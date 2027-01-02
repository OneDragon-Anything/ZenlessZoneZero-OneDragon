from typing import ClassVar

from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from zzz_od.application.engagement_reward import engagement_reward_const
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld


class EngagementRewardApp(ZApplication):

    """活跃度奖励:领取快捷手册-日常的活跃度奖励。日刷新、无消耗。"""

    STATUS_NO_REWARD: ClassVar[str] = '无奖励可领取'
    STATUS_CLAIM_SUCCESS: ClassVar[str] = '日常奖励领取成功'

    def __init__(self, ctx: ZContext):
        """
        领取活跃度奖励
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=engagement_reward_const.APP_ID,
            op_name=engagement_reward_const.APP_NAME,
        )
        self._reward_popup_status: str | None = None  # 已点击的奖励弹窗结果，下一帧复验弹窗关闭后返回

    @operation_node(name='返回大世界', is_start_node=True)
    def back_at_first(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='返回大世界')
    @operation_node(name='快捷手册-日常')
    def goto_compendium_daily(self) -> OperationRoundResult:
        return self.round_by_goto_screen(screen_name='快捷手册-日常')

    @node_from(from_name='快捷手册-日常')
    @node_notify(when=NotifyTiming.CURRENT_FAIL, detail=True)
    @operation_node(name='点击奖励', node_max_retry_times=5)
    def click_reward(self) -> OperationRoundResult:
        # 未弹出确认或奖励预览时在本节点重试点击，不跨节点回跳
        if (
            self.round_by_find_area(self.last_screenshot, '快捷手册', '活跃度奖励-确认').is_success
            or self.round_by_find_area(self.last_screenshot, '快捷手册', '活跃度奖励-奖励预览').is_success
        ):
            return self.round_success('奖励弹窗已出现', wait=0)

        result = self.round_by_find_and_click_area(
            self.last_screenshot, '快捷手册', '今日最大活跃度',
            pre_delay=0.3, success_wait=0, retry_wait=0,
        )
        return self.round_retry(result.status, wait=1)

    @node_from(from_name='点击奖励')
    @node_notify(when=NotifyTiming.CURRENT_FAIL, detail=True)
    @operation_node(name='查看奖励结果', node_max_retry_times=5)
    def check_reward(self) -> OperationRoundResult:
        if self.node_retry_times == 0:
            self._reward_popup_status = None

        result = self.round_by_find_and_click_area(
            self.last_screenshot, '快捷手册', '活跃度奖励-确认',
            pre_delay=0.3, success_wait=0, retry_wait=0,
        )
        if result.is_success:
            self._reward_popup_status = self.STATUS_CLAIM_SUCCESS
            return self.round_retry('等待领奖弹窗关闭', wait=1)

        if self.round_by_find_area(self.last_screenshot, '快捷手册', '活跃度奖励-奖励预览').is_success:
            close_result = self.round_by_find_and_click_area(
                self.last_screenshot, '画面-通用', '关闭',
                pre_delay=0.3, success_wait=0, retry_wait=0,
            )
            if close_result.is_success:
                self._reward_popup_status = '日常奖励已领取或活跃度未满'
            return self.round_retry('等待奖励预览关闭', wait=1)

        if self._reward_popup_status is not None:
            return self.round_success(self._reward_popup_status, wait=0)

        return self.round_fail('未找到奖励弹窗', wait=0)

    @node_from(from_name='查看奖励结果')
    @node_notify(when=NotifyTiming.CURRENT_DONE, detail=True)
    @operation_node(name='识别活跃度', node_max_retry_times=3)
    def check_engagement(self) -> OperationRoundResult:
        # 先确认回到日常主视图，再以进度条亮色连通域判满（兼容领奖后的发光动画与稳态）
        if not self.round_by_find_area(self.last_screenshot, '快捷手册', '今日最大活跃度').is_success:
            return self.round_retry('未识别到活跃度界面', wait=1)

        bar_area = self.ctx.screen_loader.get_area('快捷手册', '活跃度进度条')
        last_node_area = self.ctx.screen_loader.get_area('快捷手册', '活跃度奖励-4')
        if bar_area is None or last_node_area is None:
            return self.round_fail('缺少进度条区域配置', wait=0)

        pipeline_ctx = self.ctx.cv_service.run_pipeline('活跃度进度条检测', self.last_screenshot)
        left_limit = bar_area.rect.x1 + int(bar_area.rect.width * 0.15)
        right_target = last_node_area.center.x
        if any(
            x1 <= left_limit and x2 >= right_target
            for x1, _y1, x2, _y2 in pipeline_ctx.get_absolute_rects()
        ):
            return self.round_success('活跃度已满', wait=0)
        return self.round_retry('活跃度未满', wait=1)

    @node_from(from_name='识别活跃度')
    @node_from(from_name='识别活跃度', success=False)
    @node_from(from_name='点击奖励', success=False)
    @node_from(from_name='查看奖励结果', success=False)
    @operation_node(name='完成后返回大世界')
    def back_afterwards(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        op.execute()
        return self.round_success() if self.previous_node.is_success else self.round_fail()


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    op = EngagementRewardApp(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
