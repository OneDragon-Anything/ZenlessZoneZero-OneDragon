from __future__ import annotations

from typing import ClassVar

from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.transport import Transport
from zzz_od.operation.zzz_operation import ZOperation


class TaskHostingTransport(ZOperation):
    """任务托管模式下的自动传送操作。

    支持两种传送策略：
    1. 地图直传：任务追踪栏已明确写出目标区域与传送点时，直接调用 `Transport`。
    2. 绳网原生导航：经「大世界 → 菜单 → 绳网 → 按钮-GO」触发游戏自带的任务追踪传送，
       并处理随后弹出的确认框、3D 地图「前往」按钮或加载等待。
    """

    STATUS_DIRECT_MAP: ClassVar[str] = '地图直传'
    STATUS_VIA_INTER_KNOT: ClassVar[str] = '经绳网前往'
    STATUS_CONFIRMED_TP: ClassVar[str] = '已确认传送'
    STATUS_TRANSPORTED: ClassVar[str] = '传送完成'
    STATUS_NO_TRACKING: ClassVar[str] = '绳网无追踪任务'

    def __init__(
        self,
        ctx: ZContext,
        area_name: str | None = None,
        tp_name: str | None = None,
        prefer_inter_knot: bool = False,
    ) -> None:
        ZOperation.__init__(
            self,
            ctx,
            op_name=gt('任务托管-自动传送'),
            need_check_game_win=False,
        )
        self.area_name: str | None = area_name
        self.tp_name: str | None = tp_name
        self.prefer_inter_knot: bool = prefer_inter_knot
        self._map_idle_rounds: int = 0

    def handle_init(self) -> None:
        self._map_idle_rounds = 0

    @operation_node(name='分析传送策略', is_start_node=True, screenshot_before_round=False)
    def choose_strategy(self) -> OperationRoundResult:
        if (
            not self.prefer_inter_knot
            and self.area_name is not None
            and self.tp_name is not None
            and self.area_name in self.ctx.map_service.area_name_map
        ):
            return self.round_success(status=self.STATUS_DIRECT_MAP, wait=0.0)
        return self.round_success(status=self.STATUS_VIA_INTER_KNOT, wait=0.0)

    @node_from(from_name='分析传送策略', status=STATUS_DIRECT_MAP)
    @operation_node(name='地图直传', screenshot_before_round=False)
    def direct_transport(self) -> OperationRoundResult:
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
        # 显式指定候选画面集合，绕过 commission_assistant 的 screen_scope 过滤（绳网归属 world_patrol scope）
        current = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=['绳网', '菜单', '大世界-普通', '大世界-勘域'],
        )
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

        if current == '大世界-普通':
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
        op = BackToNormalWorld(self.ctx)
        op.execute()
        return self.round_success(status=self.STATUS_NO_TRACKING, wait=0.2)

    @node_from(from_name='绳网点击前往', status='已点击绳网GO')
    @operation_node(name='处理前往跳转', node_max_retry_times=12)
    def handle_go_result(self) -> OperationRoundResult:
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
                return self.round_success(status=self.STATUS_CONFIRMED_TP, wait=1.5)

        # 2. 跳转到 3D 地图并选中了任务传送点时，点击「前往」
        go_3d_res = self.round_by_find_and_click_area(
            self.last_screenshot,
            '3D地图',
            '按钮-前往',
            pre_delay=0.1,
            success_wait=1.5,
            retry_wait=0.0,
        )
        if go_3d_res.is_success:
            return self.round_success(status=self.STATUS_CONFIRMED_TP, wait=1.5)

        # 3. 已直接回到大世界或切入剧情/战斗，说明无需额外确认
        world_screen = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=['大世界-普通', '大世界-勘域'],
        )
        if world_screen is not None:
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.5)

        if self._is_in_battle_or_story():
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.3)

        # 4. 停留在 2D/3D 地图且连续几轮无「前往/确认」按钮，说明目标就在附近或需退出地图走过去
        in_2d_map = self.round_by_find_area(self.last_screenshot, '地图', '左上角返回').is_success
        in_3d_map = self.round_by_find_area(self.last_screenshot, '3D地图', '按钮-快捷导航').is_success
        if in_2d_map or in_3d_map:
            self._map_idle_rounds += 1
            if self._map_idle_rounds >= 3:
                if in_3d_map:
                    self.round_by_find_and_click_area(
                        self.last_screenshot,
                        '3D地图',
                        '菜单-返回',
                        pre_delay=0.1,
                        success_wait=1.0,
                        retry_wait=0.0,
                    )
                else:
                    self.round_by_find_and_click_area(
                        self.last_screenshot,
                        '地图',
                        '左上角返回',
                        pre_delay=0.1,
                        success_wait=1.0,
                        retry_wait=0.0,
                    )
                return self.round_success(status=self.STATUS_CONFIRMED_TP, wait=1.0)

        return self.round_retry(status='等待绳网GO跳转结果', wait=0.5)

    @node_from(from_name='处理前往跳转', status=STATUS_CONFIRMED_TP)
    @operation_node(name='等待传送落地', node_max_retry_times=30)
    def wait_transport_landing(self) -> OperationRoundResult:
        world_screen = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=['大世界-普通', '大世界-勘域'],
        )
        if world_screen is not None:
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.5)

        if self._is_in_battle_or_story():
            return self.round_success(status=self.STATUS_TRANSPORTED, wait=0.3)

        # 处理偶发二次确认弹窗
        confirm_res = self.round_by_find_and_click_area(
            self.last_screenshot,
            '大世界',
            '对话框确认',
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
