from typing import ClassVar

from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.matcher.match_result import MatchResultList
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import cv2_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.charge_plan.charge_plan_config import (
    ChargePlanConfig,
    RestoreChargeEnum,
)
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.charge_plan.daily_charge import (
    DailyCharge,
    has_payment_or_exchange,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class RestoreCharge(ZOperation):
    """
    电量恢复操作类
    负责处理副本内的恢复电量弹窗，支持储蓄电量和以太电池两种恢复方式
    """

    SOURCE_BACKUP_CHARGE: ClassVar[str] = '储蓄电量'
    SOURCE_ETHER_BATTERY: ClassVar[str] = '以太电池'
    STATUS_CHARGE_NOT_ENOUGH: ClassVar[str] = '电量不足'
    STATUS_RESTORE_SUCCESS: ClassVar[str] = '恢复电量成功'
    STATUS_VERIFY_DAILY: ClassVar[str] = '回手册核对恢复电量'

    def __init__(self, ctx: ZContext) -> None:
        """
        初始化电量恢复操作

        Args:
            ctx: ZContext实例
        """
        ZOperation.__init__(
            self,
            ctx=ctx,
            op_name='恢复电量'
        )
        run = self.ctx.run_context
        idx = run.current_instance_idx if run.current_instance_idx is not None else self.ctx.current_instance_idx
        record: ChargePlanRunRecord = run.get_run_record(app_id=charge_plan_const.APP_ID, instance_idx=idx)
        self.config: ChargePlanConfig = record.challenge_config or run.get_config(
            app_id=charge_plan_const.APP_ID,
            instance_idx=idx,
            group_id=run.current_group_id or application_const.DEFAULT_GROUP_ID,
        )

        self.is_after_battle_retry: bool = False
        self.skip_backup_charge: bool = False
        self.record: ChargePlanRunRecord | None = None
        self._daily_receipt_closed = False
        if record.daily_challenge or self.config.daily_charge_only:
            self.record = record

    def _can_confirm_daily(self) -> bool:
        return (
            self._same_daily_session() and not self.is_after_battle_retry
            and self.record.can_plan_daily_charge(self.ctx.current_instance_idx)
        )

    def _same_daily_session(self) -> bool:
        run = self.ctx.run_context
        return (
            self.config.daily_charge_only and self.record is not None
            and not run.is_context_stop and not run.is_context_pause
            and run.current_instance_idx in (None, self.ctx.current_instance_idx)
            and self.ctx.current_instance_idx == self.record.instance_idx
            and self.record.daily_dt == self.record.get_current_dt()
            and self.record.daily_charge is not None
        )

    def _quick_use_matches(
        self, ocr: dict[str, MatchResultList], stock: int | None, quantity: int | None, *, reserved: bool = False,
    ) -> bool:
        if not (self._same_daily_session() if reserved else self._can_confirm_daily()):
            return False
        order = self.record.daily_charge
        if not order.quick_use(set(ocr), stock, quantity):
            return False
        # 多出的金额即使恰好等于库存或兑换数量，也不能落在按钮或说明区。
        field = self.ctx.screen_loader.get_area('恢复电量', '兑换数量-数字输入框').rect
        plus = self.ctx.screen_loader.get_area('恢复电量', '兑换数量-加').rect
        row = self.ctx.screen_loader.get_area('恢复电量', '类型').rect
        seen = set()
        for text, boxes in ocr.items():
            if not text.isdecimal():
                continue
            for hit in boxes:
                point = hit.center
                if field.x1 <= point.x <= field.x2 and field.y1 <= point.y <= field.y2 and int(text) == quantity:
                    tag = '数量'
                elif plus.y1 <= point.y <= plus.y2 and row.x2 < point.x < plus.x1 and int(text) == min(240, stock):
                    tag = '上限'
                elif (plus.y1 <= point.y <= plus.y2 and 2 * row.center.x - plus.x1 < point.x < row.x1
                      and int(text) == 1):
                    tag = '下限'
                else:
                    return False
                if tag in seen:
                    return False
                seen.add(tag)
        return all(
            len(ocr[label]) == 1 and .9 <= ocr[label][0].confidence <= 1
            for label in ('快捷使用', '兑换数量', f'{order.source}×{order.stock}')
        )

    def _daily_button(self, ocr: dict[str, MatchResultList]) -> Point | None:
        area = self.ctx.screen_loader.get_area('恢复电量', '确认')
        buttons = ocr.get('确认', [])
        if area is None or len(buttons) != 1 or not .9 <= buttons[0].confidence <= 1:
            return None
        button = buttons[0].center
        if not (area.rect.x1 <= button.x <= area.rect.x2 and area.rect.y1 <= button.y <= area.rect.y2):
            return None
        return button

    def check_reserved_confirmation(
        self, button: Point, order: DailyCharge, pause: float, *, consume: bool = True,
    ) -> bool:
        """确认前重新截取同一物品、库存、数量和按钮。此前的坐标不能单独授权。"""
        def active() -> bool:
            if not consume:
                return (self._can_confirm_daily() and self.pause_start_time == pause
                        and self.record.daily_charge is order)
            pending = self.record.get('daily_restore', {})
            return (
                self._same_daily_session() and self.pause_start_time == pause and not self.is_after_battle_retry
                and self.record.daily_charge is order and pending.get('dt') == self.record.daily_dt
                and pending.get('left') == self.record.daily_left and pending.get('expected') == list(order.after)
                and self.record.get('daily_charge_done_dt') != self.record.daily_dt
            )
        if not active():
            return False
        _, frame = self.ctx.controller.screenshot(independent=True)
        if frame is None or frame.shape != self.last_screenshot.shape:
            return False
        ocr = self.ctx.ocr.run_ocr(frame)
        seen = self._daily_button(ocr)
        if not seen or (seen.x, seen.y) != (button.x, button.y):
            return False
        if not consume:
            return order.selected(frame, ocr) and active()
        return (self._quick_use_matches(ocr, self._get_amount_by_area('当前数量', frame),
                                        self._get_amount_by_area('兑换数量-数字输入框', frame), reserved=True)
                and active())

    def _confirm_daily(self, ocr: dict[str, MatchResultList], *, consume: bool) -> OperationRoundResult:
        """仅点击当前弹窗的确认文字。未识别到按钮时不写入待核对的消耗记录。"""
        button = self._daily_button(ocr)
        if button is None:
            return self.round_retry('未找到唯一确认按钮', wait=0.5)
        if not self._can_confirm_daily():
            return self.round_fail('日常补电条件已变化')
        previous = self.record.get('daily_restore', {})
        order, pause = self.record.daily_charge, self.pause_start_time
        if consume and not self.record.begin_daily_restore(self.ctx.current_instance_idx):
            return self.round_fail('已有待核对的日常补电')
        receipt = self.record.daily_receipt
        verified = False
        try:
            verified = (self.check_reserved_confirmation(button, order, pause, consume=consume)
                        and (not consume or self.record.daily_receipt_current(receipt)))
        finally:
            if consume and not verified and self.record.daily_receipt == receipt:
                self.record.update('daily_restore', previous)
        if not verified:
            return self.round_fail('日常补电确认画面已变化')
        area = self.ctx.screen_loader.get_area('恢复电量', '确认')
        background = getattr(self.ctx.controller, 'background_mode', False)
        if not self.ctx.controller.click(button, pc_alt=area.pc_alt, gamepad_key=area.gamepad_key):
            # 后台鼠标或手柄可能只送达部分按键，等电量和库存核对后再决定。
            if consume and not background and self.record.daily_receipt == receipt:
                self.record.update('daily_restore', previous)
            return self.round_fail('无法确认日常补电结果')
        return self.round_success(self.record.daily_charge.source, wait=1)

    def _should_confirm_restore(self, current_amount: int, exchange_amount: int) -> bool:
        if exchange_amount > current_amount:
            return False
        return exchange_amount < current_amount

    def _should_reselect_source(self, source: str) -> bool:
        return (
            source == self.SOURCE_BACKUP_CHARGE
            and self.config.restore_charge == RestoreChargeEnum.BOTH.value.value
        )

    def _get_amount_by_area(self, area_name: str, screen: MatLike | None = None) -> int | None:
        amount_area = self.ctx.screen_loader.get_area('恢复电量', area_name)
        part = cv2_utils.crop_image_only(self.last_screenshot if screen is None else screen, amount_area.rect)
        ocr_result = self.ctx.ocr.run_ocr_single_line(part)
        if self.record is not None:
            return int(ocr_result) if ocr_result and ocr_result.isascii() and ocr_result.isdecimal() else None
        return str_utils.get_positive_digits(ocr_result)

    @node_from(from_name='关闭快捷使用', status='重新选择电量来源')
    @operation_node(name='打开恢复界面', is_start_node=True)
    def click_charge_text(self) -> OperationRoundResult:
        if self.ctx.run_context.current_instance_idx not in (None, self.ctx.current_instance_idx):
            return self.round_fail('当前账号已变化')
        if self.record is not None or self.config.daily_charge_only:
            if not self._can_confirm_daily():
                return self.round_fail('未核实日常耗电缺口')
            return self.round_by_find_area(self.last_screenshot, '恢复电量', '标题-恢复电量', retry_wait=0.5)
        # 检查是否已经在恢复界面
        result = self.round_by_find_area(self.last_screenshot, '恢复电量', '标题-恢复电量')
        if result.is_success:
            return self.round_success()

        if self.is_after_battle_retry:
            return self.round_by_find_and_click_area(self.last_screenshot, '战斗画面', '战斗结果-再来一次', success_wait=0.5)
        return self.round_by_find_and_click_area(self.last_screenshot, '实战模拟室', '下一步', success_wait=0.5)

    @node_from(from_name='打开恢复界面')
    @operation_node(name='选择电量来源')
    def select_charge_source(self) -> OperationRoundResult:
        if self.record is not None or self.config.daily_charge_only:
            if not self._can_confirm_daily():
                return self.round_fail('日常补电条件已变化')
            source = self.record.daily_charge.source
            ocr = self.ctx.ocr.run_ocr(self.last_screenshot)
            if has_payment_or_exchange(set(ocr), main_popup=True):
                return self.round_fail('不是免费补电界面')
            if ('恢复电量' not in ocr or len(ocr.get(source, [])) != 1
                    or not .9 <= ocr[source][0].confidence <= 1):
                return self.round_retry('未找到日常补电物品', wait=0.5)
            area = self.ctx.screen_loader.get_area('恢复电量', '类型').rect
            label = ocr[source][0].center
            if not (area.x1 <= label.x <= area.x2 and area.y1 <= label.y <= area.y2):
                return self.round_fail('补电物品区域不符')
            # 沿用类型区域的图标偏移，只点击精确命中的物品。
            if not self.ctx.controller.click(ocr[source][0].center + Point(0, -100)):
                return self.round_fail('选择补电物品失败')
            return self.round_success(source, wait=0.5)
        if self.config.restore_charge == RestoreChargeEnum.BACKUP_ONLY.value.value:
            target_list = [self.SOURCE_BACKUP_CHARGE]
        elif self.config.restore_charge == RestoreChargeEnum.ETHER_ONLY.value.value:
            target_list = [self.SOURCE_ETHER_BATTERY]
        elif self.config.restore_charge == RestoreChargeEnum.BOTH.value.value:
            target_list = [self.SOURCE_BACKUP_CHARGE, self.SOURCE_ETHER_BATTERY]
            if self.skip_backup_charge:
                target_list = target_list[1:]
        else:
            target_list = []

        target_text_list = [gt(text, 'game') for text in target_list]
        target_area = self.ctx.screen_loader.get_area('恢复电量', '类型')

        return self.round_by_ocr_and_click_by_priority(
            screen=self.last_screenshot,
            target_cn_list=target_text_list,
            area=target_area,
            offset=Point(0, -100)
        )

    @node_from(from_name='选择电量来源')
    @operation_node(name='确认电量来源')
    def confirm_charge_source(self) -> OperationRoundResult:
        if self.record is not None or self.config.daily_charge_only:
            if not self._can_confirm_daily():
                return self.round_fail('日常补电条件已变化')
            ocr = self.ctx.ocr.run_ocr(self.last_screenshot)
            if not self.record.daily_charge.selected(self.last_screenshot, ocr):
                return self.round_retry('未确认已选中日常补电物品', wait=0.5)
            return self._confirm_daily(ocr, consume=False)
        click = self.round_by_find_and_click_area(self.last_screenshot, '恢复电量', '确认', success_wait=0.5, retry_wait=0.5)
        if click.is_success:
            return self.round_success(status=self.previous_node.status, wait=0.5)
        return self.round_retry('未找到确认按钮', wait=0.5)

    @node_from(from_name='确认电量来源')
    @operation_node(name='识别当前数量')
    def set_charge_amount(self) -> OperationRoundResult:
        source = self.previous_node.status
        if source is None:
            return self.round_retry('未识别到电量来源', wait=0.5)

        current_amount = self._get_amount_by_area('当前数量')
        if current_amount is None:
            return self.round_retry('未识别到当前数量', wait=0.5)

        log.info(f'{source} {current_amount}')

        exchange_amount = self._get_amount_by_area('兑换数量-数字输入框')
        if exchange_amount is None:
            return self.round_retry('未识别到兑换数量', wait=0.5)

        log.info(f'{source} 兑换数量 {exchange_amount}')
        if exchange_amount > current_amount:
            return self.round_retry('兑换数量大于当前数量', wait=0.5)

        if self.record is not None or self.config.daily_charge_only:
            if not self._quick_use_matches(self.ctx.ocr.run_ocr(self.last_screenshot), current_amount, exchange_amount):
                return self.round_success(status=self.STATUS_CHARGE_NOT_ENOUGH)
            return self.round_success(status=source, data=exchange_amount, wait=0.5)

        if not self._should_confirm_restore(current_amount, exchange_amount):
            if self._should_reselect_source(source):
                self.skip_backup_charge = True
                return self.round_success(status='重新选择电量来源', data=exchange_amount, wait=0.5)
            return self.round_success(status=self.STATUS_CHARGE_NOT_ENOUGH, data=exchange_amount, wait=0.5)

        return self.round_success(status=source, data=exchange_amount, wait=0.5)

    @node_from(from_name='识别当前数量', status='重新选择电量来源')
    @node_from(from_name='识别当前数量', status=STATUS_CHARGE_NOT_ENOUGH)
    @operation_node(name='关闭快捷使用')
    def close_quick_use_popup(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '恢复电量', '标题-快捷使用')
        if not result.is_success:
            return self.round_success(status=self.previous_node.status, wait=0.5)

        result = self.round_by_find_and_click_area(self.last_screenshot, '菜单', '关闭', success_wait=0.5, retry_wait=0.5)
        if result.is_success:
            return self.round_retry('尝试关闭快捷使用', wait=0.5)

        return self.round_retry('未关闭快捷使用', wait=0.5)

    @node_from(from_name='识别当前数量', status=SOURCE_BACKUP_CHARGE)
    @node_from(from_name='识别当前数量', status=SOURCE_ETHER_BATTERY)
    @operation_node(name='确认恢复电量')
    def confirm_restore_charge(self) -> OperationRoundResult:
        if self.record is not None or self.config.daily_charge_only:
            ocr = self.ctx.ocr.run_ocr(self.last_screenshot)
            if not self._quick_use_matches(
                ocr, self._get_amount_by_area('当前数量'),
                self._get_amount_by_area('兑换数量-数字输入框'),
            ):
                return self.round_fail('日常补电物品或数量已变化')
            return self._confirm_daily(ocr, consume=True)
        return self.round_by_find_and_click_area(self.last_screenshot, '恢复电量', '确认', success_wait=1, retry_wait=0.5)

    @node_from(from_name='确认恢复电量')
    @operation_node(name='恢复后处理')
    def confirm_after_restore(self) -> OperationRoundResult:
        """
        选副本阶段触发恢复：“恢复电量”的确认->“快捷使用”的确认->“获得”的确认
        战斗后点“再来一次”触发恢复：“恢复电量”的确认->“快捷使用”的确认
        上个节点已处理“快捷使用”的确认，这个节点处理后续可能出现的确认层
        """
        if self.record is not None or self.config.daily_charge_only:
            if self.record is None or self.record.daily_charge is None:
                return self.round_fail('未找到日常补电记录')
            if self._daily_receipt_closed:
                return self.round_success(self.STATUS_VERIFY_DAILY)
            if not self._same_daily_session():
                return self.round_fail('日常补电账号或游戏日已变化')
            ocr = self.ctx.ocr.run_ocr(self.last_screenshot)
            labels = set(ocr)
            if has_payment_or_exchange(labels):
                return self.round_fail('恢复结果存在支付或合成提示')
            if '快捷使用' in labels:
                return self.round_retry('等待日常补电结果', wait=0.5)
            if {'获得', '电量', '确认', str(self.record.daily_charge.gained)} <= labels:
                counters = [t for t, hits in ocr.items() if t.isdecimal() for _ in hits]
                if counters != [str(self.record.daily_charge.gained)] or self._daily_button(ocr) is None:
                    return self.round_fail('恢复结果确认按钮不明确')
                self._daily_receipt_closed = True
                self.round_by_find_and_click_area(self.last_screenshot, '恢复电量', '确认', success_wait=0.5)
            return self.round_success(self.STATUS_VERIFY_DAILY)

        for area_name in ('标题-获得', '标题-快捷使用'):
            result = self.round_by_find_area(self.last_screenshot, '恢复电量', area_name)
            if not result.is_success:
                continue
            result = self.round_by_find_and_click_area(self.last_screenshot, '恢复电量', '确认', success_wait=0.5, retry_wait=0.5)
            if result.is_success:
                return self.round_wait('等待恢复完成', wait=0.5)
            return self.round_retry('恢复电量失败', wait=0.5)

        return self.round_success(self.STATUS_RESTORE_SUCCESS, wait=0.5)

def __debug_charge():
    ctx = ZContext()
    ctx.init()
    ctx.init_ocr()
    ctx.run_context.start_running()
    from one_dragon.utils import debug_utils
    screen = debug_utils.get_debug_image('_1753519599239')
    amount_area = ctx.screen_loader.get_area('恢复电量', '当前数量')
    part = cv2_utils.crop_image_only(screen, amount_area.rect)
    ocr_result = ctx.ocr.run_ocr_single_line(part)
    current_amount = str_utils.get_positive_digits(ocr_result, 0)
    print(f'当前数量识别结果: {current_amount}')
    cv2_utils.show_image(part, wait=0)
    print(ocr_result)

def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.init_ocr()
    ctx.run_context.start_running()
    op = RestoreCharge(ctx)
    op.execute()

if __name__ == '__main__':
    __debug()
