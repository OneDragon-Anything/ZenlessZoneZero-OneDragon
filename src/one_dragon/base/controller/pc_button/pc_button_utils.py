import sys
from functools import lru_cache

from pynput import keyboard, mouse

if sys.platform == 'darwin':
    from one_dragon.base.controller.pc_button.macos_keyboard import (
        NUMPAD_NAMES,
        KeyboardListener,
        shortcut_key_names,
    )
else:
    KeyboardListener = keyboard.Listener
    NUMPAD_NAMES = {96 + i: f'numpad_{i}' for i in range(10)}

    def shortcut_key_names() -> dict[int, str]:
        # Ctrl 组合键可能只产生控制字符。Windows 的数字和字母键码与 ASCII 一致。
        return {ord(c): c.lower() for c in '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'} | NUMPAD_NAMES

_NUMPAD_CODES = {name: vk for vk, name in NUMPAD_NAMES.items()}


@lru_cache
def is_mouse_button(key: str) -> bool:
    """
    是否鼠标按键
    :param key:
    :return:
    """
    return key.startswith('mouse_')


@lru_cache
def is_xbox_button(key: str) -> bool:
    """
    是否xbox按键
    :param key:
    :return:
    """
    return key.startswith('xbox_')


@lru_cache
def is_ds4_button(key: str) -> bool:
    """
    是否ds4按键
    :param key:
    :return:
    """
    return key.startswith('ds4_')


@lru_cache
def get_button(key: str):
    if is_mouse_button(key):
        return get_mouse_button(key)
    else:
        return get_keyboard_button(key)


@lru_cache
def get_mouse_button(key: str) -> mouse.Button:
    real_key = key[6:]  # 取mouse_之后的部分
    return mouse.Button[real_key]


@lru_cache
def get_keyboard_button(key: str) -> keyboard.KeyCode | keyboard.Key | str:
    if key in _NUMPAD_CODES:
        return keyboard.KeyCode.from_vk(_NUMPAD_CODES[key])

    # PcButtonListener 遇到无字符、无枚举名的物理键时以 vk_N 保存。
    if key.startswith('vk_') and len(key) <= 6 and key[3:].isdecimal():
        vk = int(key[3:])
        if vk < (128 if sys.platform == 'darwin' else 256):
            return keyboard.KeyCode.from_vk(vk)

    if key in keyboard.Key.__members__:
        return keyboard.Key[key]
    elif len(key) == 1:
        return keyboard.KeyCode.from_char(key)
    else:
        return key


def is_vgamepad_installed() -> bool:
    """
    虚拟手柄是否可用（vgamepad 依赖已随主环境内置，此处返回 ViGEmBus 驱动是否已安装）
    :return:
    """
    return is_vigembus_driver_installed()


def is_vigembus_driver_installed() -> bool:
    """
    是否安装了 ViGEmBus 驱动（检查 Windows 服务注册表项，不创建虚拟手柄）
    非 Windows 或无法读取时返回 False
    :return:
    """
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r'SYSTEM\CurrentControlSet\Services\ViGEmBus'):
            return True
    except Exception:
        return False
