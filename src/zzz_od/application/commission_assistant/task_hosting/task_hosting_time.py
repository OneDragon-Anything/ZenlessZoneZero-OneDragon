from __future__ import annotations

from typing import ClassVar

import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.commission_assistant.task_hosting.tracking_utils import (
    detect_overworld_screen,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation

# 按 T 呼出的「时段选择」面板关键区域（基于 1920x1080 实机截图校验）
TIME_PANEL_TABS_RECT: Rect = Rect(800, 120, 1650, 220)
TIME_PANEL_CARDS_RECT: Rect = Rect(660, 710, 1640, 850)
TIME_PANEL_APPLY_BTN_RECT: Rect = Rect(780, 845, 1140, 935)
TIME_PANEL_APPLY_LUM_RECT: Rect = Rect(840, 860, 1080, 915)

# 四个时段卡片的兜底点击中心（当 OCR 偶发漏检时使用）
_PERIOD_FALLBACK_CENTERS: dict[str, Point] = {
    '上午': Point(794, 780),
    '下午': Point(1033, 780),
    '夜晚': Point(1271, 780),
    '凌晨': Point(1509, 780),
}

# 「调整时段」按钮亮起可点态 vs 灰暗禁用态的亮度门限：
# 实测（1920x1080）：
# - 禁用态（已处于该时段）: p95=102.0, bright>=180 占比 0.0%
# - 可点态（已选中不同时段）: p95=255.0, bright>=180 占比 16.9%
_APPLY_BTN_ACTIVE_P95: float = 170.0
_APPLY_BTN_ACTIVE_BRIGHT_PIXEL: float = 180.0
_APPLY_BTN_ACTIVE_BRIGHT_RATIO: float = 0.05


def is_time_panel_open(ctx: ZContext, screen: MatLike) -> bool:
    """判断当前是否已打开按 T 呼出的时间/角色切换面板（含「时段选择」标签）。"""
    tabs = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=TIME_PANEL_TABS_RECT,
        crop_first=True,
    )
    return any('时段选择' in (item.data or '') for item in tabs)


def is_apply_time_btn_enabled(screen: MatLike) -> bool:
    """判断底部的「调整时段」按钮是否处于亮白可点击状态（排除当前已在该时段的灰态）。"""
    if screen is None or screen.ndim != 3:
        return False
    img_h, img_w = screen.shape[:2]
    x1 = max(0, TIME_PANEL_APPLY_LUM_RECT.x1)
    y1 = max(0, TIME_PANEL_APPLY_LUM_RECT.y1)
    x2 = min(img_w, TIME_PANEL_APPLY_LUM_RECT.x2)
    y2 = min(img_h, TIME_PANEL_APPLY_LUM_RECT.y2)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return False

    patch = screen[y1:y2, x1:x2]
    lum = patch.mean(axis=2)
    p95 = float(np.percentile(lum, 95))
    bright_ratio = float(np.mean(lum >= _APPLY_BTN_ACTIVE_BRIGHT_PIXEL))
    return p95 >= _APPLY_BTN_ACTIVE_P95 and bright_ratio >= _APPLY_BTN_ACTIVE_BRIGHT_RATIO


class TaskHostingChangeTime(ZOperation):
    """任务托管模式下的自动切换时间段操作。

    流程：
    1. 在大世界按 `T` 呼出「时段选择」面板；
    2. 选中目标时段卡片（上午 / 下午 / 夜晚 / 凌晨）；
    3. 校验「调整时段」按钮点亮后点击确认（若因当前已处于目标时段而呈灰态，
       例如任务要求“次日上午”，先切至过渡时段推进时间）；
    4. 等待时间切换动画结束回到大世界或直接切入剧情。
    """

    STATUS_CHANGED: ClassVar[str] = '时段切换完成'
    STATUS_LOCKED: ClassVar[str] = '当前无法自由切换时段'

    def __init__(self, ctx: ZContext, target_period: str, pause_in_background: bool = False) -> None:
        ZOperation.__init__(
            self,
            ctx,
            op_name=gt('任务托管-切换时段'),
            need_check_game_win=False,
        )
        self.target_period: str = target_period
        self._pause_in_background: bool = pause_in_background
        self._selected_period: str | None = None
        self._tried_intermediate: bool = False
        self._applying_intermediate: bool = False
        self._t_press_count: int = 0

    def handle_init(self) -> None:
        self._selected_period = None
        self._tried_intermediate = False
        self._applying_intermediate = False
        self._t_press_count = 0

    @node_from(from_name='等待时段切换完成', status='过渡时段完成')
    @operation_node(name='打开时段选择', is_start_node=True, node_max_retry_times=6)
    def open_time_panel(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)

        if is_time_panel_open(self.ctx, self.last_screenshot):
            self._t_press_count = 0
            return self.round_success(status='已打开时段面板', wait=0.2)

        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is not None:
            if self._t_press_count >= 4:
                log.warning('连续按 T 键未呼出时段选择面板，当前场景可能禁止自由切换时段')
                return self.round_fail(status=self.STATUS_LOCKED, wait=0.5)
            self._t_press_count += 1
            log.info('任务托管需要切换至「%s」，点按 T 呼出时段选择面板', self.target_period)
            self.ctx.controller.btn_press('t', press_time=0.1)
            return self.round_wait(status='按T呼出时段选择', wait=0.8)

        return self.round_retry(status='等待进入时段选择面板', wait=0.5)

    @node_from(from_name='打开时段选择')
    @operation_node(name='选择并确认时段', node_max_retry_times=8)
    def select_and_apply_period(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)

        if not is_time_panel_open(self.ctx, self.last_screenshot):
            # 可能已完成切换并自动关闭了面板
            return self.round_success(status='时段面板已关闭', wait=0.4)

        # 1. 确保当前处于「时段选择」标签页（识别到至少一个时段卡片文字）
        cards = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=TIME_PANEL_CARDS_RECT,
            crop_first=True,
        )
        period_centers: dict[str, Point] = {}
        for item in cards:
            text = (item.data or '').strip()
            for period in _PERIOD_FALLBACK_CENTERS:
                if period in text:
                    period_centers[period] = Point(item.center.x, item.center.y - 25)

        if not period_centers:
            # 当前可能在「角色选择 / 绳匠时装」标签，点击「时段选择」切回
            self.ctx.controller.click(Point(963, 168))
            return self.round_retry(status='切换到时段选择标签', wait=0.5)

        # 2. 若已选中时段且底部「调整时段」亮起，直接点击确认切换
        if self._selected_period is not None and is_apply_time_btn_enabled(self.last_screenshot):
            btn_center = self._find_apply_btn_center()
            self._applying_intermediate = self._selected_period != self.target_period
            log.info('任务托管点击「调整时段」切换至「%s」', self._selected_period)
            self.ctx.controller.click(btn_center)
            return self.round_success(status='已点击调整时段', wait=1.5)

        # 3. 尚未选择目标时段：点击目标时段卡片
        if self._selected_period is None:
            click_pos = period_centers.get(self.target_period) or _PERIOD_FALLBACK_CENTERS.get(
                self.target_period
            )
            if click_pos is None:
                self.ctx.controller.btn_press('esc', press_time=0.12)
                return self.round_fail(status=f'未知目标时段: {self.target_period}', wait=0.5)
            log.info('任务托管点击目标时段卡片: %s (%s)', self.target_period, click_pos)
            self.ctx.controller.click(click_pos)
            self._selected_period = self.target_period
            return self.round_wait(status=f'选中时段 {self.target_period}', wait=0.45)

        # 4. 已点目标时段但「调整时段」仍为灰态：可能当前已处于该时段（如任务要求次日上午）
        if not self._tried_intermediate:
            intermediate = '凌晨' if self.target_period != '凌晨' else '上午'
            click_pos = period_centers.get(intermediate) or _PERIOD_FALLBACK_CENTERS[intermediate]
            log.info(
                '目标时段「%s」调整按钮为灰态，先切至过渡时段「%s」推进时间',
                self.target_period,
                intermediate,
            )
            self.ctx.controller.click(click_pos)
            self._selected_period = intermediate
            self._tried_intermediate = True
            return self.round_wait(status=f'选择过渡时段 {intermediate}', wait=0.45)

        # 尝试过渡时段后按钮仍不可点，说明当前主线/场景禁止自由休息
        log.warning('当前场景「调整时段」按钮不可用，退出时段面板')
        self.ctx.controller.btn_press('esc', press_time=0.12)
        return self.round_fail(status=self.STATUS_LOCKED, wait=0.6)

    @node_from(from_name='选择并确认时段')
    @operation_node(name='等待时段切换完成', node_max_retry_times=20)
    def wait_time_changed(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)

        # 处理可能弹出的二次确认框
        for screen_name, area_name in (
            ('大世界', '对话框确认'),
            ('委托助手', '对话框确认'),
        ):
            res = self.round_by_find_and_click_area(
                self.last_screenshot,
                screen_name,
                area_name,
                pre_delay=0.1,
                success_wait=1.0,
                retry_wait=0.0,
            )
            if res.is_success:
                return self.round_wait(status='确认时段切换弹窗', wait=1.0)

        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is not None:
            if self._applying_intermediate:
                log.info('过渡时段加载完成，继续打开时段面板切换至目标时段「%s」', self.target_period)
                self._applying_intermediate = False
                self._selected_period = None
                self._t_press_count = 0
                return self.round_success(status='过渡时段完成', wait=0.5)
            return self.round_success(status=self.STATUS_CHANGED, wait=0.5)

        # 切时段后可能直接切入剧情对话（右上角出现跳过/自动/菜单）
        area = self.ctx.screen_loader.get_area('委托助手', '文本-剧情右上角')
        if area is not None:
            ocr_list = self.ctx.ocr_service.get_ocr_result_list(
                image=self.last_screenshot,
                rect=area.rect,
                crop_first=True,
            )
            if any(any(kw in (item.data or '') for kw in ('菜单', '跳过', '自动')) for item in ocr_list):
                return self.round_success(status=self.STATUS_CHANGED, wait=0.3)

        return self.round_retry(status='等待时段切换加载完成', wait=0.6)

    def _find_apply_btn_center(self) -> Point:
        btn_list = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=TIME_PANEL_APPLY_BTN_RECT,
            crop_first=True,
        )
        for item in btn_list:
            if '调整' in (item.data or '') or '时段' in (item.data or ''):
                return item.center
        return Point(962, 890)
