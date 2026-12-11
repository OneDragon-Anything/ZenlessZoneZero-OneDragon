from __future__ import annotations

import atexit
import contextlib
import ctypes
import datetime
import os
import signal
import subprocess
import sys
import time
import traceback
from ctypes import wintypes
from pathlib import Path
from typing import TYPE_CHECKING

from colorama import Fore, Style, init

from one_dragon.launcher.splash import console_utils
from one_dragon.launcher.splash.controller import LauncherSplashController
from one_dragon.launcher.splash.models import SplashConfig, SplashLogLevel, SplashMode
from one_dragon.launcher.splash.window_probe import (
    WindowProbeResult,
    collect_process_tree_pids,
    detect_visible_target_window,
)
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import (
    LoggerConfig,
    configure_logger,
    get_log_file_path,
)
from one_dragon.utils.log_utils import (
    log as framework_log,
)

if TYPE_CHECKING:
    from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
    from one_dragon.launcher.splash.renderer import SplashRendererFactory

PYTHON_LAUNCHER_FRAMEWORK_LOG_FILE_NAME = 'python_launcher_framework.log'
_GUI_BOOT_LOG_FILE_NAME = 'gui_boot.log'
_MAX_REASON_CHARS = 160
_SOURCE_STAGES: tuple[str, ...] = (
    '01 环境核验',
    '02 代码同步',
    '03 依赖检查',
    '04 拉起面板',
)

# 初始化 colorama
init(autoreset=True)

_active_splash: LauncherSplashController | None = None
_hide_uv_window: bool = False


class _SplashFatalError(Exception):
    def __init__(self, title: str, detail: str = '') -> None:
        super().__init__(title)
        self.title = title
        self.detail = detail


def _resolve_launcher_log_dir() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / '.log'
    return Path(get_log_file_path(default_name=PYTHON_LAUNCHER_FRAMEWORK_LOG_FILE_NAME)).parent


def print_message(message: str, level: str = "INFO", flush: bool = False) -> None:
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]
    colors = {
        "DEBUG": Fore.WHITE,
        "INFO": Fore.CYAN,
        "WARNING": Fore.YELLOW,
        "ERROR": Fore.YELLOW + Style.BRIGHT,
        "PASS": Fore.GREEN,
    }
    color = colors.get(level, Fore.WHITE)
    if flush:
        print(f"{timestamp} | {color}{level}{Style.RESET_ALL} | {message}", end='\r', flush=True)
    else:
        print(f"{timestamp} | {color}{level}{Style.RESET_ALL} | {message}")

    if _active_splash is not None:
        _active_splash.log(message, level=level, replace_last=flush)


def _last_error_reason(splash: LauncherSplashController | None) -> str:
    """取最近一条 ERROR 日志，作为退出码之外的真正失败原因。"""
    if splash is None:
        return ''
    try:
        entries = splash.output_hub.snapshot_entries()
    except Exception:
        return ''
    for entry in reversed(entries):
        if entry.level is not SplashLogLevel.ERROR:
            continue
        text = entry.compact_text.strip()
        if not text:
            continue
        return text if len(text) <= _MAX_REASON_CHARS else text[:_MAX_REASON_CHARS] + '…'
    return ''


def _exception_brief() -> str:
    """取当前异常的最后一环（类型与消息），窗口只来得及显示这一行。"""
    lines = [ln.strip() for ln in traceback.format_exc().strip().splitlines() if ln.strip()]
    if not lines:
        return '未知异常'
    last = lines[-1]
    return last if len(last) <= _MAX_REASON_CHARS else last[:_MAX_REASON_CHARS] + '…'


def create_git_progress_callback():
    def _report(progress: float, message: str) -> None:
        refresh = '%' in message and 'done' not in message.lower()
        if _active_splash is not None and progress >= 0:
            _active_splash.set_progress(24.0 + max(0.0, min(1.0, float(progress))) * 34.0)
        print_message(message, 'INFO', flush=refresh)

    return _report


def _configure_runtime_logger() -> None:
    if getattr(sys, 'frozen', False):
        log_dir = Path(sys.executable).resolve().parent / '.log'
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file_path = str(log_dir / PYTHON_LAUNCHER_FRAMEWORK_LOG_FILE_NAME)
    else:
        log_file_path = get_log_file_path(default_name=PYTHON_LAUNCHER_FRAMEWORK_LOG_FILE_NAME)

    configure_logger(
        framework_log,
        LoggerConfig(
            log_file_path=log_file_path,
            add_console_handler=False,
            propagate=False,
        ),
    )

def verify_working_directory() -> str:
    """切换并校验启动器工作目录。

    Returns:
        启动器使用的工作目录。
    """
    if getattr(sys, 'frozen', False):
        cwd = str(Path(sys.executable).resolve().parent)
    else:
        cwd = os.getcwd()

    os.chdir(cwd)
    print_message(f"当前工作目录：{cwd}", "INFO")

    # 验证路径是否存在问题
    if any('\u4e00' <= char <= '\u9fff' for char in cwd):
        print_message("路径包含中文字符", "ERROR")
        sys.exit(1)
    if ' ' in cwd:
        print_message("路径中存在空格", "ERROR")
        sys.exit(1)
    print_message("目录核验通过", "PASS")

    return cwd

def configure_environment(ctx: OneDragonEnvContext, cwd):
    uv_path = ctx.env_config.uv_path
    if not uv_path or not os.path.exists(uv_path):
        print_message("获取 UV 路径失败，请运行安装程序。", "ERROR")
        sys.exit(1)

    # 配置环境变量
    print_message("开始配置环境变量...", "INFO")
    os.environ.update({
        'PYTHONPATH': os.path.join(cwd, "src"),
        'UV_DEFAULT_INDEX': ctx.env_config.pip_source,
        # uv 构建 vgamepad 时默认会弹出 ViGEmBus 驱动安装程序，启动器中跳过
        'VGAMEPAD_SKIP_VIGEMBUS_INSTALL': 'true',
    })

    for var in ['PYTHONPATH', 'UV_DEFAULT_INDEX']:
        if not os.environ.get(var):
            print_message(f"{var} 未设置", "ERROR")
            sys.exit(1)

    print_message(f"PYTHONPATH：{os.environ['PYTHONPATH']}", "PASS")
    print_message(f"UV_DEFAULT_INDEX：{os.environ['UV_DEFAULT_INDEX']}", "PASS")

def _collect_process_tree_pids(tracked_pids: set[int]) -> tuple[set[int], bool]:
    """收集已知进程树中的所有后代 PID，并返回是否仍有进程存活。"""
    return collect_process_tree_pids(tracked_pids)


def _has_visible_pyside_window(pids: set[int]) -> bool:
    """检查目标进程集合中是否已出现可见的 PySide 顶层窗口。"""
    exclude = {_active_splash.hwnd} if (_active_splash is not None and _active_splash.hwnd) else None
    hit = detect_visible_target_window(pids, exclude_hwnds=exclude)
    return hit in (WindowProbeResult.PYSIDE_WINDOW, WindowProbeResult.MODAL_DIALOG)


def _tail_log_file(log_path: Path, offset: int) -> int:
    if _active_splash is None or not log_path.is_file():
        return offset
    with contextlib.suppress(OSError):
        with log_path.open('r', encoding='utf-8', errors='replace') as f:
            f.seek(offset)
            chunk = f.read()
            new_offset = f.tell()
        if chunk:
            for line in chunk.splitlines():
                if line.strip():
                    lvl = 'ERROR' if ('Error' in line or 'Traceback' in line) else 'INFO'
                    _active_splash.log(line, level=lvl)
        return new_offset
    return offset


def _build_child_env() -> dict[str, str]:
    """构建脱离 PyInstaller onefile 临时目录的子进程环境，防止长驻 GUI 锁住 _MEI*。"""
    env = os.environ.copy()
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        meipass_norm = os.path.normcase(os.path.normpath(str(meipass)))
        if 'PATH' in env:
            parts = [
                p for p in env['PATH'].split(os.pathsep)
                if os.path.normcase(os.path.normpath(p)) != meipass_norm
            ]
            env['PATH'] = os.pathsep.join(parts)
        for key in list(env):
            if key.startswith('_PYI_') or key == '_MEIPASS2':
                env.pop(key, None)
    return env


def _run_process_in_job_object(
    cmd: list[str],
    *,
    no_windows: bool,
    watch_gui_splash: LauncherSplashController | None = None,
) -> int:
    """在 Windows Job Object 中同步运行子进程，共享当前控制台并支持 Ctrl+C 整树终止。"""
    kernel32 = ctypes.WinDLL('kernel32')
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
    JobObjectExtendedLimitInformation = 9

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    job_handle = kernel32.CreateJobObjectW(None, None)
    if not job_handle:
        raise OSError("CreateJobObjectW failed")
    job_info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    job_info.BasicLimitInformation.LimitFlags = (
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK
    )
    if not kernel32.SetInformationJobObject(
        job_handle,
        JobObjectExtendedLimitInformation,
        ctypes.byref(job_info),
        ctypes.sizeof(job_info),
    ):
        kernel32.CloseHandle(job_handle)
        raise OSError("SetInformationJobObject failed")

    process = subprocess.Popen(
        cmd,
        stdout=None,
        stderr=None,
        stdin=None,
        env=_build_child_env(),
        creationflags=subprocess.CREATE_NO_WINDOW if no_windows else 0,
        text=True,
        encoding='utf-8',
    )

    if not kernel32.AssignProcessToJobObject(job_handle, process._handle):
        try:
            process.terminate()
        finally:
            kernel32.CloseHandle(job_handle)
        raise OSError("AssignProcessToJobObject failed")

    def _cleanup() -> None:
        with contextlib.suppress(Exception):
            kernel32.CloseHandle(job_handle)

    atexit.register(_cleanup)

    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateJobObject.restype = wintypes.BOOL

    def _on_signal(signum, frame) -> None:
        del signum, frame
        if watch_gui_splash is not None:
            watch_gui_splash.close(fade=False, wait_timeout=0.5)
        # Qt 事件循环可能忽略 CTRL_BREAK/SIGINT，直接终止 Job Object 确保子进程树无残留
        with contextlib.suppress(Exception):
            kernel32.TerminateJobObject(job_handle, 130)
        with contextlib.suppress(Exception):
            process.terminate()

    signal.signal(signal.SIGINT, _on_signal)
    with contextlib.suppress(Exception):
        signal.signal(signal.SIGTERM, _on_signal)

    if watch_gui_splash is not None and watch_gui_splash.active:
        watch_gui_splash.start_gui_watchdog(
            process=process,
            timeout=90.0,
            grace_seconds=0.18,
            on_detected=lambda res: (
                print_message("主界面已弹出", "PASS")
                if res is WindowProbeResult.PYSIDE_WINDOW
                else None
            ),
        )

    try:
        return process.wait()
    finally:
        with contextlib.suppress(Exception):
            kernel32.CloseHandle(job_handle)


def wait_for_pyside_window(
        process: subprocess.Popen[bytes] | subprocess.Popen[str],
        timeout: float = 60.0,
        poll_interval: float = 0.2,
        boot_log_path: Path | None = None,
) -> bool:
    """轮询等待子进程树的可见 PySide 窗口出现。"""
    tracked_pids: set[int] = {process.pid}
    deadline = time.monotonic() + timeout
    log_offset = 0

    while True:
        if boot_log_path is not None:
            log_offset = _tail_log_file(boot_log_path, log_offset)
        tracked_pids, has_alive = _collect_process_tree_pids(tracked_pids)
        if _has_visible_pyside_window(tracked_pids):
            print_message("主界面已弹出", "PASS")
            return True

        if process.poll() is not None and not has_alive:
            if boot_log_path is not None:
                _tail_log_file(boot_log_path, log_offset)
            print_message("子进程已退出，未检测到主界面窗口", "WARNING")
            return False

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print_message(f"等待主界面超时（{timeout:.0f}秒），启动器即将退出", "WARNING")
            return False

        time.sleep(min(poll_interval, remaining))


def execute_python_script(
        ctx: OneDragonEnvContext,
        app_path: list[str],
        no_windows: bool,
        args: list[str] | None = None,
        piped: bool = False,
        attach_console: bool = False,
) -> bool:
    uv_path = ctx.env_config.uv_path
    app_module_parts = app_path.copy()
    module_name = app_module_parts[-1]
    if module_name.endswith('.py'):
        module_name = module_name[:-3]
    app_module_parts[-1] = module_name
    app_module = '.'.join(app_module_parts)

    app_module_path = Path(os.environ.get('PYTHONPATH', '')).joinpath(*app_module_parts)
    app_file_path = app_module_path.with_suffix('.py')
    if not app_file_path.is_file():
        print_message(f"PYTHONPATH 设置错误，无法找到 {app_file_path}", "ERROR")
        sys.exit(1)

    run_args = ['run', '--frozen', '-m', app_module]
    if args:
        run_args.extend(args)
        print_message(f"传递参数：{' '.join(args)}", "INFO")

    if (piped or attach_console) and os.name == 'nt':
        exit_code = _run_process_in_job_object(
            [uv_path, *run_args],
            no_windows=no_windows if piped else False,
            watch_gui_splash=_active_splash if attach_console else None,
        )
        if exit_code != 0:
            sys.exit(exit_code)
        return bool(attach_console)

    if os.name == 'nt':
        creationflags = (
            subprocess.CREATE_NO_WINDOW if no_windows else subprocess.CREATE_NEW_CONSOLE
        ) | subprocess.CREATE_NEW_PROCESS_GROUP

        boot_log_path: Path | None = None
        boot_log_file = None
        stdout_target = subprocess.DEVNULL if no_windows else None
        stderr_target = subprocess.DEVNULL if no_windows else None

        if no_windows and _active_splash is not None and _active_splash.active:
            with contextlib.suppress(OSError):
                log_dir = _resolve_launcher_log_dir()
                log_dir.mkdir(parents=True, exist_ok=True)
                boot_log_path = log_dir / _GUI_BOOT_LOG_FILE_NAME
                boot_log_file = boot_log_path.open('w', encoding='utf-8')
                stdout_target = boot_log_file
                stderr_target = subprocess.STDOUT

        try:
            process = subprocess.Popen(
                [uv_path, *run_args],
                stdin=subprocess.DEVNULL,
                stdout=stdout_target,
                stderr=stderr_target,
                env=_build_child_env(),
                creationflags=creationflags,
            )
        finally:
            if boot_log_file is not None:
                # 子进程已继承 OS 文件句柄，父进程关闭后退出也不会引发 BrokenPipeError
                boot_log_file.close()

        print_message("等待主界面弹出...", "INFO")
        if boot_log_path is not None:
            detected = wait_for_pyside_window(process, boot_log_path=boot_log_path)
            if not detected and _active_splash is not None and _active_splash.active:
                raise _SplashFatalError(
                    '主界面未能正常启动',
                    f'子进程提前退出或超时，完整引导日志见 {boot_log_path}',
                )
            return detected
        return wait_for_pyside_window(process)

    subprocess.Popen([uv_path, *run_args])
    print_message("等待主界面弹出...", "INFO")
    return False

def fetch_latest_code(ctx: OneDragonEnvContext) -> None:
    """
    获取最新代码
    """
    if not ctx.env_config.auto_update_code:
        print_message(gt('未开启代码自动更新，跳过'), "INFO")
        return
    _configure_runtime_logger()
    from one_dragon.envs.git_service import GitSyncStatus

    progress_callback = create_git_progress_callback()
    status, message = ctx.git_service.fetch_latest_code(progress_callback=progress_callback)
    if status in (GitSyncStatus.SUCCESS, GitSyncStatus.UP_TO_DATE):
        level = 'PASS'
    elif status is GitSyncStatus.RUNTIME_INCOMPATIBLE:
        message = f'{message}, {gt("继续使用当前版本")}'
        level = 'WARNING'
    elif status is GitSyncStatus.BUILTIN_TAG_UNAVAILABLE:
        message = f'{message}, {gt("继续使用内置版本")}'
        level = 'WARNING'
    elif status in (GitSyncStatus.REMOTE_UNAVAILABLE, GitSyncStatus.LOCAL_CHANGES):
        message = f'{message}, {gt("继续使用当前版本")}'
        level = 'WARNING'
    elif status is GitSyncStatus.LOCAL_UPDATE_FAILED:
        message = f'{message}, {gt("请重新运行启动器；仍然失败时请重新安装")}'
        level = 'ERROR'
    else:
        message = f'{message}, {gt("请查看日志后重试")}'
        level = 'ERROR'
    print_message(message, level)


def sync_dependencies(ctx: OneDragonEnvContext) -> None:
    """按需同步运行依赖。"""
    print_message("开始检查运行环境...", "INFO")
    if _active_splash is not None and _active_splash.active:
        def _on_uv_line(line: str) -> None:
            lvl = 'ERROR' if ('error:' in line.lower() or 'failed' in line.lower()) else 'INFO'
            _active_splash.log(line, level=lvl)

        success, msg = ctx.python_service.uv_sync_runtime_dependencies(
            line_callback=_on_uv_line,
            hide_window=_hide_uv_window,
        )
    else:
        success, msg = ctx.python_service.uv_sync_runtime_dependencies()

    print_message(msg, "PASS" if success else "ERROR")
    if not success:
        if _active_splash is not None and _active_splash.active:
            raise _SplashFatalError(
                '运行环境检查未通过',
                msg or '请重新启动程序；若问题仍然存在，请下载最新安装器重新配置运行环境。',
            )
        with contextlib.suppress(EOFError):
            input("请重新启动程序；若问题仍然存在，请下载最新安装器重新配置运行环境。按回车键退出...")
        sys.exit(1)


def run_python(
        app_path: list[str],
        no_windows: bool = True,
        args: list[str] | None = None,
        piped: bool = False,
        show_splash: bool = False,
        attach_console: bool = False,
        splash_title: str = 'OneDragon',
        splash_renderer_factory: SplashRendererFactory | None = None,
) -> None:
    global _active_splash, _hide_uv_window
    window_detected = False
    splash: LauncherSplashController | None = None

    from one_dragon.version import __version__

    if show_splash:
        cfg = SplashConfig(
            title=splash_title,
            subtitle='LAUNCHER',
            mode=SplashMode.SOURCE,
            version=__version__,
            stages=_SOURCE_STAGES,
            log_file_path=_resolve_launcher_log_dir() / 'launcher.log',
            can_toggle_console=console_utils.owns_console(),
        )
        splash = LauncherSplashController(
            cfg,
            enabled=True,
            renderer_factory=splash_renderer_factory,
        )
        if splash.start():
            _active_splash = splash
            _hide_uv_window = not attach_console
        else:
            splash = None

    try:
        if splash is not None:
            splash.set_stage(0, '正在校验运行目录与环境...', 10.0, 'ENV CHECK // PYTHONPATH & UV')
        print_message(f"OneDragon 启动器 {__version__}", "INFO")
        cwd = verify_working_directory()
        from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
        ctx = OneDragonEnvContext(prefer_bundled_config=True)
        configure_environment(ctx, cwd)

        if splash is not None:
            splash.set_stage(1, '正在检查并同步最新代码...', 24.0, 'GIT SYNC // CHECKING REMOTE')
        fetch_latest_code(ctx)

        if splash is not None:
            splash.set_stage(2, '正在检查并同步运行依赖...', 62.0, 'UV SYNC // LOCKED ENVIRONMENT')
        sync_dependencies(ctx)

        if splash is not None:
            splash.set_stage(3, '正在拉起主界面...', 88.0, 'PROCESS TREE // WATCHING Qt*QWindow*')
        if attach_console:
            window_detected = execute_python_script(
                ctx, app_path, no_windows, args, piped, attach_console=True
            )
        else:
            window_detected = execute_python_script(ctx, app_path, no_windows, args, piped)

        if window_detected and splash is not None and splash.active:
            splash.mark_done('主界面已弹出')
            time.sleep(0.18)
    except _SplashFatalError as e:
        reason = _last_error_reason(splash)
        print_message(e.title, "ERROR")
        if splash is not None and splash.active:
            detail = reason if reason and reason != e.title else e.detail
            splash.show_error(e.title, detail, wait_for_close=True)
            window_detected = True
        sys.exit(1)
    except SystemExit as e:
        reason = _last_error_reason(splash)
        print_message(f"程序已退出，状态码：{e.code}", "ERROR")
        if e.code not in (None, 0) and splash is not None and splash.active:
            detail = f'{reason}（退出码 {e.code}）' if reason else f'程序已退出，状态码：{e.code}'
            splash.show_error('启动未能完成', detail, wait_for_close=True)
            window_detected = True
        raise
    except Exception as e:
        print_message(f"出现未处理的异常：{e}", "ERROR")
        if splash is not None and splash.active:
            splash.show_error('启动出现未处理异常', _exception_brief(), wait_for_close=True)
            window_detected = True
    finally:
        if splash is not None:
            splash.close(fade=True, wait_timeout=1.5)
        _active_splash = None
        _hide_uv_window = False
        if not window_detected and not attach_console:
            time.sleep(5)
