import time
from typing import ClassVar

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log
from zzz_od.application.hollow_zero.withered_domain import withered_domain_const
from zzz_od.application.hollow_zero.withered_domain.withered_domain_config import (
    WitheredDomainConfig,
)
from zzz_od.application.hollow_zero.withered_domain.withered_domain_hosting import (
    get_hosting_zone_missions,
    scan_entry_screen_progress,
)
from zzz_od.application.hollow_zero.withered_domain.withered_domain_run_record import (
    WitheredDomainRunRecord,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.game_data.hollow_zero_event import HollowZeroSpecialEvent
from zzz_od.hollow_zero.hollow_runner import HollowRunner
from zzz_od.hollow_zero.hollow_zero_challenge_config import HollowZeroChallengeConfig
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.deploy import Deploy
from zzz_od.screen_area.screen_normal_world import ScreenNormalWorldEnum


class WitheredDomainApp(ZApplication):

    """枯萎之都:零号空洞-枯萎之都副本,周限 rogue 玩法(与迷失之地共享每周奖励次数)。消耗周次数、进入战斗、耗时较长。"""

    STATUS_IN_HOLLOW: ClassVar[str] = '在空洞内'
    STATUS_NO_REWARD: ClassVar[str] = '无奖励可领取'
    STATUS_TIMES_FINISHED: ClassVar[str] = '已完成基本次数'
    STATUS_NO_EVAL_POINT: ClassVar[str] = '已完成刷取业绩'
    STATUS_HOSTING_ALL_CLEARED: ClassVar[str] = '托管全部通关'
    STATUS_MISSION_UNAVAILABLE: ClassVar[str] = '副本不可进入'

    HOSTING_MAX_ATTEMPTS_PER_MISSION: ClassVar[int] = 2

    SPEED_RUN: ClassVar[bool] = False  # 是否为速刷 子类修改

    def __init__(self, ctx: ZContext,
                 app_id: str = withered_domain_const.APP_ID,
                 op_name: str = withered_domain_const.APP_NAME):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=app_id,
            op_name=op_name,
        )
        self.config: WitheredDomainConfig = self.ctx.run_context.get_config(
            app_id=app_id,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.run_record: WitheredDomainRunRecord = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=app_id,
        )

        self.mission_name: str = '内部'
        self.mission_type_name: str = '旧都列车'
        self.level: int = 1
        self.phase: int = 1

        # 托管模式运行期状态
        self._hosting_zone_missions: list[tuple[str, list[str]]] = []
        self._hosting_locked_missions: set[str] = set()
        self._hosting_failed_missions: set[str] = set()
        self._hosting_attempt_counts: dict[str, int] = {}
        self._hosting_last_cleared_counts: dict[str, int] = {}
        self._hosting_empty_confirm_cnt: int = 0
        self._next_click_times: int = 0

    def _is_hosting_mode(self) -> bool:
        return (not self.SPEED_RUN) and bool(getattr(self.config, 'hosting_mode', False))

    def _get_challenge_config(self) -> HollowZeroChallengeConfig | None:
        """
        应用自己提供的挑战配置 返回None时使用设置里选择的挑战配置
        """
        return None

    def _create_runner(self) -> HollowRunner:
        """
        创建在空洞内运行的操作器
        """
        return HollowRunner(self.ctx)

    def handle_init(self):
        hosting_mode = self._is_hosting_mode()
        self.ctx.withered_domain.init_before_run(
            app_id=self.app_id,
            challenge_config=self._get_challenge_config(),
            speed_run=self.SPEED_RUN,
            hosting_mode=hosting_mode,
        )
        mission_name = self.config.mission_name
        idx = mission_name.find('-')
        if idx != -1:
            self.mission_name = mission_name
            self.mission_type_name = mission_name[:idx]
        else:
            self.mission_name = mission_name
            self.mission_type_name = mission_name

        self._hosting_zone_missions = get_hosting_zone_missions(self.ctx) if hosting_mode else []
        self._hosting_locked_missions.clear()
        self._hosting_failed_missions.clear()
        self._hosting_attempt_counts.clear()
        self._hosting_last_cleared_counts.clear()
        self._hosting_empty_confirm_cnt = 0
        self._next_click_times = 0
        if hosting_mode:
            log.info(
                '枯萎之都托管模式已开启，计划扫描大区: %s',
                [z for z, _ in self._hosting_zone_missions],
            )

    @operation_node(name='初始画面识别', is_start_node=True)
    def check_first_screen(self) -> OperationRoundResult:
        event_name = hollow_event_utils.check_screen(self.ctx, self.last_screenshot, set())
        # 特殊兼容：已在副本内，接力运行（层信息忽略）
        if (event_name is not None
                and event_name not in [
                    HollowZeroSpecialEvent.OLD_CAPITAL.value.event_name,  # 旧都失物是左上角的返回符合 有较多地方存在 不适合这里判断
                ]):
            self.level = -1
            self.phase = -1
            return self.round_success(WitheredDomainApp.STATUS_IN_HOLLOW)

        # 特殊兼容：已在出战页，直接出战
        deploy_result = self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '出战')
        if deploy_result.is_success:
            return self.round_success('出战')

        screen_name, _ = self.check_screen_with_can_go(self.last_screenshot, '零号空洞-入口')
        # 特殊兼容：在入口区域或难度选择子页开始，接力运行
        if (screen_name == '零号空洞-入口'
                or self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '街区').is_success
                or self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '下一步').is_success):
            return self.round_success('零号空洞-入口')

        # 未识别到画面；走快捷手册传送流程
        can_go = self.check_current_can_go('快捷手册-作战')
        if can_go:
            return self.round_success('可前往快捷手册')

        return self.round_success('未识别初始画面', wait=1)

    @node_from(from_name='初始画面识别', status='可前往快捷手册')
    @node_from(from_name='初始画面识别', status='未识别初始画面')
    @operation_node(name='前往零号空洞-入口')
    def tp(self) -> OperationRoundResult:
        op = TransportByCompendium(self.ctx,
                                   '作战',
                                   '周期征讨',
                                   '迷失之地')
        return self.round_by_op_result(op.execute())

    @node_from(from_name='前往零号空洞-入口')
    @node_from(from_name='初始画面识别', status='零号空洞-入口')
    @node_from(from_name='自动运行')
    @operation_node(name='前往枯萎之都-入口', node_max_retry_times=20)
    def choose_withered_domain_entry(self) -> OperationRoundResult:
        """前往枯萎之都入口"""
        entry_result = self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '街区')
        if entry_result.is_success:
            return self.round_success('已进入枯萎之都-入口')

        next_result = self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '下一步')
        if next_result.is_success:
            return self.round_success('已进入枯萎之都-入口')

        result = self.round_by_ocr_and_click(self.last_screenshot, '枯萎之都')
        if result.is_success:
            return self.round_retry('尝试进入枯萎之都-入口', wait=1)

        return self.round_retry(result.status, wait=1)

    @node_from(from_name='前往枯萎之都-入口')
    @node_from(from_name='选择副本', status=STATUS_MISSION_UNAVAILABLE)
    @node_from(from_name='下一步', status=STATUS_MISSION_UNAVAILABLE)
    @operation_node(name='选择副本类型', node_max_retry_times=10)
    def choose_mission_type(self) -> OperationRoundResult:
        if self._is_hosting_mode():
            return self._choose_mission_type_hosting()

        if (self.run_record.is_finished_by_week()
            or self.run_record.is_finished_by_day()):
            return self.round_success(WitheredDomainApp.STATUS_TIMES_FINISHED)

        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '下一步')
        if result.is_success:
            return self.round_success(result.status)

        return self.round_by_ocr_and_click(self.last_screenshot, self.mission_type_name,
                                           success_wait=1, retry_wait=1)

    def _choose_mission_type_hosting(self) -> OperationRoundResult:
        """托管模式：在枯萎之都入口总览页扫描进度点，自动定位并进入下一个未初次通关的副本与难度。"""
        # 若当前处于某个大区的难度列表子页（可见「下一步」），先退回总览页再扫描全部大区进度点
        if self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '下一步').is_success:
            back_res = self.round_by_click_area('菜单', '返回')
            if not back_res.is_success:
                return self.round_retry(back_res.status or '点击返回枯萎之都总览页失败', wait=1)
            return self.round_retry('返回枯萎之都总览页', wait=1)

        skipped = self._hosting_locked_missions | self._hosting_failed_missions
        scan = scan_entry_screen_progress(
            self.ctx,
            self.last_screenshot,
            self._hosting_zone_missions,
            skipped_missions=skipped,
        )
        if not scan.screen_ready:
            return self.round_retry('等待枯萎之都入口画面加载', wait=1)

        # 若任意大区已通关数较上次增加，说明刚完成初通，可能解锁了此前锁定的难度，清空锁定缓存重扫
        any_new_clear = False
        for zp in scan.zones:
            prev = self._hosting_last_cleared_counts.get(zp.zone_name)
            if prev is not None and zp.cleared_count > prev:
                any_new_clear = True
            self._hosting_last_cleared_counts[zp.zone_name] = zp.cleared_count

        if any_new_clear and self._hosting_locked_missions:
            log.info('托管模式检测到新初通进度，重置未解锁跳过列表并恢复其尝试预算以重新检查')
            for locked_name in self._hosting_locked_missions:
                self._hosting_attempt_counts.pop(locked_name, None)
            self._hosting_locked_missions.clear()
            scan = scan_entry_screen_progress(
                self.ctx,
                self.last_screenshot,
                self._hosting_zone_missions,
                skipped_missions=self._hosting_failed_missions,
            )

        log.info('枯萎之都托管扫描: %s', scan.format_summary())

        if (scan.next_mission_name is not None
                and scan.next_zone_name is not None
                and scan.next_zone_rect is not None):
            attempts = self._hosting_attempt_counts.get(scan.next_mission_name, 0)
            if attempts >= self.HOSTING_MAX_ATTEMPTS_PER_MISSION:
                log.warning(
                    '托管模式: 副本 [%s] 已尝试 %d 次仍未完成初通，本次托管跳过并继续下一个',
                    scan.next_mission_name, attempts,
                )
                self._hosting_failed_missions.add(scan.next_mission_name)
                return self.round_wait('跳过多次未通关副本', wait=0.5)

            self._hosting_empty_confirm_cnt = 0
            self._next_click_times = 0
            self.mission_type_name = scan.next_zone_name
            self.mission_name = scan.next_mission_name
            self.level = 1
            self.phase = 1
            self._hosting_attempt_counts[scan.next_mission_name] = attempts + 1
            log.info(
                '托管模式选择未初通副本: [%s] -> [%s] (第 %d 次尝试)',
                self.mission_type_name, self.mission_name, attempts + 1,
            )
            self.ctx.controller.click(scan.next_zone_rect.center)
            return self.round_success(f'进入大区-{self.mission_type_name}', wait=1)

        self._hosting_empty_confirm_cnt += 1
        if self._hosting_empty_confirm_cnt < 2:
            return self.round_wait('托管二次确认所有副本已完成', wait=1)

        if self._hosting_locked_missions or self._hosting_failed_missions:
            log.warning(
                '枯萎之都托管结束：剩余未通副本均不可进入或多次未通关 (未解锁/不可选=%s, 多次未通=%s)',
                sorted(self._hosting_locked_missions),
                sorted(self._hosting_failed_missions),
            )
        else:
            log.info('枯萎之都托管完成：所有副本与难度均已完成初次通关！')
        return self.round_success(WitheredDomainApp.STATUS_HOSTING_ALL_CLEARED)

    @node_from(from_name='选择副本类型')
    @operation_node(name='选择副本', node_max_retry_times=6)
    def choose_mission(self) -> OperationRoundResult:
        self._next_click_times = 0
        area = self.ctx.screen_loader.get_area('零号空洞-入口', '副本列表')
        if self._is_hosting_mode():
            # 托管模式必须精确核对难度后缀（如「核心」），避免模糊匹配把「旧都列车-核心」误点成「旧都列车-腹地」
            target_diff = self.mission_name.split('-')[-1].strip()
            ocr_list = self.ctx.ocr_service.get_ocr_result_list(
                image=self.last_screenshot,
                rect=area.rect,
                crop_first=True,
            )
            matched = None
            for mr in ocr_list:
                txt = (mr.data or '').replace(' ', '')
                if txt == self.mission_name.replace(' ', '') or (target_diff and txt.endswith(target_diff)):
                    matched = mr
                    break
            if matched is not None:
                self.ctx.controller.click(matched.center)
                return self.round_success(self.mission_name, wait=1)

            if self.node_retry_times == 2:
                # 兜底：若副本列表较长，尝试在列表区域内向下滚动一次
                self.ctx.controller.drag_to(start=Point(1360, 750), end=Point(1360, 350), duration=0.5)
                return self.round_retry('滚动副本列表查找难度', wait=1)
            if self.node_retry_times >= 4:
                log.warning('托管模式: 未在副本列表中找到 [%s]，跳过并退回总览页', self.mission_name)
                self._hosting_locked_missions.add(self.mission_name)
                self._hosting_attempt_counts[self.mission_name] = max(
                    0, self._hosting_attempt_counts.get(self.mission_name, 1) - 1
                )
                self.round_by_click_area('菜单', '返回')
                return self.round_success(WitheredDomainApp.STATUS_MISSION_UNAVAILABLE, wait=1)
            return self.round_retry(f'未精确匹配到难度 {self.mission_name}', wait=1)

        return self.round_by_ocr_and_click(self.last_screenshot, self.mission_name, area=area,
                                           success_wait=1, retry_wait=1)

    @node_from(from_name='选择副本类型', status='下一步')
    @node_from(from_name='选择副本')
    @operation_node(name='下一步', node_max_retry_times=8)
    def click_next(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '行动中-确认')
        if result.is_success:
            return self.round_wait(wait=1)

        result = self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '出战')
        if result.is_success:
            self._next_click_times = 0
            return self.round_success(result.status, wait=1)

        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '继续-确认')
        if result.is_success:
            self._next_click_times = 0
            self.level = -1
            self.phase = -1
            return self.round_success(result.status, wait=1)

        next_area = self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '下一步')
        if next_area.is_success:
            if self._is_hosting_mode() and self._next_click_times >= 4:
                log.warning(
                    '托管模式: 副本 [%s] 点击下一步多次无响应（可能未解锁），跳过并退回总览页',
                    self.mission_name,
                )
                self._next_click_times = 0
                self._hosting_locked_missions.add(self.mission_name)
                self._hosting_attempt_counts[self.mission_name] = max(
                    0, self._hosting_attempt_counts.get(self.mission_name, 1) - 1
                )
                self.round_by_click_area('菜单', '返回')
                return self.round_success(WitheredDomainApp.STATUS_MISSION_UNAVAILABLE, wait=1)

            click_res = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-入口', '下一步')
            if click_res.is_success:
                self._next_click_times += 1
                time.sleep(0.5)
                self.ctx.controller.mouse_move(ScreenNormalWorldEnum.UID.value.center)  # 点击后 移开鼠标 防止识别不到出战
                return self.round_wait(click_res.status, wait=0.5)

        if self._is_hosting_mode() and self.node_retry_times >= 6:
            log.warning('托管模式: 副本 [%s] 下一步界面异常，跳过并退回总览页', self.mission_name)
            self._next_click_times = 0
            self._hosting_locked_missions.add(self.mission_name)
            self.round_by_click_area('菜单', '返回')
            return self.round_success(WitheredDomainApp.STATUS_MISSION_UNAVAILABLE, wait=1)

        return self.round_retry(wait=1)

    @node_from(from_name='初始画面识别', status='出战')
    @node_from(from_name='下一步', status='出战')
    @operation_node(name='出战')
    def deploy(self) -> OperationRoundResult:
        op = Deploy(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='初始画面识别', status=STATUS_IN_HOLLOW)  # 最开始就在
    @node_from(from_name='下一步', status='继续-确认')
    @node_from(from_name='出战')
    @operation_node(name='自动运行')
    def auto_run(self) -> OperationRoundResult:
        try:
            self.ctx.withered_domain.init_before_hollow_start(self.mission_type_name, self.mission_name, self.level, self.phase)
        except Exception:
            log.error('模型加载失败', exc_info=True)
            return self.round_fail('模型加载失败 请重新下载模型')
        op = self._create_runner()
        return self.round_by_op_result(op.execute())

    @node_from(from_name='选择副本类型', status=STATUS_TIMES_FINISHED)
    @node_from(from_name='选择副本类型', status=STATUS_HOSTING_ALL_CLEARED)
    @operation_node(name='完成后等待加载', node_max_retry_times=20)
    def wait_back_loading(self) -> OperationRoundResult:
        return self.round_by_find_area(self.last_screenshot, '零号空洞-入口', '街区', retry_wait=1)

    @node_from(from_name='完成后等待加载')
    @node_notify(when=NotifyTiming.PREVIOUS_DONE)
    @operation_node(name='完成')
    def finish(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init()
    op = WitheredDomainApp(ctx)
    op.execute()


if __name__ == '__main__':
    __debug()
