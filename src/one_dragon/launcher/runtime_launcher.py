import contextlib
import ctypes
import importlib
import os
import signal
import sys
import traceback
from pathlib import Path

from one_dragon.launcher.exe_launcher import ExeLauncher
from one_dragon.launcher.splash import console_utils
from one_dragon.launcher.splash.controller import LauncherSplashController
from one_dragon.launcher.splash.models import SplashConfig, SplashLogLevel, SplashMode

_RUNTIME_STAGES: tuple[str, ...] = (
    '01 启动自检',
    '02 代码同步',
    '03 加载面板',
    '04 面板就绪',
)

_MAX_REASON_CHARS = 160


def _exit_detail(splash: LauncherSplashController, code: object) -> str:
    """退出码之外补上最近一条 ERROR 日志，否则用户只看得到一串数字。"""
    reason = ''
    with contextlib.suppress(Exception):
        for entry in reversed(splash.output_hub.snapshot_entries()):
            text = entry.compact_text.strip()
            if entry.level is SplashLogLevel.ERROR and text:
                reason = text
                break
    if len(reason) > _MAX_REASON_CHARS:
        reason = reason[:_MAX_REASON_CHARS] + '…'
    return f'{reason}（退出码 {code}）' if reason else f'退出码: {code}'


def _exception_brief(tb: str) -> str:
    """取 traceback 的最后一环（异常类型与消息），窗口只来得及显示这一行。"""
    lines = [ln.strip() for ln in tb.strip().splitlines() if ln.strip()]
    if not lines:
        return '未知异常'
    last = lines[-1]
    return last if len(last) <= _MAX_REASON_CHARS else last[:_MAX_REASON_CHARS] + '…'


class RuntimeLauncher(ExeLauncher):
    """集成启动器基类

    将 Python 运行时嵌入到应用目录中的启动器。
    提供代码同步、加载窗复用、控制台管理等通用功能。
    """

    def __init__(self, description: str, version: str) -> None:
        ExeLauncher.__init__(self, description, version)

    def _create_splash(self) -> LauncherSplashController:
        log_dir = (
            Path(sys.executable).resolve().parent / '.log'
            if getattr(sys, 'frozen', False)
            else Path.cwd() / '.log'
        )
        cfg = SplashConfig(
            title=self.get_splash_title(),
            subtitle='LAUNCHER',
            mode=SplashMode.RUNTIME,
            version=self.version,
            stages=_RUNTIME_STAGES,
            # 框架 logger 已写入 .log/log.txt，此处直接指向该文件，避免重复落盘
            log_file_path=log_dir / 'log.txt',
            persist_log_file=False,
            can_toggle_console=console_utils.owns_console(),
        )
        return LauncherSplashController(
            cfg,
            enabled=self.splash_enabled,
            renderer_factory=self.create_splash_renderer_factory(),
        )

    def _sync_code(self, splash: LauncherSplashController | None = None) -> None:
        """同步代码：首次运行时克隆，后续运行时自动更新"""
        pre_modules = set(sys.modules)

        from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
        from one_dragon.envs.git_service import GitSyncStatus
        from one_dragon.utils.i18_utils import gt
        from one_dragon.utils.log_utils import log
        from one_dragon.version import __version__

        if splash is not None:
            splash.attach_logger(log)
            splash.set_stage(0, '正在校验运行环境...', 16.0, 'ONEDIR FAST BOOT // RUNTIME CHECK')

        log.info(f"OneDragon 集成启动器 {__version__}")

        env_context = OneDragonEnvContext()
        env_config = env_context.env_config
        git_service = env_context.git_service
        first_run = git_service.is_initial_checkout_pending()

        if not first_run and not env_config.auto_update_code:
            log.info(gt('未开启代码自动更新，跳过'))
            if splash is not None:
                splash.set_stage(1, '已跳过代码自动更新', 65.0, 'GIT SYNC // SKIPPED')
            return

        if splash is not None:
            splash.set_stage(
                1,
                '首次运行，正在同步代码仓库...' if first_run else '正在检查并同步最新代码...',
                24.0,
                'GIT SYNC // MANIFEST COMPATIBILITY',
            )

        last_progress_printed = False

        def log_progress(progress: float, message: str) -> None:
            nonlocal last_progress_printed
            refresh = '%' in message and 'done' not in message.lower()
            if splash is not None:
                if progress >= 0:
                    splash.set_progress(24.0 + max(0.0, min(1.0, float(progress))) * 44.0)
                if refresh:
                    splash.log(message, 'INFO', replace_last=True, write_file=False)
            if refresh:
                print(message, end='\r', flush=True)
                last_progress_printed = True
                return

            if last_progress_printed:
                print(' ' * 120, end='\r', flush=True)
                last_progress_printed = False

            log.info(message)

        log.info(gt('首次运行，正在同步代码仓库...') if first_run else gt('正在检查代码更新...'))
        initial_tag = __version__ if first_run and __version__.startswith('v') and __version__ != 'v0.0.0' else None
        status, message = git_service.fetch_latest_code(log_progress, initial_tag=initial_tag)

        if status is GitSyncStatus.SUCCESS:
            log.info(message)
            self._clear_src_modules(pre_modules)
            importlib.invalidate_caches()
        elif status is GitSyncStatus.UP_TO_DATE:
            log.info(message)
        elif status is GitSyncStatus.RUNTIME_INCOMPATIBLE:
            log.warning(f'{message}, {gt("继续使用当前版本")}')
        elif status is GitSyncStatus.BUILTIN_TAG_UNAVAILABLE:
            log.warning(f'{message}, {gt("继续使用内置版本")}')
        elif status is GitSyncStatus.REMOTE_UNAVAILABLE:
            if first_run:
                err_msg = f'{message}, {gt("请稍后重试或切换代码源")}'
                log.error(err_msg)
                raise RuntimeError(err_msg)
            log.warning(f'{message}, {gt("继续使用当前版本")}')
        elif status is GitSyncStatus.LOCAL_CHANGES:
            log.warning(f'{message}, {gt("继续使用当前版本")}')
        elif status is GitSyncStatus.LOCAL_UPDATE_FAILED:
            err_msg = f'{message}, {gt("请重新运行启动器；仍然失败时请重新安装")}'
            log.error(err_msg)
            raise RuntimeError(err_msg)
        else:
            err_msg = f'{message}, {gt("请查看日志后重试")}'
            log.error(err_msg)
            raise RuntimeError(err_msg)

    @staticmethod
    def _clear_src_modules(pre_modules: set[str]) -> None:
        """清除同步期间加载的源码模块，不清除运行时和第三方模块。"""
        src_dir = (Path(sys.executable).parent / 'src').resolve()
        if not src_dir.is_dir():
            return

        for name in set(sys.modules) - pre_modules:
            module = sys.modules.get(name)
            module_file = getattr(module, '__file__', None)
            if module_file is None or not Path(module_file).resolve().is_relative_to(src_dir):
                continue

            del sys.modules[name]

    @staticmethod
    def _hide_console() -> None:
        """隐藏自有控制台窗口，不隐藏继承自外部终端的窗口。"""
        console_utils.hide_console_window()

    @staticmethod
    def _show_fatal_error(error_info: str) -> None:
        """显示致命错误对话框并退出"""
        ctypes.windll.user32.MessageBoxW(
            None,
            f"启动失败，报错信息如下:\n{error_info}",
            "OneDragon 集成启动器",
            0x10,
        )
        sys.exit(1)

    def run_onedragon_mode(self, launch_args: list[str]) -> None:
        try:
            self._sync_code()
            self._do_run_onedragon(launch_args)
        except Exception:
            self._show_fatal_error(traceback.format_exc())

    def run_gui_mode(self) -> None:
        splash = self._create_splash()
        splash_started = splash.start()
        try:
            self._sync_code(splash=splash)
            if not self.attach_console:
                self._hide_console()
            else:
                # 终端启动同进程 GUI 时恢复 SIGINT 默认处理，确保 Ctrl+C 可直接打断 Qt 事件循环
                with contextlib.suppress(Exception):
                    signal.signal(signal.SIGINT, signal.SIG_DFL)

            if splash_started:
                splash.set_stage(2, '正在加载主界面与资源服务...', 78.0, 'IN-PROCESS // LOADING PYSIDE6 UI')
                splash.log('正在加载主界面模块...', 'INFO', write_file=False)
                splash.start_gui_watchdog(
                    pids={os.getpid()},
                    timeout=120.0,
                    grace_seconds=0.18,
                )
            self._do_run_gui()
        except SystemExit as exc:
            if exc.code not in (None, 0) and splash.active:
                splash.show_error('启动器异常退出', _exit_detail(splash, exc.code), wait_for_close=True)
            raise
        except Exception:
            tb = traceback.format_exc()
            if splash.active:
                splash.show_error('启动失败', _exception_brief(tb), wait_for_close=True)
                sys.exit(1)
            self._show_fatal_error(tb)
        finally:
            splash.close(fade=True, wait_timeout=1.5)

    def _do_run_onedragon(self, launch_args: list[str]) -> None:
        """运行一条龙模式，子类实现"""
        pass

    def _do_run_gui(self) -> None:
        """运行GUI模式，子类实现"""
        pass
