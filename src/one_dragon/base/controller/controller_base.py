from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point

if TYPE_CHECKING:
    from one_dragon.base.controller.drag_timing import DragTiming


class ScreenshotUnavailable(RuntimeError):
    """当前游戏节点需要新画面，但窗口暂时无法提供。"""


# 入场、开发工具或其他线程仍可独立查询窗口是否有画面。
_required_frame_controller: ContextVar[ControllerBase | None] = ContextVar('required_frame_controller', default=None)


def retries_missing_frames(controller: ControllerBase | None) -> bool:
    """兼容未声明截图策略的控制器或旧插件，只有明确启用才等待新帧。"""
    return getattr(controller, 'retry_on_missing_frame', False) is True


@contextmanager
def game_frame_scope(controller: ControllerBase | None, *, check_game_window: bool) -> Iterator[bool]:
    """游戏节点可要求同一控制器在本轮（包括节点内再次截图）提供有效帧。"""
    required = check_game_window and retries_missing_frames(controller)
    # 入场等子节点允许暂时没有画面，即使外层游戏节点要求新帧。
    token = _required_frame_controller.set(controller if required else None)
    try:
        yield required
    finally:
        _required_frame_controller.reset(token)


class ScreenshotWithTime:

    def __init__(self, screenshot: MatLike, create_time: float):
        self.image: MatLike = screenshot
        self.create_time: float = create_time


class ControllerBase:

    retry_on_missing_frame: bool = False

    def __init__(self,
                 screenshot_alive_seconds: float = 5,
                 max_screenshot_cnt: int = 0):
        """
        基础控制器的定义
        """
        self.screenshot_history: list[ScreenshotWithTime] = []
        self.screenshot_alive_seconds: float = screenshot_alive_seconds  # 截图在内存的存活时间
        self.max_screenshot_cnt: int = max_screenshot_cnt  # 内存中最多保持的截图数量

    def init_before_context_run(self) -> bool:
        """
        运行前初始化
        :return:
        """
        return False

    def cleanup_after_app_shutdown(self) -> None:
        """
        清理资源
        """
        pass

    @property
    def is_game_window_ready(self) -> bool:
        """
        游戏窗口是否已经准备好了
        :return:
        """
        return False

    def click(self, pos: Point = None, press_time: float = 0, pc_alt: bool = False, gamepad_key: str | None = None) -> bool:
        """
        点击位置
        :param pos: 点击位置 (x,y) 默认分辨率下的游戏窗口里的坐标
        :param press_time: 大于0时长按若干秒
        :param pc_alt: 只在PC端有用 使用ALT键进行点击（仅前台模式）
        :param gamepad_key: 后台模式下用手柄按键替代点击的动作名
        :return: 不在窗口区域时不点击 返回False
        """
        pass

    def screenshot(self, independent: bool = False) -> tuple[float, MatLike | None]:
        """
        截图并保存在内存中
        """
        self.before_screenshot()
        screenshot_time = time.time()
        screen = self.get_screenshot(independent)
        if screen is None:
            if _required_frame_controller.get() is self:
                raise ScreenshotUnavailable
            return screenshot_time, None
        fix_screen = self.fill_uid_black(screen)

        if self.max_screenshot_cnt > 0:
            self.screenshot_history.append(ScreenshotWithTime(fix_screen, screenshot_time))
            while len(self.screenshot_history) > self.max_screenshot_cnt:
                self.screenshot_history.pop(0)

            while (len(self.screenshot_history) > 0
                and screenshot_time - self.screenshot_history[0].create_time > self.screenshot_alive_seconds):
                self.screenshot_history.pop(0)

        return screenshot_time, fix_screen

    def before_screenshot(self) -> None:
        """
        截图前的操作 由子类实现
        """
        pass

    def get_screenshot(self, independent: bool = False) -> MatLike:
        """
        截图 如果分辨率和默认不一样则进行缩放
        由子类实现 做具体的截图
        :return: 缩放到默认分辨率的截图
        """
        pass

    def fill_uid_black(self, screen: MatLike) -> MatLike:
        """
        遮挡UID 由子类实现
        """
        return screen

    def scroll(self, down: int, pos: Point | None = None):
        """
        向下滚动
        :param down: 负数时为相上滚动
        :param pos: 滚动位置 默认分辨率下的游戏窗口里的坐标
        :return:
        """
        pass

    def drag_to(
        self, end: Point, start: Point | None = None, duration: float = 0.5,
        *, timing: DragTiming | None = None,
    ) -> None:
        """按住拖拽。

        Args:
            end: 拖拽目的点。
            start: 拖拽开始点。
            duration: 未指定 timing 时的原有时长预算。
            timing: 显式指定三段时序；提供时忽略 duration，None 保留原行为。
        """
        pass

    def close_game(self):
        """
        关闭游戏
        :return:
        """
        pass

    def input_str(self, to_input: str, interval: float = 0.1):
        """
        输入文本 需要自己先选择好输入框
        :param to_input: 文本
        :param interval: 输入间隙 秒
        :return:
        """
        pass

    def delete_all_input(self):
        """
        删除所有输入文本
        :return:
        """
        pass
