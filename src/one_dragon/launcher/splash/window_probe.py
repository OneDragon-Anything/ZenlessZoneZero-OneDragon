from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from enum import StrEnum


class WindowProbeResult(StrEnum):
    """主界面弹出探测结果。"""

    PYSIDE_WINDOW = 'pyside_window'
    MODAL_DIALOG = 'modal_dialog'
    PROCESS_EXITED = 'process_exited'
    TIMEOUT = 'timeout'
    CANCELLED = 'cancelled'


def collect_process_tree_pids(tracked_pids: set[int]) -> tuple[set[int], bool]:
    """收集已知进程树中的所有后代 PID，并返回是否仍有进程存活。"""
    import psutil

    alive = False
    for pid in list(tracked_pids):
        try:
            proc = psutil.Process(pid)
        except psutil.NoSuchProcess:
            continue
        if proc.is_running():
            alive = True
        with contextlib.suppress(psutil.Error):
            tracked_pids.update(child.pid for child in proc.children(recursive=True))
    return tracked_pids, alive


_USER32: ctypes.WinDLL | None = None
_ENUM_PROC_T: type | None = None


def _get_user32() -> tuple[ctypes.WinDLL, type]:
    """返回私有 user32 句柄，避免修改全局 ``ctypes.windll.user32`` 污染同进程第三方库（如 pygetwindow）。"""
    global _USER32, _ENUM_PROC_T
    if _USER32 is None or _ENUM_PROC_T is None:
        u = ctypes.WinDLL('user32')
        enum_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [enum_t, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        _USER32, _ENUM_PROC_T = u, enum_t
    return _USER32, _ENUM_PROC_T


def detect_visible_target_window(
    pids: set[int],
    exclude_hwnds: set[int] | None = None,
) -> WindowProbeResult | None:
    """检查目标 PID 集合中是否已出现可见的 PySide 主窗口或原生模态错误弹窗。

    识别 ``#32770`` 模态弹窗（如 ``app.py`` 导入失败弹出的 ``MessageBoxW``）是为了及时收起
    置顶加载窗，避免遮挡用户的错误提示。
    """
    if os.name != 'nt' or not pids:
        return None

    user32, enum_proc_t = _get_user32()

    excluded = exclude_hwnds or set()
    detected: WindowProbeResult | None = None
    cls_buf = ctypes.create_unicode_buffer(128)

    def _enum_cb(hwnd: int, _extra: int) -> bool:
        nonlocal detected
        if detected is not None or hwnd in excluded or not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value not in pids:
            return True
        length = user32.GetClassNameW(wintypes.HWND(hwnd), cls_buf, 128)
        class_name = cls_buf.value[:length] if length > 0 else ''
        if class_name.startswith('Qt') and 'QWindow' in class_name:
            detected = WindowProbeResult.PYSIDE_WINDOW
            return False
        if class_name == '#32770':
            detected = WindowProbeResult.MODAL_DIALOG
            return False
        return True

    with contextlib.suppress(Exception):
        user32.EnumWindows(enum_proc_t(_enum_cb), 0)
    return detected


def wait_for_target_window(
    *,
    process: subprocess.Popen[bytes] | subprocess.Popen[str] | None = None,
    pids: set[int] | None = None,
    exclude_hwnds: set[int] | None = None,
    timeout: float = 60.0,
    poll_interval: float = 0.15,
    stop_event: threading.Event | None = None,
    on_tick: Callable[[], None] | None = None,
) -> WindowProbeResult:
    """轮询等待指定子进程树或当前进程出现可见的 PySide 主窗口。"""
    tracked_pids: set[int] = set(pids or ())
    if process is not None:
        tracked_pids.add(process.pid)
    if not tracked_pids:
        return WindowProbeResult.PROCESS_EXITED

    deadline = time.monotonic() + max(0.1, float(timeout))
    while True:
        if stop_event is not None and stop_event.is_set():
            return WindowProbeResult.CANCELLED

        if on_tick is not None:
            with contextlib.suppress(Exception):
                on_tick()

        if process is not None:
            tracked_pids, has_alive = collect_process_tree_pids(tracked_pids)
        else:
            has_alive = True

        hit = detect_visible_target_window(tracked_pids, exclude_hwnds=exclude_hwnds)
        if hit is not None:
            return hit

        if process is not None and process.poll() is not None and not has_alive:
            if on_tick is not None:
                with contextlib.suppress(Exception):
                    on_tick()
            return WindowProbeResult.PROCESS_EXITED

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return WindowProbeResult.TIMEOUT

        sleep_for = min(poll_interval, remaining)
        if stop_event is not None:
            if stop_event.wait(sleep_for):
                return WindowProbeResult.CANCELLED
        else:
            time.sleep(sleep_for)
