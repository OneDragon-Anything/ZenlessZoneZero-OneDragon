from __future__ import annotations

from typing import ClassVar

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
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.transport import Transport
from zzz_od.operation.zzz_operation import ZOperation


class TaskHostingTransport(ZOperation):
    """任务托管模式下的自动定位与传送操作。

    支持三种策略（按优先级）：
    1. 按键 V 原生任务地图定位（默认首选）：在大世界点按 `V` 呼出当前追踪任务对应的地图位置；
       若弹出传送确认框或地图右侧出现「前往/传送」按钮则点击传送并等待落地；
       若地图无传送按钮（目标就在本区附近）则关闭地图返回大世界；若仅刷新大世界指引标则直接交回寻路。
    2. 地图直传：任务追踪栏已明确写出目标区域与传送点时，直接调用 `Transport`。
    3. 绳网原生导航（兜底）：经「大世界 → 菜单 → 绳网 → 按钮-GO」触发游戏自带的任务追踪传送。
    """

    STATUS_VIA_V_KEY: ClassVar[str] = '按键V呼出地图'
    STATUS_DIRECT_MAP: ClassVar[str] = '地图直传'
    STATUS_VIA_INTER_KNOT: ClassVar[str] = '经绳网前往'
    STATUS_CONFIRMED_TP: ClassVar[str] = '已确认传送'
    STATUS_TRANSPORTED: ClassVar[str] = '传送完成'
    STATUS_NO_TRACKING: ClassVar[str] = '绳网无追踪任务'

    # 2D/3D 地图右下角动作按钮兜底搜索区（兼容「前往」「传送」按钮位置略有偏移的场景）
    _MAP_ACTION_BTN_RECT: ClassVar[Rect] = Rect(1260, 760, 1890, 1020)

    def __init__(
        self,
        ctx: ZContext,
        area_name: str | None = None,
        tp_name: str | None = None,
        prefer_v_key: bool = True,
        prefer_inter_knot: bool = False,
        pause_in_background: bool = False,
    ) -> None:
        ZOperation.__init__(
            self,
            ctx,
            op_name=gt('任务托管-自动传送'),
            need_check_game_win=False,
        )
        self.area_name: str | None = area_name
        self.tp_name: str | None = tp_name
        self.prefer_v_key: bool = prefer_v_key
        self.prefer_inter_knot: bool = prefer_inter_knot
        self._pause_in_background: bool = pause_in_background
        self._map_idle_rounds: int = 0
        self._world_stay_rounds: int = 0
        self._tp_disabled: bool = False

    def handle_init(self) -> None:
        self._map_idle_rounds = 0
        self._world_stay_rounds = 0
        self._tp_disabled = False

    @operation_node(name='分析传送策略', is_start_node=True, screenshot_before_round=False)
    def choose_strategy(self) -> OperationRoundResult:
        if self.prefer_v_key:
            return self.round_success(status=self.STATUS_VIA_V_KEY, wait=0.0)
        if (
            not self.prefer_inter_knot
            and self.area_name is not None
            and self.tp_name is not None
            and self.area_name in self.ctx.map_service.area_name_map
        ):
            return self.round_success(status=self.STATUS_DIRECT_MAP, wait=0.0)
        return self.round_success(status=self.STATUS_VIA_INTER_KNOT, wait=0.0)

    @node_from(from_name='分析传送策略', status=STATUS_VIA_V_KEY)
    @operation_node(name='按键V呼出地图', node_max_retry_times=3)
    def press_v_for_map(self) -> OperationRoundResult:
        """在大世界点按 V 键呼出当前追踪任务对应的地图位置。"""
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)
        # 若已经在 2D/3D 地图界面，直接进入地图结果处理
        if (
            self.round_by_find_area(self.last_screenshot, '3D地图', '按钮-快捷导航').is_success
            or self.round_by_find_area(self.last_screenshot, '地图', '左上角返回').is_success
        ):
            return self.round_success(status='已呼出地图', wait=0.3)

        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is None:
            return self.round_fail(status='非大世界界面，跳过V键定位', wait=0.2)

        log.info('任务托管检测到追踪任务，点按 V 键呼出任务地图位置')
        self.ctx.controller.btn_press('v', press_time=0.1)
        return self.round_success(status='已呼出地图', wait=0.9)

    @node_from(from_name='分析传送策略', status=STATUS_DIRECT_MAP)
    @operation_node(name='地图直传', screenshot_before_round=False)
    def direct_transport(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)
        if self.area_name is None or self.tp_name is None:
            return self.round_fail(status='缺少传送目标', wait=0.0)
        op = Transport(self.ctx, self.area_name, self.tp_name, wait_at_last=True)
        result = op.execute()
        if result.success:
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.5)
        return self.round_fail(status=result.status or '地图直传失败', wait=0.5)

    @node_from(from_name='分析传送策略', status=STATUS_VIA_INTER_KNOT)
    @node_from(from_name='地图直传', success=False)
    @operation_node(name='打开菜单前往绳网', node_max_retry_times=10)
    def open_inter_knot(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)
        # 显式指定候选画面集合，绕过 commission_assistant 的 screen_scope 过滤（绳网归属 world_patrol scope）
        current = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=['绳网', '菜单', '大世界-普通', '大世界-勘域'],
        )
        if current is None:
            current = detect_overworld_screen(self.ctx, self.last_screenshot)
        if current == '绳网':
            return self.round_success(status='已在绳网', wait=0.3)

        if current == '菜单':
            click_res = self.round_by_find_and_click_area(
                self.last_screenshot,
                '菜单',
                '底部-绳网',
                pre_delay=0.1,
                success_wait=1.0,
                retry_wait=0.5,
            )
            if click_res.is_success:
                return self.round_wait(status='点击底部-绳网', wait=1.0)
            return self.round_retry(status='未找到底部-绳网', wait=0.5)

        if current in ('大世界-普通', '大世界-剧情'):
            click_res = self.round_by_find_and_click_area(
                self.last_screenshot,
                '大世界-普通',
                '按钮-菜单',
                pre_delay=0.1,
                success_wait=0.8,
                retry_wait=0.5,
            )
            if click_res.is_success:
                return self.round_wait(status='打开大世界菜单', wait=0.8)
            return self.round_retry(status='点击大世界菜单失败', wait=0.5)

        if current == '大世界-勘域':
            click_res = self.round_by_find_and_click_area(
                self.last_screenshot,
                '大世界-勘域',
                '勘域-菜单',
                pre_delay=0.1,
                success_wait=0.8,
                retry_wait=0.5,
            )
            if click_res.is_success:
                return self.round_wait(status='打开勘域菜单', wait=0.8)
            return self.round_retry(status='点击勘域菜单失败', wait=0.5)

        return self.round_retry(status='未处于大世界或菜单', wait=0.5)

    @node_from(from_name='打开菜单前往绳网')
    @operation_node(name='绳网点击前往', node_max_retry_times=6)
    def click_inter_knot_go(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)
        # 优先判定是否已无正在追踪的任务：只出现「追踪」而无「停止追踪」
        stop_track_res = self.round_by_find_area(self.last_screenshot, '绳网', '按钮-停止追踪')
        if not stop_track_res.is_success:
            start_track_res = self.round_by_find_area(self.last_screenshot, '绳网', '按钮-追踪')
            if start_track_res.is_success:
                return self.round_success(status=self.STATUS_NO_TRACKING, wait=0.2)

        click_res = self.round_by_find_and_click_area(
            self.last_screenshot,
            '绳网',
            '按钮-GO',
            pre_delay=0.1,
            success_wait=1.0,
            retry_wait=0.5,
            until_not_find_all=[('绳网', '按钮-GO')],
        )
        if click_res.is_success:
            return self.round_success(status='已点击绳网GO', wait=1.0)
        return self.round_retry(status='未命中绳网GO按钮', wait=0.5)

    @node_from(from_name='绳网点击前往', status=STATUS_NO_TRACKING)
    @operation_node(name='退出绳网返回大世界', screenshot_before_round=False)
    def exit_when_no_tracking(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)
        op = BackToNormalWorld(self.ctx)
        result = op.execute()
        if not result.success:
            return self.round_fail(status=result.status or '退出绳网返回大世界失败', wait=0.5)
        return self.round_success(status=self.STATUS_NO_TRACKING, wait=0.2)

    @node_from(from_name='按键V呼出地图', status='已呼出地图')
    @node_from(from_name='绳网点击前往', status='已点击绳网GO')
    @operation_node(name='处理前往跳转', node_max_retry_times=12)
    def handle_go_result(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)
        # 1. 处理各种传送确认弹窗
        for screen_name, area_name in (
            ('地图', '确认'),
            ('大世界', '对话框确认'),
            ('委托助手', '对话框确认'),
        ):
            confirm_res = self.round_by_find_and_click_area(
                self.last_screenshot,
                screen_name,
                area_name,
                pre_delay=0.1,
                success_wait=1.5,
                retry_wait=0.0,
            )
            if confirm_res.is_success:
                log.info('任务托管点击传送确认: %s/%s', screen_name, area_name)
                return self.round_success(status=self.STATUS_CONFIRMED_TP, wait=1.5)

        # 2. 3D 地图选中任务点/传送点时，优先点击标准「按钮-前往」
        go_3d_res = self.round_by_find_and_click_area(
            self.last_screenshot,
            '3D地图',
            '按钮-前往',
            pre_delay=0.1,
            success_wait=1.5,
            retry_wait=0.0,
        )
        if go_3d_res.is_success:
            log.info('任务托管在 3D地图 点击「前往」')
            return self.round_success(status=self.STATUS_CONFIRMED_TP, wait=1.5)

        # 3. 检测是否处于 2D/3D 地图界面；若右下角存在「前往/传送」文字按钮则兜底点击
        in_3d_map = self.round_by_find_area(self.last_screenshot, '3D地图', '按钮-快捷导航').is_success
        in_2d_map = self.round_by_find_area(self.last_screenshot, '地图', '左上角返回').is_success
        if in_3d_map or in_2d_map:
            ocr_list = self.ctx.ocr_service.get_ocr_result_list(
                image=self.last_screenshot,
                rect=self._MAP_ACTION_BTN_RECT,
                crop_first=True,
            )
            for item in ocr_list:
                text = (item.data or '').strip()
                if text in ('前往', '传送') or (len(text) <= 4 and ('前往' in text or '传送' in text)):
                    log.info('任务托管在地图右下角命中动作按钮: %s (%s)', text, item.center)
                    self.ctx.controller.click(item.center)
                    return self.round_success(status=self.STATUS_CONFIRMED_TP, wait=1.5)

            # 连续几轮停留在地图且无可点传送按钮：说明目标就在本区域附近或当前视角无需传送，退出地图开始走动
            self._map_idle_rounds += 1
            if self._map_idle_rounds >= 2:
                log.info('地图中未检测到可传送按钮，退出地图返回大世界开始追踪移动')
                if in_3d_map:
                    res = self.round_by_find_and_click_area(
                        self.last_screenshot,
                        '3D地图',
                        '菜单-返回',
                        pre_delay=0.1,
                        success_wait=0.8,
                        retry_wait=0.0,
                    )
                    if not res.is_success:
                        self.ctx.controller.click(Point(116, 51))
                else:
                    res = self.round_by_find_and_click_area(
                        self.last_screenshot,
                        '地图',
                        '左上角返回',
                        pre_delay=0.1,
                        success_wait=0.8,
                        retry_wait=0.0,
                    )
                    if not res.is_success:
                        self.ctx.controller.btn_press('esc', press_time=0.12)
                return self.round_success(status=self.STATUS_CONFIRMED_TP, wait=0.8)
            return self.round_retry(status='地图已打开，等待前往按钮出现', wait=0.4)

        # 4. 仍在大世界：首次等一帧防止按 V 打开地图动画延迟；连续 2 轮仍在大世界说明目标已在附近
        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is not None:
            self._world_stay_rounds += 1
            if self._world_stay_rounds >= 2:
                log.info('按 V 后仍留在大世界（目标在附近或已刷新指引），直接进入追踪寻路')
                return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.2)
            return self.round_wait(status='等待地图响应', wait=0.4)

        # 5. 已直接切入战斗或剧情
        if self._is_in_battle_or_story():
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.3)

        return self.round_retry(status='等待地图/传送跳转结果', wait=0.5)

    @node_from(from_name='处理前往跳转', status=STATUS_CONFIRMED_TP)
    @operation_node(name='等待传送落地', node_max_retry_times=30)
    def wait_transport_landing(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)
        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is not None:
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.5)

        if self._is_in_battle_or_story():
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.3)

        # 处理单按钮居中系统提示框（如主线行动中「传送功能暂时无法使用。」+ 居中「确认」）
        center_modal_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=Rect(600, 460, 1320, 660),
            crop_first=True,
        )
        if center_modal_ocr:
            modal_texts = ''.join((item.data or '').strip() for item in center_modal_ocr)
            is_tp_blocked = any(kw in modal_texts for kw in ('无法使用', '无法传送', '暂不可用', '禁止传送'))
            for item in center_modal_ocr:
                if (item.data or '').strip() == '确认' and 840 <= item.center.x <= 1080 and 560 <= item.center.y <= 665:
                    if is_tp_blocked:
                        log.info('当前场景传送功能暂时无法使用，关闭提示框并退出地图回大世界寻路')
                        self._tp_disabled = True
                    self.ctx.controller.click(item.center)
                    return self.round_wait(status='关闭居中传送提示框', wait=0.6)

        if self._tp_disabled and (
            self.round_by_find_area(self.last_screenshot, '3D地图', '按钮-快捷导航').is_success
            or self.round_by_find_area(self.last_screenshot, '地图', '左上角返回').is_success
        ):
            back_res = self.round_by_find_and_click_area(
                self.last_screenshot,
                '3D地图',
                '菜单-返回',
                pre_delay=0.1,
                success_wait=0.8,
                retry_wait=0.0,
            )
            if not back_res.is_success:
                self.ctx.controller.click(Point(116, 51))
            return self.round_wait(status='传送受限，退出地图返回大世界', wait=0.8)

        # 处理偶发二次确认弹窗（例如在地图点「前往」后又弹出确认框）
        for screen_name, area_name in (
            ('地图', '确认'),
            ('大世界', '对话框确认'),
            ('委托助手', '对话框确认'),
        ):
            confirm_res = self.round_by_find_and_click_area(
                self.last_screenshot,
                screen_name,
                area_name,
                pre_delay=0.1,
                success_wait=1.0,
                retry_wait=0.0,
            )
            if confirm_res.is_success:
                return self.round_wait(status='处理传送二次确认', wait=1.0)

        return self.round_retry(status='等待传送加载完成', wait=1.0)

    def _is_in_battle_or_story(self) -> bool:
        """传送落地后可能直接触发剧情或战斗，此时应立即结束等待并交由主循环接管。"""
        if self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击').is_success:
            return True
        if self.round_by_find_area(self.last_screenshot, '委托助手', '对话框确认').is_success:
            return True
        area = self.ctx.screen_loader.get_area('委托助手', '文本-剧情右上角')
        if area is not None:
            ocr_list = self.ctx.ocr_service.get_ocr_result_list(
                image=self.last_screenshot,
                rect=area.rect,
                crop_first=True,
            )
            for item in ocr_list:
                if any(kw in item.data for kw in ('菜单', '跳过', '自动')):
                    return True
        return False
