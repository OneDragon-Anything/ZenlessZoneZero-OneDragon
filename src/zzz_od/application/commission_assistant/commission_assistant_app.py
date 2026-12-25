import time

from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult
from one_dragon.base.matcher.ocr import ocr_utils
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.context_event_bus import ContextEventItem
from one_dragon.base.operation.one_dragon_context import ContextKeyboardEventEnum
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import (
    OperationRoundResult,
    OperationRoundResultEnum,
)
from one_dragon.utils import cv2_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.commission_assistant import commission_assistant_const
from zzz_od.application.commission_assistant.commission_assistant_config import (
    CommissionAssistantConfig,
    DialogOptionEnum,
    StoryMode,
)
from zzz_od.application.commission_assistant.task_hosting.hdd_hard_sweep import (
    HDD_SWEEP_MAX_ATTEMPTS,
    POS_CHAPTER_BAR,
    POS_CHAPTER_RIGHT_ARROW,
    POS_HARD_PILL,
    POS_NEXT_BTN_FALLBACK,
    POS_TOP_LEFT_BACK,
    find_hdd_story_entry,
    is_chapter_right_arrow_active,
    is_first_chapter_name,
    is_hdd_chapter_hub,
    is_hdd_deploy_screen,
    is_hdd_hard_mode_active,
    is_hdd_non_story_list_screen,
    is_hdd_story_list_screen,
    parse_hdd_chapter_dropdown,
    parse_hdd_current_chapter,
    scan_hdd_hard_missions,
)
from zzz_od.application.commission_assistant.task_hosting.task_hosting_hdd import (
    is_in_hdd_screen,
)
from zzz_od.application.commission_assistant.task_hosting.task_hosting_navigator import (
    TaskHostingNavigator,
)
from zzz_od.application.commission_assistant.task_hosting.task_hosting_photo import (
    TaskHostingPhoto,
)
from zzz_od.application.commission_assistant.task_hosting.task_hosting_time import (
    TaskHostingChangeTime,
    is_time_panel_open,
)
from zzz_od.application.commission_assistant.task_hosting.task_hosting_transport import (
    TaskHostingTransport,
)
from zzz_od.application.commission_assistant.task_hosting.tracking_utils import (
    detect_minimap_guidance,
    detect_overworld_screen,
    detect_tracking_target,
    find_tutorial_action_point,
    is_grayscale_replay_screen,
    is_hdd_terminal_prompt,
    is_interact_btn_active,
    is_photo_target_detected,
    is_same_task_summary,
    is_task_complete_banner,
    read_task_track_info,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.operation.challenge_mission.exit_in_battle import ExitInBattle
from zzz_od.operation.transport import Transport
from zzz_od.operation.wait_normal_world import WaitNormalWorld


class CommissionAssistantApp(ZApplication):

    """委托助手:辅助工具,剧情/委托/钓鱼等画面自动推进。非玩法、无独立消耗。"""

    def __init__(self, ctx: ZContext):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=commission_assistant_const.APP_ID,
            op_name=commission_assistant_const.APP_NAME,
        )
        self.CHOSEN_OPT_HOLD_SEC: float = 0.5  # 点击右侧选项之后的保护时间 (绝区零按钮经常点了没反应而且按钮变透明, 此时即使ocr识别不到这个选项了也要一直逮着选)
        self.CHOSEN_OPT_MAX_SEC: float = 2  # 一个按钮连续存在2s则大概率是误识别
        self.OPTION_CLICK_INTERVAL_MIN: float = 0.1  # 选项的最小点击间隔, 加上pyautogui.click()自带的0.1s就是0.2s

        self.config: CommissionAssistantConfig = self.ctx.run_context.get_config(
            app_id=commission_assistant_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        # self.last_recorded_time: float = self.last_screenshot_time  # 用于性能分析
        self.withered_domain_inited: bool = False  # 空洞初始化标志

        self.run_mode: int = 0  # 0=对话 1=闪避 2=自动战斗

        self.last_dialog_opts: set[str] = set()  # 上一次对话的全部选项

        self.chosen_opt: str | None = None  # 如果一直卡在选择选项, 记录选择的对话选项历史记录
        self.chosen_opt_last_time: float = 0  # 上一次点击选项的时间

        self.fishing_btn_pressed: str | None = None  # 钓鱼在按下的按键
        self.fishing_done: bool = False  # 钓鱼是否结束 通常是比赛类 最后会有挑战结果显示
        self.main_story_click_time: float = 0.  # 跳过主线时, 添加一个标记 点击菜单后的5s内没有跳过确认按钮出现则不处理对话框和黑框
        self.option_click_interval_min = max(self.OPTION_CLICK_INTERVAL_MIN,
                                             self.config.dialog_click_interval)  # 选项的最小点击间隔(需要等待点击动画结束)
        self.dialog_clicked: bool = False  # 有些对话框内容为'......', ocr不识别, 故引进这个参数, 使得结束对话框点击之后的3次识别不到任何内容时也点击屏幕

        # 任务托管模式运行时状态
        self._hosting_in_battle: bool = False
        self._hosting_empty_track_rounds: int = 0
        self._hosting_saw_complete_banner: bool = False
        self._hosting_last_track_summary: str = ''
        self._hosting_last_track_lines: list[str] = []
        self._hosting_hdd_mission_selected: bool = False
        self._hosting_pending_time_period: str | None = None
        self._hosting_time_change_attempts: int = 0
        self._hosting_photo_attempts: int = 0
        self._hosting_v_locate_done: bool = False
        self._hosting_just_teleported: bool = False
        self._hosting_secondary_ui_rounds: int = 0
        self._hosting_tutorial_tip_rounds: int = 0
        self._hosting_black_screen_rounds: int = 0
        self._hosting_transport_attempts: int = 0
        self._hosting_need_transport: bool = False
        self._hosting_prefer_v_key: bool = True
        self._hosting_prefer_inter_knot: bool = False
        self._hosting_pending_area: str | None = None
        self._hosting_pending_tp: str | None = None
        self._hosting_allow_battle_zone_move: bool = False
        self._hosting_battle_not_in_frames: int = 0
        self._hosting_consecutive_interact_count: int = 0
        self._hosting_same_track_interact_count: int = 0
        self._hosting_stuck_rounds: int = 0

        # HDD 剧情困难委托扫荡状态
        self._hdd_started_from_ch1: bool = False
        self._hdd_current_chapter: str = ''
        self._hdd_current_mission: str = ''
        self._hdd_finished_chapters: set[str] = set()
        self._hdd_cleared_missions: set[tuple[str, str]] = set()
        self._hdd_skipped_missions: set[tuple[str, str]] = set()
        self._hdd_attempt_counts: dict[tuple[str, str], int] = {}
        self._hdd_scroll_count: int = 0
        self._hdd_scroll_no_change: int = 0
        self._hdd_last_visible_names: tuple[str, ...] = ()
        self._hdd_chapter_advance_retries: int = 0
        self._hdd_chapter_dropdown_scrolls: int = 0
        self._hdd_in_mission: bool = False
        self._hdd_deploy_clicked: bool = False
        self._hdd_deploy_no_btn_streak: int = 0
        self._hdd_interact_streak: int = 0
        self._hdd_nav_fail_streak: int = 0
        self._hdd_black_screen_rounds: int = 0
        self._hdd_ever_entered_hdd: bool = False
        self._hdd_tp_done: bool = False

    def _is_hdd_hard_sweep_mode(self) -> bool:
        return bool(self.config.hdd_hard_sweep_mode)

    def _is_task_hosting_mode(self) -> bool:
        return bool(self.config.task_hosting_mode) and not self._is_hdd_hard_sweep_mode()

    def handle_init(self):
        self._listen_btn()
        self._reset_task_hosting_state()

    def _reset_task_hosting_state(self) -> None:
        """每次启动时重置任务托管运行时状态，支持重复执行。"""
        self._hosting_in_battle = False
        self._hosting_empty_track_rounds = 0
        self._hosting_saw_complete_banner = False
        self._hosting_last_track_summary = ''
        self._hosting_last_track_lines = []
        self._hosting_hdd_mission_selected = False
        self._hosting_pending_time_period = None
        self._hosting_time_change_attempts = 0
        self._hosting_photo_attempts = 0
        self._hosting_v_locate_done = False
        self._hosting_just_teleported = False
        self._hosting_secondary_ui_rounds = 0
        self._hosting_tutorial_tip_rounds = 0
        self._hosting_black_screen_rounds = 0
        self._hosting_transport_attempts = 0
        self._hosting_need_transport = False
        self._hosting_prefer_v_key = True
        self._hosting_prefer_inter_knot = False
        self._hosting_pending_area = None
        self._hosting_pending_tp = None
        self._hosting_allow_battle_zone_move = False
        self._hosting_battle_not_in_frames = 0
        self._hosting_consecutive_interact_count = 0
        self._hosting_same_track_interact_count = 0

        self._hdd_started_from_ch1 = False
        self._hdd_current_chapter = ''
        self._hdd_current_mission = ''
        self._hdd_finished_chapters.clear()
        self._hdd_cleared_missions.clear()
        self._hdd_skipped_missions.clear()
        self._hdd_attempt_counts.clear()
        self._hdd_scroll_count = 0
        self._hdd_scroll_no_change = 0
        self._hdd_last_visible_names = ()
        self._hdd_chapter_advance_retries = 0
        self._hdd_chapter_dropdown_scrolls = 0
        self._hdd_in_mission = False
        self._hdd_deploy_clicked = False
        self._hdd_deploy_no_btn_streak = 0
        self._hdd_interact_streak = 0
        self._hdd_nav_fail_streak = 0
        self._hdd_black_screen_rounds = 0
        self._hdd_ever_entered_hdd = False
        self._hdd_tp_done = False
        self._hdd_timer_unrecognized_streak = 0
        self._hdd_empty_list_streak = 0
        self._hdd_battle_bg_paused_at: float | None = None

    def _unlisten_btn(self) -> None:
        self.ctx.unlisten_event(ContextKeyboardEventEnum.PRESS.value, self._on_key_press)

    def _listen_btn(self) -> None:
        self.ctx.listen_event(ContextKeyboardEventEnum.PRESS.value, self._on_key_press)

    def _on_key_press(self, event: ContextEventItem):
        if not self.ctx.run_context.is_context_running:
            return
        key = event.data
        if key == self.config.dodge_switch:
            if self.run_mode == 0:
                self.run_mode = 1
            else:  # 防止并发有问题导致值错乱 最后兜底成初始值
                self.run_mode = 0
        elif key == self.config.auto_battle_switch:
            if self.run_mode == 0:
                self.run_mode = 2
            else:  # 防止并发有问题导致值错乱 最后兜底成初始值
                self.run_mode = 0

    def _need_pause_in_background(self) -> bool:
        return self.config.pause_in_background and not self.ctx.controller.game_win.is_win_active

    @node_from(from_name='委托助手')
    @node_from(from_name='自动战斗模式')
    @node_from(from_name='剧情模式')
    @node_from(from_name='未知画面')
    @node_from(from_name='钓鱼')
    @node_from(from_name='钓鱼', success=False)
    @operation_node(name='委托助手', is_start_node=True)
    def dialog_mode(self) -> OperationRoundResult:
        if self._need_pause_in_background():
            return self.round_wait('等待游戏切换至前台', wait=1)

        if self.run_mode in [1, 2]:
            self._load_auto_op()
            return self.round_success('自动战斗模式')

        if self._is_hdd_hard_sweep_mode():
            return self.round_success('HDD困难扫荡分派', wait=0.0)

        if self._is_task_hosting_mode():
            return self.round_success('任务托管分派', wait=0.0)

        result = self.round_by_find_and_click_area(self.screenshot(), '委托助手', '对话框确认', pre_delay=0)
        if result.is_success:
            # 一些对话时出现确认
            return self.round_wait(result.status, wait=0.1)

        # start = datetime.now()

        # 邀约同行移动时 下面的current_screen会识别不到
        result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')
        if result.is_success:
            return self.round_wait(status='战斗画面-按键-交互', wait=1)

        current_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if current_screen is not None:
            return self.round_wait(status=current_screen, wait=1)

        # 判断二级菜单
        result = self.round_by_find_area(self.last_screenshot, '委托助手', '左上角返回')
        if result.is_success:
            return self.round_wait('处于二级界面, 等待用户操作', wait=1)

        # 判断是否在空洞中
        result = hollow_event_utils.check_in_hollow(self.ctx, self.last_screenshot)
        if result is not None:
            result = self._handle_hollow(self.last_screenshot_time)
            return self.round_wait(result.status, wait=0.5)

        # 判断是否空洞内完成
        result = self.round_by_find_and_click_area(self.last_screenshot, '零号空洞-事件', '通关-完成', pre_delay=0)
        if result.is_success:
            return self.round_wait(result.status, wait=1)

        # elapsed = timedelta.total_seconds(datetime.now() - start)
        # log.debug('判断游戏模式耗时: ' + str(elapsed))

        # 剧情模式 以及一些检测优先级在剧情模式之后的界面
        return self.round_success('检测剧情模式')

    def _do_dialog_click(self, check_center_words: bool = True) -> OperationRoundResult:
        """
        普通的对话点击：选项、对话框标题/中间区域
        """
        if self._click_dialog_options(self.last_screenshot, '右侧选项区域',
                                      color_range=[[240, 240, 240], [255, 255, 255]]):
            return self.round_wait(status='点击右方选项', wait=self.option_click_interval_min)

        center_area = self.ctx.screen_loader.get_area('委托助手', '中间选项区域')
        if not check_center_words:
            # 不检查中间的字, 但是识别中间区域是否为黑屏, 黑屏就点. 适用于跳过剧情
            # 这种检测方式不会在中间为花色区域时抢鼠标导致需要暂停才能手动与游戏交互
            center_image, _ = cv2_utils.crop_image(self.last_screenshot, center_area.rect)
            if not cv2_utils.is_colorful(center_image, saturation_threshold=1, color_ratio_threshold=0.01):
                self.ctx.controller.click(press_time=0.001)
                return self.round_wait(status='黑屏点击', wait=self.config.dialog_click_interval)
        elif self._click_dialog_options(self.last_screenshot, '中间选项区域',
                                        color_range=[[240, 240, 240], [255, 255, 255]]):
            # 中间有白色的字, 一般是主线的中间选项
            return self.round_wait(status='点击中间选项', wait=self.option_click_interval_min)

        # 对话框检测和处理 (右上角有主线标志且识别不到对话框内容时大概率是对话框出现'......'了)
        with_dialog = self._check_dialog(self.last_screenshot)
        if with_dialog or (
                self.check_main_story() and self.config.story_mode != StoryMode.SKIP.value.value):
            # 因为前面的检测也需要时间, 所以这里的点击需要尽可能快, 不然跳过效果在视觉上就慢了
            self.ctx.controller.click(press_time=0.001)
            self.dialog_clicked = True
            return self.round_wait(status='对话中点击', wait=self.config.dialog_click_interval)

        # 对话框替换期间或者对话内容为 '......' 时是无法识别出内容的
        # 如果前几帧识别到对话框则需要继续点击屏幕, 但是不能一直点, 所以这里是retry
        if self.dialog_clicked:
            self.ctx.controller.click(press_time=0.001)
            return self.round_retry(status='点击未知画面 (对话后)', wait=0.2)
        else:
            return self.round_retry(status='未知画面', wait=0.2)

    def _check_dialog(self, screen: MatLike) -> bool:
        """
        识别当前是否有对话
        """
        # 对话框标题有可能不存在可还行 (旁白)
        # 对话框内容不为黑白配色, 不是对话
        area = self.ctx.screen_loader.get_area('委托助手', '对话框内容')
        if not cv2_utils.is_in_gray_mask(screen, rect=area.rect):
            return False

        # 检测对话框中的中文 (字刚蹦出来的时候是灰色所以不能加rgb颜色蒙版)
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect
        )
        for ocr_result in ocr_result_list:
            if str_utils.with_chinese(ocr_result.data):
                return True
        return False

    def _click_dialog_options(self, screen: MatLike, area_name: str,
                              color_range: list[list[int]] | None = None) -> bool:
        """
        点击对话选项
        """
        area = self.ctx.screen_loader.get_area('委托助手', area_name)
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
            color_range=color_range
        )
        if len(ocr_result_list) == 0:
            return False

        now: float = time.time()
        if now < self.CHOSEN_OPT_HOLD_SEC + self.chosen_opt_last_time:
            # 点击按钮的保护时间
            self.ctx.controller.click()
            return True

        to_click: Point | None = None
        to_choose_opt: str | None = None

        for mr in ocr_result_list:
            opt_point = mr.center
            if self.chosen_opt_last_time > 0 \
                    and now - self.chosen_opt_last_time > self.CHOSEN_OPT_MAX_SEC + self.option_click_interval_min \
                    and mr.data == self.chosen_opt \
                    and self.check_same_opts(set([i.data for i in ocr_result_list])):
                # 忽略一直选择但是仍然存在的选项
                continue

            if self.config.dialog_option == DialogOptionEnum.LAST.value.value:
                if to_click is None or opt_point.y > to_click.y:  # 最后一个选项 找y轴最大的
                    to_click = opt_point
                    to_choose_opt = mr.data
            else:
                if to_click is None or opt_point.y < to_click.y:  # 第一个选项 找y轴最小的
                    to_click = opt_point
                    to_choose_opt = mr.data

        if to_click is None:
            return False
        if self.chosen_opt_last_time == 0:
            self.chosen_opt_last_time = now
        self.chosen_opt = to_choose_opt
        self.ctx.controller.click(to_click)
        return True

    def check_same_opts(self, ocr_results: set[str]) -> bool:
        """
        @param ocr_results: 本次对话选项
        @return: 判断跟上一次对话选项是否完全一致
        """
        is_same: bool = True
        if len(self.last_dialog_opts) != len(ocr_results):
            is_same = False
        else:
            for ocr_result in ocr_results:
                if ocr_result not in self.last_dialog_opts:
                    is_same = False
                    break

        if not is_same:
            self.last_dialog_opts.clear()
            for ocr_result in ocr_results:
                self.last_dialog_opts.add(ocr_result)

        return is_same

    def _handle_hollow(self, screenshot_time: float) -> OperationRoundResult:
        """
        处理在空洞里的情况
        :param screen: 游戏画面
        :param screenshot_time: 截图时间
        """
        # 空洞内不好处理事件
        # return self.round_wait(status='空洞中', wait=1) # Original line, commented out as per previous logic.
        self.ctx.withered_domain.map_service.init_event_yolo()
        if not self.withered_domain_inited:
            self.ctx.withered_domain.init_before_run()
            self.withered_domain_inited = True

        # 判断当前邦布是否存在
        hollow_map = self.ctx.withered_domain.map_service.cal_current_map_by_screen(self.last_screenshot,
                                                                                    screenshot_time)
        if hollow_map is None or hollow_map.contains_entry('当前'):
            return self.round_wait(status='空洞走格子中', wait=1)

        # 处理对话
        return hollow_event_utils.check_event_text_and_run(self, self.last_screenshot, [])

    def check_game_tutorial(self) -> OperationRoundResult:
        """
        判断是否在玩法引导中
        """
        area = self.ctx.screen_loader.get_area('委托助手', '玩法引导')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(image=self.last_screenshot, rect=area.rect)
        for mr in ocr_result_list:
            if mr.data in ['战斗引导', '玩法引导']:
                # 战斗引导不作处理, 等待用户点击
                return self.round_success(mr.data)
        return self.round_fail()

    def check_knock_knock(self) -> OperationRoundResult:
        """
        判断是否在短信中
        返回值:
        wait 表示检测成功, 上游执行 wait 操作
        retry 表示检测失败, 上游会继续检测别的场景
        本函数不返回 success 和 fail
        """
        result = self.round_by_find_area(self.last_screenshot, '委托助手', '标题-短信')
        if not result.is_success:
            return self.round_retry()

        area = self.ctx.screen_loader.get_area('委托助手', '区域-短信-文本框')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(image=self.last_screenshot, rect=area.rect)
        bottom_text: str | None = None  # 最下方的文本
        bottom_mr: MatchResult | None = None  # 找到最下方的文本进行点击
        for mr in ocr_result_list:
            if bottom_mr is None or mr.center.y > bottom_mr.center.y:
                bottom_mr = mr
                bottom_text = mr.data

        if bottom_text is None:
            return self.round_retry()

        if '以上为最新' in bottom_text:
            result = self.round_by_find_and_click_area(self.last_screenshot, '委托助手', '按钮-短信-关闭')
            if result.is_success:
                return self.round_wait(result.status, wait=1)
            else:
                return self.round_retry()
        elif str_utils.find_by_lcs('密友同行', bottom_text, 0.75):
            return self.round_wait('忽略密友同行界面', wait=1)

        self.ctx.controller.click(bottom_mr.center)
        return self.round_wait(bottom_text, wait=0.3)

    @node_from(from_name='委托助手', status='自动战斗模式')
    @node_from(from_name='任务托管分派', status='自动战斗模式')
    @node_from(from_name='HDD困难扫荡-分派', status='自动战斗模式')
    @operation_node(name='自动战斗模式')
    def auto_mode(self) -> OperationRoundResult:
        if self.run_mode == 0:
            self.ctx.auto_battle_context.stop_auto_battle()
            return self.round_success()

        self.ctx.auto_battle_context.check_battle_state(self.last_screenshot, self.last_screenshot_time)

        return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

    def _load_auto_op(self) -> None:
        """
        加载战斗指令
        """
        self.ctx.auto_battle_context.init_auto_op(
            sub_dir='auto_battle' if self.run_mode == 2 else 'dodge',
            op_name=self.config.auto_battle if self.run_mode == 2 else self.config.dodge_config
        )
        self.ctx.auto_battle_context.start_auto_battle()

    def check_fishing(self) -> OperationRoundResult | None:
        """
        判断是否进入钓鱼画面
        - 左上角有返回
        - 出现了抛竿文本
        """
        if self._need_pause_in_background():
            return self.round_wait('等待游戏切换至前台', wait=1)
        result = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-返回')
        if not result.is_success:
            return None

        area = self.ctx.screen_loader.get_area('钓鱼', '指令文本区域')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=area.rect
        )
        ocr_word_list = [i.data for i in ocr_result_list]
        if str_utils.find_best_match_by_difflib(gt('点击按键抛竿', 'game'), ocr_word_list) is None:
            return None

        self.fishing_done = False
        self.ctx.controller.mouse_move(area.left_top)  # 移开鼠标 防止遮挡指令
        return self.round_success('钓鱼', wait=0.1)

    def check_main_story(self) -> bool:
        """
        判断是否进入了剧情模式 右上角有 菜单/跳过/自动
        """
        area = self.ctx.screen_loader.get_area('委托助手', '文本-剧情右上角')
        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(
            image=self.last_screenshot,
            rect=area.rect
        )
        keywords = ['菜单', '跳过', '自动']
        match_word, _ = ocr_utils.match_word_list_by_priority(ocr_result_map, keywords)
        if match_word is not None:
            return True
        return False

    @node_from(from_name='委托助手', status='检测剧情模式')
    @node_from(from_name='任务托管分派', status='检测剧情模式')
    @node_from(from_name='HDD困难扫荡-分派', status='检测剧情模式')
    @operation_node(name='剧情模式', node_max_retry_times=5)
    def story_mode(self) -> OperationRoundResult:
        """
        剧情模式：右上角有 菜单/自动/跳过（点击前后显隐性或位置性会改变）
        """

        if self._need_pause_in_background():
            return self.round_wait('等待游戏切换至前台', wait=1)
        # 如果按快捷键键切换了别的模式, 跳出循环
        if self.run_mode != 0:
            return self.round_success('切换自动对话模式')
        # log.debug('@@@@@@@@@@@@@@循环耗时:%2f', self.last_screenshot_time - self.last_recorded_time)
        # self.last_recorded_time = self.last_screenshot_time

        area = self.ctx.screen_loader.get_area('委托助手', '文本-剧情右上角')

        # 自动播放模式
        if self.config.story_mode == StoryMode.AUTO.value.value:
            # 优先通过模板定位Y轴，再点击中间选项（模板位置点击无反应）
            result = self.round_by_find_and_click_area(self.last_screenshot, '委托助手', '中间选项区域', center_x=True,
                                                       pre_delay=0)
            if result.is_success:
                return self.round_wait('点击中间选项', wait=self.option_click_interval_min)
            # 文本-剧情右上角，里面显示'自动'
            result = self.round_by_ocr(self.last_screenshot, '自动', area=area)
            if result.is_success:
                # 自动播剧情, 1秒检测一次
                return self.round_wait('剧情自动播放中', wait=1)
            # 文本-剧情右上角，里面显示'菜单'
            result = self.round_by_ocr_and_click(self.last_screenshot, '菜单', area=area, pre_delay=0)
            if result.is_success:
                # 点完会有动画, 需要等待动画结束不然白点
                return self.round_wait('尝试展开剧情菜单', wait=1)
            # 文本-剧情右上角，下面显示'菜单'（展开菜单后）
            result = self.round_by_find_and_click_area(self.last_screenshot, '委托助手', '按钮-自动', pre_delay=0)
            if result.is_success:
                return self.round_wait('尝试切换到自动模式', wait=0.1)

        # 跳过剧情模式
        if self.config.story_mode == StoryMode.SKIP.value.value:
            now = time.time()
            # (主线和支线) 识别跳过按钮
            result = self.round_by_ocr_and_click(self.last_screenshot, '跳过', area=area, pre_delay=0, success_wait=0.4,
                                                 color_range=[[240, 240, 240], [255, 255, 255]])
            if result.is_success:
                log.info('节点 委托助手 -> 剧情模式 返回状态点击跳过键')
            else:
                # (主线) 按优先级处理 跳过/菜单/自动, 不识别遮罩后的按钮
                result = self.round_by_ocr_and_click_by_priority(['菜单', '自动'], area=area, pre_delay=0,
                                                                 color_range=[[240, 240, 240], [255, 255, 255]])
                if result.is_success:
                    self.main_story_click_time = now
                    self.chosen_opt_last_time = 0.
                    return self.round_wait(f'点击剧情按钮 {result.status}', wait=0.1)

            # 识别跳过后的确认框
            result = self.round_by_find_and_click_area(self.screenshot(), '委托助手', '对话框确认', pre_delay=0)
            if result.is_success:
                self.chosen_opt_last_time = 0.
                self.main_story_click_time = 0
                return self.round_wait('跳过剧情', wait=0.1)

            # 因为有动画, 点击主线菜单后的5s 不处理对话框和黑屏
            if now - self.main_story_click_time <= 5:
                return self.round_wait('等待跳过键和确认框', wait=0.1)

        # region 容易和剧情模式穿插的界面, 放在剧情模式之后检测
        # HDD 困难委托扫荡模式下，剧情对话结束后若回到战斗/交互/结算/HDD/大世界，立即交回 HDD 扫荡分派
        if self._is_hdd_hard_sweep_mode():
            if is_interact_btn_active(self.ctx, self.last_screenshot):
                return self.round_success('返回HDD扫荡', wait=0.1)
            if (
                self.ctx.auto_battle_context.is_normal_attack_btn_available(self.last_screenshot)
                or self.round_by_find_area(self.last_screenshot, '委托助手', '战斗-菜单').is_success
                or self.round_by_find_area(self.last_screenshot, '战斗画面', '战斗结果-完成').is_success
                or self.round_by_find_area(self.last_screenshot, '战斗画面', '战斗结果-退出').is_success
                or self.round_by_find_area(self.last_screenshot, '战斗画面', '战斗结果-撤退').is_success
                or is_hdd_story_list_screen(self.ctx, self.last_screenshot)
                or is_hdd_chapter_hub(self.ctx, self.last_screenshot)
                or is_hdd_deploy_screen(self.ctx, self.last_screenshot)
                or detect_overworld_screen(self.ctx, self.last_screenshot) is not None
            ):
                return self.round_success('返回HDD扫荡', wait=0.1)

        # 任务托管模式下，若剧情已结束并回到大世界/交互/战斗画面，立即退出剧情模式回托管调度
        if self._is_task_hosting_mode():
            if is_task_complete_banner(self.ctx, self.last_screenshot):
                if not self._hosting_saw_complete_banner:
                    log.info('剧情阶段检测到「委托/任务完成」横幅提示')
                self._hosting_saw_complete_banner = True
            if is_interact_btn_active(self.ctx, self.last_screenshot):
                return self.round_success('返回托管分派', wait=0.1)
            world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
            if world_screen is not None:
                return self.round_success('返回托管分派', wait=0.2)
            if (
                self.ctx.auto_battle_context.is_normal_attack_btn_available(self.last_screenshot)
                or self.round_by_find_area(self.last_screenshot, '委托助手', '战斗-菜单').is_success
            ):
                return self.round_success('返回托管分派', wait=0.1)
            # 对话结束后若直接弹出 HDD / 出战编队界面，立即交回托管分派处理
            if is_in_hdd_screen(self, self.last_screenshot):
                return self.round_success('返回托管分派', wait=0.1)
            for hdd_screen, hdd_area in (
                ('通用-出战', '按钮-下一步'),
                ('通用-出战', '按钮-出战'),
            ):
                if self.round_by_find_area(self.last_screenshot, hdd_screen, hdd_area).is_success:
                    return self.round_success('返回托管分派', wait=0.1)
            if is_time_panel_open(self.ctx, self.last_screenshot):
                return self.round_success('返回托管分派', wait=0.1)

        # 排除二级菜单（任务托管模式下若误进咖啡店/商店等非 HDD 二级界面，自动按返回退出避免卡死）
        result = self.round_by_find_area(self.last_screenshot, '委托助手', '左上角返回')
        if result.is_success:
            if self._is_hdd_hard_sweep_mode():
                return self.round_success('返回HDD扫荡', wait=0.2)
            if self._is_task_hosting_mode():
                self._hosting_secondary_ui_rounds += 1
                if self._hosting_secondary_ui_rounds >= 2:
                    log.info('任务托管检测到误入非 HDD 二级界面（如店铺菜单），自动点击返回退出')
                    self._hosting_secondary_ui_rounds = 0
                    self._hosting_same_track_interact_count += 2
                    back_res = self.round_by_find_and_click_area(
                        self.last_screenshot,
                        '委托助手',
                        '左上角返回',
                        pre_delay=0.1,
                        success_wait=0.8,
                        retry_wait=0.0,
                    )
                    if not back_res.is_success:
                        self.ctx.controller.btn_press('esc', press_time=0.1)
                    return self.round_success('返回托管分派', wait=0.8)
                return self.round_wait('确认是否误入二级界面', wait=0.6)
            return self.round_wait('处于二级界面, 等待用户操作', wait=1)
        self._hosting_secondary_ui_rounds = 0
        # 排除勘域中的对话（正常勘域大世界已在上方 detect_overworld_screen 交回托管分派；
        # 若走到此处仍命中勘域-菜单，说明处于暗屏教程/叠加对话态，不再盲目 ping-pong 回分派）
        if not self._is_task_hosting_mode() and not self._is_hdd_hard_sweep_mode():
            result = self.round_by_find_area(self.last_screenshot, '大世界-勘域', '勘域-菜单')
            if result.is_success:
                return self.round_wait('在勘域中, 不自动点击鼠标', wait=1)
        # 排除主线空洞中的对话
        if not self._is_task_hosting_mode() and not self._is_hdd_hard_sweep_mode():
            result = self.round_by_find_area(self.last_screenshot, '委托助手', '战斗-菜单')
            if result.is_success:
                return self.round_wait('在空洞自由行动场景中, 不自动点击鼠标', wait=1)
        # 判断玩法引导（任务托管 / HDD 扫荡模式下自动翻页/点击右上角红 X 关闭，避免阻塞推进）
        result = self.check_game_tutorial()
        if result.is_success:
            if self._is_task_hosting_mode() or self._is_hdd_hard_sweep_mode():
                pt, action_label = find_tutorial_action_point(self.last_screenshot)
                log.info('检测到「%s」玩法引导弹窗，自动点击 %s (%s)', result.status, action_label, pt)
                self.ctx.controller.click(pt)
                return self.round_wait(action_label, wait=0.6)
            return self.round_wait(result.status, wait=1)
        # 判断短信
        result = self.check_knock_knock()
        if result.result == OperationRoundResultEnum.WAIT:
            return result
        # 判断钓鱼
        result = self.check_fishing()
        if result is not None:
            return result

        # 跳过剧情模式：没有'确认'弹窗，说明这个'跳过'是无反馈的灰按钮
        # 跳过剧情模式：文本-剧情右上角，很多情况下是没有内容可点击的
        # 自动点击模式
        result = self._do_dialog_click(check_center_words=(self.config.story_mode != StoryMode.SKIP.value.value))
        if self._is_hdd_hard_sweep_mode():
            if result.status == '黑屏点击':
                self._hdd_black_screen_rounds += 1
                if self._hdd_black_screen_rounds >= 10:
                    self._hdd_black_screen_rounds = 0
                    return self.round_success('返回HDD扫荡', wait=0.3)
            else:
                self._hdd_black_screen_rounds = 0
        elif self._is_task_hosting_mode():
            if result.status == '黑屏点击':
                self._hosting_black_screen_rounds += 1
                if self._hosting_black_screen_rounds >= 20:
                    self._hosting_black_screen_rounds = 0
                    return self._pause_hosting(
                        status='暗屏或特殊玩法界面无响应，已暂停交由玩家处理',
                        reason='连续 20 次黑屏点击仍未脱离当前画面',
                        reset_stage=False,
                    )
            else:
                self._hosting_black_screen_rounds = 0
        # endregion

        return result

    @node_from(from_name='剧情模式', success=False)
    @operation_node(name='未知画面', screenshot_before_round=False)
    def sleep_after_empty_screen_func(self) -> OperationRoundResult:
        # 及时重置这个标记以免一直点屏幕中间
        self.dialog_clicked = False
        return self.round_success('等待重新检测', wait=self.config.sleep_after_empty_screen)

    @node_from(from_name='剧情模式', status='钓鱼')
    @operation_node('钓鱼', node_max_retry_times=50)  # 约5s没识别到指令就退出
    def on_finishing(self) -> OperationRoundResult:
        # 判断当前指令
        area = self.ctx.screen_loader.get_area('钓鱼', '指令文本区域')
        ocr_result_map = self.ctx.ocr.crop_and_run_ocr(self.last_screenshot, area.rect)
        ocr_result_list = list(ocr_result_map.keys())

        target_command_list = [
            gt('点击按键抛竿', 'game'),
            gt('等待上鱼', 'game'),
            gt('正确时机点击按键上鱼', 'game'),
            gt('连点', 'game'),
            gt('长按', 'game'),
        ]
        command_idx, _ = str_utils.find_most_similar(target_command_list, ocr_result_list)

        if command_idx != 4:  # 松开按键
            if self.fishing_btn_pressed == 'd':
                self.ctx.controller.move_d(release=True)
            elif self.fishing_btn_pressed == 'a':
                self.ctx.controller.move_a(release=True)
            self.fishing_btn_pressed = None

        if command_idx is not None:
            self.fishing_done = False

        if command_idx == 0:  # 点击按键抛竿
            self.ctx.controller.interact(press=True, press_time=0.2)
            return self.round_wait(target_command_list[command_idx], wait=0.1)
        elif command_idx == 1:  # 等待上鱼
            return self.round_wait(target_command_list[command_idx], wait=0.1)
        elif command_idx == 2:  # 正确时机点击按键上鱼
            result = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-时机上鱼')
            if result.is_success:
                self.ctx.controller.interact(press=True, press_time=0.2)
                return self.round_wait(target_command_list[command_idx], wait=0.1)
            else:
                return self.round_wait(target_command_list[command_idx], wait_round_time=0.1)  # 这个要尽快按
        elif command_idx == 3:  # 连点
            power = None
            left = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-左')
            if left.is_success:
                self.ctx.controller.move_a(press=True, press_time=0.05)
                power = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-强力-左')
            else:
                self.ctx.controller.move_d(press=True, press_time=0.05)
                power = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-强力-右')

            if power is not None and power.is_success:
                self.ctx.controller.btn_controller.press(key='space', press_time=0.05)
            return self.round_wait(target_command_list[command_idx], wait_round_time=0.1)  # 这个要尽快按
        elif command_idx == 4:  # 长按
            if self.fishing_btn_pressed is None:
                power = None
                left = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-左')
                if left.is_success:
                    self.fishing_btn_pressed = 'a'
                    self.ctx.controller.move_a(press=True)
                    power = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-强力-左')

                right = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-右')
                if right.is_success:
                    self.fishing_btn_pressed = 'd'
                    self.ctx.controller.move_d(press=True)
                    power = self.round_by_find_area(self.last_screenshot, '钓鱼', '按键-强力-右')

                if power is not None and power.is_success:
                    time.sleep(0.05)  # 稍微等待前面长按 避免按键冲突
                    self.ctx.controller.btn_controller.press(key='space', press_time=0.05)
            return self.round_wait(target_command_list[command_idx], wait_round_time=0.1)

        if command_idx is None:
            result = self.round_by_find_and_click_area(self.last_screenshot, '钓鱼', '按钮-点击空白处关闭')
            if result.is_success:
                return self.round_wait(result.status, wait=0.1)

            result = self.round_by_find_area(self.last_screenshot, '钓鱼', '标题-挑战结果')
            if result.is_success:  # 只判断确定有时候会误判 加上标题
                result = self.round_by_find_and_click_area(self.last_screenshot, '钓鱼', '按钮-确定')
                if result.is_success:
                    self.fishing_done = True
                    return self.round_wait(result.status, wait=0.1)

            if self.fishing_done:
                return self.round_success('钓鱼结束')

            op = WaitNormalWorld(self.ctx, check_once=True)
            result = self.round_by_op_result(op.execute())
            if result.is_success:
                return self.round_success('钓鱼结束')

        return self.round_retry('未识别到指令', wait=0.1)

    # region 任务托管模式核心事件循环

    @node_from(from_name='委托助手', status='任务托管分派')
    @node_from(from_name='剧情模式', status='返回托管分派')
    @node_from(from_name='任务托管-切换时段', status='继续托管')
    @node_from(from_name='任务托管-切换时段', success=False)
    @node_from(from_name='任务托管-拍照', status='继续托管')
    @node_from(from_name='任务托管-拍照', success=False)
    @node_from(from_name='任务托管-自动传送', status='继续托管')
    @node_from(from_name='任务托管-自动传送', success=False)
    @node_from(from_name='任务托管-追踪寻路', status='继续托管')
    @node_from(from_name='任务托管-追踪寻路', success=False)
    @node_from(from_name='任务托管-自动战斗')
    @node_from(from_name='任务托管-战斗异常清理')
    @operation_node(name='任务托管分派')
    def task_hosting_dispatch(self) -> OperationRoundResult:
        """任务托管主调度节点：感知当前游戏态并分发至传送、寻路、交互、对话或自动战斗。"""
        if self._need_pause_in_background():
            return self.round_wait('等待游戏切换至前台', wait=1.0)

        if self.run_mode in [1, 2]:
            self._load_auto_op()
            return self.round_success('自动战斗模式', wait=0.0)

        # 0. 检测屏幕上方的「委托完成 / 任务完成 / 委托达成」横幅并记录完成标记
        if is_task_complete_banner(self.ctx, self.last_screenshot):
            if not self._hosting_saw_complete_banner:
                log.info('任务托管检测到「委托/任务完成」横幅提示')
            self._hosting_saw_complete_banner = True

        # 1. 通用弹窗与明确结算按钮优先处理（排除把 HDD「出战」误匹配为「战斗结果-退出」）
        for screen_name, area_name, wait_sec in (
            ('委托助手', '对话框确认', 0.2),
            ('大世界', '对话框确认', 0.3),
            ('战斗画面', '战斗结果-完成', 1.0),
            ('零号空洞-事件', '通关-完成', 1.0),
            ('画面-通用', '完成', 0.8),
        ):
            res = self.round_by_find_and_click_area(
                self.last_screenshot,
                screen_name,
                area_name,
                pre_delay=0.0,
                success_wait=wait_sec,
                retry_wait=0.0,
            )
            if res.is_success:
                return self.round_wait(status=f'托管点击 {area_name}', wait=wait_sec)

        # 1.5 单按钮居中系统/章节完成弹窗：
        #     - 章节/任务完成奖励弹窗（「已完成」+ 居中「确认」）：先标记完成并点击确认领奖，返回大世界后自动暂停；
        #     - 居中系统提示框（如「传送功能暂时无法使用。」+ 居中「确认」）：直接点击确认关闭。
        center_modal_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=Rect(600, 360, 1320, 770),
            crop_first=True,
        )
        if center_modal_ocr:
            modal_texts = ''.join((item.data or '').strip() for item in center_modal_ocr)
            is_complete_modal = any(
                kw in modal_texts for kw in ('已完成', '任务完成', '委托完成', '委托达成')
            )
            is_alert_modal = any(
                kw in modal_texts for kw in ('无法使用', '无法传送', '暂不可用', '禁止传送')
            )
            if is_complete_modal or is_alert_modal:
                for item in center_modal_ocr:
                    if (
                        (item.data or '').strip() == '确认'
                        and 840 <= item.center.x <= 1080
                        and 560 <= item.center.y <= 765
                    ):
                        if is_complete_modal:
                            log.info('任务托管检测到任务/章节完成领奖弹窗，点击确认领取并准备暂停')
                            self._hosting_saw_complete_banner = True
                            self.ctx.controller.click(item.center)
                            return self.round_wait(status='确认任务完成领奖弹窗', wait=0.8)
                        log.info('任务托管检测到居中系统提示框「%s」，点击居中确认关闭', modal_texts[:24])
                        self.ctx.controller.click(item.center)
                        return self.round_wait(status='关闭居中系统提示框', wait=0.6)

        # 1.6 暗屏高亮玩法提示遮罩（如「点击[屏幕任意处]继续下一步」/「点按右键进入潜行」）：
        #     依次尝试点击屏幕中央 → 原始左键 → 原始右键(dodge) → 空格；若仍未关闭则暂停交由玩家处理，绝不死循环
        tutorial_tip_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=Rect(1260, 20, 1900, 220),
            crop_first=True,
        )
        if tutorial_tip_ocr:
            tip_text = ''.join((item.data or '').strip() for item in tutorial_tip_ocr)
            if any(kw in tip_text for kw in ('屏幕任意处', '继续下一步', '任意位置继续')):
                self._hosting_tutorial_tip_rounds += 1
                if self._hosting_tutorial_tip_rounds == 1:
                    log.info('任务托管检测到暗屏玩法提示「%s」，点击屏幕中央继续', tip_text[:28])
                    self.ctx.controller.click(Point(960, 540))
                    return self.round_wait(status='点击暗屏玩法提示继续', wait=0.6)
                if self._hosting_tutorial_tip_rounds == 2:
                    log.info('暗屏玩法提示未响应普通点击，尝试原始鼠标左键')
                    self.ctx.controller.normal_attack(press=True, press_time=0.12)
                    return self.round_wait(status='左键响应玩法提示', wait=0.6)
                if self._hosting_tutorial_tip_rounds == 3:
                    log.info('暗屏玩法提示尝试右键(闪避/潜行)')
                    self.ctx.controller.dodge(press=True, press_time=0.12)
                    return self.round_wait(status='右键响应玩法提示', wait=0.6)
                if self._hosting_tutorial_tip_rounds == 4:
                    log.info('暗屏玩法提示尝试空格键继续')
                    self.ctx.controller.btn_press('space', press_time=0.12)
                    return self.round_wait(status='空格响应玩法提示', wait=0.6)
                self._hosting_tutorial_tip_rounds = 0
                return self._pause_hosting(
                    status='交互式玩法提示需手动操作，已暂停交由玩家处理',
                    reason=f'暗屏玩法提示「{tip_text[:24]}」连续尝试多种输入后仍未关闭',
                    reset_stage=False,
                )
        self._hosting_tutorial_tip_rounds = 0
        self._hosting_black_screen_rounds = 0

        # 1.7 特殊潜行/小游戏失败重试界面（全屏黑白 REPLAY + 底部居中「继续」）：立即暂停交由玩家手动处理
        if is_grayscale_replay_screen(self.ctx, self.last_screenshot):
            return self._pause_hosting(
                status='检测到潜行/玩法重试界面（REPLAY），已暂停交由玩家处理',
                reason='特殊潜行/玩法关卡触发 REPLAY 重试，交由玩家手动通过',
                reset_stage=False,
            )

        # 2. 大世界探索态：永远最先读取并追踪当前任务（切换时段 → 按 V 呼出地图定位 → 交互/寻路）
        #    避免站在 HDD 终端或路人 NPC 前时，未先追踪当前任务就误按交互键抢跑进 HDD
        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is not None:
            # 若刚检测到「委托完成 / 任务完成」横幅并已返回大世界，直接自动暂停进程
            # （避免游戏自动切换追踪下一个无关主线任务导致误跑）
            if self._hosting_saw_complete_banner:
                return self._pause_hosting(
                    status='任务已完成，已自动暂停',
                    reason='检测到「委托/任务完成」并已返回大世界',
                    reset_stage=True,
                )

            track_info = read_task_track_info(self.ctx, self.last_screenshot)
            if track_info.is_empty:
                self._hosting_empty_track_rounds += 1
                # 连续 3 轮确认无任务追踪，过滤阶段切换瞬间的短暂空窗，确认后自动暂停进程
                if self._hosting_empty_track_rounds >= 3:
                    return self._pause_hosting(
                        status='任务已完成（无追踪目标），已自动暂停',
                        reason='任务追踪栏连续确认已清空，判定当前任务已完成',
                        reset_stage=True,
                    )
                return self.round_wait(
                    status=f'确认任务是否完成 ({self._hosting_empty_track_rounds}/3)',
                    wait=1.0,
                )

            self._hosting_empty_track_rounds = 0
            self._hosting_hdd_mission_selected = False
            if track_info.raw_lines:
                self._hosting_last_track_lines = list(track_info.raw_lines)

            # 任务目标文案变更说明任务已推进到新阶段（使用模糊比对容忍背景招牌 OCR 噪声，防止重复按 V 传送）
            normalized_summary = ''.join(track_info.summary.split())
            if normalized_summary and not is_same_task_summary(
                self._hosting_last_track_summary,
                normalized_summary,
            ):
                log.info('任务托管追踪目标更新: %s (匹配传送: %s / %s, 目标时段: %s)',
                         track_info.summary,
                         track_info.matched_area_name,
                         track_info.matched_tp_name,
                         track_info.target_time_period)
                self._hosting_last_track_summary = normalized_summary
                self._hosting_v_locate_done = False
                self._hosting_just_teleported = False
                self._hosting_transport_attempts = 0
                self._hosting_time_change_attempts = 0
                self._hosting_photo_attempts = 0
                self._hosting_need_transport = False
                self._hosting_prefer_v_key = True
                self._hosting_prefer_inter_knot = False
                self._hosting_consecutive_interact_count = 0
                self._hosting_same_track_interact_count = 0
                self._hosting_stuck_rounds = 0

            # 步骤 0：若任务追踪栏提示需要等待至特定时间段（如“还不到时候，等到上午吧”），优先按 T 切换时段
            if track_info.needs_time_change:
                if self._hosting_time_change_attempts < 2:
                    self._hosting_pending_time_period = track_info.target_time_period
                    return self.round_success('执行切换时段', wait=0.0)
                self._hosting_time_change_attempts = 0
                return self._pause_hosting(
                    status=f'无法自动切换至时段 {track_info.target_time_period}，已暂停交由玩家处理',
                    reason=f'连续 2 次自动切换时段（{track_info.target_time_period}）未生效，疑似卡住',
                    reset_stage=False,
                )

            # 步骤 A：若任务明确要求在 HDD 中操作，暂停托管并交由玩家处理（避免应用接管 HDD 内部行动）
            if track_info.needs_hdd:
                return self._pause_for_hdd_handover(f'当前追踪任务需在 HDD 中操作: {track_info.summary}')

            # 步骤 A2：左下角出现黄色「发现目标」提示（就在拍照目标前），直接按 L 呼出相机并按 F 拍照
            if is_photo_target_detected(self.ctx, self.last_screenshot):
                if self._hosting_photo_attempts < 3:
                    return self.round_success('执行拍照', wait=0.0)
                self._hosting_photo_attempts = 0
                return self._pause_hosting(
                    status='拍照多次未完成，已暂停交由玩家处理',
                    reason='连续 3 次自动拍照后仍提示发现目标，疑似拍照角度受阻',
                    reset_stage=False,
                )

            # 步骤 B：检测到正在追踪的任务后，若目标不在当前小地图内圈且并非主线「行动中」禁传模式，先点按 V 呼出地图传送；
            #         - 主线「行动中」大世界（大世界-剧情）游戏本身禁用传送功能，直接跳过按 V 走小地图寻路；
            #         - 普通/勘域大世界若目标贴在小地图外沿（r>75px）或无星标，优先按 V 快速传送（避免长距离绕行或遇到「禁止通行」空气墙）
            mm_guidance = detect_minimap_guidance(self.last_screenshot)
            if not self._hosting_v_locate_done:
                self._hosting_v_locate_done = True
                if (
                    world_screen != '大世界-剧情'
                    and (mm_guidance is None or mm_guidance.star_distance_px > 75.0)
                ):
                    self._hosting_pending_area = track_info.matched_area_name
                    self._hosting_pending_tp = track_info.matched_tp_name
                    self._hosting_prefer_v_key = True
                    self._hosting_prefer_inter_knot = False
                    return self.round_success('执行自动传送', wait=0.0)

            # 步骤 C：若寻路未找到追踪点或连续脱困超限，按次数回退至地图直传 / 绳网 GO（主线「行动中」禁传态跳过传送）
            if self._hosting_need_transport and self._hosting_transport_attempts < 3:
                self._hosting_need_transport = False
                if world_screen != '大世界-剧情':
                    self._hosting_pending_area = track_info.matched_area_name
                    self._hosting_pending_tp = track_info.matched_tp_name
                    return self.round_success('执行自动传送', wait=0.0)

            # 步骤 D：已完成本阶段定位后，仅在「非刚传送落地」「小地图星标与 3D 距离确认目标在近处」「非 HDD 终端」时才允许交互
            #         防止传送落地站在咖啡店/拉面店门口或跨楼层经过录像店电脑桌时误打开店铺或 HDD 界面
            quest_far_away = mm_guidance is not None and (
                mm_guidance.star_distance_px > 34.0 or mm_guidance.path_dot_count >= 3
            )
            if (
                not self._hosting_just_teleported
                and not quest_far_away
                and is_interact_btn_active(self.ctx, self.last_screenshot)
                and not is_hdd_terminal_prompt(self.ctx, self.last_screenshot)
            ):
                dist_now = detect_tracking_target(self.ctx, self.last_screenshot, use_yolo=False)
                if dist_now is not None and dist_now.distance is not None and dist_now.distance > 5.0:
                    self._hosting_consecutive_interact_count = 0
                elif (
                    self._hosting_consecutive_interact_count < 2
                    and self._hosting_same_track_interact_count < 2
                ):
                    self._hosting_consecutive_interact_count += 1
                    self._hosting_same_track_interact_count += 1
                    self.ctx.controller.interact(press=True, press_time=0.2)
                    return self.round_wait(status='托管触发交互', wait=0.8)
                else:
                    log.info('交互后任务进度未变化，本轮跳过原地交互继续走任务追踪/寻路流程')
            else:
                self._hosting_consecutive_interact_count = 0

            # 步骤 D2：勘域/主线空洞探索区同时支持实时战斗：若普攻按钮亮起且无远距移动目标，转入自动战斗；
            #          若有远距追踪目标则允许边移动边应对遇敌（allow_battle_zone_move=True）
            in_world_combat_capable = (
                world_screen in ('大世界-勘域', '大世界-剧情')
                and self.ctx.auto_battle_context.is_normal_attack_btn_available(self.last_screenshot)
            )
            if in_world_combat_capable:
                has_far_mm = mm_guidance is not None and (
                    mm_guidance.has_path_dots or mm_guidance.star_distance_px > 28.0
                )
                dist_now = detect_tracking_target(self.ctx, self.last_screenshot, use_yolo=False)
                has_far_3d = (
                    dist_now is not None
                    and dist_now.distance is not None
                    and dist_now.distance >= 8.0
                )
                if not has_far_mm and not has_far_3d:
                    return self.round_success('执行自动战斗', wait=0.0)
                self._hosting_allow_battle_zone_move = True
                return self.round_success('执行追踪寻路', wait=0.0)

            self._hosting_allow_battle_zone_move = False
            return self.round_success('执行追踪寻路', wait=0.0)

        # 3. 若滞留在 3D 地图界面，点击左上角返回退出回到大世界（放在 HDD 检测前，防止地名含「街/区」误判）
        if self.round_by_find_area(self.last_screenshot, '3D地图', '按钮-快捷导航').is_success:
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
            return self.round_wait(status='退出滞留的3D地图', wait=0.8)

        # 3.5 处于 HDD 界面：暂不处理 HDD 内部行动，立即暂停进程交由玩家操作（完成后按 F9 恢复）
        if is_in_hdd_screen(self, self.last_screenshot):
            return self._pause_for_hdd_handover('检测到已进入 HDD 界面')

        # 4. 非大世界 / 非 HDD 界面下检查「战斗结果-退出」与点亮态交互按键
        exit_res = self.round_by_find_and_click_area(
            self.last_screenshot,
            '战斗画面',
            '战斗结果-退出',
            pre_delay=0.0,
            success_wait=1.0,
            retry_wait=0.0,
        )
        if exit_res.is_success:
            return self.round_wait(status='托管点击 战斗结果-退出', wait=1.0)

        if is_interact_btn_active(self.ctx, self.last_screenshot):
            if self._hosting_consecutive_interact_count < 2:
                self._hosting_consecutive_interact_count += 1
                self.ctx.controller.interact(press=True, press_time=0.2)
                return self.round_wait(status='托管触发交互', wait=0.8)
        else:
            self._hosting_consecutive_interact_count = 0

        # 5. 处于空洞走格子/空洞事件中，复用既有空洞事件处理逻辑
        hollow_res = hollow_event_utils.check_in_hollow(self.ctx, self.last_screenshot)
        if hollow_res is not None:
            result = self._handle_hollow(self.last_screenshot_time)
            return self.round_wait(result.status, wait=0.5)

        # 6. 战斗或副本自由探索态：有远距追踪标时先寻路，否则进入自动战斗
        in_battle_hud = (
            self.ctx.auto_battle_context.is_normal_attack_btn_available(self.last_screenshot)
            or self.round_by_find_area(self.last_screenshot, '委托助手', '战斗-菜单').is_success
        )
        if in_battle_hud:
            dist_target = detect_tracking_target(self.ctx, self.last_screenshot)
            if (
                dist_target is not None
                and dist_target.distance is not None
                and dist_target.distance >= 8.0
            ):
                self._hosting_allow_battle_zone_move = True
                return self.round_success('执行追踪寻路', wait=0.0)
            return self.round_success('执行自动战斗', wait=0.0)

        # 7. 其余画面（剧情对话 / 选项 / 短信 / 黑屏过渡）交给剧情模式推进
        return self.round_success('检测剧情模式', wait=0.0)

    def _pause_hosting(
        self,
        status: str,
        reason: str,
        reset_stage: bool = False,
    ) -> OperationRoundResult:
        """安全停步/停战并将应用切入暂停态（PAUSE），等待玩家处理或追踪新任务后按热键恢复。"""
        log.info('%s，已自动暂停任务托管（按 %s 可继续）',
                 reason,
                 self.ctx.key_start_running.upper())
        self.ctx.controller.stop_moving_forward()
        if self._hosting_in_battle:
            self._stop_hosting_battle()
        if reset_stage:
            self._hosting_empty_track_rounds = 0
            self._hosting_saw_complete_banner = False
            self._hosting_last_track_summary = ''
            self._hosting_last_track_lines = []
            self._hosting_hdd_mission_selected = False
            self._hosting_v_locate_done = False
            self._hosting_transport_attempts = 0
            self._hosting_time_change_attempts = 0
            self._hosting_photo_attempts = 0
            self._hosting_need_transport = False
            self._hosting_consecutive_interact_count = 0
            self._hosting_same_track_interact_count = 0
            self._hosting_stuck_rounds = 0
        if self.ctx.run_context.is_context_running:
            self.ctx.run_context.switch_context_pause_and_run()
        return self.round_wait(status=status, wait=1.0)

    def _pause_for_hdd_handover(self, reason: str) -> OperationRoundResult:
        """涉及 HDD 内部操作时暂停托管进程并交由玩家手动处理，完成后按开始/继续热键恢复。"""
        return self._pause_hosting(
            status='任务下一步需在HDD操作，已暂停交由玩家处理',
            reason=reason,
            reset_stage=False,
        )

    @node_from(from_name='任务托管分派', status='执行切换时段')
    @operation_node(name='任务托管-切换时段', screenshot_before_round=False)
    def task_hosting_change_time(self) -> OperationRoundResult:
        """按 T 打开时段选择面板并自动切换至任务要求的时间段。"""
        target_period = self._hosting_pending_time_period or '上午'
        self._hosting_pending_time_period = None
        self._hosting_time_change_attempts += 1
        op = TaskHostingChangeTime(
            self.ctx,
            target_period=target_period,
            pause_in_background=self.config.pause_in_background,
        )
        result = op.execute()
        if result.success:
            # 切完时段回到大世界后允许重新触发按 V 定位新阶段任务
            self._hosting_v_locate_done = False
            self._hosting_transport_attempts = 0
        return self.round_success('继续托管', wait=0.5)

    @node_from(from_name='任务托管分派', status='执行拍照')
    @node_from(from_name='任务托管-追踪寻路', status='执行拍照')
    @operation_node(name='任务托管-拍照', screenshot_before_round=False)
    def task_hosting_photo(self) -> OperationRoundResult:
        """点按 L 呼出相机，对任务目标按 F 拍照并自动收尾。"""
        self._hosting_photo_attempts += 1
        op = TaskHostingPhoto(
            self.ctx,
            pause_in_background=self.config.pause_in_background,
        )
        op.execute()
        return self.round_success('继续托管', wait=0.5)

    @node_from(from_name='任务托管分派', status='执行自动传送')
    @operation_node(name='任务托管-自动传送', screenshot_before_round=False)
    def task_hosting_transport(self) -> OperationRoundResult:
        """执行自动定位与传送：优先按 V 呼出任务地图，失败或复查时回退地图直传/绳网 GO。"""
        self._hosting_transport_attempts += 1
        op = TaskHostingTransport(
            self.ctx,
            area_name=self._hosting_pending_area,
            tp_name=self._hosting_pending_tp,
            prefer_v_key=self._hosting_prefer_v_key,
            prefer_inter_knot=self._hosting_prefer_inter_knot,
            pause_in_background=self.config.pause_in_background,
        )
        result = op.execute()
        self._hosting_pending_area = None
        self._hosting_pending_tp = None
        self._hosting_prefer_v_key = True
        self._hosting_prefer_inter_knot = False

        if result.success and result.status == TaskHostingTransport.STATUS_NO_TRACKING:
            return self._pause_hosting(
                status='任务已完成（绳网无追踪目标），已自动暂停',
                reason='绳网界面确认当前无追踪任务，判定当前任务已完成',
                reset_stage=True,
            )

        if result.success and result.status == TaskHostingTransport.STATUS_TRANSPORTED:
            # 刚传送落地时常见站在咖啡店/拉面店等 NPC 面前，标记跳过落地首帧盲交互
            self._hosting_just_teleported = True

        return self.round_success('继续托管', wait=0.5)

    @node_from(from_name='任务托管分派', status='执行追踪寻路')
    @operation_node(name='任务托管-追踪寻路', screenshot_before_round=False)
    def task_hosting_navigate(self) -> OperationRoundResult:
        """根据追踪目标连续移动并触发交互，必要时切换战斗或重新定位传送。"""
        suppress_interact = (
            self._hosting_same_track_interact_count >= 2
            or self._hosting_just_teleported
        )
        self._hosting_just_teleported = False
        op = TaskHostingNavigator(
            self.ctx,
            allow_battle_zone_move=self._hosting_allow_battle_zone_move,
            max_stuck_times=self.config.task_hosting_max_stuck_times,
            suppress_initial_interact=suppress_interact,
            pause_in_background=self.config.pause_in_background,
        )
        result = op.execute()

        if result.status == TaskHostingNavigator.STATUS_COMPLETE_BANNER:
            self._hosting_saw_complete_banner = True
            return self._pause_hosting(
                status='任务已完成（寻路期间检测到完成横幅），已自动暂停',
                reason='寻路期间检测到委托/任务完成横幅，判定当前任务已完成',
                reset_stage=True,
            )

        if result.status == TaskHostingNavigator.STATUS_TASK_COMPLETED:
            self._hosting_empty_track_rounds += 1
            return self.round_success('继续托管', wait=0.3)

        if result.status == TaskHostingNavigator.STATUS_INTERACTED:
            self._hosting_same_track_interact_count += 1
            return self.round_success('继续托管', wait=0.2)

        if result.status == TaskHostingNavigator.STATUS_PHOTO_TARGET:
            return self.round_success('执行拍照', wait=0.0)

        if result.status == TaskHostingNavigator.STATUS_ENTER_BATTLE:
            return self.round_success('执行自动战斗', wait=0.0)

        if result.status == TaskHostingNavigator.STATUS_STUCK_LIMIT or not result.success:
            self._hosting_stuck_rounds += 1
            # 疑似地形卡死/原地打转/寻路超时：立刻暂停进程交由玩家手动绕过，按 F9 即可从当前位置无缝续跑
            self._hosting_stuck_rounds = 0
            return self._pause_hosting(
                status='寻路疑似卡死，已暂停交由玩家处理',
                reason=f'寻路异常或疑似卡死（status={result.status}），暂停交由玩家处理',
                reset_stage=False,
            )

        if result.status == TaskHostingNavigator.STATUS_TARGET_NOT_FOUND:
            self._hosting_stuck_rounds += 1
            if self._hosting_stuck_rounds >= 2 or self._hosting_transport_attempts >= 2:
                self._hosting_stuck_rounds = 0
                return self._pause_hosting(
                    status='多次未找到追踪目标，已暂停交由玩家处理',
                    reason='连续未找到追踪目标且重传无果，暂停交由玩家处理',
                    reset_stage=False,
                )
            self._hosting_need_transport = True
            # 若已按过 V 仍找不到，下一次回退到地图直传或绳网 GO
            self._hosting_prefer_v_key = False
            self._hosting_prefer_inter_knot = True

        return self.round_success('继续托管', wait=0.2)

    @node_from(from_name='任务托管分派', status='执行自动战斗')
    @node_from(from_name='任务托管-追踪寻路', status='执行自动战斗')
    @operation_node(name='任务托管-自动战斗', mute=True, timeout_seconds=600)
    def task_hosting_battle(self) -> OperationRoundResult:
        """任务托管下的全自动战斗循环：自动进战、清怪，检测结束/转剧情/切寻路时自动停战。"""
        if self._need_pause_in_background():
            if self._hosting_in_battle:
                self._stop_hosting_battle()
            if self._hdd_battle_bg_paused_at is None:
                self._hdd_battle_bg_paused_at = time.time()
            return self.round_wait('等待游戏切换至前台', wait=1.0)

        if self._hdd_battle_bg_paused_at is not None:
            # 扣除后台等待时长，防止后台挂机触发 600s 战斗超时撤退
            bg_elapsed = max(0.0, time.time() - self._hdd_battle_bg_paused_at)
            self._hdd_battle_bg_paused_at = None
            self.pause_total_time += bg_elapsed
            if hasattr(self, 'node_start_time') and self.node_start_time is not None:
                self.node_start_time += bg_elapsed

        if not self._hosting_in_battle:
            self._start_hosting_battle()

        ctx = self.ctx.auto_battle_context

        # 1. 检测到异步战斗结算结果或明确退出按钮 → 停战交回主分派点击结算
        if ctx.last_check_end_result is not None:
            end_status = ctx.last_check_end_result
            self._stop_hosting_battle()
            return self.round_success(status=end_status, wait=0.3)

        for area_name in ('战斗结果-完成', '战斗结果-退出'):
            if self.round_by_find_area(self.last_screenshot, '战斗画面', area_name).is_success:
                self._stop_hosting_battle()
                return self.round_success(status=area_name, wait=0.2)

        # 2. 出现点亮态交互按钮（清怪后出现机关/NPC/传送门）→ 停战交回主分派交互
        if is_interact_btn_active(self.ctx, self.last_screenshot):
            self._stop_hosting_battle()
            return self.round_success(status='发现交互目标', wait=0.1)

        # 3. 推送当前帧给自动战斗感知引擎（开启普通战斗结束检测与距离检测）
        in_battle = ctx.check_battle_state(
            self.last_screenshot,
            self.last_screenshot_time,
            check_battle_end_normal_result=True,
            check_distance=True,
        )

        # 4. 连续数帧离开战斗画面（切入剧情/对话/回到大世界）→ 停战交回主分派
        if in_battle:
            self._hosting_battle_not_in_frames = 0
            # 副本清完一波怪后刷出远距离下一个房间的追踪标，自动停战切回寻路
            if ctx.with_distance_times >= 3 and ctx.last_check_distance >= 12.0:
                self._stop_hosting_battle()
                return self.round_success(status='切换至下一追踪点', wait=0.2)
        else:
            self._hosting_battle_not_in_frames += 1
            if self._hosting_battle_not_in_frames >= 5:
                self._stop_hosting_battle()
                return self.round_success(status='离开战斗画面', wait=0.2)

        return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

    @node_from(from_name='任务托管-自动战斗', success=False)
    @operation_node(name='任务托管-战斗异常清理', screenshot_before_round=False)
    def task_hosting_battle_cleanup(self) -> OperationRoundResult:
        """自动战斗超时或异常退出时先停止异步战斗线程并清理状态，再交回主分派。"""
        if self._hosting_in_battle:
            self._stop_hosting_battle()
        return self.round_success('已停止异常托管战斗', wait=0.2)

    def _start_hosting_battle(self) -> None:
        self.ctx.auto_battle_context.init_auto_op(
            sub_dir='auto_battle',
            op_name=self.config.auto_battle,
        )
        self.ctx.auto_battle_context.start_auto_battle()
        self._hosting_in_battle = True
        self._hosting_battle_not_in_frames = 0

    def _stop_hosting_battle(self) -> None:
        self.ctx.auto_battle_context.stop_auto_battle()
        self._hosting_in_battle = False
        self._hosting_battle_not_in_frames = 0

    # endregion

    # region HDD 剧情困难委托扫荡模式

    def _mark_current_hdd_mission_cleared(self) -> None:
        if self._hdd_current_chapter and self._hdd_current_mission:
            key = (self._hdd_current_chapter, self._hdd_current_mission)
            if key not in self._hdd_cleared_missions:
                self._hdd_cleared_missions.add(key)
                log.info(
                    'HDD困难扫荡: 已记录通关 [%s / %s]（累计通关 %d 个）',
                    self._hdd_current_chapter,
                    self._hdd_current_mission,
                    len(self._hdd_cleared_missions),
                )

    @node_from(from_name='委托助手', status='HDD困难扫荡分派')
    @node_from(from_name='剧情模式', status='返回HDD扫荡')
    @node_from(from_name='HDD困难扫荡-前往HDD')
    @node_from(from_name='HDD困难扫荡-前往HDD', success=False)
    @node_from(from_name='HDD困难扫荡-出战')
    @node_from(from_name='HDD困难扫荡-出战', success=False)
    @node_from(from_name='HDD困难扫荡-空洞寻路')
    @node_from(from_name='HDD困难扫荡-空洞寻路', success=False)
    @node_from(from_name='HDD困难扫荡-自动战斗')
    @node_from(from_name='HDD困难扫荡-自动战斗', success=False)
    @node_from(from_name='HDD困难扫荡-超时退出')
    @node_from(from_name='HDD困难扫荡-扫描委托', success=False)
    @node_from(from_name='HDD困难扫荡-切换章节', success=False)
    @operation_node(name='HDD困难扫荡-分派')
    def hdd_sweep_dispatch(self) -> OperationRoundResult:
        """HDD 剧情困难委托扫荡总控节点：根据当前界面分发至选章、选困难委托、出战、寻路、战斗或剧情推进。"""
        if self._need_pause_in_background():
            return self.round_wait('等待游戏切换至前台', wait=1.0)

        if self.run_mode in [1, 2]:
            self._load_auto_op()
            return self.round_success('自动战斗模式', wait=0.0)

        # 1. HDD 剧情委托列表页
        if is_hdd_story_list_screen(self.ctx, self.last_screenshot):
            self._hdd_ever_entered_hdd = True
            self._hdd_tp_done = False
            self._hdd_in_mission = False
            self._hdd_interact_streak = 0
            self._hdd_nav_fail_streak = 0
            if not self._hdd_current_chapter:
                # 直接从剧情委托列表启动时，先退回章节主画面初始化起始章节，确保从第一章开始并正确累计尝试次数
                log.info('HDD困难扫荡: 尚未初始化当前章节，先返回章节主画面建立章节状态')
                self.ctx.controller.click(POS_TOP_LEFT_BACK)
                return self.round_wait('返回HDD章节主画面初始化章节', wait=1.0)
            return self.round_success('扫描困难委托', wait=0.0)

        # 2. HDD 章节主画面
        if is_hdd_chapter_hub(self.ctx, self.last_screenshot):
            self._hdd_ever_entered_hdd = True
            self._hdd_tp_done = False
            self._hdd_in_mission = False
            self._hdd_interact_streak = 0
            self._hdd_nav_fail_streak = 0
            return self.round_success('切换章节', wait=0.0)

        # 3. 误入 HDD 其他委托分类列表（如探索委托/战斗委托）→ 点返回回到章节主画面
        if is_hdd_non_story_list_screen(self.ctx, self.last_screenshot):
            log.info('HDD困难扫荡: 当前处于非剧情委托列表，返回章节主画面')
            self.ctx.controller.click(POS_TOP_LEFT_BACK)
            return self.round_wait('返回HDD章节主画面', wait=1.0)

        # 4. HDD 出战编队页或出战确认弹窗
        if (
            is_hdd_deploy_screen(self.ctx, self.last_screenshot)
            or self.round_by_find_area(self.last_screenshot, 'HDD', '确定并出战').is_success
            or self.round_by_find_area(self.last_screenshot, '通用-出战', '按钮-等级低-确定并出战').is_success
            or self.round_by_find_area(self.last_screenshot, '通用-出战', '按钮-队员数量少-确认').is_success
        ):
            self._hdd_deploy_clicked = False
            self._hdd_deploy_no_btn_streak = 0
            return self.round_success('执行出战', wait=0.0)

        # 5. 战斗胜利 / 失败结算与确认弹窗
        for screen_name, area_name, is_victory_btn in (
            ('战斗画面', '战斗结果-完成', True),
            ('战斗画面', '战斗结果-退出', False),
            ('零号空洞-事件', '通关-完成', True),
            ('迷失之地-挑战结果', '按钮-完成', True),
            ('战斗画面', '战斗结果-撤退', False),
            ('迷失之地-战斗失败', '按钮-撤退', False),
            ('委托助手', '对话框确认', False),
            ('大世界', '对话框确认', False),
            ('画面-通用', '完成', True),
        ):
            res = self.round_by_find_and_click_area(
                self.last_screenshot,
                screen_name,
                area_name,
                pre_delay=0.0,
                success_wait=1.0,
                retry_wait=0.0,
            )
            if res.is_success:
                if is_victory_btn:
                    self._mark_current_hdd_mission_cleared()
                return self.round_wait(status=f'HDD扫荡点击 {area_name}', wait=1.0)

        # 6. 大世界（未进 HDD，或完成委托后触发过夜退回录像店）→ 传送/交互进入 HDD
        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is not None:
            self._hdd_in_mission = False
            return self.round_success('前往HDD', wait=0.0)

        # 7. 空洞走格子/空洞事件（兼容极少数含走格子事件弹窗的章节委托）
        hollow_res = hollow_event_utils.check_in_hollow(self.ctx, self.last_screenshot)
        if hollow_res is not None:
            result = self._handle_hollow(self.last_screenshot_time)
            return self.round_wait(result.status, wait=0.5)

        # 8. 局内交互按钮（门、裂隙、开关、NPC）
        if is_interact_btn_active(self.ctx, self.last_screenshot):
            if self._hdd_interact_streak < 2:
                self._hdd_interact_streak += 1
                self.ctx.controller.interact(press=True, press_time=0.2)
                return self.round_wait(status='HDD局内触发交互', wait=0.8)
        else:
            self._hdd_interact_streak = 0

        # 9. 局内 3D 战斗 / 空洞走廊探索
        in_battle_hud = (
            self.ctx.auto_battle_context.is_normal_attack_btn_available(self.last_screenshot)
            or self.round_by_find_area(self.last_screenshot, '委托助手', '战斗-菜单').is_success
        )
        if in_battle_hud:
            self._hdd_in_mission = True
            dist_target = detect_tracking_target(self.ctx, self.last_screenshot)
            if (
                dist_target is not None
                and dist_target.distance is not None
                and dist_target.distance >= 8.0
            ):
                if self._hdd_nav_fail_streak < 2:
                    return self.round_success('空洞寻路', wait=0.0)
                if self._hdd_nav_fail_streak >= 3:
                    log.warning('HDD困难扫荡: 空洞寻路多次失败且切战斗后仍无进展，执行安全撤退')
                    return self.round_success('寻路受阻撤退', wait=0.0)
                # 达到 2 次寻路失败后尝试一次战斗推进，不清零失败计数，避免与战斗节点反复互切死循环
                self._hdd_nav_fail_streak += 1
            return self.round_success('自动战斗', wait=0.0)

        # 10. 局内剧情对话 / 过场 / 奖励黑屏 → 复用剧情模式推进
        return self.round_success('检测剧情模式', wait=0.0)

    @node_from(from_name='HDD困难扫荡-分派', status='前往HDD')
    @operation_node(name='HDD困难扫荡-前往HDD', node_max_retry_times=20)
    def hdd_sweep_goto_hdd(self) -> OperationRoundResult:
        """进入 HDD 界面：若已在 HDD 前（刚打完副本或交互键亮起）直接按 F 交互，否则才从地图传送至录像店 HDD。"""
        if (
            is_hdd_chapter_hub(self.ctx, self.last_screenshot)
            or is_hdd_story_list_screen(self.ctx, self.last_screenshot)
        ):
            self._hdd_ever_entered_hdd = True
            self._hdd_tp_done = False
            return self.round_success('已进入HDD')

        # 刚从 HDD 副本退回录像店，或当前已有 HDD/交互按键提示时，优先直接按 F 交互，不重复开地图传送
        can_direct_interact = (
            self._hdd_ever_entered_hdd
            or is_hdd_terminal_prompt(self.ctx, self.last_screenshot)
            or is_interact_btn_active(self.ctx, self.last_screenshot)
        )
        if can_direct_interact and self.node_retry_times < 3:
            log.info('HDD困难扫荡: 角色位于 HDD 终端前，直接按交互键打开 HDD (%d/3)', self.node_retry_times + 1)
            self.ctx.controller.interact(press=True, press_time=0.2, release=True)
            return self.round_retry('直接交互打开HDD', wait=1.2)

        # 首次启动且不在 HDD 前（或连续 3 次直接交互未打开），通过地图传送到录像店 HDD
        if not self._hdd_tp_done:
            tp_op = Transport(self.ctx, '录像店', 'HDD')
            tp_res = tp_op.execute()
            if tp_res.success:
                self._hdd_tp_done = True
                WaitNormalWorld(self.ctx).execute()
                self.ctx.controller.interact(press=True, press_time=0.2, release=True)
                return self.round_wait('传送至HDD并交互', wait=1.5)
            log.warning('HDD困难扫荡: 传送至录像店 HDD 失败 (%s)，保留重试机会', tp_res.status)
            return self.round_retry('传送至录像店HDD失败', wait=1.5)

        self.ctx.controller.interact(press=True, press_time=0.2, release=True)
        return self.round_retry('等待打开HDD界面', wait=1.2)

    @node_from(from_name='HDD困难扫荡-分派', status='切换章节')
    @node_from(from_name='HDD困难扫荡-扫描委托', status='返回章节')
    @operation_node(name='HDD困难扫荡-切换章节', node_max_retry_times=30)
    def hdd_sweep_select_chapter(self) -> OperationRoundResult:
        """在 HDD 主画面从「序章·第一章」起按顺序进入各章「剧情委托」，全部章节完成后结束扫荡。"""
        if is_hdd_story_list_screen(self.ctx, self.last_screenshot):
            return self.round_success('进入剧情委托')

        if not is_hdd_chapter_hub(self.ctx, self.last_screenshot):
            return self.round_retry('等待HDD章节主画面', wait=0.8)

        cur_chapter = parse_hdd_current_chapter(self.ctx, self.last_screenshot)
        if cur_chapter is None:
            return self.round_retry('未识别到当前章节名', wait=0.8)

        dropdown_items = parse_hdd_chapter_dropdown(self.ctx, self.last_screenshot)

        # 1. 首次启动必须从「序章·第一章」开始扫荡
        if not self._hdd_started_from_ch1:
            if is_first_chapter_name(cur_chapter):
                self._hdd_started_from_ch1 = True
                self._hdd_current_chapter = cur_chapter
                if dropdown_items:
                    self.ctx.controller.click(POS_CHAPTER_BAR)
                    return self.round_wait('收起章节下拉列表', wait=0.6)
            else:
                if dropdown_items:
                    for ch_name, ch_pos in dropdown_items:
                        if is_first_chapter_name(ch_name):
                            log.info('HDD困难扫荡: 切换起始章节 -> [%s]', ch_name)
                            self.ctx.controller.click(ch_pos)
                            return self.round_wait(f'选择{ch_name}', wait=1.0)
                    self.ctx.controller.drag_to(start=Point(1670, 150), end=Point(1670, 420), duration=0.4)
                    return self.round_wait('上滑章节列表查找第一章', wait=0.6)
                log.info('HDD困难扫荡: 当前处于 [%s]，展开章节列表以切回第一章', cur_chapter)
                self.ctx.controller.click(POS_CHAPTER_BAR)
                return self.round_wait('展开章节下拉列表', wait=0.8)

        self._hdd_current_chapter = cur_chapter

        # 2. 若当前章节尚未完成扫荡，关闭下拉菜单并点击「剧情委托」球形入口
        if cur_chapter not in self._hdd_finished_chapters:
            self._hdd_chapter_advance_retries = 0
            self._hdd_chapter_dropdown_scrolls = 0
            if dropdown_items:
                self.ctx.controller.click(POS_CHAPTER_BAR)
                return self.round_wait('收起章节下拉列表', wait=0.6)

            story_pos = find_hdd_story_entry(self.ctx, self.last_screenshot)
            if story_pos is not None:
                log.info('HDD困难扫荡: 进入 [%s] 的「剧情委托」', cur_chapter)
                self._hdd_scroll_count = 0
                self._hdd_scroll_no_change = 0
                self._hdd_last_visible_names = ()
                self.ctx.controller.click(story_pos)
                return self.round_wait(f'进入{cur_chapter}-剧情委托', wait=1.2)
            return self.round_retry(f'在 {cur_chapter} 未识别到剧情委托入口', wait=0.8)

        # 3. 当前章节已扫荡完毕，切换至下一未扫荡章节
        if dropdown_items:
            for ch_name, ch_pos in dropdown_items:
                if ch_name not in self._hdd_finished_chapters:
                    log.info('HDD困难扫荡: 切换至下一未扫荡章节 -> [%s]', ch_name)
                    self._hdd_chapter_dropdown_scrolls = 0
                    self.ctx.controller.click(ch_pos)
                    return self.round_wait(f'切换章节-{ch_name}', wait=1.0)

            if self._hdd_chapter_dropdown_scrolls < 2:
                self._hdd_chapter_dropdown_scrolls += 1
                self.ctx.controller.drag_to(start=Point(1670, 400), end=Point(1670, 140), duration=0.4)
                return self.round_wait('下滑章节列表检查后续章节', wait=0.6)

            self.ctx.controller.click(POS_CHAPTER_BAR)
            log.info(
                'HDD困难委托扫荡全部完成！已扫荡章节: %s，本次累计通关 %d 个困难委托，跳过 %d 个',
                sorted(self._hdd_finished_chapters),
                len(self._hdd_cleared_missions),
                len(self._hdd_skipped_missions),
            )
            return self.round_success('HDD困难扫荡全部完成')

        if is_chapter_right_arrow_active(self.last_screenshot) and self._hdd_chapter_advance_retries < 2:
            self._hdd_chapter_advance_retries += 1
            log.info('HDD困难扫荡: [%s] 已完成，点击右侧箭头切换下一章', cur_chapter)
            self.ctx.controller.click(POS_CHAPTER_RIGHT_ARROW)
            return self.round_wait('点击下一章箭头', wait=1.0)

        log.info('HDD困难扫荡: 展开章节下拉列表核验是否还有后续章节')
        self.ctx.controller.click(POS_CHAPTER_BAR)
        return self.round_wait('展开章节下拉列表', wait=0.8)

    @node_from(from_name='HDD困难扫荡-分派', status='扫描困难委托')
    @node_from(from_name='HDD困难扫荡-切换章节', status='进入剧情委托')
    @operation_node(name='HDD困难扫荡-扫描委托', node_max_retry_times=30)
    def hdd_sweep_scan_missions(self) -> OperationRoundResult:
        """在剧情委托列表页确保切换至「困难」模式，扫描 00:00:00 未通关委托并点击下一步进入出战。"""
        if is_hdd_deploy_screen(self.ctx, self.last_screenshot):
            self._hdd_deploy_clicked = False
            self._hdd_deploy_no_btn_streak = 0
            return self.round_success('前往出战')

        if is_hdd_chapter_hub(self.ctx, self.last_screenshot):
            return self.round_success('返回章节')

        if not is_hdd_story_list_screen(self.ctx, self.last_screenshot):
            if is_hdd_non_story_list_screen(self.ctx, self.last_screenshot):
                self.ctx.controller.click(POS_TOP_LEFT_BACK)
                return self.round_wait('退出非剧情委托列表', wait=1.0)
            return self.round_retry('等待剧情委托列表加载', wait=0.8)

        # 1. 确保右上角处于「困难」模式
        if not is_hdd_hard_mode_active(self.last_screenshot):
            log.info('HDD困难扫荡: 切换至「困难」模式')
            self._hdd_scroll_count = 0
            self._hdd_scroll_no_change = 0
            self._hdd_last_visible_names = ()
            self.ctx.controller.click(POS_HARD_PILL)
            return self.round_wait('切换困难模式', wait=0.8)

        # 2. 扫描当前视口所有困难委托行
        chapter = self._hdd_current_chapter
        if not chapter:
            log.info('HDD困难扫荡: 扫描列表时当前章节为空，返回章节主画面重新初始化')
            self.ctx.controller.click(POS_TOP_LEFT_BACK)
            return self.round_wait('返回HDD章节页初始化章节', wait=1.0)
        rows = scan_hdd_hard_missions(self.ctx, self.last_screenshot)
        visible_names = tuple(r.name for r in rows)
        if visible_names and visible_names != self._hdd_last_visible_names:
            summary = ', '.join(
                f'{r.name}({"未通" if r.is_uncompleted is True else ("未知" if r.is_uncompleted is None else r.timer_text)})'
                for r in rows
            )
            log.info('HDD困难扫荡 [%s] 可见委托: %s', chapter, summary)

        has_unrecognized_timer = False
        for row in rows:
            key = (chapter, row.name)
            if key in self._hdd_cleared_missions or key in self._hdd_skipped_missions:
                continue
            if row.is_uncompleted is None:
                has_unrecognized_timer = True
                continue
            if not row.is_uncompleted:
                continue

            attempts = self._hdd_attempt_counts.get(key, 0)
            if attempts >= HDD_SWEEP_MAX_ATTEMPTS:
                log.warning(
                    'HDD困难扫荡 [%s / %s] 已尝试 %d 次仍未通关，跳过',
                    chapter,
                    row.name,
                    attempts,
                )
                self._hdd_skipped_missions.add(key)
                continue

            if not row.is_selected:
                log.info('HDD困难扫荡 [%s] 选中未通关困难委托: [%s]', chapter, row.name)
                self.ctx.controller.click(row.click_pos)
                return self.round_wait(f'选中委托-{row.name}', wait=0.6)

            self._hdd_current_mission = row.name
            self._hdd_scroll_no_change = 0
            self._hdd_last_visible_names = ()
            log.info(
                'HDD困难扫荡 [%s / %s] 已高亮选中，点击下一步 (第 %d 次尝试)',
                chapter,
                row.name,
                attempts + 1,
            )
            next_res = self.round_by_find_and_click_area(
                self.last_screenshot,
                'HDD',
                '下一步',
                pre_delay=0.0,
                success_wait=1.2,
                retry_wait=0.0,
            )
            if not next_res.is_success:
                self.ctx.controller.click(POS_NEXT_BTN_FALLBACK)
            return self.round_wait(f'点击下一步-{row.name}', wait=1.2)

        if has_unrecognized_timer:
            self._hdd_timer_unrecognized_streak += 1
            if self._hdd_timer_unrecognized_streak >= 6:
                self._hdd_timer_unrecognized_streak = 0
                return self._pause_hosting(
                    status='HDD困难委托计时持续无法识别，已自动暂停',
                    reason=f'章节 [{chapter}] 连续多次无法识别委托通关计时，暂停交由玩家确认',
                    reset_stage=False,
                )
            log.warning(
                'HDD困难扫荡 [%s] 存在未识别通关计时的委托行，重试识别避免漏扫 (%d/6)',
                chapter,
                self._hdd_timer_unrecognized_streak,
            )
            return self.round_retry('存在未识别通关计时的委托行', wait=0.6)

        self._hdd_timer_unrecognized_streak = 0

        # 3. 当前视口无未通关困难委托，向下滚动列表查找更多委托
        if len(visible_names) == 0:
            self._hdd_empty_list_streak += 1
            if self._hdd_empty_list_streak < 3:
                log.warning(
                    'HDD困难扫荡 [%s] 当前帧未识别到委托标题，重试确认 (%d/3)',
                    chapter,
                    self._hdd_empty_list_streak,
                )
                return self.round_retry('未识别到委托标题', wait=0.8)
        else:
            self._hdd_empty_list_streak = 0

        if visible_names == self._hdd_last_visible_names:
            self._hdd_scroll_no_change += 1
        else:
            self._hdd_scroll_no_change = 0
            self._hdd_last_visible_names = visible_names

        if (
            self._hdd_scroll_no_change >= 2
            or self._hdd_scroll_count >= 10
            or self._hdd_empty_list_streak >= 3
        ):
            log.info('HDD困难扫荡: 章节 [%s] 所有可见困难委托已处理完毕，返回章节页', chapter)
            if self._hdd_current_chapter:
                self._hdd_finished_chapters.add(self._hdd_current_chapter)
            self._hdd_scroll_count = 0
            self._hdd_scroll_no_change = 0
            self._hdd_empty_list_streak = 0
            self._hdd_last_visible_names = ()
            self.ctx.controller.click(POS_TOP_LEFT_BACK)
            return self.round_wait('返回HDD章节页', wait=1.0)

        self.ctx.controller.drag_to(start=Point(1380, 760), end=Point(1380, 260), duration=0.5)
        self._hdd_scroll_count += 1
        return self.round_wait(f'向下滚动委托列表 ({self._hdd_scroll_count})', wait=0.8)

    @node_from(from_name='HDD困难扫荡-分派', status='执行出战')
    @node_from(from_name='HDD困难扫荡-扫描委托', status='前往出战')
    @operation_node(name='HDD困难扫荡-出战', node_max_retry_times=20)
    def hdd_sweep_deploy(self) -> OperationRoundResult:
        """沿用游戏内当前默认编队直接出战，并处理低等级/人数不足二次确认弹窗。"""
        for screen_name, area_name in (
            ('HDD', '确定并出战'),
            ('通用-出战', '按钮-等级低-确定并出战'),
            ('通用-出战', '按钮-队员数量少-确认'),
        ):
            res = self.round_by_find_and_click_area(
                self.last_screenshot,
                screen_name,
                area_name,
                pre_delay=0.0,
                success_wait=1.2,
                retry_wait=0.0,
            )
            if res.is_success:
                return self.round_wait(f'确认出战-{area_name}', wait=1.2)

        if self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击').is_success:
            return self.round_success('已进入副本')

        if is_hdd_deploy_screen(self.ctx, self.last_screenshot):
            self._hdd_deploy_no_btn_streak = 0
            if not self._hdd_deploy_clicked and self._hdd_current_chapter and self._hdd_current_mission:
                key = (self._hdd_current_chapter, self._hdd_current_mission)
                self._hdd_attempt_counts[key] = self._hdd_attempt_counts.get(key, 0) + 1
                log.info(
                    'HDD困难扫荡出战: [%s / %s] 第 %d 次尝试（沿用默认编队）',
                    key[0],
                    key[1],
                    self._hdd_attempt_counts[key],
                )
            self._hdd_deploy_clicked = True
            for screen_name, area_name in (('HDD', '出战'), ('通用-出战', '按钮-出战')):
                res = self.round_by_find_and_click_area(
                    self.last_screenshot,
                    screen_name,
                    area_name,
                    pre_delay=0.0,
                    success_wait=1.0,
                    retry_wait=0.0,
                )
                if res.is_success:
                    return self.round_wait('点击出战', wait=1.0)
            return self.round_retry('点击出战失败', wait=0.8)

        if self._hdd_deploy_clicked:
            self._hdd_deploy_no_btn_streak += 1
            if self._hdd_deploy_no_btn_streak >= 2:
                return self.round_success('出战完成')
            return self.round_wait('等待出战跳转', wait=0.8)

        return self.round_retry('等待出战界面', wait=0.8)

    @node_from(from_name='HDD困难扫荡-分派', status='空洞寻路')
    @operation_node(name='HDD困难扫荡-空洞寻路', screenshot_before_round=False)
    def hdd_sweep_navigate(self) -> OperationRoundResult:
        """在困难委托 3D 空洞走廊内沿追踪距离标奔跑移动并触发裂隙/机关交互。"""
        op = TaskHostingNavigator(
            self.ctx,
            allow_battle_zone_move=True,
            max_stuck_times=4,
            timeout_seconds=60.0,
            pause_in_background=self.config.pause_in_background,
        )
        result = op.execute()
        if result.status in (
            TaskHostingNavigator.STATUS_STUCK_LIMIT,
            TaskHostingNavigator.STATUS_TARGET_NOT_FOUND,
        ) or not result.success:
            self._hdd_nav_fail_streak += 1
        else:
            self._hdd_nav_fail_streak = 0
        return self.round_success('寻路结束', wait=0.2)

    @node_from(from_name='HDD困难扫荡-分派', status='自动战斗')
    @operation_node(name='HDD困难扫荡-自动战斗', mute=True, timeout_seconds=600)
    def hdd_sweep_battle(self) -> OperationRoundResult:
        """困难委托局内自动战斗：清怪、检测胜利/失败结算、交互点、远距下波追踪标或过场对话。"""
        if self._need_pause_in_background():
            if self._hosting_in_battle:
                self._stop_hosting_battle()
            if self._hdd_battle_bg_paused_at is None:
                self._hdd_battle_bg_paused_at = time.time()
            return self.round_wait('等待游戏切换至前台', wait=1.0)

        if self._hdd_battle_bg_paused_at is not None:
            # 扣除后台等待时长，防止后台挂机触发 600s 战斗超时撤退
            bg_elapsed = max(0.0, time.time() - self._hdd_battle_bg_paused_at)
            self._hdd_battle_bg_paused_at = None
            self.pause_total_time += bg_elapsed
            if hasattr(self, 'node_start_time') and self.node_start_time is not None:
                self.node_start_time += bg_elapsed

        if not self._hosting_in_battle:
            self._start_hosting_battle()

        ctx = self.ctx.auto_battle_context

        if ctx.last_check_end_result is not None:
            end_status = ctx.last_check_end_result
            self._stop_hosting_battle()
            if '完成' in end_status:
                self._mark_current_hdd_mission_cleared()
            return self.round_success(status=end_status, wait=0.3)

        for area_name in ('战斗结果-完成', '战斗结果-退出', '战斗结果-撤退'):
            if self.round_by_find_area(self.last_screenshot, '战斗画面', area_name).is_success:
                self._stop_hosting_battle()
                if area_name == '战斗结果-完成':
                    self._mark_current_hdd_mission_cleared()
                return self.round_success(status=area_name, wait=0.2)

        if is_interact_btn_active(self.ctx, self.last_screenshot):
            self._stop_hosting_battle()
            return self.round_success(status='发现交互目标', wait=0.1)

        in_battle = ctx.check_battle_state(
            self.last_screenshot,
            self.last_screenshot_time,
            check_battle_end_normal_result=True,
            check_distance=True,
        )

        if in_battle:
            self._hosting_battle_not_in_frames = 0
            if (
                self._hdd_nav_fail_streak < 2
                and ctx.with_distance_times >= 3
                and ctx.last_check_distance >= 12.0
            ):
                self._stop_hosting_battle()
                return self.round_success(status='前往下一区域', wait=0.2)
        else:
            self._hosting_battle_not_in_frames += 1
            if self._hosting_battle_not_in_frames >= 5:
                self._stop_hosting_battle()
                return self.round_success(status='离开战斗画面', wait=0.2)

        return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

    @node_from(from_name='HDD困难扫荡-分派', status='寻路受阻撤退')
    @node_from(from_name='HDD困难扫荡-自动战斗', success=False, status=Operation.STATUS_TIMEOUT)
    @operation_node(name='HDD困难扫荡-超时退出')
    def hdd_sweep_battle_timeout(self) -> OperationRoundResult:
        """单场战斗超过 10 分钟时安全撤退，交回分派跳过或重试。"""
        if self._need_pause_in_background():
            if self._hosting_in_battle:
                self._stop_hosting_battle()
            return self.round_wait('等待游戏切换至前台', wait=1.0)
        if self._hosting_in_battle:
            self._stop_hosting_battle()
        op = ExitInBattle(self.ctx, '战斗-挑战结果-失败', '按钮-退出')
        op.execute()
        return self.round_success('超时已退出', wait=1.0)

    # endregion

    def handle_pause(self):
        ZApplication.handle_pause(self)
        self._unlisten_btn()
        self.ctx.controller.stop_moving_forward()
        if self.run_mode != 0 or self._hosting_in_battle:
            self.ctx.auto_battle_context.stop_auto_battle()

    def handle_resume(self) -> None:
        ZApplication.handle_resume(self)
        self._listen_btn()
        if self.run_mode != 0 or self._hosting_in_battle:
            self.ctx.auto_battle_context.resume_auto_battle()

    def after_operation_done(self, result: OperationResult):
        ZApplication.after_operation_done(self, result)
        self._unlisten_btn()
        self.ctx.controller.stop_moving_forward()
        if self._hosting_in_battle:
            self._stop_hosting_battle()


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    app = CommissionAssistantApp(ctx)
    app.execute()


if __name__ == '__main__':
    __debug()
