import re
import time
from datetime import datetime
from typing import ClassVar

from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import str_utils
from one_dragon.utils.log_utils import log
from zzz_od.application.city_fund import city_fund_const
from zzz_od.application.city_fund.city_fund_run_record import CityFundRunRecord
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.goto.goto_menu import GotoMenu

# 「本期剩余」里的数字和单位 例如 15天 / 5小时 / 30分钟
_REMAINING_PART_PATTERN: re.Pattern[str] = re.compile(r'(\d+)(天|小时|时|分钟|分)')
_UNIT_SECONDS: dict[str, int] = {
    '天': 24 * 3600,
    '小时': 3600,
    '时': 3600,
    '分钟': 60,
    '分': 60,
}


def parse_remaining_seconds(text: str) -> int | None:
    """
    把丽都城募页面左下角的「本期剩余」文本解析成秒数

    Args:
        text: OCR 文本 例如 '本期剩余15天'、'本期剩余5小时'

    Returns:
        int | None: 剩余秒数；没有可识别的数字和单位时返回 None
    """
    parts = _REMAINING_PART_PATTERN.findall(str_utils.remove_whitespace(text))
    if len(parts) == 0:
        return None
    return sum(int(num) * _UNIT_SECONDS[unit] for num, unit in parts)


class CityFundApp(ZApplication):

    """丽都城募:领取成长任务/等级回馈奖励(随版本周期开放,含每日刷新任务)。无消耗。

    版本末期旧一期已结束、新一期还没开时(空档期)菜单里没有丽都城募入口,此时跳过不报错。
    """

    STATUS_PERIOD_GAP: ClassVar[str] = '本期丽都城募已结束'

    def __init__(self, ctx: ZContext):
        """
        领取大月卡
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=city_fund_const.APP_ID,
            op_name=city_fund_const.APP_NAME,
        )
        self.run_record: CityFundRunRecord = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=city_fund_const.APP_ID,
        )

    @operation_node(name='打开菜单', is_start_node=True)
    def open_menu(self) -> OperationRoundResult:
        op = GotoMenu(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='打开菜单')
    @operation_node(name='点击丽都城募')
    def click_fund(self) -> OperationRoundResult:
        area = self.ctx.screen_loader.get_area('菜单', '底部列表')
        return self.round_by_ocr_and_click(self.last_screenshot, '丽都城募', area=area,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='点击丽都城募', success=False)
    @operation_node(name='判断空档期')
    def check_period_gap(self) -> OperationRoundResult:
        """
        菜单里找不到丽都城募时 判断是不是两期之间的空档期

        空档期 → 跳过(返回大世界后算成功)；
        其它情况 → 保持原来的失败状态。
        """
        if self.run_record.is_in_period_gap(time.time()):
            log.info(f'本期丽都城募已结束(记录的结束时间 {self._period_end_str()}) 新一期还没开启 跳过')
            return self.round_success(status=CityFundApp.STATUS_PERIOD_GAP)

        return self.round_fail(status=self.previous_node.status)

    def _period_end_str(self) -> str:
        """记录的本期结束时间 用于日志显示"""
        return datetime.fromtimestamp(self.run_record.period_end_time).strftime('%Y-%m-%d %H:%M')

    @node_from(from_name='点击丽都城募')
    @operation_node(name='识别剩余时间', node_max_retry_times=2)
    def check_remaining_time(self) -> OperationRoundResult:
        """
        识别页面左下角「本期剩余」 记录本期结束时间 供以后判断空档期

        识别不到也不影响后续领取。
        """
        area = self.ctx.screen_loader.get_area('丽都城募', '本期剩余时间')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(image=self.last_screenshot, rect=area.rect)
        text = ''.join(i.data for i in ocr_result_list)
        remaining_seconds = parse_remaining_seconds(text)
        if remaining_seconds is None:
            return self.round_retry(status=f'未识别到剩余时间 {text}', wait=1)

        self.run_record.record_period_end(remaining_seconds, time.time())
        log.info(f'丽都城募 {text} 记录本期结束时间 {self._period_end_str()}')
        return self.round_success(status=text)

    @node_from(from_name='识别剩余时间')
    @node_from(from_name='识别剩余时间', success=False)
    @node_from(from_name='点击成长任务', status='按钮-确认')
    @operation_node(name='点击成长任务')
    def click_task(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '开启丽都城募')
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)

        result = self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '按钮-确认')
        if result.is_success:
            return self.round_success(status=result.status, wait=1)

        return self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '成长任务',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击成长任务')
    @operation_node(name='任务全部领取')
    def click_task_claim(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '任务-全部领取',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='任务全部领取')
    @operation_node(name='点击等级回馈')
    def click_level(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(self.last_screenshot, '丽都城募', '等级回馈',
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='点击等级回馈')
    @node_notify(when=NotifyTiming.CURRENT_SUCCESS)
    @operation_node(name='等级全部领取')
    def click_level_claim(self) -> OperationRoundResult:
        # 2.6版本更新，等级回馈领取，已领取过全部领取按钮是会消失的
        for screen_name, area_name in [
            ('丽都城募', '等级-全部领取'),
            ('丽都城募', '按钮-确认'),
        ]:
            result = self.round_by_find_and_click_area(self.last_screenshot, screen_name, area_name, success_wait=1)
            if result.is_success:
                return self.round_retry(status=result.status, wait=1)

        return self.round_success()  # 两个按钮都未找到，说明已领取完毕

    @node_from(from_name='等级全部领取')
    @node_from(from_name='等级全部领取', success=False)
    @node_from(from_name='判断空档期')
    @operation_node(name='返回大世界')
    def back_to_world(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init()
    app = CityFundApp(ctx)
    app.execute()


if __name__ == '__main__':
    __debug()
