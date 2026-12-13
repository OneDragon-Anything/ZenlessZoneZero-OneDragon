"""启动器层的控制台、标准流与 UAC 提权工具（Windows 优先，非 Windows 安全降级）。

统一收口标准流兜底（``consoleAllocationPolicy=detached`` 等无控制台启动场景）、
按需附着/分配控制台、控制台显隐与归属探测以及纯 ``ctypes`` 提权，避免冻结包
（``one_dragon.launcher``）反向依赖 ``one_dragon.devtools`` 或散落多套实现。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from typing import IO

_SW_HIDE = 0
_SW_SHOWNORMAL = 1
_SW_SHOW = 5
_ERROR_CANCELLED = 1223
_ATTACH_PARENT_PROCESS = 0xFFFFFFFF

# 使用私有 WinDLL 实例，避免修改全局 ctypes.windll.* 的 argtypes/restype 污染同进程第三方库
_KERNEL32: ctypes.WinDLL | None = None
_USER32: ctypes.WinDLL | None = None
_SHELL32: ctypes.WinDLL | None = None


def _k32() -> ctypes.WinDLL:
    global _KERNEL32
    if _KERNEL32 is None:
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetConsoleWindow.restype = wintypes.HWND
        k.FreeConsole.restype = wintypes.BOOL
        k.AttachConsole.argtypes = [wintypes.DWORD]
        k.AttachConsole.restype = wintypes.BOOL
        k.AllocConsole.argtypes = []
        k.AllocConsole.restype = wintypes.BOOL
        _KERNEL32 = k
    return _KERNEL32


def _u32() -> ctypes.WinDLL:
    global _USER32
    if _USER32 is None:
        u = ctypes.WinDLL('user32')
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        _USER32 = u
    return _USER32


def _s32() -> ctypes.WinDLL:
    global _SHELL32
    if _SHELL32 is None:
        s = ctypes.WinDLL('shell32', use_last_error=True)
        s.IsUserAnAdmin.restype = wintypes.BOOL
        _SHELL32 = s
    return _SHELL32


def _open_fd(fd: int, mode: str) -> IO[str] | None:
    """接管已存在的标准输出句柄；句柄无效时返回 None。"""
    try:
        # 管道或文件重定向场景下该文件描述符有效
        return open(fd, mode, encoding='utf-8', errors='replace', closefd=False)
    except OSError:
        return None


def bootstrap_standard_streams() -> None:
    """无控制台启动时确保 ``sys.stdout`` / ``sys.stderr`` 可用。

    在 Win11 24H2+ ``consoleAllocationPolicy=detached`` 双击/提权或窗口子系统下，
    进程没有控制台时 ``sys.stdout`` / ``sys.stderr`` 为 ``None``，任何 ``print`` 都会崩溃：
    - 若父进程传入了有效管道/重定向句柄，直接接管对应 fd；
    - 否则兜底重定向到 ``os.devnull``，保证日志写文件与界面启动不受影响。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return

    for name, fd, mode in (('stdout', 1, 'w'), ('stderr', 2, 'w')):
        if getattr(sys, name) is not None:
            continue
        stream = _open_fd(fd, mode)
        if stream is None:
            # 空设备供整个进程生命周期使用，不能交给 with 管理
            stream = open(os.devnull, mode, encoding='utf-8')  # noqa: SIM115
        setattr(sys, name, stream)


def stdout_is_redirected() -> bool:
    """标准输出是否指向有效句柄（管道或文件重定向）。

    Windows UCRT 保留了 fd 0/1/2 槽位，``bootstrap_standard_streams`` 兜底打开
    ``os.devnull`` 时会分配 fd >= 3，因此 ``os.fstat(1)`` 成功说明输出已被外部接管，
    不应再改绑到新建控制台。
    """
    try:
        os.fstat(1)
    except OSError:
        return False
    return True


def attach_console() -> bool:
    """无控制台场景下按需附着父控制台或新建控制台，并把标准流改绑到 ``CONIN$`` / ``CONOUT$``。

    用于 ``consoleAllocationPolicy=detached`` 下通过快捷方式、计划任务或普通终端 UAC 提权
    带参数启动（如 ``--onedragon`` / ``--console``）时确保控制台可见且可实时输出。
    """
    if sys.platform != 'win32':
        return False

    kernel32 = _k32()
    if not kernel32.AttachConsole(_ATTACH_PARENT_PROCESS):
        if not kernel32.AllocConsole():
            return False

    for name, target, mode in (
        ('stdin', 'CONIN$', 'r'),
        ('stdout', 'CONOUT$', 'w'),
        ('stderr', 'CONOUT$', 'w'),
    ):
        with contextlib.suppress(OSError):
            # 行缓冲：否则控制台输出会滞留在缓冲区直到进程结束
            # 控制台流供整个进程生命周期使用，不能交给 with 管理
            stream = open(  # noqa: SIM115
                target, mode, encoding='utf-8', errors='replace',
                buffering=1 if mode == 'w' else -1,
            )
            setattr(sys, name, stream)
    return True


def _redirect_dead_console_stdio() -> None:
    """FreeConsole 脱离后将仍绑定失效控制台的 TTY 流切到 devnull，避免后续 print 抛 WinError 6。"""
    for attr in ('stdout', 'stderr'):
        stream = getattr(sys, attr, None)
        with contextlib.suppress(Exception):
            if stream is not None and stream.isatty():
                setattr(sys, attr, open(os.devnull, 'w', encoding='utf-8'))  # noqa: SIM115


def get_console_hwnd() -> int:
    """返回当前进程绑定的控制台窗口句柄，无控制台时返回 0。"""
    if sys.platform != 'win32':
        return 0
    with contextlib.suppress(Exception):
        return int(_k32().GetConsoleWindow() or 0)
    return 0


def _list_console_pids() -> list[int]:
    """返回附着在当前控制台上的全部进程 PID。

    ``GetConsoleProcessList`` 在缓冲区不足时不会写入任何元素而仅返回所需容量，
    因此必须按返回值二次分配后再读。
    """
    kernel32 = _k32()
    cap = 16
    buf = (wintypes.DWORD * cap)()
    count = int(kernel32.GetConsoleProcessList(buf, cap))
    if count <= 0:
        return []
    if count > cap:
        buf = (wintypes.DWORD * count)()
        count = int(kernel32.GetConsoleProcessList(buf, count))
    return [int(buf[i]) for i in range(min(count, len(buf))) if buf[i]]


def _get_onefile_bootloader_pid() -> int | None:
    """PyInstaller onefile 运行时，父引导进程与子 Python 进程共享同一 exe 与控制台。"""
    if not getattr(sys, 'frozen', False):
        return None
    with contextlib.suppress(Exception):
        import psutil

        me = psutil.Process(os.getpid())
        parent = me.parent()
        if parent is None:
            return None
        if Path(parent.exe()).resolve() == Path(sys.executable).resolve():
            return parent.pid
    return None


def owns_console() -> bool:
    """判断当前进程是否独占自有控制台（双击或独立提权启动）。

    在既有 cmd / PowerShell / IDE 终端中启动时，控制台进程列表中存在宿主 shell，
    返回 False；此时绝不隐藏宿主终端，并保持子进程附着以便输出与 Ctrl+C 中断。
    """
    if sys.platform != 'win32' or not get_console_hwnd():
        return False
    with contextlib.suppress(Exception):
        pids = set(_list_console_pids())
        if not pids:
            return False
        pids.discard(os.getpid())
        boot_pid = _get_onefile_bootloader_pid()
        if boot_pid is not None:
            pids.discard(boot_pid)
        return len(pids) == 0
    return False


def is_console_visible() -> bool:
    hwnd = get_console_hwnd()
    if not hwnd:
        return False
    with contextlib.suppress(Exception):
        return bool(_u32().IsWindowVisible(wintypes.HWND(hwnd)))
    return False


def hide_console_window(*, force: bool = False) -> bool:
    """隐藏自有控制台；默认仅在 ``owns_console()`` 为真时隐藏，避免误藏宿主终端。"""
    if sys.platform != 'win32':
        return False
    if not force and not owns_console():
        return False
    hwnd = get_console_hwnd()
    if not hwnd:
        return False
    with contextlib.suppress(Exception):
        user32 = _u32()
        cls_buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(wintypes.HWND(hwnd), cls_buf, 64)
        if cls_buf.value == 'PseudoConsoleWindow' and not force:
            # Windows 11 Windows Terminal 托管的伪控制台忽略 ShowWindow(SW_HIDE)，
            # 在独占控制台场景直接脱离以关闭空终端窗口。
            if _k32().FreeConsole():
                _redirect_dead_console_stdio()
            return True
        user32.ShowWindow(wintypes.HWND(hwnd), _SW_HIDE)
        return True
    return False


def show_console_window(*, bring_to_front: bool = False) -> bool:
    hwnd = get_console_hwnd()
    if not hwnd:
        return False
    with contextlib.suppress(Exception):
        user32 = _u32()
        user32.ShowWindow(wintypes.HWND(hwnd), _SW_SHOW)
        if bring_to_front:
            user32.SetForegroundWindow(wintypes.HWND(hwnd))
        return True
    return False


def toggle_console_window() -> bool:
    if is_console_visible():
        hide_console_window(force=True)
        return False
    show_console_window(bring_to_front=True)
    return is_console_visible()


def is_user_admin() -> bool:
    if sys.platform != 'win32':
        return True
    with contextlib.suppress(Exception):
        return bool(_s32().IsUserAnAdmin())
    return False


def elevate_self(argv: list[str], *, hide_window: bool = False) -> bool:
    """以管理员权限重新拉起当前程序；GUI 模式传 ``SW_HIDE`` 避免提权进程闪黑框。"""
    if sys.platform != 'win32':
        return False

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD),
            ('fMask', wintypes.ULONG),
            ('hwnd', wintypes.HWND),
            ('lpVerb', wintypes.LPCWSTR),
            ('lpFile', wintypes.LPCWSTR),
            ('lpParameters', wintypes.LPCWSTR),
            ('lpDirectory', wintypes.LPCWSTR),
            ('nShow', ctypes.c_int),
            ('hInstApp', wintypes.HINSTANCE),
            ('lpIDList', ctypes.c_void_p),
            ('lpClass', wintypes.LPCWSTR),
            ('hkeyClass', wintypes.HKEY),
            ('dwHotKey', wintypes.DWORD),
            ('hIconOrMonitor', wintypes.HANDLE),
            ('hProcess', wintypes.HANDLE),
        ]

    params = subprocess.list2cmdline(argv[1:] if getattr(sys, 'frozen', False) else argv)
    work_dir = (
        str(Path(sys.executable).resolve().parent)
        if getattr(sys, 'frozen', False)
        else os.getcwd()
    )
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    # 不申请 SEE_MASK_NOCLOSEPROCESS：无需等待提权子进程，避免持有额外句柄影响 onefile 退出清理 _MEI*
    info.fMask = 0
    info.lpVerb = 'runas'
    info.lpFile = sys.executable
    info.lpParameters = params
    info.lpDirectory = work_dir
    info.nShow = _SW_HIDE if hide_window else _SW_SHOWNORMAL

    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL

    ctypes.set_last_error(0)
    if bool(shell32.ShellExecuteExW(ctypes.byref(info))):
        return True

    last_err = ctypes.get_last_error()
    if last_err == _ERROR_CANCELLED:
        return False
    raise OSError(f'ShellExecuteExW(runas) failed with error code {last_err}')
