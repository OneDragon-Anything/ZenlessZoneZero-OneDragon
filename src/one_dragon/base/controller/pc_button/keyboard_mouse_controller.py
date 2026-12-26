import threading
import time

from pynput import keyboard, mouse

from one_dragon.base.controller.pc_button import pc_button_utils
from one_dragon.base.controller.pc_button.pc_button_controller import PcButtonController
from one_dragon.utils.log_utils import log


class KeyboardMouseController(PcButtonController):

    def __init__(self):
        PcButtonController.__init__(self)
        self.keyboard = keyboard.Controller()
        self.mouse = mouse.Controller()
        self._pressed_keys: set[str] = set()  # 当前按下的键
        self._pressed_lock: threading.Lock = threading.Lock()  # 多个线程会同时按同一个键

    def is_held(self, key: str) -> bool:
        """查询当前通道已按下且等待显式松开的按键。"""
        with self._pressed_lock:
            return key in self._pressed_keys

    def tap(self, key: str) -> None:
        """
        按一次按键
        :param key: 按键
        :return:
        """
        if pc_button_utils.is_mouse_button(key):
            self.mouse.click(pc_button_utils.get_mouse_button(key))
        else:
            self.keyboard.tap(pc_button_utils.get_keyboard_button(key))

    @staticmethod
    def _is_unknown_keyboard_key(real_key: keyboard.Key | keyboard.KeyCode | str) -> bool:
        """键名不认识时 get_keyboard_button 不会报错，会原样返回字符串（认识的返回 Key/KeyCode）；
        再往下发会抛异常，所以 press / release 都先拦掉，别让无效键进账本。"""
        return isinstance(real_key, str)

    def press(self, key: str, press_time: float | None = None) -> None:
        """
        :param key: 按键
        :param press_time: 持续按键时间
        :return:
        """
        is_mouse = pc_button_utils.is_mouse_button(key)
        real_key = pc_button_utils.get_mouse_button(key) if is_mouse else pc_button_utils.get_keyboard_button(key)
        if not is_mouse and self._is_unknown_keyboard_key(real_key):
            log.error('无效的按键名 %r，未按下', key)
            return
        with self._pressed_lock:
            # 记账与发键在同一把锁里：reset() 取快照时不会漏掉正在按下的键。
            # 只包这两件事，press_time 的 sleep 留在锁外，否则长按会堵住整个通道。
            if is_mouse:
                self.mouse.press(real_key)
            else:
                self.keyboard.press(real_key)
            if press_time is None:
                self._pressed_keys.add(key)

        if press_time is not None:
            time.sleep(press_time)

            if is_mouse:
                self.mouse.release(real_key)
            else:
                self.keyboard.release(real_key)

    def release(self, key: str) -> None:
        """松开按键。

        键盘键：账本只记状态，不当门禁，不管账本里有没有都发 key-up。多发的
        key-up 无害，漏发会让按键一直卡在按下状态。多个线程同时按同一个键、
        或者进程中断时，账本和真实键态会错开，按账本判断就永远松不掉。

        鼠标键：账本里有才发。没按下就发鼠标松开，系统会当成一次完整点击的
        抬起，在桌面上会弹出右键菜单（实测）。
        """
        with self._pressed_lock:
            was_pressed = key in self._pressed_keys
            self._pressed_keys.discard(key)
            if pc_button_utils.is_mouse_button(key):
                if was_pressed:
                    self.mouse.release(pc_button_utils.get_mouse_button(key))
                return
            real_key = pc_button_utils.get_keyboard_button(key)
            if self._is_unknown_keyboard_key(real_key):
                log.error('无效的按键名 %r，未松开', key)
                return
            self.keyboard.release(real_key)

    def reset(self) -> None:
        """松开账本里的所有按键；单个键失败只记日志，不中断其余键。"""
        with self._pressed_lock:
            keys = list(self._pressed_keys)
        for key in keys:
            try:
                self.release(key)
            except Exception:
                # 一个键松不掉不能连累其余键，否则收尾清理会整批失败。
                log.error('松开按键 %r 失败', key, exc_info=True)


if __name__ == '__main__':
    _c = KeyboardMouseController()
    t1 = time.time()
    _c.press('a')
    _c.release('a')
    print('%.4f' % (time.time() - t1))
