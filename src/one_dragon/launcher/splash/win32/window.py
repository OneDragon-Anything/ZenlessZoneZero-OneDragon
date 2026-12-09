from __future__ import annotations

import contextlib
import ctypes
import os
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

from one_dragon.launcher.splash.models import SplashSnapshot
from one_dragon.launcher.splash.renderer import (
    DefaultSplashRenderer,
    SplashRenderer,
    SplashRendererFactory,
)
from one_dragon.launcher.splash.win32.canvas import Win32SplashSurface
from one_dragon.launcher.splash.win32.gdiplus import (
    BITMAPINFO,
    BITMAPINFOHEADER,
    BLENDFUNCTION,
)

_WS_POPUP = 0x80000000
_WS_EX_LAYERED = 0x00080000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_APPWINDOW = 0x00040000

_WM_DESTROY = 0x0002
_WM_CLOSE = 0x0010
_WM_SETCURSOR = 0x0020
_WM_KEYDOWN = 0x0100
_WM_TIMER = 0x0113
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_MOUSEWHEEL = 0x020A
_WM_MOUSELEAVE = 0x02A3
_WM_NCLBUTTONDOWN = 0x00A1
_WM_APP = 0x8000
_WM_APP_REFRESH = _WM_APP + 1
_WM_APP_CLOSE = _WM_APP + 2
_WM_APP_DROP_TOPMOST = _WM_APP + 3

_HTCAPTION = 2
_VK_RETURN = 0x0D
_VK_ESCAPE = 0x1B
_ULW_ALPHA = 0x00000002
_AC_SRC_OVER = 0x00
_AC_SRC_ALPHA = 0x01
_DIB_RGB_COLORS = 0
_SPI_GETWORKAREA = 0x0030
_SW_SHOW = 5
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_HWND_NOTOPMOST = -2
_IDC_ARROW = 32512
_IDC_HAND = 32649
_TME_LEAVE = 0x00000002
_TIMER_ANIM_ID = 1
_TIMER_INTERVAL_MS = 33
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

_WNDPROC = (
    ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    if sys.platform == 'win32'
    else ctypes.CFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ('cbSize', wintypes.UINT),
        ('style', wintypes.UINT),
        ('lpfnWndProc', _WNDPROC),
        ('cbClsExtra', ctypes.c_int),
        ('cbWndExtra', ctypes.c_int),
        ('hInstance', wintypes.HINSTANCE),
        ('hIcon', wintypes.HICON),
        ('hCursor', wintypes.HANDLE),
        ('hbrBackground', wintypes.HBRUSH),
        ('lpszMenuName', wintypes.LPCWSTR),
        ('lpszClassName', wintypes.LPCWSTR),
        ('hIconSm', wintypes.HICON),
    ]


class _TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ('cbSize', wintypes.DWORD),
        ('dwFlags', wintypes.DWORD),
        ('hwndTrack', wintypes.HWND),
        ('dwHoverTime', wintypes.DWORD),
    ]


def copy_text_to_clipboard(text: str) -> bool:
    """用原生 Win32 Clipboard API 复制 UTF-16 文本。"""
    if sys.platform != 'win32':
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.restype = wintypes.BOOL

    raw = (text + '\x00').encode('utf-16-le')
    h_mem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
    if not h_mem:
        return False
    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        kernel32.GlobalFree(h_mem)
        return False
    ctypes.memmove(ptr, raw, len(raw))
    kernel32.GlobalUnlock(h_mem)

    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(h_mem)
        return False
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(_CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        return True
    finally:
        user32.CloseClipboard()


def open_log_path(log_file_path: Path | None) -> bool:
    if log_file_path is None:
        return False
    target = log_file_path if log_file_path.exists() else log_file_path.parent
    if not target.exists():
        return False
    with contextlib.suppress(Exception):
        os.startfile(str(target))  # noqa: S606
        return True
    return False


class Win32SplashWindow:
    """独立线程运行的游戏无关 Win32 分层透明加载窗口宿主。

    仅在自身 UI 线程设置 ``SetThreadDpiAwarenessContext(PER_MONITOR_AWARE_V2)``，
    不修改进程级 DPI 状态，与集成启动器同进程内的 PySide6 ``QApplication`` 零冲突。
    """

    def __init__(
        self,
        get_snapshot: Callable[[], SplashSnapshot],
        on_action: Callable[[str], None],
        on_scroll: Callable[[int], None],
        window_title: str = 'OneDragon',
        renderer_factory: SplashRendererFactory | None = None,
    ) -> None:
        self._get_snapshot = get_snapshot
        self._on_action = on_action
        self._on_scroll = on_scroll
        self._window_title = window_title
        self._renderer_factory: SplashRendererFactory = renderer_factory or DefaultSplashRenderer

        self._thread: threading.Thread | None = None
        self._ready_event = threading.Event()
        self._closed_event = threading.Event()
        self._hwnd: int = 0
        self._startup_error: BaseException | None = None

        self._start_mono: float = 0.0
        self._fade_out_start: float | None = None
        self._hovered_action: str | None = None
        self._tracking_mouse: bool = False
        self._dpi_scale: float = 1.0
        self._wndproc_ref: _WNDPROC | None = None
        self._renderer: SplashRenderer | None = None
        self._surface: Win32SplashSurface | None = None
        self._mem_dc: int = 0
        self._hbmp: int = 0
        self._old_bmp: int = 0
        self._dib_bits = ctypes.c_void_p()
        self._dib_size: tuple[int, int] = (0, 0)
        self._dropped_topmost: bool = False

    @property
    def hwnd(self) -> int:
        return self._hwnd

    @property
    def is_running(self) -> bool:
        return (
            self._thread is not None
            and self._thread.is_alive()
            and not self._closed_event.is_set()
        )

    @property
    def expanded_log_rows(self) -> int:
        return self._renderer.expanded_log_rows if self._renderer is not None else 10

    def start(self, ready_timeout: float = 2.5) -> bool:
        if sys.platform != 'win32':
            return False
        if self._thread is not None and self._thread.is_alive():
            return self._hwnd != 0
        self._ready_event.clear()
        self._closed_event.clear()
        self._startup_error = None
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name='launcher-splash-ui',
        )
        self._thread.start()
        self._ready_event.wait(timeout=ready_timeout)
        return self._hwnd != 0 and self._startup_error is None

    def notify_update(self) -> None:
        if self._hwnd:
            with contextlib.suppress(Exception):
                ctypes.windll.user32.PostMessageW(
                    wintypes.HWND(self._hwnd), _WM_APP_REFRESH, 0, 0
                )

    def drop_topmost(self) -> None:
        if self._hwnd and not self._dropped_topmost:
            self._dropped_topmost = True
            with contextlib.suppress(Exception):
                ctypes.windll.user32.PostMessageW(
                    wintypes.HWND(self._hwnd), _WM_APP_DROP_TOPMOST, 0, 0
                )

    def request_close(self, *, fade: bool = True) -> None:
        if self._hwnd:
            with contextlib.suppress(Exception):
                ctypes.windll.user32.PostMessageW(
                    wintypes.HWND(self._hwnd), _WM_APP_CLOSE, 1 if fade else 0, 0
                )
        else:
            self._closed_event.set()

    def wait_closed(self, timeout: float | None = None) -> bool:
        return self._closed_event.wait(timeout=timeout)

    def _configure_win32_apis(self) -> None:
        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        k = ctypes.windll.kernel32
        vp = ctypes.c_void_p

        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = vp
        u.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        u.RegisterClassExW.restype = wintypes.ATOM
        u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, vp]
        u.UnregisterClassW.restype = wintypes.BOOL
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            vp,
        ]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL
        u.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        u.SetWindowPos.restype = wintypes.BOOL
        u.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, vp]
        u.SetTimer.restype = ctypes.c_size_t
        u.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        u.KillTimer.restype = wintypes.BOOL
        u.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        u.GetMessageW.restype = wintypes.BOOL
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.PostMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        u.SendMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        u.ReleaseCapture.restype = wintypes.BOOL
        u.LoadCursorW.argtypes = [wintypes.HINSTANCE, vp]
        u.LoadCursorW.restype = vp
        u.SetCursor.argtypes = [vp]
        u.SetCursor.restype = vp
        u.TrackMouseEvent.argtypes = [ctypes.POINTER(_TRACKMOUSEEVENT)]
        u.TrackMouseEvent.restype = wintypes.BOOL
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetDC.argtypes = [wintypes.HWND]
        u.GetDC.restype = vp
        u.ReleaseDC.argtypes = [wintypes.HWND, vp]
        u.ReleaseDC.restype = ctypes.c_int
        u.UpdateLayeredWindow.argtypes = [
            wintypes.HWND,
            vp,
            ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(wintypes.SIZE),
            vp,
            ctypes.POINTER(wintypes.POINT),
            wintypes.COLORREF,
            ctypes.POINTER(BLENDFUNCTION),
            wintypes.DWORD,
        ]
        u.UpdateLayeredWindow.restype = wintypes.BOOL
        u.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, vp, wintypes.UINT]
        u.SystemParametersInfoW.restype = wintypes.BOOL

        g.CreateCompatibleDC.argtypes = [vp]
        g.CreateCompatibleDC.restype = vp
        g.DeleteDC.argtypes = [vp]
        g.DeleteDC.restype = wintypes.BOOL
        g.CreateDIBSection.argtypes = [
            vp,
            ctypes.POINTER(BITMAPINFO),
            wintypes.UINT,
            ctypes.POINTER(vp),
            vp,
            wintypes.DWORD,
        ]
        g.CreateDIBSection.restype = vp
        g.SelectObject.argtypes = [vp, vp]
        g.SelectObject.restype = vp
        g.DeleteObject.argtypes = [vp]
        g.DeleteObject.restype = wintypes.BOOL
        g.GetDeviceCaps.argtypes = [vp, ctypes.c_int]
        g.GetDeviceCaps.restype = ctypes.c_int

    def _run_loop(self) -> None:
        self._configure_win32_apis()
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        prev_dpi_ctx = None
        if hasattr(user32, 'SetThreadDpiAwarenessContext'):
            user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            with contextlib.suppress(Exception):
                prev_dpi_ctx = user32.SetThreadDpiAwarenessContext(
                    _DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                )

        class_name = f'OneDragonSplash_{os.getpid()}_{threading.get_ident()}'
        hinstance = kernel32.GetModuleHandleW(None)
        registered = False

        try:
            self._surface = Win32SplashSurface()
            try:
                self._renderer = self._renderer_factory()
            except Exception:
                self._renderer = DefaultSplashRenderer()
            self._wndproc_ref = _WNDPROC(self._wnd_proc)

            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinstance
            wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(_IDC_ARROW))
            wc.lpszClassName = class_name
            if not user32.RegisterClassExW(ctypes.byref(wc)):
                raise RuntimeError('RegisterClassExW 失败')
            registered = True

            work_rect = wintypes.RECT()
            user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(work_rect), 0)
            self._dpi_scale = self._query_system_dpi() / 96.0
            lw, lh = self._renderer.canvas_size(False)
            pw = round(lw * self._dpi_scale)
            ph = round(lh * self._dpi_scale)
            x = work_rect.left + ((work_rect.right - work_rect.left) - pw) // 2
            y = work_rect.top + ((work_rect.bottom - work_rect.top) - ph) // 2

            hwnd = user32.CreateWindowExW(
                _WS_EX_LAYERED | _WS_EX_TOPMOST | _WS_EX_APPWINDOW,
                class_name,
                self._window_title,
                _WS_POPUP,
                x,
                y,
                pw,
                ph,
                None,
                None,
                hinstance,
                None,
            )
            if not hwnd:
                raise RuntimeError('CreateWindowExW 失败')
            self._hwnd = int(hwnd)
            self._dpi_scale = self._query_window_dpi(self._hwnd) / 96.0
            pw = round(lw * self._dpi_scale)
            ph = round(lh * self._dpi_scale)
            x = work_rect.left + ((work_rect.right - work_rect.left) - pw) // 2
            y = work_rect.top + ((work_rect.bottom - work_rect.top) - ph) // 2
            self._start_mono = time.monotonic()

            self._paint_frame(initial_pos=(x, y))
            user32.ShowWindow(wintypes.HWND(self._hwnd), _SW_SHOW)
            user32.SetTimer(wintypes.HWND(self._hwnd), _TIMER_ANIM_ID, _TIMER_INTERVAL_MS, None)
            self._ready_event.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except BaseException as exc:
            self._startup_error = exc
            self._ready_event.set()
        finally:
            self._hwnd = 0
            self._release_dib()
            self._renderer = None
            if self._surface is not None:
                with contextlib.suppress(Exception):
                    self._surface.dispose()
                self._surface = None
            if registered:
                with contextlib.suppress(Exception):
                    user32.UnregisterClassW(class_name, hinstance)
            if prev_dpi_ctx is not None and hasattr(user32, 'SetThreadDpiAwarenessContext'):
                with contextlib.suppress(Exception):
                    user32.SetThreadDpiAwarenessContext(prev_dpi_ctx)
            self._closed_event.set()

    def _query_system_dpi(self) -> int:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        if hasattr(user32, 'GetDpiForSystem'):
            user32.GetDpiForSystem.restype = wintypes.UINT
            dpi = int(user32.GetDpiForSystem())
            if dpi > 0:
                return dpi
        dc = user32.GetDC(None)
        if dc:
            try:
                dpi = int(gdi32.GetDeviceCaps(dc, 88))
                if dpi > 0:
                    return dpi
            finally:
                user32.ReleaseDC(None, dc)
        return 96

    def _query_window_dpi(self, hwnd: int) -> int:
        user32 = ctypes.windll.user32
        if hasattr(user32, 'GetDpiForWindow'):
            user32.GetDpiForWindow.argtypes = [wintypes.HWND]
            user32.GetDpiForWindow.restype = wintypes.UINT
            dpi = int(user32.GetDpiForWindow(wintypes.HWND(hwnd)))
            if dpi > 0:
                return dpi
        return self._query_system_dpi()

    def _ensure_dib(self, pw: int, ph: int) -> None:
        if self._dib_size == (pw, ph) and self._mem_dc and self._hbmp:
            return
        self._release_dib()
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        screen_dc = user32.GetDC(None)
        try:
            self._mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = pw
            bmi.bmiHeader.biHeight = -ph
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            self._dib_bits = ctypes.c_void_p()
            self._hbmp = gdi32.CreateDIBSection(
                self._mem_dc,
                ctypes.byref(bmi),
                _DIB_RGB_COLORS,
                ctypes.byref(self._dib_bits),
                None,
                0,
            )
            self._old_bmp = gdi32.SelectObject(self._mem_dc, self._hbmp)
            self._dib_size = (pw, ph)
        finally:
            user32.ReleaseDC(None, screen_dc)

    def _release_dib(self) -> None:
        gdi32 = ctypes.windll.gdi32
        if self._mem_dc and self._old_bmp:
            with contextlib.suppress(Exception):
                gdi32.SelectObject(self._mem_dc, self._old_bmp)
            self._old_bmp = 0
        if self._hbmp:
            with contextlib.suppress(Exception):
                gdi32.DeleteObject(self._hbmp)
            self._hbmp = 0
        if self._mem_dc:
            with contextlib.suppress(Exception):
                gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = 0
        self._dib_bits = ctypes.c_void_p()
        self._dib_size = (0, 0)

    def _paint_frame(self, initial_pos: tuple[int, int] | None = None) -> None:
        if not self._hwnd or self._renderer is None or self._surface is None:
            return
        user32 = ctypes.windll.user32
        now = time.monotonic()
        elapsed = max(0.0, now - self._start_mono)
        snap = self._get_snapshot()

        if snap.is_error and not self._dropped_topmost:
            self._dropped_topmost = True
            user32.SetWindowPos(
                wintypes.HWND(self._hwnd),
                wintypes.HWND(_HWND_NOTOPMOST),
                0,
                0,
                0,
                0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
            )

        alpha_ratio = min(1.0, elapsed / 0.14) if elapsed < 0.14 else 1.0
        if self._fade_out_start is not None:
            fade_elapsed = now - self._fade_out_start
            if fade_elapsed >= 0.22:
                user32.DestroyWindow(wintypes.HWND(self._hwnd))
                return
            alpha_ratio *= max(0.0, 1.0 - fade_elapsed / 0.22)

        show_expanded = snap.expanded or snap.is_error
        lw, lh = self._renderer.canvas_size(show_expanded)
        pw = max(1, round(lw * self._dpi_scale))
        ph = max(1, round(lh * self._dpi_scale))
        self._ensure_dib(pw, ph)
        if not self._dib_bits.value:
            return

        self._surface.render_frame(
            self._renderer,
            snap,
            self._dib_bits,
            pw,
            ph,
            self._dpi_scale,
            elapsed,
            hovered_action=self._hovered_action,
            hdc=self._mem_dc,
        )

        if initial_pos is not None:
            dst_x, dst_y = initial_pos
        else:
            rect = wintypes.RECT()
            user32.GetWindowRect(wintypes.HWND(self._hwnd), ctypes.byref(rect))
            dst_x, dst_y = rect.left, rect.top

        pt_dst = wintypes.POINT(dst_x, dst_y)
        pt_src = wintypes.POINT(0, 0)
        size = wintypes.SIZE(pw, ph)
        blend = BLENDFUNCTION(
            _AC_SRC_OVER,
            0,
            max(0, min(255, round(255 * alpha_ratio))),
            _AC_SRC_ALPHA,
        )
        screen_dc = user32.GetDC(None)
        try:
            user32.UpdateLayeredWindow(
                wintypes.HWND(self._hwnd),
                screen_dc,
                ctypes.byref(pt_dst),
                ctypes.byref(size),
                self._mem_dc,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                _ULW_ALPHA,
            )
        finally:
            user32.ReleaseDC(None, screen_dc)

    def _client_to_card_logical(self, lparam: int) -> tuple[float, float]:
        cx = ctypes.c_short(lparam & 0xFFFF).value
        cy = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        margin = self._renderer.shadow_margin if self._renderer is not None else 0
        return (cx / self._dpi_scale) - margin, (cy / self._dpi_scale) - margin

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        user32 = ctypes.windll.user32
        try:
            if msg in (_WM_TIMER, _WM_APP_REFRESH):
                if msg == _WM_APP_REFRESH or wparam == _TIMER_ANIM_ID:
                    self._paint_frame()
                return 0
            if msg == _WM_APP_DROP_TOPMOST:
                user32.SetWindowPos(
                    wintypes.HWND(hwnd),
                    wintypes.HWND(_HWND_NOTOPMOST),
                    0,
                    0,
                    0,
                    0,
                    _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
                )
                return 0
            if msg == _WM_APP_CLOSE:
                if wparam and self._fade_out_start is None:
                    self._fade_out_start = time.monotonic()
                else:
                    user32.DestroyWindow(wintypes.HWND(hwnd))
                return 0
            if msg == _WM_MOUSEMOVE:
                if not self._tracking_mouse:
                    tme = _TRACKMOUSEEVENT(ctypes.sizeof(_TRACKMOUSEEVENT), _TME_LEAVE, hwnd, 0)
                    user32.TrackMouseEvent(ctypes.byref(tme))
                    self._tracking_mouse = True
                lx, ly = self._client_to_card_logical(lparam)
                hit = self._renderer.hit_test(lx, ly) if self._renderer else None
                if hit != self._hovered_action:
                    self._hovered_action = hit
                    self._paint_frame()
                return 0
            if msg == _WM_MOUSELEAVE:
                self._tracking_mouse = False
                if self._hovered_action is not None:
                    self._hovered_action = None
                    self._paint_frame()
                return 0
            if msg == _WM_SETCURSOR:
                cursor_id = _IDC_HAND if self._hovered_action is not None else _IDC_ARROW
                user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(cursor_id)))
                return 1
            if msg == _WM_LBUTTONDOWN:
                lx, ly = self._client_to_card_logical(lparam)
                hit = self._renderer.hit_test(lx, ly) if self._renderer else None
                if hit is not None:
                    self._on_action(hit)
                    self._paint_frame()
                    return 0
                user32.ReleaseCapture()
                user32.SendMessageW(wintypes.HWND(hwnd), _WM_NCLBUTTONDOWN, _HTCAPTION, 0)
                return 0
            if msg == _WM_MOUSEWHEEL:
                delta = ctypes.c_short((wparam >> 16) & 0xFFFF).value
                self._on_scroll(2 if delta > 0 else -2)
                self._paint_frame()
                return 0
            if msg == _WM_KEYDOWN and wparam in (_VK_ESCAPE, _VK_RETURN):
                if self._get_snapshot().is_error:
                    self._on_action('close')
                return 0
            if msg == _WM_CLOSE:
                if self._get_snapshot().is_error:
                    user32.DestroyWindow(wintypes.HWND(hwnd))
                return 0
            if msg == _WM_DESTROY:
                with contextlib.suppress(Exception):
                    user32.KillTimer(wintypes.HWND(hwnd), _TIMER_ANIM_ID)
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return int(user32.DefWindowProcW(wintypes.HWND(hwnd), msg, wparam, lparam))
