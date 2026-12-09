from __future__ import annotations

import argparse
import ctypes
import importlib
import json
import os
import subprocess
import sys
import traceback
from dataclasses import dataclass
from importlib.machinery import PathFinder
from pathlib import Path
from types import ModuleType

import pyuac

from one_dragon.launcher import launch_options
from one_dragon.launcher.runtime_launcher_bootstrap import runtime_layout
from one_dragon.launcher.runtime_launcher_bootstrap.builtin_source_validator import (
    BuiltinSourceValidator,
)
from one_dragon.launcher.runtime_launcher_bootstrap.profile import (
    RuntimeLauncherProfile,
)
from one_dragon.launcher.runtime_launcher_bootstrap.source_packages import (
    SourcePackageFinder,
)
from one_dragon.version import __version__

_UPDATE_TRANSACTION_MODULE = 'one_dragon.envs.launcher_update_transaction'
"""启动器替换事务所在模块，从所选源码树加载，不冻结。"""


@dataclass(frozen=True, slots=True)
class LauncherOptions:
    """集成启动器解析后的命令行选项。"""

    show_version: bool
    onedragon: bool
    recovery: bool
    launch_args: tuple[str, ...] = ()
    """转交给一条龙应用的参数，只在 onedragon 为 True 时使用。"""


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    install_root: Path
    external_src: Path
    builtin_src: Path
    builtin_manifest: Path
    failure_log: Path

    @classmethod
    def from_executable(cls, executable: Path) -> RuntimePaths:
        """根据集成启动器路径建立三层源码位置。"""
        install_root = executable.resolve().parent
        builtin_root = (
            install_root
            / runtime_layout.RUNTIME_DIR
            / runtime_layout.BUILTIN_SOURCE_DIR
        )
        return cls(
            install_root=install_root,
            external_src=install_root / runtime_layout.EXTERNAL_SOURCE_DIR,
            builtin_src=builtin_root / runtime_layout.BUILTIN_SOURCE_SUBDIR,
            builtin_manifest=builtin_root / runtime_layout.BUILTIN_MANIFEST,
            failure_log=(
                install_root
                / runtime_layout.LOG_DIR
                / runtime_layout.STARTUP_ERROR_LOG
            ),
        )


class RuntimeLauncherSupervisor:
    """冻结启动内核，负责源码选择、ready 判定和进程级回退。"""

    def __init__(
        self,
        paths: RuntimePaths,
        version: str,
        profile: RuntimeLauncherProfile,
    ) -> None:
        self.paths: RuntimePaths = paths
        self.version: str = version
        self.profile: RuntimeLauncherProfile = profile
        self.ready: bool = False

    def run_normal(self, options: LauncherOptions) -> int:
        """使用安装目录外部源码启动正常应用。"""
        try:
            self._validate_external_source()
            self._activate_source(
                self.paths.external_src,
                runtime_layout.RUNTIME_MODE_EXTERNAL,
            )
            os.environ.pop(runtime_layout.SOURCE_SYNC_FAILURE_ENV, None)
            pre_modules = set(sys.modules)
            self._restore_interrupted_update()
            self._sync_external_source(pre_modules)

            runtime_entry = importlib.import_module(
                self.profile.runtime_entry_module
            )
            if options.onedragon:
                result = runtime_entry.run_onedragon(
                    list(options.launch_args),
                    self.mark_ready,
                )
            else:
                self._hide_console()
                result = runtime_entry.run_gui(self.mark_ready)

            exit_code = int(result or 0)
            if not self.ready:
                if not options.onedragon and exit_code == 0:
                    return 0
                raise RuntimeError('应用在 ready 前退出')
            return exit_code
        except SystemExit as exc:
            if self.ready:
                # ready 之后业务入口主动退出（例如参数错误）是正常的命令行结果，
                # 不弹对话框，避免卡住无人值守的定时任务。
                return self._get_exit_code(exc)
            return self._start_recovery_process(self._format_failure(exc))
        except Exception as exc:
            error_info = self._format_failure(exc)
            if self.ready:
                self._show_fatal_error('运行失败', error_info)
                return 1
            return self._start_recovery_process(error_info)

    @staticmethod
    def _get_exit_code(exc: SystemExit) -> int:
        """把 SystemExit 转成进程退出码，非整数的退出信息写到 stderr 并按失败处理。"""
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1

    def run_recovery(self) -> int:
        """只使用内置源码启动轻量恢复界面。"""
        try:
            self._validate_builtin_source()
            self._activate_source(
                self.paths.builtin_src,
                runtime_layout.RUNTIME_MODE_RECOVERY,
            )
            self._restore_interrupted_update()
            self._hide_console()
            recovery_entry = importlib.import_module(
                self.profile.recovery_entry_module
            )
            return int(recovery_entry.main(launcher_version=self.version) or 0)
        except (Exception, SystemExit) as exc:
            self._show_fatal_error(
                '恢复模式启动失败',
                self._format_failure(exc),
            )
            return 1

    def _sync_external_source(self, pre_modules: set[str]) -> None:
        """同步外部源码；能确认现有源码完好时，同步失败不阻止启动。

        失败信息通过环境变量交给主程序提示用户，可以从主程序进入恢复模式。
        源码可能被改了一半、或入口文件已不完整时，异常继续抛出进入恢复模式。
        """
        try:
            source_changed = bool(self.profile.sync_source(self.version))
        except Exception as exc:
            # 同步过程中加载的模块可能来自改动前的源码，统一清掉后再校验入口
            self._clear_source_modules(pre_modules, self.paths.external_src)
            importlib.invalidate_caches()
            if not getattr(exc, 'source_intact', False):
                raise
            self._validate_external_source()
            traceback.print_exc()
            os.environ[runtime_layout.SOURCE_SYNC_FAILURE_ENV] = json.dumps(
                {
                    'stage': str(getattr(exc, 'stage', '') or ''),
                    'reason': self._summarize_error(exc),
                    'target': str(getattr(exc, 'target', '') or ''),
                },
                ensure_ascii=False,
            )
            return
        if source_changed:
            self._clear_source_modules(pre_modules, self.paths.external_src)
            importlib.invalidate_caches()

    @staticmethod
    def _summarize_error(exc: BaseException, max_length: int = 200) -> str:
        """取异常消息的第一行作为给用户看的原因摘要。"""
        lines = str(exc).strip().splitlines()
        summary = lines[0] if lines else type(exc).__name__
        if len(summary) > max_length:
            summary = summary[:max_length] + '...'
        return summary

    @staticmethod
    def _restore_interrupted_update() -> None:
        """处理上次没有走完的启动器替换事务，每次启动只在这里执行一次。

        事务代码属于所选源码树，因此必须在激活源码之后、导入业务入口之前调用；
        一条龙、GUI 和恢复模式都会经过这里。处理失败只打印错误，不阻止启动。
        """
        try:
            transaction_module = importlib.import_module(_UPDATE_TRANSACTION_MODULE)
            transaction_module.LauncherUpdateTransaction().restore_interrupted()
        except Exception:
            traceback.print_exc()

    def mark_ready(self) -> None:
        """记录业务应用已经越过自动回退边界。"""
        self.ready = True

    def _validate_external_source(self) -> None:
        """确认外部源码目录和项目入口文件存在。"""
        if not self.paths.external_src.is_dir():
            raise FileNotFoundError(
                f'缺少外部源码目录: {self.paths.external_src}'
            )
        missing = [
            relative_path
            for relative_path in self.profile.required_external_files
            if not (self.paths.external_src / relative_path).is_file()
        ]
        if missing:
            raise FileNotFoundError(
                f'外部源码入口不完整: {", ".join(missing)}'
            )

    def _validate_builtin_source(self) -> None:
        """确认内置源码清单与当前启动内核匹配。"""
        BuiltinSourceValidator(
            self.paths.builtin_src,
            self.paths.builtin_manifest,
            self.version,
            self.profile,
        ).validate()

    def _activate_source(self, source_root: Path, mode: str) -> None:
        """只激活选中的一棵业务源码树。

        冻结包（one_dragon、one_dragon.launcher、one_dragon.version、
        项目入口父包等）在调用前已经由启动内核和项目入口的顶层导入加载，
        之后才把源码根追加到 sys.path 末尾。顺序不能反：若先放入源码路径，
        磁盘上的同名模块（例如 one_dragon.version）可能先于冻结版本被加载。

        冻结包只包含白名单内的模块，其余子模块要从磁盘源码加载。PyInstaller
        的冻结查找器对冻结包只查 PYZ 和 _MEIPASS 下的同名目录，因此需要给
        每个已加载的包追加所选源码中的对应目录，并在 PathFinder 前插入
        SourcePackageFinder，覆盖之后才首次导入的包。
        """
        selected = source_root.resolve()
        candidate_roots = (
            self.paths.external_src.resolve(),
            self.paths.builtin_src.resolve(),
        )
        retained: list[str] = []
        for entry in sys.path:
            try:
                entry_path = Path(entry).resolve()
            except (OSError, RuntimeError, ValueError):
                retained.append(entry)
                continue
            if entry_path not in candidate_roots:
                retained.append(entry)
        sys.path[:] = [*retained, str(selected)]

        finder = SourcePackageFinder(selected, candidate_roots)
        sys.meta_path[:] = [
            entry for entry in sys.meta_path
            if not isinstance(entry, SourcePackageFinder)
        ]
        sys.meta_path.insert(sys.meta_path.index(PathFinder), finder)
        for package_name, package in tuple(sys.modules.items()):
            package_path = getattr(package, '__path__', None)
            if package_path is None:
                continue
            package.__path__ = finder.package_paths(package_name, package_path)
            spec = getattr(package, '__spec__', None)
            if spec is not None and spec.submodule_search_locations is not None:
                spec.submodule_search_locations = package.__path__
        importlib.invalidate_caches()

        if mode == runtime_layout.RUNTIME_MODE_RECOVERY:
            sys.dont_write_bytecode = True
        os.environ[runtime_layout.SOURCE_ROOT_ENV] = str(selected)
        os.environ[runtime_layout.RUNTIME_MODE_ENV] = mode

    @staticmethod
    def _is_module_under_root(module: ModuleType | None, resolved_root: Path) -> bool:
        """判断模块或命名空间包是否来自指定源码根。"""
        if module is None:
            return False
        candidates: list[str] = []
        module_file = getattr(module, '__file__', None)
        if module_file is not None:
            candidates.append(module_file)
        else:
            module_path = getattr(module, '__path__', None)
            if module_path is not None:
                candidates.extend(module_path)
        for candidate in candidates:
            try:
                if Path(candidate).resolve().is_relative_to(resolved_root):
                    return True
            except (OSError, RuntimeError, ValueError):
                continue
        return False

    @classmethod
    def _clear_source_modules(
        cls,
        pre_modules: set[str],
        source_root: Path,
    ) -> None:
        """源码更新后清除本轮从外部源码加载的模块及父包上的旧引用。"""
        resolved_root = source_root.resolve()
        for name in sorted(set(sys.modules) - pre_modules, reverse=True):
            module = sys.modules.get(name)
            if not cls._is_module_under_root(module, resolved_root):
                continue
            del sys.modules[name]
            parent_name, sep, attr = name.rpartition('.')
            if sep:
                parent = sys.modules.get(parent_name)
                if parent is not None and getattr(parent, attr, None) is module:
                    delattr(parent, attr)

    def _start_recovery_process(self, error_info: str) -> int:
        """把启动失败原因写入日志供排查，并拉起恢复模式进程。"""
        try:
            self.paths.failure_log.parent.mkdir(parents=True, exist_ok=True)
            self.paths.failure_log.write_text(error_info, encoding='utf-8')
            env = os.environ.copy()
            env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
            for key in (
                runtime_layout.SOURCE_ROOT_ENV,
                runtime_layout.RUNTIME_MODE_ENV,
                runtime_layout.SOURCE_SYNC_FAILURE_ENV,
            ):
                env.pop(key, None)
            subprocess.Popen(
                [sys.executable, runtime_layout.RECOVERY_ARGUMENT],
                cwd=self.paths.install_root,
                env=env,
                close_fds=True,
            )
        except Exception:
            fallback_error = (
                f'{error_info}\n\n拉起恢复模式失败:\n'
                f'{traceback.format_exc()}'
            )
            self._show_fatal_error('启动失败', fallback_error)
        return 1

    @staticmethod
    def _format_failure(exc: BaseException) -> str:
        """把启动异常格式化成可写入日志的文本。"""
        if isinstance(exc, SystemExit):
            prefix = f'业务入口在 ready 前退出，退出码: {exc.code}\n'
        else:
            prefix = ''
        return prefix + ''.join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )

    @staticmethod
    def _hide_console() -> None:
        """隐藏当前控制台窗口。"""
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)

    def _show_fatal_error(self, title: str, error_info: str) -> None:
        """显示无法继续启动时的错误对话框。"""
        ctypes.windll.user32.MessageBoxW(
            None,
            f'{title}，报错信息如下:\n{error_info}',
            self.profile.application_name,
            0x10,
        )


def _parse_args(
    argv: list[str] | None = None,
    application_name: str = 'Application launcher',
) -> LauncherOptions | None:
    """解析集成启动器命令行参数；参数组合不合法时输出错误并返回 None。"""
    parser = argparse.ArgumentParser(
        description=application_name,
        add_help=False,
    )
    parser.add_argument('-h', '--help', action='help', help='显示帮助信息')
    launch_options.add_launcher_arguments(parser)
    launch_options.add_common_arguments(parser)
    parser.add_argument(
        runtime_layout.RECOVERY_ARGUMENT,
        action='store_true',
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args(argv)
    if not args.onedragon and launch_options.has_onedragon_only_arguments(args):
        print(launch_options.ONEDRAGON_ONLY_ERROR)
        return None
    return LauncherOptions(
        show_version=bool(args.version),
        onedragon=bool(args.onedragon),
        recovery=bool(args.runtime_recovery),
        launch_args=tuple(launch_options.build_launch_args(args)),
    )


def main(
    profile: RuntimeLauncherProfile,
    argv: list[str] | None = None,
) -> int:
    """使用具体项目配置运行集成启动器。"""
    paths = RuntimePaths.from_executable(Path(sys.executable))
    options = _parse_args(argv, profile.application_name)
    if options is None:
        return 1
    if options.show_version:
        launch_options.print_version(profile.application_name, __version__)
        return 0

    if not pyuac.isUserAdmin():
        pyuac.runAsAdmin(sys.argv, wait=False)
        return 0

    supervisor = RuntimeLauncherSupervisor(paths, __version__, profile)
    if options.recovery:
        return supervisor.run_recovery()
    return supervisor.run_normal(options)
