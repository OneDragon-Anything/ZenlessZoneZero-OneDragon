from __future__ import annotations

import contextlib
import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from one_dragon.launcher import console_utils
from one_dragon.launcher.splash.models import (
    SplashConfig,
    SplashLogLevel,
    SplashSnapshot,
    SplashStage,
    SplashStageStatus,
)
from one_dragon.launcher.splash.output_hub import LauncherOutputHub
from one_dragon.launcher.splash.renderer import SplashRendererFactory
from one_dragon.launcher.splash.window_probe import (
    WindowProbeResult,
    wait_for_target_window,
)


def _default_copy_clipboard(text: str) -> bool:
    if sys.platform != 'win32':
        return False
    from one_dragon.launcher.splash.win32.window import copy_text_to_clipboard

    return copy_text_to_clipboard(text)


def _default_open_log(log_file_path: Path | None) -> bool:
    if sys.platform != 'win32':
        return False
    from one_dragon.launcher.splash.win32.window import open_log_path

    return open_log_path(log_file_path)


class SplashWindowLike(Protocol):
    @property
    def hwnd(self) -> int: ...

    @property
    def is_running(self) -> bool: ...

    @property
    def expanded_log_rows(self) -> int: ...

    def start(self, ready_timeout: float = 2.5) -> bool: ...

    def notify_update(self) -> None: ...

    def drop_topmost(self) -> None: ...

    def request_close(self, *, fade: bool = True) -> None: ...

    def wait_closed(self, timeout: float | None = None) -> bool: ...


WindowFactory = Callable[
    [Callable[[], SplashSnapshot], Callable[[str], None], Callable[[int], None], str],
    SplashWindowLike,
]


class LauncherSplashController:
    """源码启动器与集成启动器共用的游戏无关加载窗控制器。"""

    def __init__(
        self,
        config: SplashConfig,
        *,
        enabled: bool = True,
        renderer_factory: SplashRendererFactory | None = None,
        window_factory: WindowFactory | None = None,
        on_copy_clipboard: Callable[[str], bool] = _default_copy_clipboard,
        on_open_log: Callable[[Path | None], bool] = _default_open_log,
        on_toggle_console: Callable[[], bool] = console_utils.toggle_console_window,
    ) -> None:
        self._config = config
        self._enabled = enabled
        self._renderer_factory = renderer_factory
        self._window_factory = window_factory or self._default_window_factory
        self._on_copy_clipboard = on_copy_clipboard
        self._on_open_log = on_open_log
        self._on_toggle_console = on_toggle_console

        self._lock = threading.Lock()
        self._start_mono = time.monotonic()
        self._stage_index: int = 0
        self._stage_title: str = '正在初始化启动环境...'
        self._stage_detail: str = ''
        self._progress: float = 4.0
        self._expanded: bool = False
        self._scroll_offset: int = 0
        self._is_error: bool = False
        self._error_title: str = ''
        self._is_done: bool = False
        self._console_visible: bool = False
        self._toast_text: str = ''
        self._toast_until: float = 0.0

        self._output_hub = LauncherOutputHub(
            max_entries=config.max_log_entries,
            log_file_path=config.log_file_path if config.persist_log_file else None,
            on_update=self._notify,
        )
        self._window: SplashWindowLike | None = None
        self._watchdog_stop = threading.Event()
        self._watchdog_thread: threading.Thread | None = None

    def _default_window_factory(
        self,
        get_snapshot: Callable[[], SplashSnapshot],
        on_action: Callable[[str], None],
        on_scroll: Callable[[int], None],
        title: str,
    ) -> SplashWindowLike:
        from one_dragon.launcher.splash.win32.window import Win32SplashWindow

        return Win32SplashWindow(
            get_snapshot,
            on_action,
            on_scroll,
            window_title=title,
            renderer_factory=self._renderer_factory,
        )

    @property
    def active(self) -> bool:
        return self._window is not None and self._window.is_running

    @property
    def hwnd(self) -> int:
        return self._window.hwnd if self._window is not None else 0

    @property
    def output_hub(self) -> LauncherOutputHub:
        return self._output_hub

    def start(self) -> bool:
        if not self._enabled or sys.platform != 'win32':
            return False
        self._start_mono = time.monotonic()
        try:
            win = self._window_factory(
                self.build_snapshot,
                self._handle_action,
                self._handle_scroll,
                f'{self._config.title} 启动中',
            )
            if win.start(ready_timeout=2.5):
                self._window = win
                return True
        except Exception:
            self._window = None
        return False

    def set_stage(self, index: int, title: str, progress: float, detail: str = '') -> None:
        """切换当前阶段。``index`` 为 ``SplashConfig.stages`` 的 0 基下标（调用期即时生效）。"""
        with self._lock:
            max_idx = max(0, len(self._config.stages) - 1)
            self._stage_index = max(0, min(int(index), max_idx))
            self._stage_title = str(title)
            self._stage_detail = str(detail)
            self._progress = max(self._progress, max(0.0, min(100.0, float(progress))))
        self._notify()

    def set_progress(
        self,
        progress: float,
        title: str | None = None,
        detail: str | None = None,
    ) -> None:
        with self._lock:
            self._progress = max(self._progress, max(0.0, min(100.0, float(progress))))
            if title is not None:
                self._stage_title = str(title)
            if detail is not None:
                self._stage_detail = str(detail)
        self._notify()

    def log(
        self,
        message: str,
        level: SplashLogLevel | str = SplashLogLevel.INFO,
        *,
        replace_last: bool = False,
        write_file: bool = True,
    ) -> None:
        self._output_hub.append(
            message,
            level=level,
            replace_last=replace_last,
            write_file=write_file,
        )

    def attach_logger(self, logger: logging.Logger) -> None:
        self._output_hub.attach_logger(logger)

    def detach_logger(self) -> None:
        self._output_hub.detach_logger()

    def mark_done(self, title: str = '主界面已就绪') -> None:
        with self._lock:
            self._stage_index = max(0, len(self._config.stages) - 1)
            self._stage_title = title
            self._stage_detail = ''
            self._progress = 100.0
            self._is_done = True
        self._notify()

    def last_error_reason(self, max_chars: int = 160) -> str:
        """取最近一条 ERROR 日志，作为退出码之外的真实失败原因。"""
        with contextlib.suppress(Exception):
            for entry in reversed(self._output_hub.snapshot_entries()):
                if entry.level is not SplashLogLevel.ERROR:
                    continue
                text = entry.compact_text.strip()
                if text:
                    return text if len(text) <= max_chars else text[:max_chars] + '…'
        return ''

    @staticmethod
    def format_exception_brief(tb: str, max_chars: int = 160) -> str:
        """取 traceback 最后一环（异常类型与消息），用于加载窗错误卡片展示。"""
        lines = [ln.strip() for ln in tb.strip().splitlines() if ln.strip()]
        if not lines:
            return '未知异常'
        last = lines[-1]
        return last if len(last) <= max_chars else last[:max_chars] + '…'

    def show_error(
        self,
        title: str,
        detail: str = '',
        *,
        wait_for_close: bool = True,
    ) -> None:
        if detail:
            self._output_hub.append_multiline(detail, level=SplashLogLevel.ERROR)
        with self._lock:
            self._is_error = True
            self._error_title = str(title)
            self._expanded = True
            self._scroll_offset = 0
        if self._window is not None:
            self._window.drop_topmost()
            self._notify()
            if wait_for_close and self._window.is_running:
                self._window.wait_closed()

    def start_gui_watchdog(
        self,
        *,
        process: subprocess.Popen[bytes] | subprocess.Popen[str] | None = None,
        pids: set[int] | None = None,
        timeout: float = 90.0,
        grace_seconds: float = 0.18,
        on_detected: Callable[[WindowProbeResult], None] | None = None,
        on_tick: Callable[[], None] | None = None,
    ) -> None:
        self.stop_gui_watchdog()
        self._watchdog_stop.clear()

        def _watch() -> None:
            exclude = {self.hwnd} if self.hwnd else set()
            result = wait_for_target_window(
                process=process,
                pids=pids,
                exclude_hwnds=exclude,
                timeout=timeout,
                stop_event=self._watchdog_stop,
                on_tick=on_tick,
            )
            if self._watchdog_stop.is_set() or result is WindowProbeResult.CANCELLED:
                return
            if on_detected is not None:
                with contextlib.suppress(Exception):
                    on_detected(result)
            if result is WindowProbeResult.PYSIDE_WINDOW:
                self.mark_done('主界面已弹出')
                if grace_seconds > 0:
                    time.sleep(grace_seconds)
                self.close(fade=True, wait_timeout=1.5)
            elif result is WindowProbeResult.MODAL_DIALOG:
                # 命中 #32770 原生错误框时立即撤走置顶加载窗，避免遮挡报错提示
                self.close(fade=False, wait_timeout=1.0)
            elif result is WindowProbeResult.TIMEOUT:
                self.close(fade=True, wait_timeout=1.5)

        self._watchdog_thread = threading.Thread(
            target=_watch,
            daemon=True,
            name='launcher-splash-watchdog',
        )
        self._watchdog_thread.start()

    def stop_gui_watchdog(self) -> None:
        self._watchdog_stop.set()
        if (
            self._watchdog_thread is not None
            and self._watchdog_thread.is_alive()
            and threading.current_thread() is not self._watchdog_thread
        ):
            self._watchdog_thread.join(timeout=1.0)
        self._watchdog_thread = None

    def close(self, *, fade: bool = True, wait_timeout: float = 2.0) -> None:
        self.stop_gui_watchdog()
        self.detach_logger()
        win = self._window
        self._window = None
        if win is not None:
            win.request_close(fade=fade)
            if wait_timeout > 0:
                win.wait_closed(timeout=wait_timeout)

    def build_snapshot(self) -> SplashSnapshot:
        entries = self._output_hub.snapshot_entries()
        with self._lock:
            stages: list[SplashStage] = []
            for i, label in enumerate(self._config.stages):
                if self._is_done:
                    st = SplashStageStatus.DONE
                elif self._is_error and i == self._stage_index:
                    st = SplashStageStatus.ERROR
                elif i < self._stage_index:
                    st = SplashStageStatus.DONE
                elif i == self._stage_index:
                    st = SplashStageStatus.CURRENT
                else:
                    st = SplashStageStatus.PENDING
                stages.append(SplashStage(label=label, status=st))

            ver = f' · {self._config.version}' if self._config.version else ''
            return SplashSnapshot(
                title=self._config.title,
                subtitle=self._config.subtitle,
                mode_tag=f'{self._config.mode.badge_label}{ver}',
                stage_index=self._stage_index,
                stage_title=self._stage_title,
                stage_detail=self._stage_detail,
                progress=self._progress,
                stages=tuple(stages),
                logs=entries,
                expanded=self._expanded,
                scroll_offset=self._scroll_offset,
                is_error=self._is_error,
                error_title=self._error_title,
                is_done=self._is_done,
                can_toggle_console=self._config.can_toggle_console,
                console_visible=self._console_visible,
                toast_text=self._toast_text,
                toast_until=self._toast_until,
            )

    def _set_toast(self, text: str, duration: float = 2.0) -> None:
        elapsed = max(0.0, time.monotonic() - self._start_mono)
        with self._lock:
            self._toast_text = text
            self._toast_until = elapsed + duration
        self._notify()

    def _handle_action(self, action: str) -> None:
        if action == 'toggle_log':
            with self._lock:
                if not self._is_error:
                    self._expanded = not self._expanded
                    self._scroll_offset = 0
            self._notify()
        elif action == 'toggle_cmd':
            visible = self._on_toggle_console()
            with self._lock:
                self._console_visible = visible
            self._set_toast('已呼出原生控制台' if visible else '已隐藏原生控制台')
        elif action == 'copy_log':
            full = self._output_hub.format_full_log_text()
            ok = self._on_copy_clipboard(full) if full else False
            self._set_toast('已复制完整启动日志' if ok else '暂无可复制日志')
        elif action == 'open_log':
            ok = self._on_open_log(self._config.log_file_path)
            self._set_toast('已打开日志路径' if ok else '日志文件尚未生成')
        elif action == 'close' and self._window is not None:
            self._window.request_close(fade=True)

    def _handle_scroll(self, delta_lines: int) -> None:
        rows = self._window.expanded_log_rows if self._window is not None else 10
        max_scroll = max(0, len(self._output_hub.snapshot_entries()) - rows)
        with self._lock:
            if not (self._expanded or self._is_error):
                return
            self._scroll_offset = max(0, min(max_scroll, self._scroll_offset + delta_lines))

    def _notify(self) -> None:
        if self._window is not None:
            self._window.notify_update()
