from dataclasses import replace
from typing import ClassVar

from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import cv2_utils, str_utils
from one_dragon.utils.log_utils import log
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.charge_plan.charge_plan_config import (
    CardNumEnum,
    ChargePlanConfig,
    ChargePlanItem,
    RestoreChargeEnum,
)
from zzz_od.application.charge_plan.charge_plan_run_record import ChargePlanRunRecord
from zzz_od.application.charge_plan.daily_charge import (
    RESOURCE_CENTERS,
    DailyCharge,
    Resources,
    activity_points,
    daily_charge_left,
    daily_charge_task_left,
    read_resources,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.challenge_mission.check_next_after_battle import (
    ChooseNextOrFinishAfterBattle,
)
from zzz_od.operation.compendium.area_patrol import AreaPatrol
from zzz_od.operation.compendium.combat_simulation import CombatSimulation
from zzz_od.operation.compendium.expert_challenge import ExpertChallenge
from zzz_od.operation.compendium.notorious_hunt import NotoriousHunt
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.exchange_ether_battery import ExchangeEtherBattery


class ChargePlanApp(ZApplication):
    """体力计划:按计划消耗电量刷训练副本(实战模拟室/区域巡防/专业挑战室/恶名狩猎-深度追猎)及电量合成(合成电池),支持循环与电量不足时用储蓄电量/以太电池补体。各分类按电量消耗,无日/周次数限。"""

    STATUS_NO_PLAN: ClassVar[str] = '没有可运行的计划'
    STATUS_ROUND_FINISHED: ClassVar[str] = '已完成一轮计划'
    STATUS_FIND_NEXT_PLAN: ClassVar[str] = '继续查找下一个计划'

    def __init__(self, ctx: ZContext, group_id: str = application_const.DEFAULT_GROUP_ID):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=charge_plan_const.APP_ID,
            op_name=charge_plan_const.APP_NAME,
        )
        self.config: ChargePlanConfig = self.ctx.run_context.get_config(
            app_id=charge_plan_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=group_id,
        )
        self.run_record: ChargePlanRunRecord = self.ctx.run_context.get_run_record(
            app_id=charge_plan_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
        )

        self.battery_charge: int = 0  # 电量
        self.backup_battery_charge: int = 0  # 储蓄电量
        self.ether_battery: int = 0  # 以太电池数量
        self.temp_plan: ChargePlanItem | None = None  # 本次运行临时插入的计划
        self.last_tried_plan: ChargePlanItem | None = None
        self.current_plan: ChargePlanItem | None = None
        self.double_reward_checked: bool = False  # 本次运行是否已检查过多倍活动
        self._daily_plan: ChargePlanItem | None = None
        self._daily_charge: DailyCharge | None = None
        self._daily_cost = 0
        self._last_daily: tuple[int, int] | None = None
        self._last_task_left: int | None = None
        self._last_receipt: str | None = None
        self._last_resources: Resources | None = None
        self._last_fought_left: int | None = None

    @operation_node(name='开始体力计划', is_start_node=True)
    def start_charge_plan(self) -> OperationRoundResult:
        # 每轮开始清理临时计划和上轮状态，确保本轮从头选择计划
        self.temp_plan = None
        self.last_tried_plan = None
        self.double_reward_checked = False
        for plan in self.config.plan_list:
            plan.skipped = False
        current_dt = self.run_record.get_current_dt()
        self.run_record.daily_dt = current_dt
        self._last_fought_left = None
        self._daily_plan = None
        self._daily_charge = None
        if self.config.try_reset_plan_times_by_dt(current_dt):
            log.info('已按游戏刷新日重置体力计划已运行次数 %s', current_dt)
        return self.round_success()

    @node_from(from_name='挑战完成')
    @node_from(from_name='开始体力计划')
    @node_from(from_name='跳过或结束计划', status=STATUS_FIND_NEXT_PLAN)
    @operation_node(name='前往大世界')
    def back_before_open_compendium(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx, ensure_normal_world=True)
        self.run_record.daily_left = 0
        self._last_daily = None
        self._last_resources = None
        return self.round_by_op_result(op.execute(), status='检查日常' if self.config.daily_charge_only else None)

    @node_from(from_name='前往大世界', status='检查日常')
    @operation_node(name='打开日常')
    def open_daily(self) -> OperationRoundResult:
        return self.round_by_goto_screen(screen_name='快捷手册-日常')

    @node_from(from_name='打开日常')
    @operation_node(name='检查耗电日常', node_max_retry_times=3)
    def check_daily_charge(self) -> OperationRoundResult:
        record = self.run_record
        if record.instance_idx != self.ctx.current_instance_idx or record.daily_dt != record.get_current_dt():
            return self.round_fail('账号或游戏日已变化')
        receipt = record.daily_receipt
        area = self.ctx.screen_loader.get_area('快捷手册', '活跃度奖励-4')
        points = activity_points(self.last_screenshot, area.rect)
        record.daily_left = 0
        if points is None:
            self._last_daily = None
            return self.round_retry('无法确认今日活跃度', wait=0.5)
        labels = self.ctx.ocr.run_ocr(self.last_screenshot)
        remaining = daily_charge_left(labels, activity=points)
        task_left = daily_charge_task_left(labels) if points == 400 else remaining
        if remaining is None or (points, remaining) != self._last_daily:
            self._last_daily = None if remaining is None else (points, remaining)
            self._last_task_left = task_left
            self._last_receipt = receipt
            return self.round_retry('复核耗电日常进度', wait=0.5)
        stable_task = task_left is not None and task_left == self._last_task_left
        if not record.refresh_daily():
            if remaining == 0:
                return self.round_success('日常无需补电')
            return self.round_fail('日常消耗记录不完整，等待核对')
        if remaining == 0:
            deploy = record.get('daily_deploy')
            restore = 'expected' in record.get('daily_restore', {})
            same_receipt = receipt is not None and receipt == self._last_receipt == record.daily_receipt
            if same_receipt and (restore or (stable_task and deploy and not deploy.get('settled'))):
                pipeline = self.ctx.cv_service.run_pipeline('电量检测', self.last_screenshot)
                resources = read_resources(pipeline.ocr_result or {})
                if resources is not None and record.instance_idx == self.ctx.current_instance_idx:
                    if stable_task:
                        record.verify_daily_deploy(resources, task_left=task_left, receipt=receipt)
                    if restore and record.daily_receipt_current(receipt):
                        record.verify_daily_restore(resources)
            record.update('daily_charge_done_dt', record.daily_dt)
            return self.round_success('日常无需补电')
        if record.get('daily_charge_done_dt') == record.daily_dt:
            return self.round_retry('日常进度与已完成记录不符', wait=0.5)
        if (not record.accepts_daily_progress(remaining)
                or (self._last_fought_left is not None and remaining >= self._last_fought_left)):
            return self.round_retry('无法确认耗电日常进度', wait=0.5)
        record.daily_left = remaining
        return self.round_success()

    @node_from(from_name='检查耗电日常')
    @node_from(from_name='前往大世界')
    @operation_node(name='打开快捷手册')
    def open_compendium(self) -> OperationRoundResult:
        return self.round_by_goto_screen(screen_name='快捷手册-训练')

    @staticmethod
    def _parse_battery_charge_ocr(ocr_result: dict) -> tuple[int, int, int]:
        """从「电量检测」流水线的 OCR 结果中解析三个电量字段 (电量, 储蓄电量, 以太电池)。

        以非数值字符（/）为分界线取左段数字（如 129/240 -> 129），纯数字直接用，无数字跳过；
        每个识别项的检测框中心与三个字段的固定中心锚点比较，归入最近的一个，
        同一字段多个候选时保留离锚点更近的；某字段无候选时该字段补 0。
        即使全部识别失败也返回 (0, 0, 0)，不抛异常。
        """
        # 三个字段的检测框中心锚点(相对裁剪区域), 来自测试样例统计
        field_centers = RESOURCE_CENTERS

        # 解析文本项: 以 / 分界取左段数字, 纯数字直接用, 无数字跳过
        items: list[tuple[float, int]] = []  # (框中心x, value)
        for text, match_list in (ocr_result or {}).items():
            if match_list is None:
                continue
            for match in match_list:
                value = str_utils.get_positive_digits(text.split('/')[0], None)
                if value is None:
                    continue
                items.append((match.x + match.w / 2, value))

        # 每个识别项归入最近的字段锚点; 同一字段多个候选时保留离锚点更近的
        slot_values: list[tuple[float, int] | None] = [None, None, None]
        for x_center, value in items:
            field_idx = min(range(3), key=lambda i: abs(x_center - field_centers[i]))
            current = slot_values[field_idx]
            if current is None or abs(x_center - field_centers[field_idx]) < abs(current[0] - field_centers[field_idx]):
                slot_values[field_idx] = (x_center, value)

        return (
            slot_values[0][1] if slot_values[0] is not None else 0,
            slot_values[1][1] if slot_values[1] is not None else 0,
            slot_values[2][1] if slot_values[2] is not None else 0,
        )

    @node_from(from_name='打开快捷手册')
    @node_notify(when=NotifyTiming.CURRENT_FAIL)
    @operation_node(name='识别电量', node_max_retry_times=3)
    def check_battery_charge(self) -> OperationRoundResult:
        """识别快捷手册资源栏中的电量、储蓄电量和以太电池。

        使用「电量检测」流水线：按「快捷手册->以太电池」区域裁剪，再做 HSV 颜色过滤，最后整栏 OCR，
        取数逻辑见 _parse_battery_charge_ocr。
        """
        pipeline_ctx = self.ctx.cv_service.run_pipeline('电量检测', self.last_screenshot)
        if self.config.daily_charge_only:
            resources = read_resources(pipeline_ctx.ocr_result or {})
            if resources is None or resources != self._last_resources:
                self._last_resources = resources
                return self.round_retry('复核电量及库存', wait=0.5)
            if not self.run_record.verify_daily_restore(resources):
                log.warning('恢复后电量或库存不符，本次仅使用现有电量')
            battery_charge, backup_battery_charge, ether_battery = resources
        else:
            battery_charge, backup_battery_charge, ether_battery = self._parse_battery_charge_ocr(pipeline_ctx.ocr_result)

        self.battery_charge = battery_charge
        self.backup_battery_charge = backup_battery_charge
        self.ether_battery = ether_battery
        self.run_record.record_current_charge_power(self.battery_charge)
        log.info('剩余电量 %s 储蓄电量 %s 以太电池 %s', self.battery_charge, self.backup_battery_charge, self.ether_battery)
        # 多倍活动只在本轮首次识别电量后检查一次，后续跳过计划时直接查找下一个计划
        if not self.config.daily_charge_only and self.config.double_reward and not self.double_reward_checked:
            self.double_reward_checked = True
            return self.round_success('查看双倍活动')
        return self.round_success('查找候选计划')

    @staticmethod
    def _is_reward_event(activity_text: str) -> bool:
        """活动横幅是否包含多倍奖励，多倍活动通常为双倍或三倍。"""
        normalized = ''.join(activity_text.split())
        return any(text in normalized for text in ('双倍', '二倍', '三倍'))

    @staticmethod
    def _get_reward_times(reward_times_text: str) -> int | None:
        """从「剩余/总数」中识别剩余量，活动总数仅支持个位数（若有超过10的例外则要加复杂度进行适配）。"""
        digit = str_utils.get_positive_digits(reward_times_text, None)
        if digit is None:
            return None
        times_left, total = divmod(digit, 10)
        if times_left > total:
            return None
        return times_left

    @node_from(from_name='识别电量', status='查看双倍活动')
    @operation_node(name='查看双倍活动')
    def check_double_reward_event(self) -> OperationRoundResult:
        """检查实战模拟室和区域巡防的多倍活动，并按剩余次数和当前电量生成临时计划。"""
        # 两个栏目的横幅布局相同：左侧识别活动倍数，右侧识别剩余/总次数
        activity_area = self.ctx.screen_loader.get_area(
            '快捷手册', '多倍活动存在特征区'
        )
        reward_times_area = self.ctx.screen_loader.get_area(
            '快捷手册', '多倍活动剩余次数区'
        )
        event_list = (
            ('实战模拟室', 20),  # 每张怪物卡 20 电量
            ('区域巡防', 60),  # 每次 60 电量
        )

        # 依次切换到实战模拟室和区域巡防两个栏目，并使用相同的横幅区域来检查对应的多倍活动
        for category_name, charge_per_run in event_list:
            op = TransportByCompendium(self.ctx, '训练', category_name)
            op_result = self.round_by_op_result(op.execute())
            if not op_result.is_success:
                return op_result

            # 横幅文案部分（多倍活动存在特征区），用于判断是否有多倍活动
            screen = self.screenshot()
            activity_part = cv2_utils.crop_image_only(screen, activity_area.rect)
            activity_text = self.ctx.ocr.run_ocr_single_line(activity_part)
            if not self._is_reward_event(activity_text):
                continue

            # 横幅数字部分（多倍活动剩余次数区），实战模拟室可指卡片数量，区域巡防可指挑战次数
            reward_times_part = cv2_utils.crop_image_only(screen, reward_times_area.rect)
            reward_times_text = self.ctx.ocr.run_ocr_single_line(reward_times_part)
            times_left = self._get_reward_times(reward_times_text)
            if times_left is None:
                return self.round_retry('多倍活动识别出错', wait=1)

            # 活动倍数不影响消耗，执行数量取活动剩余数量与当前电量可承担数量的较小值
            executable_times = min(self.battery_charge // charge_per_run, times_left)
            if executable_times <= 0:
                continue

            # 执行数量：实战模拟室选对应数量的卡片（游戏内上限为5）进行单次挑战，区域巡防按对应次数进行多次挑战
            if category_name == '实战模拟室':
                # 实战模拟室活动总数通常固定为5，所以「剩余/总数」可在单次挑战中搞定
                temp_plan = self.config.combat_simulation_double_reward_config
                temp_plan.card_num = str(executable_times)
                temp_plan.run_times = 1
                temp_plan.plan_times = 1
            else:
                # 区域巡防活动总数通常为2，活动剩余次数=多次挑战次数
                temp_plan = self.config.area_patrol_double_reward_config
                if temp_plan.category_name != category_name:
                    continue
                temp_plan.run_times = 0
                temp_plan.plan_times = executable_times

            temp_plan.skipped = False
            self.temp_plan = temp_plan
            log.info('识别到%s多倍活动，计划执行%s次', category_name, executable_times)
            return self.round_success()

        return self.round_success('无多倍活动')

    @node_from(from_name='识别电量', status='查找候选计划')
    @node_from(from_name='查看双倍活动')
    @node_from(from_name='查看双倍活动', success=False)
    @node_from(from_name='判断是否执行', status=STATUS_FIND_NEXT_PLAN)
    @operation_node(name='查找候选计划')
    def find_next_plan(self) -> OperationRoundResult:
        """
        查找计划列表中的下一个候选计划

        找到后更新 self.current_plan；是否执行交给后续节点判断。
        """
        if self.temp_plan is not None:
            self.current_plan = self.temp_plan
            return self.round_success()

        # 检查是否所有计划都已完成
        if self.config.all_plan_finished():
            # 如果开启了循环模式且所有计划已完成，重置计划并继续
            if self.config.loop:
                self.last_tried_plan = None
                self.config.reset_plans()
            else:
                return self.round_success(ChargePlanApp.STATUS_ROUND_FINISHED)

        candidate_plan = self.config.get_next_plan(self.last_tried_plan)
        if candidate_plan is None:
            return self.round_fail(ChargePlanApp.STATUS_NO_PLAN)

        self.current_plan = candidate_plan
        return self.round_success()

    @node_from(from_name='查找候选计划')
    @operation_node(name='判断是否执行')
    def check_before_transport(self) -> OperationRoundResult:
        if self.config.daily_charge_only:
            if self._prepare_daily_plan():
                return self.round_success()
            return self._skip_or_finish()

        if self.current_plan is self.temp_plan:
            return self.round_success()

        # 未知类型会返回 0，交给副本内流程继续判断真实消耗
        need_battery_charge = self.current_plan.estimated_charge_power
        if need_battery_charge <= 0 or self.battery_charge >= need_battery_charge:
            return self.round_success()

        if self._can_restore_charge(need_battery_charge - self.battery_charge):
            return self.round_success()
        return self._skip_or_finish()

    def _skip_or_finish(self) -> OperationRoundResult:
        if not self.config.skip_plan:
            return self.round_success(ChargePlanApp.STATUS_ROUND_FINISHED)

        self.current_plan.skipped = True
        self.last_tried_plan = self.current_plan
        return self.round_success(ChargePlanApp.STATUS_FIND_NEXT_PLAN)

    def _prepare_daily_plan(self) -> bool:
        """只执行一场，再回手册检查日常进度。临时计划不修改用户卡片数或连战设置。"""
        plan, record = self.current_plan, self.run_record
        self._daily_charge = None
        self._daily_plan = None
        self._daily_cost = 0
        if (not record.accepts_daily_progress(record.daily_left)
                or plan.is_agent_plan or plan.category_name not in ('实战模拟室', '专业挑战室', '区域巡防', '恶名狩猎')
                or not 0 < record.daily_left <= 60 or record.daily_dt != record.get_current_dt()
                or record.instance_idx != self.ctx.current_instance_idx or self._last_resources is None):
            return False
        charge = self._last_resources[0]
        record.verify_daily_deploy(self._last_resources)
        once = replace(plan, plan_id=None, run_times=0, plan_times=1)
        if plan.category_name == '实战模拟室':
            cards = (record.daily_left + 19) // 20
            if plan.card_num != CardNumEnum.DEFAULT.value.value:
                if plan.card_num not in ('1', '2', '3', '4', '5'):
                    return False
                cards = min(cards, int(plan.card_num))
            # 先打能用现有电量完成的卡片，再看日常是否还需要消耗电量。
            # 连一张也不够时，只按一张的实际报价补电，不为凑满一场多取储蓄。
            once.card_num = str(min(cards, max(1, charge // 20)))
        cost = once.estimated_charge_power
        if charge < cost:
            if not record.can_plan_daily_charge(self.ctx.current_instance_idx):
                return False
            self._daily_charge = DailyCharge.plan(self._last_resources, cost)
            if self._daily_charge is None:
                return False
        self._daily_plan = once
        self._daily_cost = cost
        return True

    def _can_restore_charge(self, required_charge: int) -> bool:
        if not self.config.is_restore_charge_enabled:
            return False

        restore_charge = self.config.restore_charge
        return (
            restore_charge in (
                RestoreChargeEnum.BACKUP_ONLY.value.value,
                RestoreChargeEnum.BOTH.value.value,
            )
            and self.backup_battery_charge >= required_charge
        ) or (
            restore_charge in (
                RestoreChargeEnum.ETHER_ONLY.value.value,
                RestoreChargeEnum.BOTH.value.value,
            )
            and self.ether_battery * 60 >= required_charge
        )

    @node_from(from_name='判断是否执行')
    @operation_node(name='传送')
    def transport(self) -> OperationRoundResult:
        # 使用已经在查找候选计划节点中设置好的 self.current_plan
        if self.current_plan.category_name == '合成电池':
            return self.round_success('合成电池')

        op = TransportByCompendium(self.ctx,
                                   self.current_plan.tab_name,
                                   self.current_plan.category_name,
                                   self.current_plan.mission_type_name)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='传送', status='合成电池')
    @operation_node(name='合成电池')
    def exchange_ether_battery(self) -> OperationRoundResult:
        op = ExchangeEtherBattery(self.ctx, self.current_plan)
        op.config = self.config
        return self.round_by_op_result(op.execute())

    @node_from(from_name='传送')
    @operation_node(name='识别副本分类')
    def check_mission_type(self) -> OperationRoundResult:
        return self.round_success(self.current_plan.category_name)

    @node_from(from_name='识别副本分类', status='实战模拟室')
    @operation_node(name='实战模拟室')
    def combat_simulation(self) -> OperationRoundResult:
        return self._run_challenge(CombatSimulation(self.ctx, self._daily_plan or self.current_plan))

    @node_from(from_name='识别副本分类', status='区域巡防')
    @operation_node(name='区域巡防')
    def area_patrol(self) -> OperationRoundResult:
        return self._run_challenge(AreaPatrol(self.ctx, self._daily_plan or self.current_plan))

    @node_from(from_name='识别副本分类', status='专业挑战室')
    @operation_node(name='专业挑战室')
    def expert_challenge(self) -> OperationRoundResult:
        return self._run_challenge(ExpertChallenge(self.ctx, self._daily_plan or self.current_plan))

    @node_from(from_name='识别副本分类', status='恶名狩猎')
    @operation_node(name='恶名狩猎')
    def notorious_hunt(self) -> OperationRoundResult:
        return self._run_challenge(NotoriousHunt(self.ctx, self._daily_plan or self.current_plan, use_charge_power=True))

    def _run_challenge(self, op: CombatSimulation | AreaPatrol | ExpertChallenge | NotoriousHunt) -> OperationRoundResult:
        if self.config.daily_charge_only != (self._daily_plan is not None):
            return self.round_fail('恢复方式已变化')
        if self._daily_plan is not None and (
            self.run_record.instance_idx != self.ctx.current_instance_idx
            or self.run_record.daily_dt != self.run_record.get_current_dt()
            or not self.run_record.accepts_daily_progress(self.run_record.daily_left)
            or not 0 < self.run_record.daily_left <= 60
            or op.plan is not self._daily_plan
            or self._daily_plan.uid != self.current_plan.uid
            or self._daily_plan.plan_times != 1 or self._daily_plan.run_times != 0
            or (self._daily_plan.category_name == '实战模拟室' and self._daily_plan.card_num not in ('1', '2', '3'))
            or self._daily_plan.estimated_charge_power != self._daily_cost
            or self._last_resources is None
            or (self._daily_charge is None and self._last_resources[0] < self._daily_cost)
            or (self._daily_charge is not None and (
                not self.run_record.can_plan_daily_charge(self.ctx.current_instance_idx)
                or (self._daily_plan.category_name == '实战模拟室' and self._daily_plan.card_num != '1')
                or self._daily_charge != DailyCharge.plan(self._last_resources, self._daily_cost)
            ))
        ):
            return self.round_fail('日常计划已变化')
        # 子操作默认读取一条龙分组。挑战、恢复和计数必须使用本次实际运行组。
        if isinstance(op, NotoriousHunt):
            op.charge_plan_config = self.config
        else:
            op.config = self.config
        self.run_record.challenge_config = self.config
        self.run_record.daily_challenge = self._daily_plan is not None
        self.run_record.daily_cost = self._daily_cost
        self.run_record.daily_resources = self._last_resources
        self.run_record.daily_charge = self._daily_charge
        try:
            result = op.execute()
        finally:
            self.run_record.daily_charge = None
            self.run_record.challenge_config = None
            self.run_record.daily_challenge = False
            self.run_record.daily_cost = 0
            self.run_record.daily_resources = None
        if self._daily_plan is not None and self._daily_plan.run_times > 0:
            self.config.add_plan_run_times(self.current_plan)
            self._last_fought_left = self.run_record.daily_left
        return self.round_by_op_result(result)

    @node_from(from_name='实战模拟室', success=True)
    @node_from(from_name='实战模拟室', success=False)
    @node_from(from_name='区域巡防', success=True)
    @node_from(from_name='区域巡防', success=False)
    @node_from(from_name='专业挑战室', success=True)
    @node_from(from_name='专业挑战室', success=False)
    @node_from(from_name='恶名狩猎', success=True)
    @node_from(from_name='恶名狩猎', success=False)
    @node_from(from_name='合成电池', success=True)
    @node_from(from_name='合成电池', success=False)
    @operation_node(name='挑战完成')
    def challenge_complete(self) -> OperationRoundResult:
        # 成功后继续正常轮转；失败则标记当前计划已跳过，避免在同一轮里死循环重试
        if self.previous_node.is_success:
            self.last_tried_plan = None
        else:
            self.current_plan.skipped = True
            self.last_tried_plan = self.current_plan
        if self.current_plan is self.temp_plan:
            self.temp_plan = None
        return self.round_success()

    @node_from(from_name='实战模拟室', status=CombatSimulation.STATUS_CHARGE_NOT_ENOUGH)
    @node_from(from_name='区域巡防', status=AreaPatrol.STATUS_CHARGE_NOT_ENOUGH)
    @node_from(from_name='专业挑战室', status=ExpertChallenge.STATUS_CHARGE_NOT_ENOUGH)
    @node_from(from_name='恶名狩猎', status=NotoriousHunt.STATUS_CHARGE_NOT_ENOUGH)
    @node_from(from_name='恶名狩猎', status=NotoriousHunt.STATUS_BLOCKED_BY_LEFT_TIMES)
    @node_from(from_name='实战模拟室', status=ChooseNextOrFinishAfterBattle.STATUS_AGENT_PLAN_FINISHED)
    @node_from(from_name='区域巡防', status=ChooseNextOrFinishAfterBattle.STATUS_AGENT_PLAN_FINISHED)
    @node_from(from_name='专业挑战室', status=ChooseNextOrFinishAfterBattle.STATUS_AGENT_PLAN_FINISHED)
    @node_from(from_name='恶名狩猎', status=ChooseNextOrFinishAfterBattle.STATUS_AGENT_PLAN_FINISHED)
    @node_from(from_name='传送', success=False, status='找不到 代理人方案培养')
    @operation_node(name='跳过或结束计划')
    def skip_plan_or_finish(self) -> OperationRoundResult:
        is_agent_plan = self.current_plan.is_agent_plan
        is_blocked_by_left_times = (
            self.previous_node.status == NotoriousHunt.STATUS_BLOCKED_BY_LEFT_TIMES
        )
        if self.config.skip_plan or is_agent_plan or is_blocked_by_left_times:
            # 标记当前计划为跳过，继续尝试下一个
            self.current_plan.skipped = True
            self.last_tried_plan = self.current_plan
            if self.current_plan is self.temp_plan:
                self.temp_plan = None
            return self.round_success(ChargePlanApp.STATUS_FIND_NEXT_PLAN)
        else:
            # 不跳过，直接结束本轮计划
            self.last_tried_plan = None
            if self.current_plan is self.temp_plan:
                self.temp_plan = None
            return self.round_success(ChargePlanApp.STATUS_ROUND_FINISHED)

    @node_from(from_name='检查耗电日常', status='日常无需补电')
    @node_from(from_name='跳过或结束计划', status=STATUS_ROUND_FINISHED)
    @node_from(from_name='查找候选计划', status=STATUS_ROUND_FINISHED)
    @node_from(from_name='查找候选计划', success=False)
    @node_from(from_name='判断是否执行', status=STATUS_ROUND_FINISHED)
    @node_notify(when=NotifyTiming.CURRENT_DONE, detail=True)
    @operation_node(name='返回大世界')
    def back_to_world(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        op_result = op.execute()
        if self.previous_node.status == '日常无需补电':
            return self.round_by_op_result(op_result, status=self.previous_node.status)
        return self.round_by_op_result(op_result, status=f'剩余电量 {self.battery_charge}')


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    app = ChargePlanApp(ctx)
    app.config.plan_list = [
        ChargePlanItem(
            tab_name='训练',
            category_name='恶名狩猎',
            mission_type_name='猎血清道夫',
            level='默认等级',
            auto_battle_config='全配队通用',
            plan_times=1,
            predefined_team_idx=-1,
        )
    ]
    app.config.data['loop'] = False
    app.execute()


if __name__ == '__main__':
    __debug()
