from cv2.typing import MatLike

from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.charge_plan.daily_charge import has_payment_or_exchange
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


def daily_deploy_position(op: ZOperation, frame: MatLike, screen: str, area: str) -> tuple[int, int] | None:
    if frame is None:
        return None
    labels = op.ctx.ocr.run_ocr(frame)
    buttons = labels.get('出战', [])
    if (len(buttons) != 1 or not .9 <= buttons[0].confidence <= 1 or has_payment_or_exchange(set(labels))
            or any(word in text for text in labels for word in ('确认', '取消', '登录', '额外', '兑换'))):
        return None
    target = op.ctx.screen_loader.get_area(screen, area)
    p = buttons[0].center
    if target and target.rect.x1 <= p.x <= target.rect.x2 and target.rect.y1 <= p.y <= target.rect.y2:
        return p.x, p.y
    return None


def click_deploy(op: ZOperation, screen: str, area: str, **kwargs) -> OperationRoundResult:
    """每日耗电只出战一次。确认已受理后，等待手册进度变化再允许补电或出战。"""
    ctx, run = op.ctx, op.ctx.run_context

    def click() -> OperationRoundResult:
        return op.round_by_find_and_click_area(op.last_screenshot, screen, area, **kwargs)

    if run.current_app_id != charge_plan_const.APP_ID:
        return click()
    record: ChargePlanRunRecord = run.get_run_record(charge_plan_const.APP_ID, run.current_instance_idx)
    if not record.daily_challenge:
        return click()
    shown = op.round_by_find_area(op.last_screenshot, screen, area)
    if op.node_clicked:
        return op.round_wait(wait=0.5) if shown.is_success else op.round_success()
    if not shown.is_success:
        return shown
    pause, cost, left = op.pause_start_time, record.daily_cost, record.daily_left
    position = daily_deploy_position(op, op.last_screenshot, screen, area)

    def active(expected: str | None = None) -> bool:
        return (
            not run.is_context_stop and not run.is_context_pause and op.pause_start_time == pause
            and run.current_app_id == charge_plan_const.APP_ID and record.daily_challenge
            and run.current_instance_idx == ctx.current_instance_idx == record.instance_idx
            and record.daily_dt == record.get_current_dt() and record.get('daily_charge_done_dt') != record.daily_dt
            and record.daily_receipt_current(expected)
            and record.daily_charge is None and record.daily_cost == cost and record.daily_left == left
            and record.challenge_config is not None and record.challenge_config.daily_charge_only
        )

    if (position is None or not active() or not record.file_path or not record.daily_resources
            or cost not in (20, 40, 60) or record.daily_resources[0] < cost
            or not 0 < left <= 60 or not record.accepts_daily_progress(left)):
        return op.round_fail('等待核对日常出战进度')
    previous = record.get('daily_deploy', {})
    if not record.begin_daily_deploy():
        return op.round_fail('无法核实日常出战记录')
    receipt = record.daily_receipt
    verified = False
    try:
        _, frame = ctx.controller.screenshot(independent=True)
        verified = (frame is not None and frame.shape == op.last_screenshot.shape
                    and daily_deploy_position(op, frame, screen, area) == position and active(receipt))
    finally:
        if not verified and record.daily_receipt == receipt:
            record.update('daily_deploy', previous)
    if not verified:
        return op.round_fail('日常出战画面已变化')
    background = getattr(ctx.controller, 'background_mode', False)
    result = op.round_by_find_and_click_area(frame, screen, area, pre_delay=0, **kwargs)
    if not op.node_clicked and not result.is_success:
        # 后台按下成功、抬起失败也会返回失败。不能据此认定未出战。
        if background:
            return op.round_fail('等待核对后台出战结果')
        if record.daily_receipt == receipt:
            record.update('daily_deploy', previous)
    return result


class Deploy(ZOperation):

    def __init__(self, ctx: ZContext):
        """
        在出战页面 点击出战
        同时处理可能出现的对话框
        :param ctx:
        """
        ZOperation.__init__(self, ctx, op_name=gt('出战', 'game'))

    @operation_node(name='出战', is_start_node=True, timeout_seconds=60)
    @node_notify(when=NotifyTiming.CURRENT_FAIL, detail=True)
    def deploy(self) -> OperationRoundResult:
        return click_deploy(
            self, '通用-出战', '按钮-出战',
            success_wait=1, retry_wait=1,
            until_not_find_all=[('通用-出战', '按钮-出战')]
        )

    @node_from(from_name='出战')
    @node_notify(when=NotifyTiming.CURRENT_FAIL, detail=True)
    @operation_node(name='出战确认')
    def check_level(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '通用-出战', '标题-驱动盘数量已达到可拥有上限')
        if result.is_success:
            return self.round_fail('驱动盘数量已达到可拥有上限')

        result = self.round_by_find_and_click_area(self.last_screenshot, '通用-出战', '按钮-队员数量少-确认')
        if result.is_success:
            return self.round_wait(result.status, wait=1)

        result = self.round_by_find_and_click_area(self.last_screenshot, '通用-出战', '按钮-等级低-确定并出战')
        if result.is_success:
            return self.round_wait(result.status, wait=1)

        if self.node_retry_times == self.node_max_retry_times - 1:
            # 这里返回成功, 从而不发送失败通知
            return self.round_success('无需确认', wait=1)
        return self.round_retry('无需确认', wait=1)


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.init_ocr()
    ctx.run_context.start_running()
    op = Deploy(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
