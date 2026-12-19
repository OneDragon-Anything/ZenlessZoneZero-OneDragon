"""复用原有的键位表、按键账本和任务生命周期，只实现前台桌面输入。"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from contextlib import contextmanager

import ApplicationServices as ax
import Quartz as cg
from pynput import keyboard

from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.controller.drag_timing import DragTiming
from one_dragon.base.controller.pc_button.keyboard_mouse_controller import (
    KeyboardMouseController,
)
from one_dragon.base.geometry.point import Point
from one_dragon.utils.log_utils import log
from zzz_od.macos.window import CloudWindow, Viewport, cloud_text_editor


class _InputUnavailable(RuntimeError):
    """前台窗口或输入目标已变化，停止后续输入。"""


class _CloudKeyboard(keyboard.Controller):
    """业务操作可直接调用 keyboard.type，每个字符都核对前台。"""

    def __init__(self, require_view):
        super().__init__()
        self.require_view = require_view

    def type(self, string, interval: float = 0):
        if not string:
            return
        editor = cloud_text_editor(self.require_view())

        def require_target():
            view = self.require_view()
            if editor is not None and cloud_text_editor(view) != editor:
                raise _InputUnavailable('原生编辑器焦点已变化，输入中断')

        for char in string:
            require_target()
            super().type(char)
            if interval:
                time.sleep(interval)
        if editor is not None:
            # Return 将原生编辑器中的文字送回当前游戏输入框。
            require_target()
            self.tap(keyboard.Key.enter)


class MacButtons(KeyboardMouseController):
    """后端也会直接调用 btn_controller，所有按下路径共用前台校验。"""

    def __init__(self, window: CloudWindow, on_reset: Callable[[], None]):
        super().__init__()
        self.window = window
        self._on_reset = on_reset
        self.keyboard = _CloudKeyboard(self.require_view)

    def reset(self) -> None:
        super().reset()
        self._on_reset()

    def require_view(self) -> Viewport:
        view = self.window.input_view()
        if view is None:
            self.reset()
            raise _InputUnavailable('云·绝区零不在前台或窗口已变化，已停止输入')
        return view

    def press(self, key: str, press_time: float | None = None) -> None:
        view = self.require_view()
        if key.startswith('mouse_'):
            x, y = self.mouse.position
            r = view.content
            if not (r.x1 <= x < r.x2 and r.y1 <= y < r.y2):
                raise _InputUnavailable('鼠标在云游戏内容区之外')
        super().press(key)
        if press_time is not None:
            try:
                time.sleep(press_time)
            finally:
                self.release(key)

    def release(self, key: str) -> None:
        # 框架退出时会要求松开全部动作键，避免把未曾按下的键发往其他应用。
        if self.is_held(key):
            super().release(key)

    def tap(self, key: str) -> None:
        self.press(key, self.key_press_time)


class MacController(ControllerBase):
    # 大世界会锁定鼠标。N 打开普通传送列表，M 打开另一个立体地图。
    _world_shortcuts = {
        'menu': 'esc',
        'map': 'n',
        'map_3d': 'm',
        'minimap': 'tab',
        'compendium': 'f2',
        'function_menu': '`',
    }
    supports_clipboard = False
    # 台前调度可能短暂移除云窗口。游戏节点须等到新帧才能识别和操作。
    retry_on_missing_frame = True
    background_mode = False
    screenshot_method = 'screencapture'

    def __init__(
        self, screenshot_method: str, standard_width: int, standard_height: int
    ):
        super().__init__()
        self.standard_width, self.standard_height = standard_width, standard_height
        self.game_win = CloudWindow(standard_width, standard_height)
        self.keyboard_controller = MacButtons(self.game_win, self._on_input_reset)
        self.btn_controller = self.keyboard_controller
        self._last_shortcut = None

    def _on_input_reset(self) -> None:
        # 前进键随账本一起释放，下次 start_moving_forward 必须重新按下。
        self.is_moving = False

    @property
    def cloud_window(self) -> CloudWindow:
        return self.game_win

    def set_window_title(self, new_title: str):
        """云游戏按应用标识定位，现有项目的本地窗口标题不适用。"""

    def init_game_win(self) -> bool:
        return self.game_win.is_win_valid

    def init_before_context_run(self) -> bool:
        if (
            not ax.AXIsProcessTrusted()
            or not cg.CGPreflightPostEventAccess()
            or not cg.CGPreflightScreenCaptureAccess()
        ):
            self.run_start_error = '缺少辅助功能或屏幕录制权限，请给启动一条龙的应用授权'
            log.error(self.run_start_error)
            return False
        self.btn_controller.reset()
        self._last_shortcut = None
        # 没有窗口时也要允许框架继续执行 OpenGame。
        if self.game_win.is_win_valid and not self.game_win.active():
            self.run_start_error = '无法激活云·绝区零，请检查登录提示或遮挡窗口的弹窗'
            log.error(self.run_start_error)
            return False
        return True

    @property
    def is_game_window_ready(self) -> bool:
        return self.game_win.is_win_valid

    def active_window(self):
        if not self.game_win.active():
            raise RuntimeError('无法激活云·绝区零窗口')

    def cleanup_after_app_shutdown(self):
        self.btn_controller.reset()

    def close_game(self):
        self.btn_controller.reset()
        self.game_win.close()

    def get_screenshot(self, independent: bool = False):
        image = self.game_win.capture()
        if image is None:
            self.btn_controller.reset()
            if not self.game_win.is_win_valid:
                return None
            # 台前调度切换和窗口动画会短暂撤下画面；业务节点需要一帧新的截图。
            deadline = time.monotonic() + 2
            while image is None and time.monotonic() < deadline:
                time.sleep(0.15)
                image = self.game_win.capture()
        if image is not None:
            # 云大厅顶部的通行证标识位于游戏内 UID 遮罩之外。
            image[:24, 1680:] = 0
        return image

    def enable_keyboard(self):
        self.btn_controller = self.keyboard_controller

    def enable_foreground_mode(self):
        self.enable_keyboard()

    def enable_background_mode(self, gamepad_type='xbox'):
        raise RuntimeError('macOS 云游戏仅支持前台键鼠，请关闭后台模式')

    def enable_xbox(self):
        self.enable_background_mode()

    def enable_ds4(self):
        self.enable_background_mode()

    def btn_tap(self, key: str):
        self.btn_controller.tap(key)

    def btn_press(self, key: str, press_time: float | None = None):
        self.btn_controller.press(key, press_time)

    def btn_release(self, key: str):
        self.btn_controller.release(key)

    @property
    def center_point(self) -> Point:
        return Point(self.standard_width // 2, self.standard_height // 2)

    def _target(self, view: Viewport, pos: Point | None):
        if pos is not None:
            return view.point(pos)
        x, y = self.btn_controller.mouse.position
        r = view.content
        return (x, y) if r.x1 <= x < r.x2 and r.y1 <= y < r.y2 else None

    @contextmanager
    def _mouse_down(self, view, point):
        device = self.btn_controller.mouse
        device.position = point
        time.sleep(0.035)
        if self.btn_controller.require_view() != view:
            raise _InputUnavailable('鼠标按下前窗口发生变化')
        x, y = device.position
        if abs(x - point[0]) > 3 or abs(y - point[1]) > 3:
            raise _InputUnavailable('鼠标没有到达云游戏目标位置')
        self.btn_press('mouse_left')
        try:
            yield
        finally:
            self.btn_release('mouse_left')

    def click(self, pos=None, press_time=0.1, pc_alt=False, gamepad_key=None) -> bool:
        try:
            return self._click(pos, press_time, pc_alt, gamepad_key)
        except _InputUnavailable as exc:
            log.debug('云游戏未执行点击：%s', exc)
            return False

    def _click(self, pos, press_time, pc_alt, gamepad_key) -> bool:
        view = self.btn_controller.require_view()
        target = self._target(view, pos)
        if target is None:
            return False
        if pc_alt and gamepad_key in self._world_shortcuts:
            now = time.monotonic()
            previous = self._last_shortcut
            if previous is None or previous[0] != gamepad_key or now - previous[1] > 8:
                self.btn_press(self._world_shortcuts[gamepad_key], 0.1)
                self._last_shortcut = (gamepad_key, now)
                return True
            # 同一 HUD 入口仍然可见。使用匹配到的按钮重新聚焦云画面。
            self._last_shortcut = None
        if pc_alt:
            self.btn_press('alt')
        try:
            if pc_alt:
                time.sleep(0.2)
            with self._mouse_down(view, target):
                time.sleep(max(0.04, press_time or 0))
        finally:
            if pc_alt:
                self.btn_release('alt')
        return True

    def drag_to(
        self, end: Point, start=None, duration=0.5, *, timing: DragTiming | None = None
    ):
        view = self.btn_controller.require_view()
        a, b = self._target(view, start), view.point(end)
        if a is None or b is None:
            raise ValueError('拖动位置超出云游戏内容区')
        t = timing or DragTiming(0, max(0.1, duration - 0.2), 0.2)
        with self._mouse_down(view, a):
            time.sleep(t.press_wait)
            begin = time.monotonic()
            while True:
                if (
                    not self.btn_controller.is_held('mouse_left')
                    or self.btn_controller.require_view() != view
                ):
                    raise RuntimeError('拖动期间窗口发生变化')
                ratio = min(1, (time.monotonic() - begin) / max(0.1, t.move_duration))
                self.btn_controller.mouse.position = (
                    round(a[0] + (b[0] - a[0]) * ratio),
                    round(a[1] + (b[1] - a[1]) * ratio),
                )
                if ratio == 1:
                    break
                time.sleep(0.01)
            time.sleep(t.release_wait)
            if not self.btn_controller.is_held('mouse_left'):
                raise RuntimeError('拖动结束前鼠标已松开，拖动中断')

    def mouse_move(self, game_pos: Point):
        point = self.btn_controller.require_view().point(game_pos)
        if point is None:
            raise ValueError('鼠标位置超出云游戏内容区')
        self.btn_controller.mouse.position = point

    def move_mouse_relative(self, dx: float, dy: float):
        # 云客户端读取每帧的相对位移。绝对光标到达窗口边界后仍须允许继续转向。
        dx, dy = round(dx), round(dy)
        steps = math.ceil(max(abs(dx), abs(dy)) / 30)
        if not steps:
            return
        view = self.btn_controller.require_view()
        center = view.point(self.center_point)
        last_x = last_y = 0
        for i in range(1, steps + 1):
            if i > 1:
                time.sleep(1 / 60)
                if self.btn_controller.require_view() != view:
                    raise RuntimeError('转向期间云游戏窗口发生变化')
            x, y = round(dx * i / steps), round(dy * i / steps)
            event = cg.CGEventCreateMouseEvent(None, cg.kCGEventMouseMoved, center, 0)
            cg.CGEventSetIntegerValueField(event, cg.kCGMouseEventDeltaX, x - last_x)
            cg.CGEventSetIntegerValueField(event, cg.kCGMouseEventDeltaY, y - last_y)
            cg.CGEventPost(cg.kCGHIDEventTap, event)
            last_x, last_y = x, y

    def scroll(self, down: int, pos=None):
        view = self.btn_controller.require_view()
        target = self._target(view, pos)
        if target is None:
            raise ValueError('滚动位置超出云游戏内容区')
        self.btn_controller.mouse.position = target
        # iOS 云窗口把正的滚轮行位移解释为向列表下方浏览。
        # 每个事件代表一格。云窗口会把单个大位移合并为一格。
        for index in range(abs(down)):
            if index:
                time.sleep(0.05)
            if self.btn_controller.require_view() != view:
                raise RuntimeError('滚动期间云游戏窗口发生变化')
            event = cg.CGEventCreateScrollWheelEvent(
                None,
                cg.kCGScrollEventUnitLine,
                1,
                1 if down > 0 else -1,
            )
            cg.CGEventSetLocation(event, target)
            cg.CGEventPost(cg.kCGHIDEventTap, event)

    def input_str(self, to_input: str, interval: float = 0.1):
        self.keyboard_controller.keyboard.type(to_input, interval=interval)

    def delete_all_input(self):
        self.btn_controller.require_view()
        self.btn_controller.tap_combo(['cmd', 'a'])
        self.btn_tap('backspace')
