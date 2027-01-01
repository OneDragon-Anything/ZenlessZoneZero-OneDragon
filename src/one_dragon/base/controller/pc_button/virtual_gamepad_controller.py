"""虚拟手柄控制器基类 —— Xbox / DS4 的公共逻辑。

子类只需提供 ``pad`` 实例并调用 ``_register_*`` 系列方法注册按键，
基类自动构建 ``tap / press / release`` 的字符串分发。
"""

import threading
import time
from collections.abc import Callable

from one_dragon.base.controller.pc_button.pc_button_controller import PcButtonController


class VirtualGamepadController(PcButtonController):
    """数据驱动的虚拟手柄控制器。

    内部维护 ``_key_bindings: dict[str, tuple[activate, deactivate]]``，
    ``activate()`` 将手柄状态设为"按下"，``deactivate()`` 将其重置。
    ``pad.update()`` 由基类统一调用。
    """

    def __init__(self) -> None:
        PcButtonController.__init__(self)
        self.pad = None
        self._pad_lock = threading.Lock()
        # 同一摇杆的各方向和 DS4 十字键分别共享一个物理输入。
        self._channels: dict[str, str] = {}
        self._owners: dict[str, object] = {}
        self._key_bindings: dict[str, tuple[Callable[[], None], Callable[[], None]]] = {}

    def _register_button(self, key: str, btn_const: int) -> None:
        """注册普通按钮（press_button / release_button）。"""
        self._key_bindings[key] = (
            lambda b=btn_const: self.pad.press_button(b),
            lambda b=btn_const: self.pad.release_button(b),
        )

    def _register_trigger(self, key: str, *, left: bool) -> None:
        """注册扳机（left_trigger / right_trigger）。"""
        trigger = 'left_trigger' if left else 'right_trigger'
        self._key_bindings[key] = (
            lambda t=trigger: getattr(self.pad, t)(value=255),
            lambda t=trigger: getattr(self.pad, t)(value=0),
        )

    def _register_stick(
        self, key: str, *, stick: str, x: float, y: float
    ) -> None:
        """注册摇杆方向。

        Args:
            key: 按键标识
            stick: ``'left'`` 或 ``'right'``
            x: 偏转 x
            y: 偏转 y
        """
        self._channels[key] = stick
        fn_name = f'{stick}_joystick_float'
        self._key_bindings[key] = (
            lambda f=fn_name, _x=x, _y=y: getattr(self.pad, f)(_x, _y),
            lambda f=fn_name: getattr(self.pad, f)(0, 0),
        )

    def _cancel_release(self, channel: str) -> None:
        owner = self._owners.pop(channel, None)
        if isinstance(owner, threading.Timer):
            owner.cancel()

    def _release_if_current(self, key: str, owner: object) -> None:
        channel = self._channels.get(key, key)
        with self._pad_lock:
            # 到期回调可能已在等待手柄锁，取消计时器后仍需核对归属。
            if self._owners.get(channel) is owner:
                del self._owners[channel]
                self._key_bindings[key][1]()
                self.pad.update()

    def tap(self, key: str) -> None:
        if key is None:
            return
        activate, deactivate = self._key_bindings[key]
        channel = self._channels.get(key, key)
        timer = threading.Timer(self.key_press_time, lambda: self._release_if_current(key, threading.current_thread()))
        timer.daemon = True
        with self._pad_lock:
            if channel in self._owners:
                self._cancel_release(channel)
                deactivate()
                self.pad.update()
            activate()
            self.pad.update()
            self._owners[channel] = timer
            try:
                timer.start()
            except RuntimeError:
                del self._owners[channel]
                deactivate()
                self.pad.update()
                raise

    def press(self, key: str, press_time: float | None = None) -> None:
        if key is None:
            return
        activate, _ = self._key_bindings[key]
        channel = self._channels.get(key, key)
        owner = object()
        with self._pad_lock:
            self._cancel_release(channel)
            activate()
            self.pad.update()
            self._owners[channel] = owner
        if press_time is not None:
            time.sleep(max(self.key_press_time, press_time))
            self._release_if_current(key, owner)

    def release(self, key: str) -> None:
        if key is None:
            return
        _, deactivate = self._key_bindings[key]
        with self._pad_lock:
            self._cancel_release(self._channels.get(key, key))
            deactivate()
            self.pad.update()

    def reset(self) -> None:
        with self._pad_lock:
            for channel in list(self._owners):
                self._cancel_release(channel)
            self.pad.reset()
            self.pad.update()
