import time
from typing import ClassVar

import cv2

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.base.screen import screen_utils
from one_dragon.utils import cv2_utils, log_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.hollow_zero.lost_void import lost_void_const
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_config import LostVoidConfig
from zzz_od.application.hollow_zero.lost_void.lost_void_run_record import (
    LostVoidRunRecord,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_run_level import (
    LostVoidRunLevel,
)
from zzz_od.application.hollow_zero.lost_void.purge_hosting import (
    ETHER_HOSTING_MISSIONS,
    POS_ETHER_TOGGLE,
    POS_REWARD_ENTRY,
    POS_REWARD_MODAL_CLOSE,
    PURGE_DIFFICULTY_OPTIONS,
    PURGE_HOSTING_MAX_ETHER,
    RECT_DIFF_BTN,
    RECT_DIFF_LIST,
    choose_next_ether_activity,
    detect_ether_modifier_toggles,
    has_reward_modal_top_marker,
    has_selected_periodic_buff,
    is_ether_panel_expanded,
    is_reward_modal_open,
    normalize_difficulty_name,
    parse_current_difficulty,
    parse_ether_activity_bar,
    parse_reward_modal_frame,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.agent import Agent
from zzz_od.operation.agent_template_matcher import match_team_agent_template
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.choose_predefined_team import ChoosePredefinedTeam
from zzz_od.operation.compendium.tp_by_compendium import TransportByCompendium
from zzz_od.operation.deploy import Deploy


class LostVoidApp(ZApplication):

    """零号空洞-迷失之地:周限肉鸽玩法(与枯萎之都共享每周奖励次数)。周限、进入战斗、耗时较长。"""
    STATUS_ENOUGH_TIMES: ClassVar[str] = '完成通关次数'
    STATUS_AGAIN: ClassVar[str] = '继续挑战'
    STATUS_AGAIN_MATRIX: ClassVar[str] = '继续挑战-矩阵行动'
    STATUS_PURGE_HOSTING_DONE: ClassVar[str] = '战线肃清托管全部完成'
    STATUS_PURGE_RECHECK: ClassVar[str] = '需重查以太浓度'
    PURGE_HOSTING_MAX_ATTEMPTS: ClassVar[int] = 2

    def __init__(self, ctx: ZContext,
                 lost_void_debug: bool = False,
                 next_region_type: LostVoidRegionType = LostVoidRegionType.ENTRY):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=lost_void_const.APP_ID,
            op_name=lost_void_const.APP_NAME,
        )
        self.config: LostVoidConfig = self.ctx.run_context.get_config(
            app_id=lost_void_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.run_record: LostVoidRunRecord = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=lost_void_const.APP_ID,
        )

        self.next_region_type = next_region_type  # 下一个区域的类型
        self.priority_agent_list: list[Agent] = []  # 优先选择的代理人列表

        self.use_priority_agent: bool = False  # 本次挑战是否使用了UP代理人

        # 战线肃清托管模式状态（0-9 以太浓度依次首通）
        self._purge_target_ether: int | None = None
        self._purge_attempt_counts: dict[int, int] = {}
        self._purge_skipped_levels: set[int] = set()
        self._purge_claimed_map: dict[int, bool] = {}
        self._purge_scan_phase: str = 'open'
        self._purge_scan_scrolls: int = 0
        self._purge_scan_no_change: int = 0
        self._purge_adjust_scrolls: int = 0

        # debug
        self.lost_void_debug = lost_void_debug

    def _is_purge_hosting_mode(self) -> bool:
        return bool(self.config.purge_hosting_mode)

    def _get_effective_mission_name(self) -> str:
        if self._is_purge_hosting_mode():
            if self.config.mission_name in ETHER_HOSTING_MISSIONS:
                return self.config.mission_name
            return '战线肃清'
        return self.config.mission_name

    def _get_hosting_label(self) -> str:
        mission = self._get_effective_mission_name()
        if mission == '战线肃清':
            return f'{mission}·{self.config.purge_hosting_difficulty}'
        return mission

    @operation_node(name='初始化加载', is_start_node=True)
    def init_for_lost_void(self) -> OperationRoundResult:
        # 重置本次托管运行状态
        self._purge_target_ether = None
        self._purge_attempt_counts.clear()
        self._purge_skipped_levels.clear()
        self._purge_claimed_map.clear()
        self._purge_scan_phase = 'open'
        self._purge_scan_scrolls = 0
        self._purge_scan_no_change = 0
        self._purge_adjust_scrolls = 0

        # 非托管模式下检查分配给今天的任务是否完成
        if not self._is_purge_hosting_mode() and self.run_record.is_finished_by_day:
            return self.round_success(LostVoidApp.STATUS_ENOUGH_TIMES)

        try:
            # 这里会加载迷失之洞的数据 识别模型 和自动战斗配置
            self.ctx.lost_void.init_before_run()
        except Exception:
            return self.round_fail('初始化失败')
        if self._is_purge_hosting_mode():
            log.info(
                '以太活性托管模式已开启，目标: [%s]，将依次通关 0-%d 未完成以太活性',
                self._get_hosting_label(),
                PURGE_HOSTING_MAX_ETHER,
            )
        return self.round_success(LostVoidApp.STATUS_AGAIN)

    @node_from(from_name='初始化加载', status=STATUS_AGAIN)
    @operation_node(name='识别初始画面')
    def check_initial_screen(self) -> OperationRoundResult:
        if self.lost_void_debug:
            return self.round_success('迷失之地-大世界')

        result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-大世界', '按钮-挑战-确认')
        # 特殊兼容：在挑战区域开始，接力运行
        if result.is_success:
            self.next_region_type = LostVoidRegionType.CHANLLENGE_TIME_TRAIL
            return self.round_wait(result.status, wait=1)

        # 1. 已处于迷失之地局内画面（大世界/武备/通用选择/商店/路径迭换/抽奖机/结算/战败），直接加载自动战斗并续跑层间流程
        in_run_screens = [
            '迷失之地-大世界',
            '迷失之地-武备选择',
            '迷失之地-通用选择',
            '迷失之地-邦布商店',
            '迷失之地-路径迭换',
            '迷失之地-抽奖机',
            '迷失之地-挑战结果',
            '迷失之地-战斗失败',
        ]
        in_run_screen = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=in_run_screens,
        )
        if in_run_screen is not None:
            log.info(f'识别到迷失之地局内画面 [{in_run_screen}]，直接接续层间挑战')
            return self.round_success('迷失之地-大世界')

        # 2. 已处于准备流程中间页，直接跳转到对应的续跑节点，避免误跳回「前往迷失之地-入口」死等
        mission_name = self._get_effective_mission_name()
        target_mission_screen = f'迷失之地-{mission_name}'

        if self._is_purge_hosting_mode() and is_reward_modal_open(self.ctx, self.last_screenshot):
            log.info('识别到战线肃清 [挑战奖励] 弹窗，直接接续托管准备流程')
            return self.round_success('当前副本画面')

        prep_screens = [
            '迷失之地-矩阵行动-编队选择',
            '迷失之地-战线肃清',
            '迷失之地-特遣调查',
            '迷失之地-矩阵行动',
            '迷失之地-入口-周期',
            '迷失之地-入口-常规',
        ]
        prep_screen = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=prep_screens,
        )
        if prep_screen == '迷失之地-矩阵行动-编队选择':
            log.info('识别到 [迷失之地-矩阵行动-编队选择]，直接接续矩阵行动选队流程')
            return self.round_success('矩阵行动-编队选择')
        if prep_screen in ('迷失之地-入口-周期', '迷失之地-入口-常规'):
            log.info(f'识别到入口画面 [{prep_screen}]，直接接续进度检测')
            return self.round_success('已在迷失之地入口')
        if prep_screen == target_mission_screen:
            log.info(f'识别到当前目标副本准备画面 [{prep_screen}]，直接接续准备流程')
            if mission_name == '矩阵行动':
                return self.round_success('矩阵行动-副本画面')
            return self.round_success('当前副本画面')
        if prep_screen in ('迷失之地-战线肃清', '迷失之地-特遣调查', '迷失之地-矩阵行动'):
            log.info(f'识别到其他迷失之地副本画面 [{prep_screen}]，自动切换至目标 [{target_mission_screen}]')
            if mission_name == '矩阵行动':
                return self.round_success('矩阵行动-副本画面')
            return self.round_success('切换副本画面')

        # 已处于最终编队出战页（通用-出战）
        if self.round_by_find_area(self.last_screenshot, '通用-出战', '按钮-出战').is_success:
            log.info('识别到 [通用-出战] 编队出战画面，直接接续编队检查与出战')
            return self.round_success('出战编队')

        # 3. 常规全局判屏与路由（大世界 / 零号空洞-入口 / 快捷手册等）
        screen_name, can_go = self.check_screen_with_can_go(self.last_screenshot, target_mission_screen)
        if screen_name == '迷失之地-大世界':
            return self.round_success('迷失之地-大世界')

        if can_go and screen_name not in ('大世界-普通', '大世界-勘域'):
            return self.round_success('可前往副本画面')

        can_go_compendium = self.check_current_can_go('快捷手册-作战')
        if can_go_compendium:
            return self.round_success('可前往快捷手册')

        # 4. 兜底识别无 id_mark 的中间界面：调查战略选择页、局内战斗中或局内事件对话
        strategy_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=Rect(140, 15, 580, 95),
            crop_first=True,
        )
        if any('调查战略' in (item.data or '') for item in strategy_ocr):
            log.info('识别到 [调查战略选择] 画面，直接接续选择调查战略')
            return self.round_success('调查战略选择')

        if (
            self.round_by_find_area(self.last_screenshot, '迷失之地-大世界', '战斗-菜单').is_success
            and (
                self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击').is_success
                or self.round_by_find_area(self.last_screenshot, '迷失之地-大世界', '区域-右侧对话图标').is_success
            )
        ):
            log.info('识别到迷失之地局内战斗或对话画面，直接接续层间挑战')
            return self.round_success('迷失之地-大世界')

        return self.round_success('未识别初始画面', wait=1)

    @node_from(from_name='识别初始画面', status='可前往快捷手册')
    @node_from(from_name='识别初始画面', status=Operation.STATUS_SCREEN_UNKNOWN)
    @node_from(from_name='识别初始画面', status='未识别初始画面')
    @operation_node(name='前往零号空洞-入口')
    def tp_to_lost_void(self) -> OperationRoundResult:
        op = TransportByCompendium(self.ctx,
                                   '作战',
                                   '周期征讨',
                                   '迷失之地')
        return self.round_by_op_result(op.execute())

    @node_from(from_name='识别初始画面', status='可前往副本画面')
    @node_from(from_name='前往零号空洞-入口')
    @operation_node(name='前往迷失之地-入口', node_max_retry_times=20)
    def choose_lost_void_entry(self) -> OperationRoundResult:
        """前往迷失之地入口"""
        result = self.round_by_ocr_and_click(self.last_screenshot, '迷失之地')
        if result.is_success:
            return self.round_retry('尝试进入迷失之地-入口', wait=1)

        if result.status == '找不到 迷失之地':
            return self._wait_for_lost_void_entry()

        return self.round_retry(result.status, wait=1)

    def _wait_for_lost_void_entry(self) -> OperationRoundResult:
        """等待迷失之地入口加载完成。"""
        result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-入口', '按钮-更新弹窗-关闭')
        if result.is_success:
            return self.round_retry(result.status, wait=0.5)

        screen_name_list = ['迷失之地-入口-周期', '迷失之地-入口-常规']
        screen_name = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=screen_name_list)
        if screen_name not in screen_name_list:
            return self.round_retry(status='等待画面加载', wait=1)
        return self.round_success(status=screen_name)

    @node_from(from_name='识别初始画面', status='已在迷失之地入口')
    @node_from(from_name='前往迷失之地-入口')
    @node_from(from_name='通关后处理')
    @node_notify(when=NotifyTiming.CURRENT_DONE, send_image=False, detail=True)
    @operation_node(name='识别悬赏委托完成进度')
    def check_bounty_commission_before(self) -> OperationRoundResult:
        """
        识别悬赏委托完成进度
        通过OCR识别屏幕中 '8000' 出现的次数来判断:
        - 1次: xxxx/8000 (未完成)
        - 2次: 8000/8000 (已完成)

        :return: 操作结果
        """
        if self._is_purge_hosting_mode():
            return self.round_success(LostVoidApp.STATUS_AGAIN)

        if not self.config.is_bounty_commission_mode:
            if self.run_record.is_finished_by_day:
                return self.round_success(LostVoidApp.STATUS_ENOUGH_TIMES)
            if self.config.mission_name == '矩阵行动':
                return self.round_success(LostVoidApp.STATUS_AGAIN_MATRIX)
            return self.round_success(LostVoidApp.STATUS_AGAIN)

        result = self.round_by_find_area(self.last_screenshot, '迷失之地-入口', '按钮-悬赏委托')
        if not result.is_success:
            return self.round_retry('未识别到悬赏委托', wait=0.5)

        TARGET_SCORE = '8000'  # 目标分数文本

        # 裁剪悬赏委托进度区域
        area = self.ctx.screen_loader.get_area('迷失之地-入口', '区域-悬赏委托-进度')
        part = cv2_utils.crop_image_only(self.last_screenshot, area.rect)

        # OCR识别
        ocr_result_list = self.ctx.ocr.ocr(part)

        # 统计 '8000' 出现次数
        target_count = sum(ocr_text.data.count(TARGET_SCORE) for ocr_text in ocr_result_list)

        # 根据次数判断完成状态
        if target_count == 1:
            # 只有一个 8000,表示 xxxx/8000 (未完成)
            if self.config.mission_name == '矩阵行动':
                return self.round_success(LostVoidApp.STATUS_AGAIN_MATRIX)
            return self.round_success(LostVoidApp.STATUS_AGAIN)
        elif target_count == 2:
            # 两个 8000,表示 8000/8000 (已完成)
            if not self.run_record.bounty_commission_complete:
                self.run_record.bounty_commission_complete = True
            return self.round_success(LostVoidApp.STATUS_ENOUGH_TIMES)
        else:
            # 未识别到预期的结果(0次或3次以上),返回重试
            return self.round_retry(wait=0.5)

    # ========== 矩阵行动入口流程节点 ==========

    @node_from(from_name='识别初始画面', status='矩阵行动-副本画面')
    @node_from(from_name='识别悬赏委托完成进度', status=STATUS_AGAIN_MATRIX)
    @operation_node(name='矩阵行动-前往入口')
    def matrix_goto_entry(self) -> OperationRoundResult:
        # 排除因为ocr太慢导致的错误信息
        error = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-矩阵行动-编队选择', '确认', success_wait=1)
        if error.is_success:
            log_utils.log('已点击意外出现的确认按钮')

        return self.round_by_goto_screen(
            screen_name='迷失之地-矩阵行动-编队选择',
            screen_switch_debounce=3,
        )

    @node_from(from_name='识别初始画面', status='矩阵行动-编队选择')
    @node_from(from_name='矩阵行动-前往入口')
    @operation_node(name='矩阵行动-点击预备编队')
    def matrix_click_preset_team(self) -> OperationRoundResult:
        if self.ctx.lost_void.challenge_config.manually_choose_agent:
            return self.round_success('手动选取角色')
        area = self.ctx.screen_loader.get_area('迷失之地-矩阵行动-编队选择', '预备编队')
        if area is not None:
            part = cv2_utils.crop_image_only(self.last_screenshot, area.rect)
            if cv2_utils.is_colorful(part):
                # 按钮已变成彩色，说明加载完成
                return self.round_success(status='预备编队已加载', wait=1)

        # 按钮还是灰度，需要点击
        result = self.round_by_find_and_click_area(
            self.last_screenshot,
            '迷失之地-矩阵行动-编队选择',
            '预备编队',
            success_wait=1,
        )
        if result.is_success:
            return self.round_wait(status='预备编队加载中', wait=0.5)

        return self.round_retry(status='点击预备编队失败', wait=0.5)

    @node_from(from_name='矩阵行动-点击预备编队')
    @operation_node(name='矩阵行动-选择预备编队', node_max_retry_times=7)
    def matrix_select_team(self) -> OperationRoundResult:
        # 初始为较高的匹配阈值，如果超过5次匹配失败则改用0.5的阈值兜底
        lcs_percent = 0.7 if self.node_retry_times < 5 else 0.5

        main_team_area = self.ctx.screen_loader.get_area('迷失之地-矩阵行动-编队选择', '主战编队槽')

        # 获取目标编队名称
        predefined_idx = self.ctx.lost_void.challenge_config.predefined_team_idx
        if predefined_idx == -1:
            predefined_idx = 0
        self.ctx.lost_void.predefined_team_idx = predefined_idx
        team_name = self.ctx.team_config.team_list[predefined_idx].name

        # 查找并点击目标配队
        team_match_result = self.round_by_ocr_and_click(
            screen=self.last_screenshot,
            target_cn=team_name,
            lcs_percent=lcs_percent,
            remove_whitespace=True, # 去除空白字符提高匹配兼容性
        )

        if team_match_result.is_success:
            # 等待画面更新
            time.sleep(0.5)
            self.screenshot()
            # 在主战编队槽区域检测是否出现"主战"
            ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
                image=self.last_screenshot,
                rect=main_team_area.rect,
            )
            success_msg = '已选择配队'
            if self.node_retry_times >= 5:
                success_msg += '(随机)'
            for ocr_text in ocr_result_list:
                if '主战' in ocr_text.data:
                    return self.round_success(success_msg, wait=1)
            return self.round_retry('未找到主战', wait=0.5)

        self.scroll_area(screen_name='迷失之地-矩阵行动-编队选择', area_name='编队列表', direction='down')
        return self.round_retry(f'未找到{team_name}, 尝试向下滚动', wait=0.3)

    @node_from(from_name='矩阵行动-点击预备编队', status='手动选取角色')
    @operation_node(name='矩阵行动-选择代理人')
    def matrix_select_agent(self) -> OperationRoundResult:
        # 代理人列表
        agent_list_str = self.ctx.lost_void.challenge_config.team_info
        # agent_list_str = ['anby', 'yeshunguang', 'ellen']
        # 记录角色在第几页的哪个位置
        agent_page_match_list: list[[int, Point] | None] = [None] * len(agent_list_str)

        agent_area = self.ctx.screen_loader.get_area('迷失之地-矩阵行动-编队选择', '代理人列表')
        main_team_area = self.ctx.screen_loader.get_area('迷失之地-矩阵行动-编队选择', '主战编队槽')

        # 1. 取消主战代理人
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=main_team_area.rect)
        if len(ocr_result_list) > 0:
            # 需要先点一下主战编队框才能取消
            self.ctx.controller.click(ocr_result_list[0].center)
            time.sleep(0.5)
        for ocr_text in ocr_result_list:
            if '主战' in ocr_text.data:
                self.ctx.controller.click(ocr_text.center)
                time.sleep(0.5)

        # 2. 找人
        found = 0
        max_swipe_times = 5
        for page in range(max_swipe_times):
            # 从取屏幕左半边选人
            agent_mr_list = match_team_agent_template(self.ctx, self.last_screenshot, agent_area.rect, agent_list_str)
            # 匹配人
            for agent_idx in range(len(agent_list_str)):
                if agent_page_match_list[agent_idx] is not None:
                    continue
                for match_idx in range(len(agent_mr_list)):
                    if agent_list_str[agent_idx] == agent_mr_list[match_idx].data.agent_id:
                        agent_page_match_list[agent_idx] = [page, agent_mr_list[match_idx].center]
                        found += 1
                        break
            if found == len(agent_list_str):
                # 角色定位齐了, 可以选角色了
                break
            # 后面一页继续找
            self.swipe_multiple_times(agent_area, 1, 0.5, 'down')
            self.screenshot()

        # 未找齐代理人
        if found < len(agent_list_str):
            self.swipe_multiple_times(agent_area, max_swipe_times, 0.2, 'up')
            return self.round_retry('未找齐代理人')

        # 3. 选人
        # noinspection PyUnboundLocalVariable
        self.swipe_multiple_times(agent_area, page, 0.1, 'up')
        for agent_loc in range(len(agent_page_match_list)):
            self.swipe_multiple_times(agent_area, agent_page_match_list[agent_loc][0], 0.1, 'down')
            self.ctx.controller.click(agent_page_match_list[agent_loc][1])
            time.sleep(0.5)
            self.swipe_multiple_times(agent_area, agent_page_match_list[agent_loc][0], 0.1, 'up')

        return self.round_success()

    # 滑动x次 (滑慢点以免帧率低时可能出现的滑不到位)
    def swipe_multiple_times(self, area, swipe_num, wait, direction) -> None:
        for _ in range(swipe_num):
            screen_utils.scroll_area(self.ctx, area, direction, 0.75, 0.25, duration=1)
            time.sleep(wait)

    @node_from(from_name='矩阵行动-选择预备编队')
    @node_from(from_name='矩阵行动-选择代理人')
    @operation_node(name='矩阵行动-点击协战代理人')
    def matrix_click_support_agent(self) -> OperationRoundResult:
        """在矩阵行动页面点击协战代理人。"""
        return self.round_by_find_and_click_area(
            self.last_screenshot,
            '迷失之地-矩阵行动-编队选择',
            '协战代理人',
            success_wait=1,
            retry_wait=1,
        )

    @node_from(from_name='矩阵行动-点击协战代理人')
    @operation_node(name='矩阵行动-等待代理人列表', node_max_retry_times=300)
    def matrix_wait_support_panel(self) -> OperationRoundResult:
        ocr_result_map = self.ctx.ocr.run_ocr(self.last_screenshot)
        if self._find_ocr_text_mr(ocr_result_map, '代理人') is not None:
            return self.round_success('已出现代理人列表')
        return self.round_retry('等待代理人列表', wait=0.1)

    @node_from(from_name='矩阵行动-等待代理人列表')
    @operation_node(name='矩阵行动-选择协战代理人')
    def matrix_select_support_agent(self) -> OperationRoundResult:
        area = self.ctx.screen_loader.get_area('迷失之地-矩阵行动-编队选择', '代理人列表')
        support_team_area = self.ctx.screen_loader.get_area('迷失之地-矩阵行动-编队选择', '协战编队槽')
        support_team_property = self.ctx.screen_loader.get_area('迷失之地-矩阵行动-编队选择', '协战代理人属性')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=area.rect,
        )

        # 找UP代理人, 或者第一个60 (有时候up识别会不成功, up代理人会在第一个位置所以也可以点击第一个60)
        center: Point | None = None
        for ocr_text in ocr_result_list:
            if ocr_text.data.lower() == 'up':
                # up
                center = ocr_text.center
                break
            elif center is None and ocr_text.data.lower() == '60':
                # 第一个60
                center = ocr_text.center

        if center is None:
            return self.round_retry('未找到协战代理人', wait=0.5)
        self.ctx.controller.click(center)

        # 等待画面更新，重新截图OCR
        time.sleep(0.5)
        self.screenshot()
        # 在协战编队槽区域检测是否出现"协战"
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=support_team_area.rect,
        )

        for ocr_text in ocr_result_list:
            if '协战' in ocr_text.data:
                self.ctx.lost_void.challenge_config.clear_artifact_priority_in_battle()
                # 检查协战代理人属性, 并添加到鸣徽选择的第一优先级中
                ocr_result_list_1 = self.ctx.ocr_service.get_ocr_result_list(
                    image=self.last_screenshot,
                    rect=support_team_property.rect,
                )
                for ocr_text_1 in ocr_result_list_1:
                    text = ocr_text_1.data.replace('【', '[')
                    if text[0] == '[':
                        text = text[1:3]
                    self.ctx.lost_void.challenge_config.artifact_priority_in_battle.append(text)
                    log.info('添加协战代理人属性武备至第一优先级: [' + text + ']')
                return self.round_success('已选择协战代理人')

        return self.round_retry('未找到协战', wait=0.5)

    @node_from(from_name='矩阵行动-选择协战代理人')
    @operation_node(name='矩阵行动-开始挑战')
    def matrix_start_challenge(self) -> OperationRoundResult:
        """在矩阵行动页面点击开始挑战。"""
        return self.round_by_find_and_click_area(
            self.last_screenshot,
            '迷失之地-矩阵行动-编队选择',
            '按钮-开始挑战',
            success_wait=1,
            retry_wait=1,
        )

    # ========== 常规副本入口流程节点 ==========

    @node_from(from_name='识别初始画面', status='切换副本画面')
    @node_from(from_name='识别悬赏委托完成进度', status=STATUS_AGAIN)
    @operation_node(name='前往副本画面')
    def goto_mission_screen(self) -> OperationRoundResult:
        return self.round_by_goto_screen(screen_name=f'迷失之地-{self._get_effective_mission_name()}')

    @node_from(from_name='识别初始画面', status='当前副本画面')
    @node_from(from_name='前往副本画面')
    @operation_node(name='副本画面识别')
    def check_for_mission(self) -> OperationRoundResult:
        """
        针对不同的副本类型 进行对应的所需识别
        :return:
        """
        if self._is_purge_hosting_mode():
            return self.round_success('战线肃清托管准备')

        mission_name = self._get_effective_mission_name()

        # 如果是特遣调查 则额外识别当期UP角色
        if mission_name == '特遣调查':
            area = self.ctx.screen_loader.get_area('迷失之地-特遣调查', '区域-代理人头像')
            match_agent_list: list[MatchResult] = match_team_agent_template(self.ctx, self.last_screenshot, area.rect, None)

            # 从左往右排序
            match_agent_list.sort(key=lambda x: x.left_top.x)
            self.priority_agent_list = [x.data for x in match_agent_list]

            display_name: str = ', '.join([i.agent_name for i in self.priority_agent_list])
            log.info(f'当前识别UP代理人列表: [{display_name}]')

            if len(self.priority_agent_list) > 0:
                return self.round_success()
            else:
                return self.round_retry(status='未识别UP代理人', wait=1)
        elif mission_name == '战线肃清':
            return self.round_success('战线肃清选择难度')
        else:
            return self.round_success()

    # ========== 战线肃清难度切换 & 以太活性托管节点（0-9 自动递进） ==========

    @node_from(from_name='副本画面识别', status='战线肃清托管准备')
    @node_from(from_name='副本画面识别', status='战线肃清选择难度')
    @operation_node(name='战线肃清-选择托管难度', node_max_retry_times=15)
    def purge_select_difficulty(self) -> OperationRoundResult:
        if is_reward_modal_open(self.ctx, self.last_screenshot):
            self.ctx.controller.click(POS_REWARD_MODAL_CLOSE)
            return self.round_wait('关闭挑战奖励弹窗', wait=0.8)

        # 特遣调查无难度下拉框，直接进入以太活性进度扫描
        if self._get_effective_mission_name() == '特遣调查':
            self._purge_claimed_map.clear()
            self._purge_scan_phase = 'open'
            self._purge_scan_scrolls = 0
            self._purge_scan_no_change = 0
            log.info('特遣调查托管: 无需切换难度，进入以太活性进度扫描')
            return self.round_success('特遣调查无需切换难度')

        target_diff = self.config.purge_hosting_difficulty
        current_diff = parse_current_difficulty(self.ctx, self.last_screenshot)

        # 检查下拉列表是否已展开
        dropdown_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=RECT_DIFF_LIST,
            crop_first=True,
        )
        dropdown_items: list[tuple[str, MatchResult]] = []
        for mr in dropdown_ocr:
            d = normalize_difficulty_name(mr.data or '')
            if d is not None:
                dropdown_items.append((d, mr))

        if current_diff == target_diff and len(dropdown_items) < 2:
            if not self._is_purge_hosting_mode():
                log.info('战线肃清: 已确认目标难度 [%s]，进入备战流程', target_diff)
                return self.round_success('常规模式已选定难度')
            self._purge_claimed_map.clear()
            self._purge_scan_phase = 'open'
            self._purge_scan_scrolls = 0
            self._purge_scan_no_change = 0
            log.info('战线肃清托管: 已确认目标难度 [%s]', target_diff)
            return self.round_success(f'已选定{target_diff}')

        if len(dropdown_items) >= 2:
            for d, mr in dropdown_items:
                if d == target_diff:
                    self.ctx.controller.click(mr.center)
                    return self.round_retry(f'选择{target_diff}', wait=1)

            # 目标难度不在当前可见下拉项中（例如难度一在上方），滚动列表查找
            visible_indices = [
                PURGE_DIFFICULTY_OPTIONS.index(d)
                for d, _ in dropdown_items
                if d in PURGE_DIFFICULTY_OPTIONS
            ]
            target_idx = (
                PURGE_DIFFICULTY_OPTIONS.index(target_diff)
                if target_diff in PURGE_DIFFICULTY_OPTIONS
                else 4
            )
            if visible_indices and target_idx < min(visible_indices):
                self.ctx.controller.drag_to(start=Point(1690, 170), end=Point(1690, 380), duration=0.4)
            else:
                self.ctx.controller.drag_to(start=Point(1690, 380), end=Point(1690, 170), duration=0.4)
            return self.round_retry(f'滚动难度列表查找{target_diff}', wait=0.8)

        # 展开右上角难度下拉框
        self.ctx.controller.click(RECT_DIFF_BTN.center)
        if current_diff is None:
            return self.round_retry('未识别当前难度，重试展开难度列表', wait=0.8)
        return self.round_wait('展开难度列表', wait=0.8)

    @node_from(from_name='战线肃清-选择托管难度')
    @node_from(from_name='战线肃清-调整以太浓度', status=STATUS_PURGE_RECHECK)
    @operation_node(name='战线肃清-检查以太浓度进度', node_max_retry_times=30)
    def purge_scan_ether_progress(self) -> OperationRoundResult:
        modal_open = is_reward_modal_open(self.ctx, self.last_screenshot)

        if self._purge_scan_phase == 'open':
            if not modal_open:
                self.ctx.controller.click(POS_REWARD_ENTRY)
                return self.round_retry('打开挑战奖励弹窗', wait=0.8)

            frame_map = parse_reward_modal_frame(self.ctx, self.last_screenshot)
            for k, v in frame_map.items():
                self._purge_claimed_map[k] = self._purge_claimed_map.get(k, False) or v

            self._purge_scan_scrolls = 0
            self._purge_scan_no_change = 0
            at_top = (0 in self._purge_claimed_map) or has_reward_modal_top_marker(self.ctx, self.last_screenshot)
            if not at_top:
                self._purge_scan_phase = 'scroll_top'
            else:
                self._purge_scan_phase = 'scan_down'
            return self.round_wait('挑战奖励弹窗已打开', wait=0.3)

        if self._purge_scan_phase == 'scroll_top':
            if not modal_open:
                self._purge_scan_phase = 'open'
                return self.round_retry('挑战奖励弹窗意外关闭，重新打开', wait=0.8)

            frame_map = parse_reward_modal_frame(self.ctx, self.last_screenshot)
            for k, v in frame_map.items():
                self._purge_claimed_map[k] = self._purge_claimed_map.get(k, False) or v

            at_top = (0 in self._purge_claimed_map) or has_reward_modal_top_marker(self.ctx, self.last_screenshot)
            if at_top or self._purge_scan_scrolls >= 2:
                self._purge_scan_phase = 'scan_down'
                self._purge_scan_scrolls = 0
                self._purge_scan_no_change = 0
                return self.round_wait('到达挑战奖励顶部，开始向下扫描', wait=0.3)

            self.ctx.controller.drag_to(start=Point(960, 440), end=Point(960, 780), duration=0.4)
            self._purge_scan_scrolls += 1
            return self.round_wait('向上滚动检查首次通关奖励', wait=0.6)

        if self._purge_scan_phase == 'scan_down':
            if not modal_open:
                self._purge_scan_phase = 'open'
                return self.round_retry('挑战奖励弹窗意外关闭，重新打开', wait=0.8)

            frame_map = parse_reward_modal_frame(self.ctx, self.last_screenshot)
            before_keys = set(self._purge_claimed_map.keys())
            for k, v in frame_map.items():
                self._purge_claimed_map[k] = self._purge_claimed_map.get(k, False) or v
            after_keys = set(self._purge_claimed_map.keys())

            if after_keys == before_keys:
                self._purge_scan_no_change += 1
            else:
                self._purge_scan_no_change = 0

            # 已从顶部顺序扫描，一旦发现首个 0-9 内未领取且未跳过、未达尝试上限的浓度即可提前结束扫描
            exhausted_levels = {
                lvl
                for lvl, cnt in self._purge_attempt_counts.items()
                if cnt >= self.PURGE_HOSTING_MAX_ATTEMPTS
            }
            early_target = choose_next_ether_activity(
                self._purge_claimed_map,
                max_target=PURGE_HOSTING_MAX_ETHER,
                skipped_levels=self._purge_skipped_levels | exhausted_levels,
            )
            all_0_9_seen = all(lvl in self._purge_claimed_map for lvl in range(1, PURGE_HOSTING_MAX_ETHER + 1))

            if (early_target is not None
                    or all_0_9_seen
                    or self._purge_scan_no_change >= 2
                    or self._purge_scan_scrolls >= 7):
                self._purge_scan_phase = 'close'
                return self.round_wait('挑战奖励扫描完成，关闭弹窗', wait=0.2)

            self.ctx.controller.drag_to(start=Point(960, 760), end=Point(960, 440), duration=0.4)
            self._purge_scan_scrolls += 1
            return self.round_wait('向下滚动扫描以太活性奖励', wait=0.6)

        # phase == 'close'
        if modal_open:
            self.ctx.controller.click(POS_REWARD_MODAL_CLOSE)
            return self.round_wait('关闭挑战奖励弹窗', wait=0.6)

        if not self._purge_claimed_map:
            self._purge_scan_phase = 'open'
            return self.round_retry('未解析到任何挑战奖励条目，重新扫描', wait=0.8)

        while True:
            next_lvl = choose_next_ether_activity(
                self._purge_claimed_map,
                max_target=PURGE_HOSTING_MAX_ETHER,
                skipped_levels=self._purge_skipped_levels,
            )
            if next_lvl is None:
                break
            attempts = self._purge_attempt_counts.get(next_lvl, 0)
            if attempts >= self.PURGE_HOSTING_MAX_ATTEMPTS:
                log.warning(
                    '战线肃清托管: 以太浓度 %d 已尝试 %d 次仍未完成首通，跳过该浓度',
                    next_lvl, attempts,
                )
                self._purge_skipped_levels.add(next_lvl)
                continue
            break

        summary = ', '.join(
            f'{lvl}:{"已通" if claimed else "未通"}'
            for lvl, claimed in sorted(self._purge_claimed_map.items())
            if lvl <= PURGE_HOSTING_MAX_ETHER
        )
        log.info(
            '以太活性托管进度 [%s]: {%s} -> 下一目标以太活性=%s',
            self._get_hosting_label(), summary, next_lvl,
        )

        if next_lvl is None:
            missing_levels = [
                lvl for lvl in range(1, PURGE_HOSTING_MAX_ETHER + 1)
                if lvl not in self._purge_claimed_map
            ]
            if missing_levels:
                log.warning(
                    '以太活性托管 [%s]: 仍有档位未观测 (%s)，重新扫描确认',
                    self._get_hosting_label(),
                    missing_levels,
                )
                self._purge_scan_phase = 'open'
                self._purge_scan_scrolls = 0
                self._purge_scan_no_change = 0
                return self.round_retry('挑战奖励扫描不完整，重新扫描', wait=0.8)
            if self._purge_skipped_levels:
                log.warning(
                    '以太活性托管结束：[%s] 剩余未通活性均已跳过或不可达 (%s)',
                    self._get_hosting_label(),
                    sorted(self._purge_skipped_levels),
                )
            else:
                log.info(
                    '以太活性托管完成：[%s] 0-%d 以太活性已全部通关！',
                    self._get_hosting_label(),
                    PURGE_HOSTING_MAX_ETHER,
                )
            return self.round_success(LostVoidApp.STATUS_PURGE_HOSTING_DONE)

        self._purge_target_ether = next_lvl
        self._purge_attempt_counts[next_lvl] = self._purge_attempt_counts.get(next_lvl, 0) + 1
        self._purge_adjust_scrolls = 0
        log.info(
            '战线肃清托管选择以太浓度 [%d] (第 %d 次尝试)',
            next_lvl, self._purge_attempt_counts[next_lvl],
        )
        return self.round_success(f'目标以太浓度-{next_lvl}')

    @node_from(from_name='战线肃清-检查以太浓度进度')
    @operation_node(name='战线肃清-调整以太浓度', node_max_retry_times=30, timeout_seconds=90)
    def purge_set_ether_activity(self) -> OperationRoundResult:
        target = self._purge_target_ether if self._purge_target_ether is not None else 0
        ether_info = parse_ether_activity_bar(self.ctx, self.last_screenshot)
        if ether_info is None:
            if target == 0:
                log.info('战线肃清托管: 当前难度无以太活性栏，直接以默认浓度 0 开始挑战')
                return self.round_success('无以太活性栏直接开始')
            return self.round_retry('未识别到以太活性栏', wait=0.8)

        cur_ether, max_ether = ether_info
        effective_target = min(target, max_ether)
        expanded = is_ether_panel_expanded(self.ctx, self.last_screenshot)

        if cur_ether == effective_target:
            if expanded:
                self.ctx.controller.click(POS_ETHER_TOGGLE)
                return self.round_wait('收起以太活性面板以选择周期增益', wait=0.8)
            log.info('战线肃清托管: 以太浓度已调整为 %d/%d，进入备战流程', cur_ether, max_ether)
            return self.round_success(f'以太浓度就绪-{cur_ether}')

        if not expanded:
            self.ctx.controller.click(POS_ETHER_TOGGLE)
            return self.round_wait('展开以太活性词条面板', wait=0.8)

        toggles = detect_ether_modifier_toggles(self.last_screenshot)
        prev_ether = getattr(self, '_purge_last_observed_ether', None)
        self._purge_last_observed_ether = cur_ether
        made_progress = prev_ether is None or prev_ether != cur_ether
        if cur_ether < effective_target:
            for t in toggles:
                if not t.enabled:
                    self.ctx.controller.click(t.center)
                    self._purge_adjust_scrolls = 0
                    if made_progress:
                        return self.round_wait(f'勾选以太词条 ({cur_ether}->{effective_target})', wait=0.6)
                    return self.round_retry(f'勾选以太词条无变化重试 ({cur_ether}->{effective_target})', wait=0.6)
        else:
            for t in reversed(toggles):
                if t.enabled:
                    self.ctx.controller.click(t.center)
                    self._purge_adjust_scrolls = 0
                    if made_progress:
                        return self.round_wait(f'取消以太词条 ({cur_ether}->{effective_target})', wait=0.6)
                    return self.round_retry(f'取消以太词条无变化重试 ({cur_ether}->{effective_target})', wait=0.6)

        # 当前可见区域没有可操作的目标词条，滚动列表继续查找
        if self._purge_adjust_scrolls >= 8:
            log.warning(
                '战线肃清托管: 遍历词条列表后仍无法将以太浓度从 %d 调至 %d（可能尚未解锁），跳过该浓度',
                cur_ether, effective_target,
            )
            self._purge_skipped_levels.add(target)
            if expanded:
                self.ctx.controller.click(POS_ETHER_TOGGLE)
            self._purge_claimed_map.clear()
            self._purge_scan_phase = 'open'
            self._purge_scan_scrolls = 0
            self._purge_scan_no_change = 0
            return self.round_success(LostVoidApp.STATUS_PURGE_RECHECK, wait=0.8)

        if self._purge_adjust_scrolls < 4:
            self.ctx.controller.drag_to(start=Point(1400, 720), end=Point(1400, 400), duration=0.45)
        else:
            self.ctx.controller.drag_to(start=Point(1400, 400), end=Point(1400, 720), duration=0.45)
        self._purge_adjust_scrolls += 1
        return self.round_retry(f'滚动以太词条列表 ({cur_ether}/{effective_target})', wait=0.6)

    def _reset_run_priority_state(self) -> None:
        """每局开始/结束后清空局内动态优先级与战斗组优先级，避免跨局残留干扰武备追新。"""
        self.ctx.lost_void.priority_updated = False
        self.ctx.lost_void.dynamic_priority_list.clear()
        self.ctx.lost_void.dynamic_abandon_list.clear()
        if self.ctx.lost_void.challenge_config is not None:
            self.ctx.lost_void.challenge_config.clear_artifact_priority_in_battle()

    @staticmethod
    def _strategy_card_click_pos(circle_x: int, circle_y: int) -> Point | None:
        """
        将调查战略卡片右上角的等级/无等级圆圈坐标转换为卡片正文中心坐标。
        过滤掉屏幕边缘被截断的卡片及右上角杂点，避免点在卡片边缘未能切换战略。
        """
        if not (260 <= circle_x <= 1850 and 240 <= circle_y <= 360):
            return None
        return Point(max(120, circle_x - 120), min(680, circle_y + 160))

    def _ocr_strategy_card_title(self, circle_x: int, circle_y: int) -> str:
        """读取指定圆圈所属调查战略卡片的标题文本，便于日志排查。"""
        h, w = self.last_screenshot.shape[:2]
        rect = Rect(
            max(0, circle_x - 270),
            max(0, circle_y + 110),
            min(w, circle_x - 10),
            min(h, circle_y + 230),
        )
        ocr_list = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=rect,
            crop_first=True,
        )
        for item in ocr_list:
            if item.data and '战略' in item.data:
                return item.data.strip()
        return ' '.join(item.data.strip() for item in ocr_list if item.data).strip() or '未知战略'

    @node_from(from_name='副本画面识别')
    @node_from(from_name='战线肃清-选择托管难度', status='常规模式已选定难度')
    @node_from(from_name='战线肃清-调整以太浓度')
    @operation_node(name='打开调查战略列表')
    def open_strategy_list(self) -> OperationRoundResult:
        self._reset_run_priority_state()
        return self.round_by_click_area('迷失之地-战线肃清', '按钮-调查战略',
                                        success_wait=1, retry_wait=1)

    @node_from(from_name='识别初始画面', status='调查战略选择')
    @node_from(from_name='打开调查战略列表')
    @operation_node(name='选择调查战略')
    def choose_strategy(self) -> OperationRoundResult:
        current_screen_name = self.check_and_update_current_screen(
            self.last_screenshot, screen_name_list=['迷失之地-战线肃清', '迷失之地-特遣调查']
        )
        if current_screen_name is not None:
            return self.round_success(current_screen_name)

        # [DEBUG] 打印关键决策参数
        config = self.ctx.lost_void.challenge_config
        log.debug(f"【决策检查】 追新模式: {config.chase_new_mode}, "
                  f"当前挑战配置: {config.module_name}, "
                  f"预设调查战略: {config.investigation_strategy}")

        # 追新模式逻辑
        if config.chase_new_mode:
            return self._choose_strategy_by_chase_new_mode()
        # 原有逻辑
        else:
            return self._choose_strategy_by_ocr()

    def _choose_strategy_by_chase_new_mode(self) -> OperationRoundResult:
        """
        追新模式下的选择逻辑
        """
        # 优先寻找无等级战略（点击卡片正文中心而非右上角边缘小圆圈）
        log.debug("【追新模式】 开始执行无等级圈圈流水线分析...")
        no_level_context = self.ctx.cv_service.run_pipeline('调查战略无等级圈圈', self.last_screenshot)
        if no_level_context.is_success and no_level_context.contours:
            offset_x, offset_y = no_level_context.crop_offset
            for target_contour in no_level_context.contours:
                M = cv2.moments(target_contour)
                if M["m00"] == 0:
                    continue
                circle_x = int(M["m10"] / M["m00"]) + offset_x
                circle_y = int(M["m01"] / M["m00"]) + offset_y
                click_pos = self._strategy_card_click_pos(circle_x, circle_y)
                if click_pos is None:
                    continue
                card_title = self._ocr_strategy_card_title(circle_x, circle_y)
                log.info(
                    '【追新模式】找到无等级战略 [%s]，点击卡片正文坐标 %s (圆圈坐标=(%d, %d))',
                    card_title, click_pos, circle_x, circle_y,
                )
                self.ctx.controller.click(click_pos)
                time.sleep(1)
                return self._click_confirm_after_strategy_chosen()

        log.debug("【追新模式】 未找到无等级战略，使用原有逻辑...")

        swipe_attempts = 0
        MAX_SWIPES = 3

        while swipe_attempts < MAX_SWIPES:
            log.debug("【追新模式】 开始执行CV流水线分析...")
            frame_context = self.ctx.cv_service.run_pipeline('调查战略等级圈圈', self.last_screenshot)
            digit_context = self.ctx.cv_service.run_pipeline('调查战略等级分析', self.last_screenshot)

            if not frame_context.is_success or not frame_context.contours:
                log.debug("【追新模式】 未找到任何战略外框，执行滑动...")
                self._swipe_strategy_list()
                swipe_attempts += 1
                continue

            offset_x, offset_y = frame_context.crop_offset
            target_circle: tuple[int, int] | None = None
            log.debug(f"【追新模式】 找到 {len(frame_context.contours)} 个战略外框，"
                      f"{len(digit_context.contours) if digit_context.is_success and digit_context.contours else 0} 个等级数字。开始匹配...")
            for frame_contour in frame_context.contours:
                M_frame = cv2.moments(frame_contour)
                if M_frame["m00"] == 0:
                    continue
                fc_x = int(M_frame["m10"] / M_frame["m00"]) + offset_x
                fc_y = int(M_frame["m01"] / M_frame["m00"]) + offset_y
                if self._strategy_card_click_pos(fc_x, fc_y) is None:
                    continue

                frame_rect = cv2.boundingRect(frame_contour)
                found_digit_contour = None

                if digit_context.is_success and digit_context.contours:
                    for digit_contour in digit_context.contours:
                        M = cv2.moments(digit_contour)
                        if M["m00"] == 0:
                            continue
                        center_x = int(M["m10"] / M["m00"])
                        center_y = int(M["m01"] / M["m00"])

                        if (frame_rect[0] < center_x < frame_rect[0] + frame_rect[2] and
                                frame_rect[1] < center_y < frame_rect[1] + frame_rect[3]):
                            found_digit_contour = digit_contour
                            break

                if found_digit_contour is None:
                    log.debug("【追新模式】 找到一个未满级/无等级目标，准备点击。")
                    target_circle = (fc_x, fc_y)
                    break

            if target_circle is not None:
                circle_x, circle_y = target_circle
                click_pos = self._strategy_card_click_pos(circle_x, circle_y)
                card_title = self._ocr_strategy_card_title(circle_x, circle_y)
                log.info(
                    '【追新模式】找到未满级战略 [%s]，点击卡片正文坐标 %s (圆圈坐标=(%d, %d))',
                    card_title, click_pos, circle_x, circle_y,
                )
                self.ctx.controller.click(click_pos)
                time.sleep(1)
                return self._click_confirm_after_strategy_chosen()

            log.debug("【追新模式】 当前屏幕无可选择目标，执行滑动...")
            self._swipe_strategy_list()
            self.screenshot()
            swipe_attempts += 1

        # 回退逻辑: 选择第一个有效战略卡片
        frame_context = self.ctx.cv_service.run_pipeline('调查战略等级圈圈', self.last_screenshot)
        if frame_context.is_success and frame_context.contours:
            offset_x, offset_y = frame_context.crop_offset
            for target_contour in frame_context.contours:
                M = cv2.moments(target_contour)
                if M["m00"] == 0:
                    continue
                circle_x = int(M["m10"] / M["m00"]) + offset_x
                circle_y = int(M["m01"] / M["m00"]) + offset_y
                click_pos = self._strategy_card_click_pos(circle_x, circle_y)
                if click_pos is None:
                    continue
                card_title = self._ocr_strategy_card_title(circle_x, circle_y)
                log.info(
                    '【追新模式-回退】点击战略 [%s]，坐标 %s (圆圈坐标=(%d, %d))',
                    card_title, click_pos, circle_x, circle_y,
                )
                self.ctx.controller.click(click_pos)
                time.sleep(1)
                return self._click_confirm_after_strategy_chosen()

        return self.round_fail("追新模式失败：未找到任何可选择的调查战略")

    def _swipe_strategy_list(self) -> None:
        """
        滑动调查战略列表
        """
        # 调查战略的详情打开之后鼠标不能在详情处滑, 会滑不动
        start = Point(self.ctx.controller.standard_width // 2, self.ctx.controller.standard_height // 2.5)
        end = start + Point(-800, 0)
        self.ctx.controller.drag_to(start=start, end=end)
        time.sleep(1)

    def _click_confirm_after_strategy_chosen(self) -> OperationRoundResult:
        """
        选择战略后，点击确定按钮
        """
        ocr_result_map = self.ctx.ocr.run_ocr(self.last_screenshot)
        ocr_word_list = list(ocr_result_map.keys())
        idx = str_utils.find_best_match_by_difflib(gt('确定', 'game'), ocr_word_list)
        if idx is None or idx < 0:
            return self.round_retry(status='未识别到确定按钮', wait=1)

        target_pos = ocr_result_map[ocr_word_list[idx]].max.center
        self.ctx.controller.click(target_pos)
        time.sleep(1)

        return self.round_wait(status='确定')

    def _choose_strategy_by_ocr(self) -> OperationRoundResult:
        """
        通过OCR识别选择调查战略
        """
        ocr_result_map = self.ctx.ocr.run_ocr(self.last_screenshot)
        ocr_word_list = list(ocr_result_map.keys())
        target = gt(self.ctx.lost_void.challenge_config.investigation_strategy, 'game')
        idx = str_utils.find_best_match_by_difflib(target, ocr_word_list)

        if idx is None or idx < 0:
            is_after = str_utils.is_target_after_ocr_list(
                target_cn=self.ctx.lost_void.challenge_config.investigation_strategy,
                order_cn_list=[i.strategy_name for i in self.ctx.lost_void.investigation_strategy_list],
                ocr_result_list=ocr_word_list
            )

            start = Point(self.ctx.controller.standard_width // 2, self.ctx.controller.standard_height // 2)
            end = start + Point(800 * (-1 if is_after else 1), 0)
            self.ctx.controller.drag_to(start=start, end=end)
            return self.round_retry(status='未识别到目标调查战略', wait=1)

        target_pos = ocr_result_map[ocr_word_list[idx]].max.center
        self.ctx.controller.click(target_pos)
        time.sleep(1)

        return self._click_confirm_after_strategy_chosen()

    @node_from(from_name='选择调查战略')
    @operation_node(name='选择周期增益')
    def choose_buff(self) -> OperationRoundResult:
        mission_name = self._get_effective_mission_name()
        if mission_name == '特遣调查':
            return self.round_success(status='无需选择')

        if self._is_purge_hosting_mode():
            if has_selected_periodic_buff(self.last_screenshot):
                log.info('战线肃清托管: 周期增益已有默认选中项，保持当前选择')
                return self.round_success(status='保持默认周期增益')
            log.info('战线肃清托管: 未检测到已选周期增益，选择最后一个（第三个）')
            return self.round_by_click_area(
                '迷失之地-战线肃清',
                '周期增益-第三个',
                success_wait=1, retry_wait=1)

        return self.round_by_click_area(
            '迷失之地-战线肃清',
            f'周期增益-{self.ctx.lost_void.challenge_config.period_buff_no}',
            success_wait=1, retry_wait=1)

    @node_from(from_name='选择周期增益')
    @operation_node(name='下一步')
    def click_next(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(screen_name='通用-出战', area_name='按钮-下一步',
                                                 until_find_all=[('通用-出战', '按钮-出战')],
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='识别初始画面', status='出战编队')
    @node_from(from_name='下一步')
    @operation_node(name='检查预备编队')
    def check_predefined_team(self) -> OperationRoundResult:
        """
        根据配置判断是否需要切换编队
        :return:
        """
        self.use_priority_agent = False
        mission_name = self._get_effective_mission_name()
        if mission_name == '特遣调查':
            # 本周第一次挑战 且开启了优先级配队
            if (self.ctx.lost_void.challenge_config.choose_team_by_priority
                    and not self.run_record.complete_task_force_with_up):
                self.ctx.lost_void.predefined_team_idx = self.get_target_team_idx_by_priority()
                if self.ctx.lost_void.predefined_team_idx != -1:
                    self.use_priority_agent = True
                    return self.round_success(status='需选择预备编队')

        # 配置中选择特定编队
        if self.ctx.lost_void.challenge_config.predefined_team_idx != -1:
            self.ctx.lost_void.predefined_team_idx = self.ctx.lost_void.challenge_config.predefined_team_idx
            return self.round_success(status='需选择预备编队')

        return self.round_success(status='无需选择预备编队')

    def get_target_team_idx_by_priority(self) -> int:
        """
        根据当前识别的优先代理人 选择最合适的预备编队
        :return:
        """
        best_match_team_idx: int = self.ctx.lost_void.challenge_config.predefined_team_idx  # 如果都没匹配 使用默认的预备编队
        best_match_agent_cnt: int = 0
        for idx, team in enumerate(self.ctx.team_config.team_list):
            match_agent_cnt: int = 0
            for agent in self.priority_agent_list:
                if agent.agent_id in team.agent_id_list:
                    match_agent_cnt += 1

            if match_agent_cnt > best_match_agent_cnt:
                best_match_team_idx = idx
                best_match_agent_cnt = match_agent_cnt

        return best_match_team_idx

    @node_from(from_name='检查预备编队', status='需选择预备编队')
    @operation_node(name='选择预备编队')
    def choose_predefined_team(self) -> OperationRoundResult:
        op = ChoosePredefinedTeam(self.ctx, target_team_idx_list=[self.ctx.lost_void.predefined_team_idx])
        return self.round_by_op_result(op.execute())

    @node_from(from_name='检查预备编队', status='无需选择预备编队')
    @node_from(from_name='选择预备编队')
    @operation_node(name='出战')
    def deploy(self) -> OperationRoundResult:
        self.next_region_type = LostVoidRegionType.ENTRY
        op = Deploy(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='识别初始画面', status='迷失之地-大世界')
    @node_from(from_name='出战')
    @node_from(from_name='矩阵行动-开始挑战')
    @operation_node(name='加载自动战斗配置')
    def load_auto_op(self) -> OperationRoundResult:
        self.ctx.auto_battle_context.init_auto_op(
            sub_dir='auto_battle',
            op_name=self.ctx.lost_void.get_auto_op_name(),
        )
        return self.round_success()

    @node_from(from_name='加载自动战斗配置')
    @node_from(from_name='层间移动')
    @operation_node(name='层间移动')
    def run_level(self) -> OperationRoundResult:
        log.info(f'推测楼层类型 {self.next_region_type.value.value}')
        op = LostVoidRunLevel(self.ctx, self.next_region_type)
        op_result = op.execute()
        if op_result.success:
            if op_result.status == LostVoidRunLevel.STATUS_NEXT_LEVEL:
                self.ctx.lost_void.had_interacted_ophelia_on_current_level = False
                if op_result.data is not None:
                    self.next_region_type = LostVoidRegionType.from_value(op_result.data)
                else:
                    self.next_region_type = LostVoidRegionType.ENTRY
            elif op_result.status == LostVoidRunLevel.STATUS_COMPLETE:
                self.ctx.lost_void.had_interacted_ophelia_on_current_level = False
                self.next_region_type = LostVoidRegionType.ENTRY

        return self.round_by_op_result(op_result)

    @node_from(from_name='层间移动', status=LostVoidRunLevel.STATUS_COMPLETE)
    @operation_node(name='通关后处理', node_max_retry_times=30)
    def after_complete(self) -> OperationRoundResult:
        if self._is_purge_hosting_mode():
            # 战线肃清通关后可能直接返回战线肃清准备页或迷失之地入口，亦可能弹出首通奖励确认框
            confirm = self.round_by_find_and_click_area(self.last_screenshot, '大世界', '对话框确认')
            if confirm.is_success:
                return self.round_wait(confirm.status, wait=0.8)

            landed = self.check_and_update_current_screen(
                self.last_screenshot,
                screen_name_list=['迷失之地-战线肃清', '迷失之地-特遣调查', '迷失之地-入口-周期', '迷失之地-入口-常规'],
            )
            if landed is not None:
                self._reset_run_priority_state()
                self.run_record.add_complete_times()
                return self.round_success(landed)

        result = self._wait_for_lost_void_entry()
        if not result.is_success:
            return result

        self._reset_run_priority_state()
        self.run_record.add_complete_times()
        if self.use_priority_agent:
            self.run_record.complete_task_force_with_up = True

        return self.round_success()

    def _find_ocr_text_mr(self, ocr_result_map: dict[str, MatchResultList], target_text: str) -> MatchResult | None:
        target = gt(target_text, 'game')
        ocr_word_list = list(ocr_result_map.keys())

        idx = str_utils.find_best_match_by_difflib(target, ocr_word_list, cutoff=0.5)
        if idx is not None and idx >= 0:
            mrl = ocr_result_map[ocr_word_list[idx]]
            if mrl.max is not None:
                return mrl.max

        for ocr_word, mrl in ocr_result_map.items():
            if str_utils.find_by_lcs(target, ocr_word, percent=0.6) and mrl.max is not None:
                return mrl.max

        return None

    @node_from(from_name='识别悬赏委托完成进度', status=STATUS_ENOUGH_TIMES)
    @operation_node(name='打开悬赏委托')
    def open_reward_list(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(screen_name='迷失之地-入口', area_name='按钮-悬赏委托',
                                                 until_not_find_all=[('迷失之地-入口', '按钮-悬赏委托')],
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='打开悬赏委托')
    @node_notify(when=NotifyTiming.CURRENT_DONE)
    @operation_node(name='全部领取', node_max_retry_times=2)
    def claim_all(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(screen_name='迷失之地-入口', area_name='按钮-悬赏委托-全部领取',
                                                 success_wait=1, retry_wait=0.5)

    @node_from(from_name='全部领取')
    @node_from(from_name='全部领取', success=False)
    @node_from(from_name='战线肃清-检查以太浓度进度', status=STATUS_PURGE_HOSTING_DONE)
    @operation_node(name='完成后返回')
    def back_at_last(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.current_app_id = lost_void_const.APP_ID
    ctx.run_context.start_running()
    op = LostVoidApp(ctx, lost_void_debug=True, next_region_type = LostVoidRegionType.FRIENDLY_TALK)
    op.execute()


if __name__ == '__main__':
    __debug()
