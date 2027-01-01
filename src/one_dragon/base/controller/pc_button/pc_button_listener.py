from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from pynput import keyboard

from one_dragon.base.controller.pc_button.raw_input import (
    KEYBOARD,
    MOUSE,
    Key,
    Subscription,
)
from one_dragon.utils import thread_utils


def _button_name(key: Key) -> str:
    if isinstance(key, str):
        return key
    if isinstance(key, keyboard.Key):
        return key.name
    if key.char:
        return key.char
    if key.vk is not None and 96 <= key.vk <= 105:
        return f'numpad_{key.vk - 96}'
    return f'vk_{key.vk}'


class PcButtonListener:
    def __init__(self, on_button_tap: Callable[[str], None], listen_keyboard: bool = False,
                 listen_mouse: bool = False, listen_gamepad: bool = False, *, ordered: bool = False) -> None:
        self.on_button_tap: Callable[[str], None] = on_button_tap
        self.listen_keyboard: bool = listen_keyboard
        self.listen_mouse: bool = listen_mouse
        self.listen_gamepad: bool = listen_gamepad
        self.gamepad_listener: None = None
        usages = tuple(u for u, enabled in ((KEYBOARD, listen_keyboard), (MOUSE, listen_mouse)) if enabled)
        self._subscription: Subscription = Subscription(usages, self._on_input)
        self.keyboard_listener: Subscription = self._subscription if listen_keyboard else Subscription(KEYBOARD, self._on_input)
        self.mouse_listener: Subscription = self._subscription if listen_mouse else Subscription(MOUSE, self._on_input)
        self._lock: Lock = Lock()
        self._ordered: bool = ordered
        self._executor: ThreadPoolExecutor | None = None

    def _on_input(self, key: Key, pressed: bool) -> None:
        if not pressed:
            return
        name = _button_name(key)
        if self._ordered:
            self.on_button_tap(name)
            return
        # 常驻监听允许停止键与耗时截图并行，临时录键直接在订阅线程保序交付。
        with self._lock:
            if self._executor is not None:
                future = self._executor.submit(self.on_button_tap, name)
                future.add_done_callback(thread_utils.handle_future_result)

    def start(self) -> None:
        with self._lock:
            if self._subscription.running or not self._subscription.usages:
                return
            self._subscription.start()
            if not self._ordered:
                self._executor = ThreadPoolExecutor(thread_name_prefix='od_key_mouse_btn_listener', max_workers=8)

    def stop(self) -> None:
        with self._lock:
            self._subscription.stop()
            if self._executor is not None:
                self._executor.shutdown(wait=False, cancel_futures=True)
                self._executor = None
