import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from pynput import keyboard, mouse

from one_dragon.base.controller.pc_button.pc_button_utils import (
    NUMPAD_NAMES,
    KeyboardListener,
    get_keyboard_button,
)
from one_dragon.utils import thread_utils


class PcButtonListener:

    def __init__(self,
                 on_button_tap: Callable[[str], None],
                 listen_keyboard: bool = False,
                 listen_mouse: bool = False,
                 listen_gamepad: bool = False,
                 ):
        self.keyboard_listener = KeyboardListener(on_press=self._on_keyboard_press)
        self.mouse_listener = mouse.Listener(on_click=self._on_mouse_click)
        self.gamepad_listener = None

        self.on_button_tap: Callable[[str], None] = on_button_tap

        self.listen_keyboard: bool = listen_keyboard
        self.listen_mouse: bool = listen_mouse
        self.listen_gamepad: bool = listen_gamepad

        self._executor = ThreadPoolExecutor(thread_name_prefix='od_key_mouse_btn_listener', max_workers=8)

    def _on_keyboard_press(self, event):
        if isinstance(event, keyboard.Key):
            k = event.name
        elif isinstance(event, keyboard.KeyCode):
            # 处理小键盘按键和特殊按键
            if sys.platform == 'darwin' and event.vk in NUMPAD_NAMES:
                # Quartz 也会为小键盘提供可打印字符，需要保留物理键位。
                k = NUMPAD_NAMES[event.vk]
            elif event.char is not None:
                k = event.char
            elif event.vk is not None:
                k = NUMPAD_NAMES.get(event.vk, f'vk_{event.vk}')
                # 录制和回放使用同一套键码范围，不能回放的事件不覆盖已有绑定。
                if isinstance(get_keyboard_button(k), str):
                    return
            else:
                return
        else:
            return

        # 确保按键名称不为空
        if k is None or k == '':
            return

        self._call_button_tap_callback(k)

    def _on_mouse_click(self, x, y, button: mouse.Button, pressed):
        if pressed == 1:
            self._call_button_tap_callback('mouse_' + button.name)

    def _call_button_tap_callback(self, key: str) -> None:
        if self.on_button_tap is not None:
            future: Future = self._executor.submit(self.on_button_tap, key)
            future.add_done_callback(thread_utils.handle_future_result)

    def start(self):
        if self.listen_keyboard:
            self.keyboard_listener.start()
        if self.listen_mouse:
            self.mouse_listener.start()

    def stop(self):
        self.keyboard_listener.stop()
        self.mouse_listener.stop()
        self._executor.shutdown(wait=False, cancel_futures=True)
