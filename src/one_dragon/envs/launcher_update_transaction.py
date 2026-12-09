import gc
import importlib
import os
import shutil
import sys
import time
from importlib import metadata
from pathlib import Path
from typing import Literal

from one_dragon.launcher.runtime_launcher_bootstrap.runtime_layout import (
    LAUNCHER_BACKUP,
    LAUNCHER_EXE,
    LAUNCHER_UPDATE_MARKER,
    RUNTIME_DIR,
    RUNTIME_DIR_BACKUP,
    RUNTIME_LAUNCHER_BACKUP,
    RUNTIME_LAUNCHER_EXE,
    RUNTIME_UPDATE_MARKER,
    LauncherType,
)
from one_dragon.utils import os_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log

LauncherUpdateMarkerState = Literal['rollback', 'cleanup']

_MODULES_NEEDED_DURING_SWAP: tuple[str, ...] = (
    'linecache',
    'shutil',
    'subprocess',
    'tokenize',
    'traceback',
    'encodings.utf_8',
)
"""替换期间和之后可能用到的标准库模块。

集成启动器替换时 .runtime 会被改名，之后进程无法再从 .runtime 加载尚未导入的
标准库或第三方模块；在改名前先导入，避免回滚、写日志或重启时因导入失败中断。
"""


class LauncherUpdateTransaction:
    """管理一次启动器替换的备份、回滚和清理。

    apply() 一次完成备份 → 放入新文件 → 标记清理 → 收尾，任一步失败都会按事务
    标记回滚；restore_interrupted() 在下次启动时处理上次没有走完的事务。
    """

    def apply(self, launcher_type: LauncherType, staging_dir: Path) -> None:
        """用已校验的暂存目录替换启动器，失败时回滚到原启动器。

        Args:
            launcher_type: 启动器类型。
            staging_dir: 已通过校验的暂存目录，包含新 exe（集成启动器还有 .runtime）。
        """
        for module_name in _MODULES_NEEDED_DURING_SWAP:
            importlib.import_module(module_name)
        work_dir = Path(os_utils.get_work_dir())
        staged_exe = staging_dir / self.get_exe_name(launcher_type)
        staged_runtime = staging_dir / RUNTIME_DIR

        self._prepare(launcher_type)
        try:
            staged_exe.replace(work_dir / staged_exe.name)
            if launcher_type == 'runtime':
                staged_runtime.rename(work_dir / RUNTIME_DIR)
            self._mark_cleanup(launcher_type)
            self._finish(launcher_type, True)
        except Exception:
            self._rollback_if_needed(launcher_type)
            raise

    def ensure_replaceable(self, launcher_type: LauncherType, staging_dir: Path) -> None:
        """在改动任何文件前确认替换可以进行，不能进行时抛出异常。

        先按启动时同样的规则处理遗留备份，再检查是否还剩未确认的备份，以及暂存目录
        和安装目录是否在同一个卷上（跨卷无法原子改名）。

        Args:
            launcher_type: 启动器类型。
            staging_dir: 已通过校验的暂存目录。
        """
        self.restore_interrupted()
        if self._has_backup(launcher_type):
            raise RuntimeError(gt('发现未确认的旧启动器备份，请先处理后重试'))
        work_dir = Path(os_utils.get_work_dir())
        if os.stat(staging_dir).st_dev != os.stat(work_dir).st_dev:
            raise RuntimeError(gt('启动器暂存目录与安装目录不在同一磁盘，无法替换'))

    @staticmethod
    def get_exe_name(launcher_type: LauncherType) -> str:
        """返回启动器类型对应的 exe 文件名。"""
        return RUNTIME_LAUNCHER_EXE if launcher_type == 'runtime' else LAUNCHER_EXE

    @staticmethod
    def _get_backup_name(launcher_type: LauncherType) -> str:
        """返回启动器类型对应的备份文件名。"""
        return RUNTIME_LAUNCHER_BACKUP if launcher_type == 'runtime' else LAUNCHER_BACKUP

    @staticmethod
    def _get_marker_path(launcher_type: LauncherType) -> Path:
        """返回本次替换事务的标记文件。"""
        name = (
            RUNTIME_UPDATE_MARKER
            if launcher_type == 'runtime'
            else LAUNCHER_UPDATE_MARKER
        )
        return Path(os_utils.get_work_dir()) / name

    def _write_marker(
        self,
        launcher_type: LauncherType,
        state: LauncherUpdateMarkerState = 'rollback',
    ) -> None:
        """写入事务阶段，供下次启动决定回滚或清理。"""
        marker = self._get_marker_path(launcher_type)
        marker.write_text(f'{launcher_type}:{state}', encoding='utf-8')

    def _read_marker_state(
        self,
        launcher_type: LauncherType,
    ) -> LauncherUpdateMarkerState:
        """读取事务阶段；标记缺失或无法读取时按需要回滚处理。"""
        marker = self._get_marker_path(launcher_type)
        try:
            value = marker.read_text(encoding='utf-8').strip()
        except OSError:
            return 'rollback'
        return 'cleanup' if value == f'{launcher_type}:cleanup' else 'rollback'

    def _remove_marker(self, launcher_type: LauncherType) -> None:
        """删除本次替换事务的标记文件。"""
        self._get_marker_path(launcher_type).unlink(missing_ok=True)

    def _has_backup(self, launcher_type: LauncherType) -> bool:
        """返回当前是否存在属于该启动器类型的备份。"""
        work_dir = Path(os_utils.get_work_dir())
        backup_path = work_dir / self._get_backup_name(launcher_type)
        return backup_path.exists() or (
            launcher_type == 'runtime'
            and (work_dir / RUNTIME_DIR_BACKUP).exists()
        )

    def _prepare(self, launcher_type: LauncherType) -> None:
        """为本次替换建立事务标记，再备份启动器。"""
        if self._has_backup(launcher_type):
            raise RuntimeError(gt('发现未确认的旧启动器备份，请先处理后重试'))
        self._write_marker(launcher_type)
        try:
            self._swap_backup(launcher_type, backup=True)
        except Exception:
            if not self._has_backup(launcher_type):
                self._remove_marker(launcher_type)
            raise

    def _mark_cleanup(self, launcher_type: LauncherType) -> None:
        """标记新启动器已经就位，下次启动只清理备份。"""
        self._write_marker(launcher_type, 'cleanup')

    def _finish(self, launcher_type: LauncherType, success: bool) -> None:
        """更新成功时安排清理备份，失败时回滚原启动器。"""
        if not success:
            self._swap_backup(launcher_type, backup=False)
            self._remove_marker(launcher_type)
            return
        if launcher_type == 'runtime':
            # 当前进程可能仍占用已改名的 exe 和 .runtime 备份，Windows 无法立即删除。
            # 保留到下次启动，由事务标记证明这些备份属于本次更新。
            log.info('集成启动器更新完成，备份将在下次启动时清理')
            return
        try:
            self._cleanup_backup(launcher_type)
        except Exception:
            # 新启动器已经就位，备份清理失败不应让更新显示为失败；保留 cleanup 标记，
            # 下次启动由 restore_interrupted() 重试。
            log.error('启动器已替换，但备份清理未完成，将在下次启动重试', exc_info=True)
            return
        self._remove_marker(launcher_type)

    def _rollback_if_needed(self, launcher_type: LauncherType) -> None:
        """替换失败且备份还在时回滚；新文件已就位则留给下次启动清理。"""
        marker_state = self._read_marker_state(launcher_type)
        if marker_state == 'cleanup':
            log.error('启动器已替换，但备份清理未完成，将在下次启动重试')
        elif self._has_backup(launcher_type):
            self._finish(launcher_type, False)
        else:
            self._remove_marker(launcher_type)

    @staticmethod
    def _is_running_from_current_runtime(launcher_type: LauncherType) -> bool:
        """返回当前进程是否正从安装目录里的 .runtime 运行。

        能走到这里说明现有 exe 和 .runtime 已经成功启动，回滚会删除正在使用的
        .runtime，只能当作新启动器已就位处理。
        """
        if launcher_type != 'runtime' or not getattr(sys, 'frozen', False):
            return False
        meipass = getattr(sys, '_MEIPASS', '')
        if not meipass:
            return False
        runtime_dir = Path(os_utils.get_work_dir()) / RUNTIME_DIR
        return os.path.normcase(os.path.realpath(meipass)) == os.path.normcase(
            os.path.realpath(runtime_dir)
        )

    def restore_interrupted(self) -> None:
        """启动时处理上次没走完的替换事务。

        有事务标记的备份按标记回滚或清理；没有标记的备份是旧版更新流程的遗留，
        现有启动器完整时直接清理，不完整时保留现场。
        """
        work_dir = Path(os_utils.get_work_dir())
        for launcher_type in ('launcher', 'runtime'):
            marker = self._get_marker_path(launcher_type)
            has_backup = self._has_backup(launcher_type)
            if not has_backup and not marker.exists():
                continue

            exe_path = work_dir / self.get_exe_name(launcher_type)
            current_valid = exe_path.is_file() and exe_path.stat().st_size > 0
            if launcher_type == 'runtime':
                current_valid = current_valid and (work_dir / RUNTIME_DIR).is_dir()

            if not marker.exists():
                if not current_valid:
                    log.warning(
                        f'发现没有事务标记的旧启动器备份，但现有启动器不完整，保留现场: '
                        f'{self._get_backup_name(launcher_type)}'
                    )
                    continue
                log.info(f'清理旧版更新流程遗留的启动器备份: {launcher_type}')
                try:
                    self._cleanup_backup(launcher_type)
                except Exception:
                    log.error(
                        f'清理遗留启动器备份未完成，将在下次启动重试: {launcher_type}',
                        exc_info=True,
                    )
                continue

            marker_state = self._read_marker_state(launcher_type)
            if marker_state == 'rollback' and self._is_running_from_current_runtime(
                launcher_type
            ):
                marker_state = 'cleanup'
            try:
                if marker_state == 'cleanup' and current_valid:
                    self._cleanup_backup(launcher_type)
                else:
                    self._swap_backup(launcher_type, backup=False)
                self._remove_marker(launcher_type)
            except Exception:
                log.error(
                    f'启动器更新事务恢复未完成，将在下次启动重试: {launcher_type}',
                    exc_info=True,
                )

    @staticmethod
    def _release_runtime_dir_handles() -> None:
        """释放进程内可能挡住 .runtime 目录改名的文件句柄。

        importlib.metadata 扫描 sys.path 时会把 base_library.zip 用 zipfile 打开，
        并把 zipfile.Path 挂在被 lru_cache 缓存的 FastPath 上，句柄不再释放。
        Windows 下会让 .runtime 目录改名报 WinError 5。
        清掉该缓存并回收引用后，句柄才会真正关闭。
        """
        metadata.FastPath.__new__.cache_clear()
        importlib.invalidate_caches()
        gc.collect()

    def _rename_runtime_dir(self, src: Path, dst: Path) -> None:
        """重命名 .runtime 相关目录；失败时释放进程内句柄后重试。"""
        last_error: OSError | None = None
        for attempt in range(3):
            try:
                src.rename(dst)
                return
            except OSError as error:
                last_error = error
                if attempt == 0:
                    log.warning(
                        f'重命名目录失败，释放文件句柄后重试: {src.name} -> {dst.name} {error}'
                    )
                self._release_runtime_dir_handles()
                time.sleep(0.3)
        if last_error is not None:
            raise last_error

    def _swap_backup(self, launcher_type: LauncherType, backup: bool) -> None:
        """备份或回滚启动器文件。"""
        work_dir = Path(os_utils.get_work_dir())
        exe_path = work_dir / self.get_exe_name(launcher_type)
        backup_path = work_dir / self._get_backup_name(launcher_type)
        runtime_path = work_dir / RUNTIME_DIR
        runtime_backup_path = work_dir / RUNTIME_DIR_BACKUP

        if backup:
            exe_backed_up = False
            try:
                if exe_path.exists():
                    exe_path.replace(backup_path)
                    exe_backed_up = True
                    log.info(f'备份文件: {exe_path.name} -> {backup_path.name}')
                if launcher_type == 'runtime' and runtime_path.exists():
                    self._rename_runtime_dir(runtime_path, runtime_backup_path)
                    log.info(
                        f'备份目录: {runtime_path.name} -> {runtime_backup_path.name}'
                    )
            except Exception:
                log.error('备份启动器失败', exc_info=True)
                if exe_backed_up and backup_path.exists():
                    try:
                        backup_path.replace(exe_path)
                    except Exception:
                        log.error('恢复已备份的启动器文件失败', exc_info=True)
                raise
            return

        rollback_errors: list[Exception] = []
        if backup_path.exists():
            try:
                backup_path.replace(exe_path)
                log.info(f'回滚文件: {backup_path.name} -> {exe_path.name}')
            except Exception as error:
                rollback_errors.append(error)
                log.error(f'回滚文件失败 {backup_path.name}', exc_info=True)

        if launcher_type == 'runtime' and runtime_backup_path.exists():
            try:
                if runtime_path.exists():
                    shutil.rmtree(runtime_path)
                self._rename_runtime_dir(runtime_backup_path, runtime_path)
                log.info(
                    f'回滚目录: {runtime_backup_path.name} -> {runtime_path.name}'
                )
            except Exception as error:
                rollback_errors.append(error)
                log.error(f'回滚目录失败 {runtime_backup_path.name}', exc_info=True)

        if rollback_errors:
            raise RuntimeError(gt('启动器回滚未完成')) from rollback_errors[0]

    @staticmethod
    def _remove_with_retry(path: Path, is_dir: bool) -> None:
        """删除备份文件或目录；重启后旧进程可能仍在释放句柄，遇占用短重试。"""
        for attempt in range(5):
            try:
                if is_dir:
                    shutil.rmtree(path)
                else:
                    path.unlink()
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.3)

    def _cleanup_backup(self, launcher_type: LauncherType) -> None:
        """删除启动器备份文件和集成启动器的运行时备份目录。"""
        work_dir = Path(os_utils.get_work_dir())
        cleanup_errors: list[Exception] = []
        backup_name = self._get_backup_name(launcher_type)
        backup_path = work_dir / backup_name
        if backup_path.exists():
            try:
                self._remove_with_retry(backup_path, is_dir=False)
                log.info(f'删除备份文件: {backup_name}')
            except Exception as error:
                cleanup_errors.append(error)
                log.error(f'删除备份文件失败 {backup_name}: {error}')

        if launcher_type == 'runtime':
            runtime_backup_path = work_dir / RUNTIME_DIR_BACKUP
            if runtime_backup_path.exists():
                try:
                    self._remove_with_retry(runtime_backup_path, is_dir=True)
                    log.info(f'删除备份目录: {RUNTIME_DIR_BACKUP}')
                except Exception as error:
                    cleanup_errors.append(error)
                    log.error(f'删除备份目录失败 {RUNTIME_DIR_BACKUP}: {error}')

        if cleanup_errors:
            raise RuntimeError(gt('启动器备份清理未完成')) from cleanup_errors[0]
