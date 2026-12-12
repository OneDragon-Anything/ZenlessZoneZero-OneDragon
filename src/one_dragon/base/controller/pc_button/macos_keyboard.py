"""macOS 上的 pynput 监听器与键盘布局。"""

import Quartz
from pynput import keyboard
from pynput._util.darwin import ListenerMixin


class KeyboardListener(keyboard.Listener):
    # pynput 1.8.1 的事件解码只用 Quartz，但 _run 仍会在后台线程调用 Carbon。
    # 直接启动它的 Quartz 事件循环，避免在 Cocoa 非主线程读取键盘布局。
    def _run(self):
        ListenerMixin._run(self)


# HIToolbox/Events.h 中的 kVK_ANSI_Keypad*，8 和 9 的键码不连续。
NUMPAD_NAMES = {
    **{vk: f'numpad_{i}' for i, vk in enumerate((82, 83, 84, 85, 86, 87, 88, 89, 91, 92))},
    65: 'numpad_decimal', 67: 'numpad_multiply', 69: 'numpad_add', 71: 'numpad_clear',
    75: 'numpad_divide', 76: 'numpad_enter', 78: 'numpad_subtract', 81: 'numpad_equal',
}


def shortcut_key_names() -> dict[int, str]:
    """在录制窗口的主线程读取当前布局。只构造事件，不向系统发送按键。"""
    names = {}
    for vk in range(128):
        event = Quartz.CGEventCreateKeyboardEvent(None, vk, True)
        Quartz.CGEventSetFlags(event, 0)
        _, char = Quartz.CGEventKeyboardGetUnicodeString(event, 8, None, None)
        if char and char.isprintable():
            names[vk] = char.lower()
    return names | NUMPAD_NAMES
