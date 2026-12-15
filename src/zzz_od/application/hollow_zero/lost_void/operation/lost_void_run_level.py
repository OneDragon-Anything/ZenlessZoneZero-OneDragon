import time
from typing import ClassVar

import cv2
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_utils import FindAreaResultEnum
from one_dragon.utils import cv2_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon.yolo.detect_utils import DetectFrameResult
from zzz_od.application.hollow_zero.lost_void import lost_void_const
from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import (
    LostVoidDetector,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidRegionType,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_run_record import (
    LostVoidRunRecord,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_bangboo_store import (
    LostVoidBangbooStore,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_choose_common import (
    LostVoidChooseCommon,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_choose_gear import (
    LostVoidChooseGear,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_interact_target_const import (
    LostVoidInteractNPC,
    LostVoidInteractTarget,
    match_interact_target,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_lottery import (
    LostVoidLottery,
)
from zzz_od.application.hollow_zero.lost_void.operation.interact.lost_void_route_change import (
    LostVoidRouteChange,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_move_by_det import (
    LostVoidMoveByDet,
    LostVoidStuckState,
)
from zzz_od.application.hollow_zero.lost_void.operation.lost_void_supply_crate import (
    LostVoidSupplyCrate,
)
from zzz_od.application.hollow_zero.lost_void.operation.update_priority_operation import (
    UpdatePriorityOperation,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.agent import AgentTypeEnum
from zzz_od.operation.challenge_mission.exit_in_battle import ExitInBattle
from zzz_od.operation.challenge_mission.restart_in_battle import RestartInBattle
from zzz_od.operation.zzz_operation import ZOperation


class LostVoidRunLevel(ZOperation):
    STATUS_NEXT_LEVEL: ClassVar[str] = '进入下层'
    STATUS_COMPLETE: ClassVar[str] = '通关'
    STATUS_AGENT_DEAD: ClassVar[str] = '代理人阵亡'

    IT_BATTLE: ClassVar[str] = 'xxxx-战斗'
    EXPLORATION_HUD_CONFIRM_TIMES: ClassVar[int] = 3  # 连续命中探索态 HUD 才判脱战 防单帧模板抖动
    EXPLORATION_HUD_GRACE_SECONDS: ClassVar[float] = 2.0  # 自动战斗开始后的宽限期 避开进层/开战 HUD 切换
    CHALLENGE_REGION_TYPES: ClassVar[tuple[LostVoidRegionType, ...]] = (
        LostVoidRegionType.CHANLLENGE_FLAWLESS,
        LostVoidRegionType.CHANLLENGE_TIME_TRAIL,
        LostVoidRegionType.CHANLLENGE_ENEMY_TRAIL,
    )

    def __init__(self, ctx: ZContext, region_type: LostVoidRegionType):
        """
        迷失之地层间移动操作初始化

        该操作负责在迷失之地的不同区域间进行移动和交互，根据区域类型执行相应的逻辑：

        运行逻辑概述：
        1. 等待加载 -> 区域类型初始化 -> 根据区域类型进入相应处理流程
        2. 非战斗区域：识别目标 -> 移动 -> 交互 -> 处理交互结果 -> 返回非战斗区域处理 / 进入下一层
        3. 战斗区域：进入战斗 -> 自动战斗 -> 战斗结束处理 -> 返回非战斗区域处理 / 进入下一层

        非战斗区域处理优先级：
        1. 朝感叹号移动（最高优先级，交互目标）
        2. 朝距离白点移动（中等优先级，可能进入混合区域的下一个区域）
        3. 朝下层入口移动（低优先级，进入下一层）
        4. 无识别目标时：检查右上角文本提示或角色血量变化判断是否进入战斗

        朝距离白点移动后的处理：
        1. 重新识别目标，如有目标则回到非战斗区域逻辑
        2. 无识别目标时：检查右上角文本提示或角色血量变化判断是否进入战斗

        战斗区域处理：
        1. 启动自动战斗系统
        2. 持续监控战斗状态和目标识别
        3. 战斗结束后进行目标识别，判断是否脱离战斗状态

        交互处理：
        - 支持多种交互类型：武备选择、通用选择、邦布商店、路径迭换、抽奖机等
        - 处理对话系统，支持选项选择
        - 交互后根据结果进行相应的移动调整

        @param ctx: 游戏上下文对象，包含各种配置和状态信息
        @param region_type: 当前区域类型，决定初始处理逻辑
        @return: 成功时返回下一个可能的区域类型作为data
        """
        ZOperation.__init__(
            self,
            ctx,
            op_name='迷失之地-层间移动',
            # timeout_seconds=600,  # 不在这里设置超时 而是统一在 '非战斗画面识别' 中处理
        )
        self.run_record: LostVoidRunRecord | None = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=lost_void_const.APP_ID,
        )

        self.region_type: LostVoidRegionType = region_type
        self.detector: LostVoidDetector = self.ctx.lost_void.detector
        self.nothing_times: int = 0  # 识别不到内容的次数
        self.restart_count: int = 0  # 重开挑战次数 寻路失败/战斗超时/阵亡共用 每层上限3次
        self.agent_dead_times: int = 0  # 连续识别到代理人阵亡的次数
        self.interact_target: LostVoidInteractTarget | None = None  # 最终识别的交互目标 后续改动应该都是用这个判断
        self.locked_interact_target: LostVoidInteractTarget | None = None  # OCR锁定的本次交互对象
        self.ao_fei_li_ya_talked: bool = False  # 开局是否选过角色武备的标志, 用于简化开局流程
        self.interact_attempted: bool = False  # 是否尝试过交互

        self.last_frame_in_battle: bool = True  # 上一帧画面在战斗
        self.current_frame_in_battle: bool = True  # 当前帧画面在战斗
        self.last_det_time: float = 0  # 上一次进行识别的时间
        self.not_in_battle_times: int = 0  # 识别到不在战斗的次数
        self.last_check_finish_time: float = 0  # 上一次识别结束的时间
        self.battle_start_time: float = 0  # 本次自动战斗开始时间 探索态 HUD 宽限期起点
        self.battle_hud_seen: bool = False  # 本次战斗内是否观察到战斗态 HUD(探索态 HUD 消失)
        self.exploration_hud_times: int = 0  # 连续识别到探索态 HUD 的次数
        self.talk_opt_idx = 0  # 交互选择的选项
        self.reward_eval_found: bool = False  # 挑战结果中可以识别到业绩点
        self.reward_dn_found: bool = False  # 挑战结果中可以识别到丁尼
        self.click_challenge_confirm: bool = False  # 点击了挑战确认
        self.boss_pre_battle: bool = self.region_type == LostVoidRegionType.BOSS  # 终结之役正式开战前的交互阶段

        self.room_inited_times: int = 0  # 挚交会谈需要初始化两次
        self.had_been_list: list[str] = []  # 已经访问过的类型 1.5更新后 交互后交互类型的图标不会消失 需要自己过滤
        self.interacted_target_key_list: list[str] = []  # 本层已经交互过的具体对象
        self.stuck_state: LostVoidStuckState = LostVoidStuckState()  # 本层共享的脱困状态

        self.attempt_start_time: float = 0  # 重开挑战后重新计时的起点 0=使用指令开始时间
        self.entry_gear_name_list: list[str] = []  # 入口层已完成选择画面的首个武备名 用于识别重复交互同一个NPC
        self.entry_gear_repeat_times: int = 0  # 入口层重复进入已完成武备选择画面的次数
        self.entry_gear_interact_done: bool = False  # 刚完成了一次入口层武备选择交互 交互后需要调整站位
        self.entry_door_block_times: int = 0  # 入口层放弃感叹号后 交互文本不是入口时前进重试的次数

    @node_from(from_name='非战斗画面识别', status='未在大世界')  # 有小概率交互入口后 没处理好结束本次RunLevel 重新从等待加载 开始
    @node_from(from_name='非战斗画面识别', status='按钮-挑战-确认')  # 挑战类型的对话框确认后 第一次点击可能无效 跳回来这里点击到最后生效为止
    @node_from(from_name='处理寻路失败或阵亡', status='准备重试')  # 寻路失败后重试
    @operation_node(name='等待加载', node_max_retry_times=60, is_start_node=True)
    def wait_loading(self) -> OperationRoundResult:
        if self.ctx.lost_void.in_normal_world(self.last_screenshot):
            self.room_inited_times = 0
            return self.round_success('大世界')

        # 1. 在精英怪后 点击完挑战结果后 加载挚交会谈前 可能会弹出奖励
        # 2. 有战略可以导致进入新一层时获取战利品
        # 因此在加载这里判断是否有奖励需要选择
        possible_screen_name_list = [
            '迷失之地-武备选择', '迷失之地-通用选择',
        ]
        screen_name = self.check_and_update_current_screen(self.last_screenshot, screen_name_list=possible_screen_name_list)
        if screen_name is not None:
            self.interact_target = LostVoidInteractTarget(name='未知', icon='感叹号', is_exclamation=True)
            return self.round_success('识别正在交互')

        # 挑战-限时 挑战-无伤都是这个 都是需要战斗
        result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-大世界', '按钮-挑战-确认')
        if result.is_success:
            self.region_type = LostVoidRegionType.CHANLLENGE_TIME_TRAIL
            self.click_challenge_confirm = True
            return self.round_wait(result.status)

        # 可能某个卡在对话
        result = self.try_talk(self.last_screenshot)
        if result is not None:
            return result

        return self.round_retry('未找到攻击交互按键', wait=1)

    @node_from(from_name='等待加载')
    @operation_node(name='区域类型初始化')
    def init_for_region_type(self) -> OperationRoundResult:
        """
        根据区域类型 跳转到具体的识别逻辑

        @return:
        """
        if self.region_type == LostVoidRegionType.ENTRY:
            return self.round_success('非战斗区域')
        # 红色战斗识别不准 目前都从非战斗区域开始处理
        # 游戏1.6版本更新后 战斗层可能出现代理人 导致直接跳过战斗 交互感叹号即可领取奖励 因此统一从非战斗区域开始处理
        if self.region_type == LostVoidRegionType.COMBAT_RESONIUM:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.COMBAT_GEAR:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.COMBAT_COIN:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.CHANLLENGE_FLAWLESS:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.CHANLLENGE_TIME_TRAIL:
            if self.click_challenge_confirm:
                # 恢复默认值 避免战斗之后 进入了下一层时 小概率还在这个op里 导致卡住
                self.click_challenge_confirm = False
                return self.round_success('战斗区域')
            else:
                return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.ENCOUNTER:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.PRICE_DIFFERENCE:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.REST:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.BANGBOO_STORE:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.FRIENDLY_TALK:
            return self.round_success('非战斗区域')
        if self.region_type == LostVoidRegionType.ELITE:
            return self.round_success('战斗区域')
        if self.region_type == LostVoidRegionType.BOSS:
            if self.boss_pre_battle:
                # 终结之役开场可能存在战前对话，先进入非战斗区域处理
                return self.round_success('非战斗区域')
            else:
                return self.round_success('战斗区域')

        return self.round_success('非战斗区域')

    def enter_battle(self, screenshot_time: float | None = None, end_boss_pre_battle: bool = False) -> OperationRoundResult:
        """更新进入战斗后的公共状态。"""
        if end_boss_pre_battle:
            self.boss_pre_battle = False

        self.nothing_times = 0
        current_time = self.last_screenshot_time if screenshot_time is None else screenshot_time
        self.last_det_time = current_time
        self.last_check_finish_time = current_time

        return self.round_success(status='进入战斗')

    def is_boss_battle_started(self) -> bool:
        """判断终结之役是否已正式进入战斗。"""
        return (self.ctx.lost_void.is_boss_health_bar_present(self.last_screenshot)
                or self.ctx.lost_void.check_battle_encounter(self.last_screenshot, self.last_screenshot_time))

    @node_from(from_name='区域类型初始化', status='非战斗区域')
    @node_from(from_name='非战斗画面识别', status=LostVoidDetector.CLASS_DISTANCE)  # 朝白点移动后重新循环
    @node_from(from_name='非战斗画面识别', status=LostVoidMoveByDet.STATUS_NEED_DETECT)  # 之前判断是入口 进入后发现有更高优先级的目标 重新识别
    @node_from(from_name='交互后处理', status='大世界')  # 目前交互之后都不会有战斗
    @node_from(from_name='清理物资箱')  # 挑战战斗结束后先清理物资箱
    @node_from(from_name='尝试交互', success=False)  # 没能交互到
    @node_from(from_name='更新优先级')  # 更新优先级后
    @node_from(from_name='追加代理人类型优先级', status='非战斗区域')
    @operation_node(name='非战斗画面识别', timeout_seconds=180)
    def non_battle_check(self) -> OperationRoundResult:
        # 不在大世界处理
        if not self.ctx.lost_void.in_normal_world(self.last_screenshot):
            result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-大世界', '按钮-挑战-确认')
            if result.is_success:
                self.region_type = LostVoidRegionType.CHANLLENGE_TIME_TRAIL
                self.click_challenge_confirm = True
                return self.round_success(result.status)

            self.nothing_times += 1
            if self.nothing_times >= 10:
                # 有小概率交互入口后 没处理好结束本次RunLevel 重新从等待加载 开始
                return self.round_success('未在大世界')
            else:
                return self.round_wait("未在大世界", wait=1)

        # 在大世界 判断整体超时
        # 在这里判断是因为需要确保在大世界画面 可以按到菜单退出按钮 防止卡在事件选择之类的地方
        # 重开挑战后以 attempt_start_time 重新计时 否则重试会立刻再次超时
        timeout_start_time = self.attempt_start_time if self.attempt_start_time > 0 else self.operation_start_time
        if self.last_screenshot_time - timeout_start_time >= 600:  # 10分钟超时
            return self.round_fail(Operation.STATUS_TIMEOUT)

        # 黄金魔神邦布开战前对话
        if self.boss_pre_battle:
            if self.is_boss_battle_started():
                return self.enter_battle(end_boss_pre_battle=True)

            result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')
            if result.is_success:
                self.nothing_times = 0
                self.interact_target = LostVoidInteractTarget(name='未知', icon='感叹号', is_exclamation=True)
                return self.round_success(LostVoidDetector.CLASS_INTERACT, wait=0.5)

        # 挚交会谈初始化
        if self.region_type == LostVoidRegionType.FRIENDLY_TALK:
            # 有一个战略会在挚交会谈时奖励一个鸣徽 这个画面会在进入大世界一秒内触发(?)
            if self.room_inited_times == 0:
                self.room_inited_times = 1
                return self.round_wait(wait=2)
            elif self.room_inited_times == 1:
                self.room_inited_times = 2
                # 挚交会谈 刚开始时 先往右走一段距离 避开桌子
                # 如果桌子旁有感叹号交互会走过去 交互之后往右后移动
                # 如果桌子旁没有感叹号交互 可以直接走到后方的感叹号
                self.ctx.controller.move_w(press=True, press_time=0.7, release=True)
                self.ctx.controller.move_d(press=True, press_time=1.4, release=True)
                log.info('挚交会谈开局向右移动')

        # 在大世界 开始检测
        frame_result: DetectFrameResult = self.ctx.lost_void.detect_to_go(
            self.last_screenshot, screenshot_time=self.last_screenshot_time,
            ignore_list=self.had_been_list)
        with_interact, with_distance, with_entry = self.ctx.lost_void.detector.is_frame_with_all(frame_result)

        # 优先处理感叹号
        if with_interact:
            self.nothing_times = 0
            op = LostVoidMoveByDet(self.ctx, self.region_type, LostVoidDetector.CLASS_INTERACT,
                                   stop_when_disappear=False,
                                   allow_arrival_by_interact_btn=self.boss_pre_battle,
                                   stuck_state=self.stuck_state)
            op_result = op.execute()
            if op_result.success:
                if op_result.status == LostVoidMoveByDet.STATUS_IN_BATTLE:
                    if self.boss_pre_battle:
                        self.screenshot()
                        if self.is_boss_battle_started():
                            return self.enter_battle(end_boss_pre_battle=True)
                        return self.round_wait('等待BOSS进入战斗', wait=0.2)
                    self.interact_target = LostVoidInteractTarget(name='战斗后', icon='战斗后', after_battle=True)
                    return self.round_success(LostVoidMoveByDet.STATUS_IN_BATTLE)
                elif op_result.status == LostVoidMoveByDet.STATUS_INTERACT:
                    self.interact_target = LostVoidInteractTarget(name='未知', icon='感叹号', is_exclamation=True)
                    return self.round_success('未在大世界')
                elif op_result.status == LostVoidMoveByDet.STATUS_NEED_DETECT:
                    return self.round_success(op_result.status)
                else:
                    self.interact_target = LostVoidInteractTarget(name='感叹号', icon='感叹号', is_exclamation=True)
                    return self.round_success(LostVoidDetector.CLASS_INTERACT, wait=1)
            elif op_result.status == Operation.STATUS_TIMEOUT:  # 移动超时
                return self.round_fail(Operation.STATUS_TIMEOUT)
            else:
                return self.round_retry('移动失败')

        # 处理白点移动
        if with_distance and not self.boss_pre_battle:
            self.nothing_times = 0
            op = LostVoidMoveByDet(self.ctx, self.region_type, LostVoidDetector.CLASS_DISTANCE,
                                   stop_when_interact=False,
                                   stuck_state=self.stuck_state)
            op_result = op.execute()
            if op_result.success:
                if op_result.status == LostVoidMoveByDet.STATUS_IN_BATTLE:
                    self.interact_target = LostVoidInteractTarget(name='战斗后', icon='战斗后', after_battle=True)
                    return self.round_success(LostVoidMoveByDet.STATUS_IN_BATTLE)
                elif op_result.status == LostVoidMoveByDet.STATUS_INTERACT:
                    self.interact_target = LostVoidInteractTarget(name='未知', icon='感叹号', is_exclamation=True)
                    return self.round_success('未在大世界')
                else:
                    self.interact_target = LostVoidInteractTarget(name=LostVoidDetector.CLASS_DISTANCE,
                                                                  icon=LostVoidDetector.CLASS_DISTANCE,
                                                                  is_distance=True)
                    return self.round_success(LostVoidDetector.CLASS_DISTANCE)
            else:
                return self.round_retry('移动失败')

        # 在转动视角之前，检查是否需要更新优先级
        if not self.boss_pre_battle and not self.ctx.lost_void.priority_updated:
            return self.round_success('需要更新优先级')

        # 处理下层入口
        if with_entry and not self.boss_pre_battle:
            self.nothing_times = 0
            op = LostVoidMoveByDet(self.ctx, self.region_type, LostVoidDetector.CLASS_ENTRY,
                                   stop_when_disappear=False, ignore_entry_list=self.had_been_list,
                                   stuck_state=self.stuck_state)
            op_result = op.execute()
            if op_result.success:
                if op_result.status == LostVoidMoveByDet.STATUS_IN_BATTLE:
                    self.interact_target = LostVoidInteractTarget(name='战斗后', icon='战斗后', after_battle=True)
                    return self.round_success(LostVoidMoveByDet.STATUS_IN_BATTLE)
                elif op_result.status == LostVoidMoveByDet.STATUS_INTERACT:
                    self.interact_target = LostVoidInteractTarget(name='未知', icon='感叹号', is_exclamation=True)
                    return self.round_success('未在大世界')
                elif op_result.status == LostVoidMoveByDet.STATUS_NEED_DETECT:
                    return self.round_success(op_result.status)
                else:
                    interact_type = op_result.data  # 根据显示图标 返回入口类型
                    self.interact_target = LostVoidInteractTarget(name=interact_type, icon=interact_type, is_entry=True)
                    return self.round_success(LostVoidDetector.CLASS_ENTRY, wait=1)
            else:
                return self.round_retry('移动失败')

        # 没找到目标时，先瞬检是否已进入战斗（战斗关卡无图标，只会落到转圈分支）
        if self.ctx.lost_void.check_battle_encounter(self.last_screenshot, self.last_screenshot_time):
            return self.enter_battle(
                screenshot_time=self.last_screenshot_time,
                end_boss_pre_battle=self.boss_pre_battle,
            )

        # 没找到目标 转动
        self.ctx.controller.turn_by_distance(-200)
        self.nothing_times += 1

        if self.nothing_times >= 50:
            self.nothing_times = 0
            return self.round_fail(Operation.STATUS_TIMEOUT)

        # 识别不到目标的时候 判断是否在战斗 转动等待的时候持续识别 否则0.5秒才识别一次间隔太久 很难识别到黄光
        in_battle = self.ctx.lost_void.check_battle_encounter_in_period(0.5)
        if in_battle:
            return self.enter_battle(screenshot_time=time.time(), end_boss_pre_battle=self.boss_pre_battle)

        return self.round_wait(status='转动识别目标')

    @node_from(from_name='战斗中', status='识别需移动交互')  # 战斗后先处理可能残留的挑战物资箱
    @operation_node(name='清理物资箱', timeout_seconds=65)
    def clear_supply_crate(self) -> OperationRoundResult:
        """挑战区战斗结束后击破场景里的物资箱，再回到层间目标识别。"""
        if self.region_type not in self.CHALLENGE_REGION_TYPES:
            return self.round_success('无需清理物资箱', wait=0.2)

        op_result = LostVoidSupplyCrate(self.ctx).execute()
        if not op_result.success:
            # 物资箱属于附加奖励，清理失败不能阻断离开当前区域
            log.warning('清理物资箱未正常结束 %s，继续层间移动', op_result.status)
        elif op_result.status == LostVoidSupplyCrate.STATUS_LEFT_WORLD:
            # 清理途中出现选择/结果等界面，交给交互处理节点路由
            return self.round_success('物资箱交互', wait=0.5)
        return self.round_success('物资箱清理结束', wait=0.2)

    @node_from(from_name='非战斗画面识别', status='需要更新优先级')
    @operation_node(name='更新优先级')
    def update_priority(self) -> OperationRoundResult:
        op = UpdatePriorityOperation(self.ctx)
        op_result = op.execute()
        if op_result.success:
            self.ctx.lost_void.priority_updated = True
            return self.round_success(status='需要追加代理人类型优先级')
        else:
            return self.round_fail(op_result.status)

    @node_from(from_name='更新优先级', status='需要追加代理人类型优先级')
    @operation_node(name='追加代理人类型优先级')
    def append_agent_type_priority(self) -> OperationRoundResult:
        """
        基于战斗上下文中已识别的当前队伍，补充强攻/异常类型优先级。
        """
        agent_context = self.ctx.auto_battle_context.agent_context
        log.info('追加代理人类型优先级前，强制刷新一次战斗上下文队伍信息')
        agent_context.team_info.request_check_all_agents()
        self.screenshot()
        agent_context._last_check_agent_time = 0
        agent_context.check_agent_related(self.last_screenshot, self.last_screenshot_time)
        team_info = agent_context.team_info

        if team_info is None or team_info.agent_list is None or len(team_info.agent_list) == 0:
            log.info('战斗上下文强制刷新后仍暂无队伍信息，跳过代理人类型优先级追加')
            return self.round_success(status='非战斗区域')

        current_priority_list = self.ctx.lost_void.dynamic_priority_list.copy()
        current_abandon_list = self.ctx.lost_void.dynamic_abandon_list.copy()
        appended_priority_list: list[str] = []
        appended_abandon_list: list[str] = []
        target_agent_type_list = [
            agent_type
            for agent_type in AgentTypeEnum
            if agent_type != AgentTypeEnum.UNKNOWN
        ]
        present_agent_type_set: set[AgentTypeEnum] = set()
        recognized_agent_text_list: list[str] = []

        protected_abandon_category_set: set[str] = set()
        protected_rule_list = self.ctx.lost_void.challenge_config.artifact_priority.copy()
        protected_rule_list.extend(self.ctx.lost_void.challenge_config.artifact_priority_in_battle)
        protected_rule_list.extend(self.ctx.lost_void.challenge_config.artifact_priority_2)
        for rule in protected_rule_list:
            if not self.ctx.lost_void._is_specific_priority_rule(rule):
                continue
            category = self.ctx.lost_void._extract_priority_rule_category(rule)
            if category is None:
                continue
            protected_abandon_category_set.add(category)

        for agent_info in team_info.agent_list:
            agent = agent_info.agent
            if agent is None:
                continue

            recognized_agent_text_list.append(f'{agent.agent_name}({agent.agent_type.value})')
            if agent.agent_type not in target_agent_type_list:
                continue
            present_agent_type_set.add(agent.agent_type)

            priority_text = agent.agent_type.value
            if priority_text in current_priority_list:
                continue

            current_priority_list.append(priority_text)
            appended_priority_list.append(priority_text)

        for agent_type in target_agent_type_list:
            category_text = agent_type.value
            if agent_type in present_agent_type_set:
                if category_text in current_abandon_list:
                    current_abandon_list.remove(category_text)
                continue
            if category_text in protected_abandon_category_set:
                continue
            if category_text in current_abandon_list:
                continue
            current_abandon_list.append(category_text)
            appended_abandon_list.append(category_text)

        self.ctx.lost_void.dynamic_priority_list = current_priority_list
        self.ctx.lost_void.dynamic_abandon_list = current_abandon_list
        recognized_agent_text = ', '.join(recognized_agent_text_list) if len(recognized_agent_text_list) > 0 else '无'
        priority_text = ', '.join(self.ctx.lost_void.dynamic_priority_list) if len(self.ctx.lost_void.dynamic_priority_list) > 0 else '空'
        abandon_text = ', '.join(self.ctx.lost_void.dynamic_abandon_list) if len(self.ctx.lost_void.dynamic_abandon_list) > 0 else '空'
        if len(appended_priority_list) > 0:
            log.info(
                f'战斗上下文代理人: {recognized_agent_text} '
                f'追加代理人类型优先级: {", ".join(appended_priority_list)} '
                f'追加动态放弃组: {", ".join(appended_abandon_list) if len(appended_abandon_list) > 0 else "无"} '
                f'当前动态优先级: {priority_text} '
                f'当前动态放弃组: {abandon_text}'
            )
        else:
            log.info(
                f'战斗上下文代理人: {recognized_agent_text} '
                f'未追加新的代理人类型优先级 '
                f'追加动态放弃组: {", ".join(appended_abandon_list) if len(appended_abandon_list) > 0 else "无"} '
                f'当前动态优先级: {priority_text} '
                f'当前动态放弃组: {abandon_text}'
            )

        return self.round_success(status='非战斗区域')

    @node_from(from_name='非战斗画面识别', status=LostVoidDetector.CLASS_ENTRY)
    @node_notify(when=NotifyTiming.CURRENT_DONE, detail=True)
    @operation_node(name='下层入口处理')
    def on_entry(self) -> OperationRoundResult:
        return self.round_success()

    @node_from(from_name='非战斗画面识别', status=LostVoidDetector.CLASS_INTERACT)
    @node_from(from_name='下层入口处理')
    @operation_node(name='尝试交互')
    def try_interact(self) -> OperationRoundResult:
        """
        走到了交互点后 尝试交互
        @return:
        """
        result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')

        if result.is_success:
            if not self.interact_attempted:
                self.locked_interact_target = None

            if self.locked_interact_target is None:
                # 尝试文本识别准备交互的目标 这样会比使用图标更为准确
                time.sleep(0.5)
                self.screenshot()  # 重新截图
                area = self.ctx.screen_loader.get_area('迷失之地-大世界', '区域-交互文本')
                ocr_result_map = self.ctx.ocr.crop_and_run_ocr(self.last_screenshot, area.rect)
                current_interact_target: LostVoidInteractTarget | None = None
                current_target_label_x: float | None = None  # 当前瞄准目标名字标签的屏幕x 用于识别其感叹号图标
                for ocr_result, mrl in ocr_result_map.items():
                    target = match_interact_target(self.ctx, ocr_result)
                    if target is not None:
                        current_interact_target = target
                        if mrl.max is not None:
                            # 游戏只给当前瞄准的对象显示「> 名字 <」标签 且标签就在其感叹号正下方
                            current_target_label_x = area.rect.x1 + mrl.max.center.x
                        break

                if current_interact_target is not None:
                    target_key = self.get_interact_target_key(current_interact_target)
                    if self.region_type != LostVoidRegionType.ENTRY and target_key in self.interacted_target_key_list:
                        log.info('当前层已交互过 %s，本次不再交互，先离开当前对象', target_key)
                        # 反复走回已交互对象 说明卡在其附近 计入卡住次数让后续脱困策略升级
                        self.stuck_state.stuck_times += 1
                        self.interact_target = current_interact_target
                        self.move_after_interact()
                        return self.round_fail('重复交互对象')

                # 入口层交互文本闭环校验(实机验证过的游戏机制 2026-08-26):
                # - 交互目标 = 角色朝向180°扇面内 按角度优先(角度>距离)选出; 朝向=最后一次移动方向
                # - 当前瞄准的对象会显示「> 名字 <」标签(只有它显示) 交互文本OCR读到的就是按F会命中谁
                # - 朝目标NPC方向迈一小步 就能把瞄准切过去
                # 完成过至少一次交互后 每次按键前都先看交互文本:
                # - 文本是入口 → 按键进门
                # - 文本是没交互过的NPC → 按键(正是要补交互的目标NPC)
                # - 文本是已交互过的NPC 或识别不出 → 不按 朝"排除当前瞄准图标后最近的感叹号"迈步再试
                #   (此前只在放弃感叹号后校验且朝最右侧感叹号侧移 而最右恰是刚交互完的NPC 永远走不到另一个)
                # - 已放弃感叹号(找门)时 朝下层入口图标迈步
                # 达到上限后直接按键 由武备画面判重退出兜底
                gave_up_interact = LostVoidDetector.CLASS_INTERACT[5:] in self.had_been_list
                if (self.region_type == LostVoidRegionType.ENTRY
                        and (gave_up_interact or len(self.interacted_target_key_list) > 0)):
                    confirmed_entry = current_interact_target is not None and current_interact_target.is_entry
                    fresh_target = (current_interact_target is not None
                                    and not current_interact_target.is_entry
                                    and self.get_interact_target_key(current_interact_target) not in self.interacted_target_key_list)
                    if not confirmed_entry and not fresh_target:
                        if self.entry_door_block_times < 8:
                            self.entry_door_block_times += 1
                            target_name = current_interact_target.name if current_interact_target is not None else '未识别'
                            log.info(f'入口层交互文本 [{target_name}] 不是入口或未交互目标 '
                                     f'走位后重试 第{self.entry_door_block_times}次')
                            if gave_up_interact:
                                # 找门: 感叹号已放弃 朝检测到的下层入口图标迈步(检测不到才蛇形兜底)
                                self._steer_towards_other_interact_icon(current_target_label_x, prefer_entry=True)
                            else:
                                # 找相邻NPC: 朝排除当前瞄准图标后的剩余感叹号迈步 让朝向指向它
                                self._steer_towards_other_interact_icon(current_target_label_x)
                            return self.round_wait('走位调整交互目标', wait=0.2)
                        # 上限后: 标签明确是已交互NPC时硬按必进重复画面(白费40秒+) 后退换角度重新接近
                        # 只有读不出标签时才硬按(可能是门 只是标签没读出来)
                        if (current_interact_target is not None
                                and not current_interact_target.is_entry
                                and self.get_interact_target_key(current_interact_target) in self.interacted_target_key_list):
                            log.info('入口层走位重试达上限 目标仍是已交互NPC 后退换角度重新接近')
                            self.entry_door_block_times = 0
                            self.stuck_state.stuck_times += 1
                            self.ctx.controller.move_s(press=True, press_time=1.2, release=True)
                            time.sleep(0.2)
                            return self.round_fail('重复交互对象')
                        log.info('入口层交互文本一直未确认到可交互目标 走位重试已达上限 直接交互')
                    else:
                        # 文本已确认到目标 本轮走位重试计数清零 后续目标重新计数
                        self.entry_door_block_times = 0

                if current_interact_target is not None:
                    self.interact_target = current_interact_target
                    self.locked_interact_target = current_interact_target

            self.ctx.controller.interact(press=True, press_time=0.2, release=True)
            self.interact_attempted = True  # 标记已经尝试过交互
            return self.round_wait('交互', wait=0.5)

        # 只有交互后才可能交互成功
        if not self.ctx.lost_void.in_normal_world(self.last_screenshot) and self.interact_attempted:
            self.interact_attempted = False  # 重置状态
            return self.round_success('交互成功')

        self.interact_attempted = False  # 重置状态

        # 没有交互按钮 可能走过头了 尝试往后走
        self.ctx.controller.move_s(press=True, press_time=0.2, release=True)
        time.sleep(0.2)
        self.ctx.controller.move_s(press=True, press_time=0.2, release=True)
        time.sleep(0.2)
        self.ctx.controller.move_s(press=True, press_time=0.2, release=True)
        time.sleep(0.2)
        self.ctx.controller.move_w(press=True, press_time=0.2, release=True)
        time.sleep(1)

        if self.node_retry_times >= self.node_max_retry_times:
            # 本轮重试后节点将失败 说明反复走到目标附近都无法交互 计入卡住次数让后续脱困策略升级
            self.stuck_state.stuck_times += 1

        return self.round_retry('未发现交互按键')

    @node_from(from_name='等待加载', status='识别正在交互')
    @node_from(from_name='尝试交互', status='交互成功')
    @node_from(from_name='战斗中', status='识别正在交互')
    @node_from(from_name='清理物资箱', status='物资箱交互')
    @operation_node(name='交互处理')
    def handle_interact(self) -> OperationRoundResult:
        """
        只有以下情况确认交互完成

        1. 返回大世界
        2. 出现挑战结果
        @return:
        """
        screen_name = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=[
                '迷失之地-武备选择',
                '迷失之地-通用选择',
                '迷失之地-邦布商店',
                '迷失之地-路径迭换',
                '迷失之地-抽奖机',
                '迷失之地-挑战结果',
                '迷失之地-大世界'
            ]
        )
        interact_op: ZOperation | None = None
        interact_type: str | None = None
        if screen_name == '迷失之地-武备选择':
            interact_op = LostVoidChooseGear(
                self.ctx,
                completed_name_list=self.entry_gear_name_list if self.region_type == LostVoidRegionType.ENTRY else None,
            )
        elif screen_name == '迷失之地-通用选择':
            interact_op = LostVoidChooseCommon(self.ctx)
        elif screen_name == '迷失之地-邦布商店':
            interact_type = '邦布商店'
            interact_op = LostVoidBangbooStore(self.ctx)
        elif screen_name == '迷失之地-路径迭换':
            interact_type = '路径迭换'
            interact_op = LostVoidRouteChange(self.ctx)
        elif screen_name == '迷失之地-抽奖机':
            interact_type = '邦布商店'  # TODO 1.6新增的抽奖机图标 会被误判成商店 等待后续模型更新
            interact_op = LostVoidLottery(self.ctx)
        elif screen_name == '迷失之地-挑战结果':
            return self.round_success('迷失之地-挑战结果')
        elif screen_name == '迷失之地-大世界':
            return self.round_success('迷失之地-大世界')

        if interact_op is not None:
            # 出现选择的情况 交互到的不是下层入口 而是中途交互到其他内容了
            if self.interact_target is not None and self.interact_target.is_entry:
                self.interact_target = LostVoidInteractTarget(name='未知', icon='感叹号', is_exclamation=True)
            op_result = interact_op.execute()
            if op_result.success:
                if interact_type is not None:
                    self.had_been_list.append(interact_type)

                if screen_name == '迷失之地-武备选择' and self.region_type == LostVoidRegionType.ENTRY:
                    # 入口层完成一次武备选择交互后 需要调整站位 让下一次交互能命中相邻的另一个NPC
                    self.entry_gear_interact_done = True
                    if op_result.status == LostVoidChooseGear.STATUS_REPEATED:
                        self.entry_gear_repeat_times += 1
                        self.entry_door_block_times = 0  # 每次重复退出后重新给尝试交互的前进重试次数
                        interact_class_name = LostVoidDetector.CLASS_INTERACT[5:]
                        if self.entry_gear_repeat_times >= 3 and interact_class_name not in self.had_been_list:
                            # 重复交互多次说明转向策略一直失败 放弃剩余感叹号 直接前往下层入口(最后兜底)
                            self.had_been_list.append(interact_class_name)
                            log.info('入口层武备选择重复交互多次 本层忽略感叹号 前往下层入口')

                return self.round_wait(op_result.status, wait=2)
            else:
                return self.round_fail(op_result.status)

        # 尝试对话
        talk_result = self.try_talk(self.last_screenshot)
        if talk_result is not None:
            # 对话的情况 说明交互到的不是下层入口 中途交互到其他内容了
            if self.interact_target is not None and self.interact_target.is_entry:
                self.interact_target = LostVoidInteractTarget(name='未知', icon='感叹号', is_exclamation=True)

            return talk_result

        # 对话后可能出现需要点击的黑屏 (如战斗区域被npc提前清理了)
        center_area = self.ctx.screen_loader.get_area('迷失之地-通用选择', '中间区域-识别黑屏')
        center_image, _ = cv2_utils.crop_image(self.last_screenshot, center_area.rect)
        if not cv2_utils.is_colorful(center_image, saturation_threshold=1, color_ratio_threshold=0.01):
            self.ctx.controller.click()
            return self.round_wait(status='黑屏点击', wait=0.5)

        if self.ctx.lost_void.in_normal_world(self.last_screenshot):
            return self.round_success('迷失之地-大世界')

        result = self.round_by_find_area(self.last_screenshot, '迷失之地-挑战结果', '标题-挑战结果')
        if result.is_success:
            return self.round_success('迷失之地-挑战结果')

        # 有可能出现对话框需要确认 issue #1104
        # 这里偷懒了 复用了挑战对话框的按钮
        result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-大世界', '按钮-挑战-确认')
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)

        # 不在大世界的话 说明交互入口成功了
        if self.interact_target is not None and self.interact_target.is_entry:
            return self.round_success(LostVoidRunLevel.STATUS_NEXT_LEVEL)

        # 交互过程中可能会出现全屏黑屏文本需要点击
        result = self.round_by_find_and_click_area(self.last_screenshot, '迷失之地-大世界', '按钮-黑屏文本-确认')
        if result.is_success:
            return self.round_wait(status=result.status, wait=1)

        # 交互后 可能出现了后续的交互
        return self.round_retry(status='未知画面', wait_round_time=1)

    def try_talk(self, screen: MatLike) -> OperationRoundResult | None:
        """
        判断是否在对话 并进行点击
        @return:
        """
        # 有对话名称的
        area = self.ctx.screen_loader.get_area('迷失之地-大世界', '区域-对话角色名称')
        part = cv2_utils.crop_image_only(screen, area.rect)
        mask = cv2.inRange(part, (200, 200, 200), (255, 255, 255))
        mask = cv2_utils.dilate(mask, 2)
        to_ocr = cv2.bitwise_and(part, part, mask=mask)
        ocr_result_map = self.ctx.ocr.run_ocr(to_ocr)

        if len(ocr_result_map) > 0:  # 有可能在交互
            # 判断是否有选项
            opt_result = self.try_talk_options(screen)
            if opt_result is not None:
                return opt_result

            self.ctx.controller.click(area.center + Point(0, 50))  # 往下一点点击 防止遮住了名称

            return self.round_wait(f'尝试交互 {str(list(ocr_result_map.keys()))}', wait=0.5)

        # 对话内容 特殊的 没有对话名称的
        area = self.ctx.screen_loader.get_area('迷失之地-大世界', '区域-对话内容')
        part = cv2_utils.crop_image_only(screen, area.rect)
        mask = cv2.inRange(part, (200, 200, 200), (255, 255, 255))
        mask = cv2_utils.dilate(mask, 2)
        to_ocr = cv2.bitwise_and(part, part, mask=mask)
        ocr_result_map = self.ctx.ocr.run_ocr(to_ocr)

        special_talk_list = [
            '似乎购买了充值卡就会得到齿轮硬币奖励，但是在离开之后身上的齿轮硬币都',  # 奸商布
            '（声音消失了，伸手从裂隙那头好像摸到了什么）',  # 零号业绩
            '这位似曾相识的研究员为我们准备了一些「礼物」。', '但当正要选择的时候，她却拦住了我们。',  # 助理研究员
        ]

        for ocr_result in ocr_result_map:
            for special_talk in special_talk_list:
                # 穷举比较麻烦 有超过10个字符的 就认为这里有对话吧
                if len(ocr_result) <= 10 and not str_utils.find_by_lcs(gt(special_talk, 'game'), ocr_result):
                    continue

                # 判断是否有选项
                opt_result = self.try_talk_options(screen)
                if opt_result is not None:
                    return opt_result

                self.ctx.controller.click(area.center)
                return self.round_wait(f'尝试交互 {str(list(ocr_result_map.keys()))}', wait=0.5)

    def try_talk_options(self, screen: MatLike) -> OperationRoundResult | None:
        """
        判断是否有对话选项
        @return:
        """
        area = self.ctx.screen_loader.get_area('迷失之地-大世界', '区域-右侧对话选项')
        part = cv2_utils.crop_image_only(screen, area.rect)
        mask = cv2.inRange(part, (200, 200, 200), (255, 255, 255))
        mask = cv2_utils.dilate(mask, 2)
        to_ocr = cv2.bitwise_and(part, part, mask=mask)
        # cv2_utils.show_image(to_ocr, wait=0)
        ocr_result_map = self.ctx.ocr.run_ocr(to_ocr)

        ocr_result_list = []
        mr_list = []
        for ocr_result, mrl in ocr_result_map.items():
            if mrl.max is None:
                continue

            for mr in mrl:
                mr_list.append(mr)
                ocr_result_list.append(ocr_result)

        if len(mr_list) > 0:
            to_click_mr = mr_list[self.talk_opt_idx] if self.talk_opt_idx < len(mr_list) else mr_list[0]
            to_click_ocr_result = ocr_result_list[self.talk_opt_idx] if self.talk_opt_idx < len(ocr_result_list) else ocr_result_list[0]
            to_click_mr.add_offset(area.left_top)

            self.ctx.controller.click(to_click_mr.center)
            self.talk_opt_idx += 1
            return self.round_wait(f'尝试交互选项 {to_click_ocr_result}', wait=0.5)
        else:
            self.talk_opt_idx = 0

        # 有可能选项里只有符号 识别不到 这时候用图标识别兜底

        result = self.round_by_find_and_click_area(screen, '迷失之地-大世界', '区域-右侧对话图标')
        if result.is_success:
            return self.round_wait('尝试交互选项图标', wait=0.5)

    @node_from(from_name='交互处理', status='迷失之地-大世界')
    @node_from(from_name='交互处理', status='迷失之地-挑战结果')
    @node_from(from_name='交互处理', status=STATUS_NEXT_LEVEL)
    @node_from(from_name='交互处理', success=False, status='未知画面')
    @operation_node(name='交互后处理', node_max_retry_times=10)
    def after_interact(self) -> OperationRoundResult:
        """
        交互后
        1. 在大世界的 先退后 让交互按键消失 再继续后续寻路
        2. 不在大世界的 可能是战斗后结果画面 也可能是交互进入下层
        @return:
        """
        completed_interact_target = self.locked_interact_target or self.interact_target
        in_normal_world = self.ctx.lost_void.in_normal_world(self.last_screenshot)
        is_challenge_result = False
        if not in_normal_world:
            result = self.round_by_find_area(self.last_screenshot, '迷失之地-挑战结果', '标题-挑战结果')
            is_challenge_result = result.is_success

        is_next_level = (not in_normal_world
                         and not is_challenge_result
                         and self.interact_target is not None
                         and self.interact_target.is_entry)
        if in_normal_world or is_challenge_result or is_next_level:
            if completed_interact_target is not None:
                target_key = self.get_interact_target_key(completed_interact_target)
                if target_key not in self.interacted_target_key_list:
                    self.interacted_target_key_list.append(target_key)
                if (self.locked_interact_target is not None
                        and self.locked_interact_target.name == LostVoidInteractNPC.MA_LIN.value
                        and LostVoidRegionType.ENCOUNTER.value.value not in self.had_been_list):
                    self.had_been_list.append(LostVoidRegionType.ENCOUNTER.value.value)

                # 入口层三个NPC(奥菲莉亚/蕾/研究员)都交互完后 剩余感叹号已无价值
                # 主动忽略 不再走过去 直接前往下层入口 避免去门途中被NPC反复抢交互
                interact_class_name = LostVoidDetector.CLASS_INTERACT[5:]
                if (self.region_type == LostVoidRegionType.ENTRY
                        and interact_class_name not in self.had_been_list
                        and len(self.entry_gear_name_list) >= 2
                        and f'感叹号:{LostVoidInteractNPC.SCGMDYJY.value}' in self.interacted_target_key_list):
                    self.had_been_list.append(interact_class_name)
                    log.info('入口层三个NPC均已交互完成 忽略剩余感叹号 直接前往下层入口')
            self.locked_interact_target = None

        if in_normal_world:
            if (completed_interact_target is not None
                    and completed_interact_target.name == LostVoidInteractNPC.AO_FEI_LI_YA.value):
                self.ctx.lost_void.had_interacted_ophelia_on_current_level = True
            if not (self.boss_pre_battle
                    and self.interact_target is not None
                    and not self.interact_target.after_battle):
                self.move_after_interact()
            return self.round_success(status='大世界', wait=1)

        if is_challenge_result:
            # 这个标题出来之后 按钮还需要一段时间才能出来
            r2 = self.round_by_find_area(self.last_screenshot, '迷失之地-挑战结果', '按钮-确定')
            if r2.is_success:
                return self.round_success('挑战结果-确定', wait=2)

            r2 = self.round_by_find_area(self.last_screenshot, '迷失之地-挑战结果', '按钮-完成')
            if r2.is_success:
                return self.round_success('挑战结果-完成', wait=2)

        if is_next_level:
            return self.round_success(
                LostVoidRunLevel.STATUS_NEXT_LEVEL, data=self.interact_target.icon
            )

        return self.round_retry('等待画面返回', wait=1)

    def get_interact_target_key(self, target: LostVoidInteractTarget) -> str:
        """
        获取交互对象在本层内的唯一标识
        """
        return f'{target.icon}:{target.name}'

    def move_after_interact(self) -> None:
        """
        交互后 进行的特殊移动
        :return:
        """
        if self.interact_target is None:
            return

        if self.interact_target.after_battle:  # 战斗后的交互 不需要移动
            return

        if self.region_type == LostVoidRegionType.ENTRY:
            # 第一层 两个武备选择后 往后走 可以方便走上楼梯
            # 2.0版本 入口左侧增加了一个研究员 因此交互后往后多走一点 方便看到这个研究员
            gear_interact_done = self.entry_gear_interact_done
            self.entry_gear_interact_done = False
            if self.interact_target.is_npc:
                default_move_back: bool = False
                # 俩npc在一起时, self.interact_target.name 有概率识别错误, 故使用 ao_fei_li_ya_talked 来判断是否选择了关卡武备
                if self.interact_target.name == LostVoidInteractNPC.AO_FEI_LI_YA.value and not self.ao_fei_li_ya_talked:
                    self.ao_fei_li_ya_talked = True
                    # 识别开局右侧是否有两个npc
                    frame_result: DetectFrameResult = self.ctx.lost_void.detect_to_go(
                        self.last_screenshot, screenshot_time=self.last_screenshot_time,
                        ignore_list=self.had_been_list)
                    with_interact = self.ctx.lost_void.detector.is_frame_with(frame_result, LostVoidDetector.CLASS_INTERACT)
                    if not with_interact:
                        # 如果开局右边只有一个npc, 交互完正常后退
                        default_move_back = True
                    else:
                        # 俩npc在一起时的寻路逻辑
                        # 绝区零交互的范围是角色朝向的180°扇面区域、且扫描交互对象的优先级是角度>距离
                        # 选择角色武备后先与奥菲利亚贴贴, 然后左转, 即可利用绝区零交互机制来与蕾交互(选择关卡武备)
                        self.ctx.controller.move_w(press=True, press_time=0.3, release=True)
                        time.sleep(0.2)  # 消除惯性
                        self.ctx.controller.move_a(press=True, press_time=0.1, release=True)
                elif self.interact_target.name == LostVoidInteractNPC.SCGMDYJY.value:
                    # 研究员交互后 往右一点方便走到白点位置
                    self.ctx.controller.move_d(press=True, press_time=0.5, release=True)
                elif gear_interact_done:
                    # 蕾等武备选择NPC交互后 若场上还有其他感叹号 朝它调整站位 避免下一次交互又命中同一个NPC
                    self._approach_remaining_interact_target()
                else:
                    default_move_back = True
                if default_move_back:
                    self.ctx.controller.move_s(press=True, press_time=2, release=True)
            elif gear_interact_done:
                # 交互文本没识别出NPC名 但确实完成了武备选择 同样需要调整站位
                self._approach_remaining_interact_target()
        elif self.region_type == LostVoidRegionType.FRIENDLY_TALK:
            # 挚交会谈
            if self.interact_target.is_agent:  # 如果是代理人 向后右移动 可以避开中间桌子的障碍
                self.ctx.controller.move_s(press=True, press_time=1, release=True)
                self.ctx.controller.move_d(press=True, press_time=1.5, release=True)
            elif self.interact_target.is_npc:  # 如果是NPC
                if self.interact_target.name in [LostVoidInteractNPC.A_YUAN.value, LostVoidInteractNPC.MA_LIN.value]:
                    # 阿援和玛琳 在左边
                    self.ctx.controller.move_s(press=True, press_time=1, release=True)
                    self.ctx.controller.move_d(press=True, press_time=1.5, release=True)
                elif self.interact_target.name == LostVoidInteractNPC.AO_FEI_LI_YA.value:
                    # 奥菲莉亚 在有右边
                    self.ctx.controller.move_s(press=True, press_time=1, release=True)
                    self.ctx.controller.move_a(press=True, press_time=1, release=True)
                else:
                    self.ctx.controller.move_s(press=True, press_time=1, release=True)
            else:
                self.ctx.controller.move_s(press=True, press_time=1, release=True)
        else:
            # 兜底的情况 统一往后走
            # 1. 由于奸商布的位置和商店很靠近 交互后往后移动可以避开奸商布
            self.ctx.controller.move_s(press=True, press_time=1, release=True)

    def _approach_remaining_interact_target(self) -> None:
        """
        入口层完成武备选择后 调整站位

        此刻角色紧贴刚交互完的NPC 后退一步让两个感叹号图标都进入画面
        后续接近+按键前的闭环校验(_steer_towards_other_interact_icon)会把朝向转向未交互的NPC
        已放弃感叹号(找门)时不后退 保持前进脱离NPC交互范围
        """
        if LostVoidDetector.CLASS_INTERACT[5:] in self.had_been_list:
            # 已放弃感叹号 剩余目标只有下层入口 不需要贴近NPC调整站位
            # 也不能后退 否则会退回刚才被NPC抢交互的位置 保持前进让下一轮从更近处接近入口
            # 每次仍被抢都说明NPC还在角色与门之间 步长随重复次数加大 加快脱离NPC的交互范围
            press_time = min(0.4 + 0.2 * self.entry_gear_repeat_times, 1.5)
            log.info(f'入口层已放弃感叹号 保持朝下层入口前进 {press_time:.1f}秒')
            self.ctx.controller.move_w(press=True, press_time=press_time, release=True)
            return

        log.info('入口层武备选择后 后退让相邻感叹号进入视野')
        self.ctx.controller.move_s(press=True, press_time=0.8, release=True)
        time.sleep(0.2)  # 消除惯性

    def _steer_towards_other_interact_icon(self, exclude_x: float | None, prefer_entry: bool = False) -> None:
        """
        入口层按键前交互文本命中已交互NPC(或读不出)时的走位调整

        实机验证的机制: 交互目标按「角色朝向扇面内角度优先」选出 朝向=最后一次移动方向
        朝目标NPC方向迈一小步 瞄准就会切换过去(名字标签跟着换)

        当前瞄准对象的名字标签就在其感叹号正下方 用标签x坐标排除该图标
        (已交互NPC的感叹号图标会消失 但本体仍在交互扫描里 图标残留/延迟消失时靠这个排除)
        再朝剩余图标里最大(=最近)的一个迈步 让角色朝向指向它
        :param exclude_x: 当前瞄准目标名字标签的屏幕x 无法识别时为None(不排除)
        :param prefer_entry: 已放弃感叹号找门时为True 直接朝下层入口图标迈步 不看感叹号
        """
        frame_result: DetectFrameResult = self.ctx.lost_void.detect_to_go(
            self.last_screenshot, screenshot_time=self.last_screenshot_time,
            ignore_list=self.had_been_list)

        if not prefer_entry:
            icon_list = [
                result
                for result in frame_result.results
                if result.detect_class.class_name == LostVoidDetector.CLASS_INTERACT
            ]
            if exclude_x is not None:
                kept_list = [i for i in icon_list if abs(i.center[0] - exclude_x) > 100]
            else:
                kept_list = icon_list

            if len(kept_list) > 0:
                target = max(kept_list, key=lambda i: i.height)  # 图标越大离得越近
                target_x = target.center[0]
                dx = target_x - self.ctx.controller.standard_width // 2
                log.info(f'入口层朝剩余感叹号迈步 目标x={target_x:.0f} dx={dx:.0f}')
                # 先前进收距离 再按目标偏向横移 最后一步移动方向决定朝向
                self.ctx.controller.move_w(press=True, press_time=0.18, release=True)
                time.sleep(0.1)
                self._sidestep_by_dx(dx)
                time.sleep(0.2)  # 消除惯性
                return

        # 找门(prefer_entry) 或 剩余感叹号不可见: 朝检测到的下层入口图标迈步
        # 前进多一点直接推出NPC交互范围 比盲目蛇形快得多
        entry_icon = None
        for result in frame_result.results:
            if result.detect_class.class_name in (LostVoidDetector.CLASS_INTERACT, LostVoidDetector.CLASS_DISTANCE):
                continue
            if entry_icon is None or result.height > entry_icon.height:
                entry_icon = result
        if entry_icon is not None:
            dx = entry_icon.center[0] - self.ctx.controller.standard_width // 2
            log.info(f'入口层朝下层入口图标迈步 目标x={entry_icon.center[0]:.0f} dx={dx:.0f}')
            self.ctx.controller.move_w(press=True, press_time=0.3, release=True)
            time.sleep(0.1)
            self._sidestep_by_dx(dx)
            time.sleep(0.2)  # 消除惯性
            return

        # 什么图标都没检测到 前进+左右交替兜底
        log.info('入口层未检测到可用图标 前进+交替侧移兜底')
        self.ctx.controller.move_w(press=True, press_time=0.2, release=True)
        time.sleep(0.1)
        if self.entry_door_block_times % 2 == 1:
            self.ctx.controller.move_a(press=True, press_time=0.15, release=True)
        else:
            self.ctx.controller.move_d(press=True, press_time=0.15, release=True)
        time.sleep(0.2)  # 消除惯性

    def _sidestep_by_dx(self, dx: float) -> None:
        """
        按目标图标的水平偏移横移一步 偏得越多步子越大 减少收敛轮数
        :param dx: 目标图标中心相对画面中心的水平偏移(1080p像素)
        """
        if abs(dx) <= 60:
            return
        press_time = min(0.3, 0.1 + abs(dx) / 800)
        if dx < 0:
            self.ctx.controller.move_a(press=True, press_time=press_time, release=True)
        else:
            self.ctx.controller.move_d(press=True, press_time=press_time, release=True)

    @node_from(from_name='非战斗画面识别', status='进入战斗')  # 非挑战类型的 识别开始战斗后
    @node_from(from_name='非战斗画面识别', status=LostVoidMoveByDet.STATUS_IN_BATTLE)  # 移动过程中 识别到战斗
    @node_from(from_name='区域类型初始化', status='战斗区域')  # 区域类型就是战斗的
    @operation_node(name='准备自动战斗')
    def init_auto_op(self) -> OperationRoundResult:
        self.ctx.auto_battle_context.start_auto_battle()
        self.battle_start_time = self.last_screenshot_time
        self.battle_hud_seen = False
        self.not_in_battle_times = 0
        self.exploration_hud_times = 0
        return self.round_success()

    def _is_battle_finished_by_exploration_hud(self) -> bool:
        """按探索态 HUD 判断当前战斗是否已经结束。

        迷失之地大世界普攻按钮常驻，战斗中也不消失，check_battle_state 无法据此区分
        战斗与探索；探索态 HUD（「迷失之地-大世界」id_mark：小地图/TAB 图标 + 战斗-菜单）
        在战斗中隐藏、回到探索态即恢复，且不依赖镜头朝向。战斗结束后若探索目标不在当前
        视野内，YOLO 探索图标与「前往下一个区域」文本都不会命中，仅靠它们会一直保持
        自动战斗输入；本信号用于覆盖这种情况。
        自动战斗开始后先等宽限期（避开进层/开战 HUD 切换），连续命中确认次数才判脱战。
        本次战斗内必须至少观察到一次战斗态 HUD（探索态 HUD 消失）才允许按探索态 HUD 判脱战：
        挑战确认/进层过渡时探索 HUD 可能短暂残留，避免开战前误停自动战斗。
        """
        if self.last_screenshot_time - self.battle_start_time < self.EXPLORATION_HUD_GRACE_SECONDS:
            self.exploration_hud_times = 0
            return False
        if not self.ctx.lost_void.is_exploration_hud(self.last_screenshot):
            if not self.battle_hud_seen:
                log.info('识别到战斗态 HUD（探索态 HUD 消失）')
            self.battle_hud_seen = True
            self.exploration_hud_times = 0
            return False
        if not self.battle_hud_seen:
            self.exploration_hud_times = 0
            return False
        self.exploration_hud_times += 1
        if self.exploration_hud_times < self.EXPLORATION_HUD_CONFIRM_TIMES:
            return False
        self.exploration_hud_times = 0
        log.info('识别到探索态 HUD，判定战斗结束')
        return True

    @node_from(from_name='准备自动战斗')
    @operation_node(name='战斗中', mute=True, timeout_seconds=600)
    def in_battle(self) -> OperationRoundResult:
        self.last_frame_in_battle = self.current_frame_in_battle
        self.current_frame_in_battle = self.ctx.auto_battle_context.check_battle_state(self.last_screenshot, self.last_screenshot_time)

        if self.current_frame_in_battle:  # 当前回到可战斗画面
            if (not self.last_frame_in_battle  # 之前在非战斗画面
                    or self.last_screenshot_time - self.last_det_time >= 0.8  # 0.8秒识别一次
                    or (self.not_in_battle_times > 0 and self.last_screenshot_time - self.last_det_time >= 0.1)  # 之前也识别到脱离战斗 0.1秒识别一次
                    or (self.exploration_hud_times > 0 and self.last_screenshot_time - self.last_det_time >= 0.1)  # 探索态 HUD 已命中 0.1秒确认一次
            ):
                self.last_det_time = self.last_screenshot_time
                if self._is_battle_finished_by_exploration_hud():
                    self.not_in_battle_times = 0
                    self.ctx.auto_battle_context.stop_auto_battle()
                    return self.round_success('识别需移动交互')
                not_in_battle = False
                found_next_region_hint = False

                # 尝试识别下层入口 (道中危机 和 终结之役 不需要识别)
                if self.region_type not in [LostVoidRegionType.ELITE, LostVoidRegionType.BOSS]:
                    try:
                        # 为了不随意打断战斗 这里的识别阈值要高一点
                        frame_result: DetectFrameResult = self.detector.run(
                            image=self.last_screenshot,
                            conf=0.9,
                            run_time=self.last_screenshot_time,
                        )
                        with_interact, with_distance, with_entry = self.detector.is_frame_with_all(frame_result)
                        if with_interact or with_distance or with_entry:
                            not_in_battle = True
                    except Exception as e:
                        # 刚开始可能有一段时间识别报错 有可能是一张图同时在两个onnx里面跑 加入第二次截图观察
                        log.error('战斗中识别交互出现异常', exc_info=e)
                        return self.round_wait()

                # 当前在战斗中
                if not not_in_battle:
                    # 阵亡标识可能闪烁误匹配 连续命中才判定阵亡
                    dead_result = screen_utils.find_area(self.ctx, self.last_screenshot, '战斗画面', '代理人阵亡')
                    if dead_result == FindAreaResultEnum.TRUE:
                        self.agent_dead_times += 1
                    else:
                        self.agent_dead_times = 0

                    if self.agent_dead_times >= 2:
                        self.agent_dead_times = 0
                        self.ctx.auto_battle_context.stop_auto_battle()
                        return self.round_fail(self.STATUS_AGENT_DEAD)

                    area = self.ctx.screen_loader.get_area('迷失之地-大世界', '区域-文本提示')
                    found = screen_utils.find_by_ocr(self.ctx, self.last_screenshot, target_cn='前往下一个区域', area=area)

                    if found:
                        found_next_region_hint = True
                        not_in_battle = True

                # "前往下一个区域" 单次命中即判脱战
                if found_next_region_hint:
                    self.ctx.auto_battle_context.stop_auto_battle()
                    self.not_in_battle_times = 0
                    return self.round_success('识别需移动交互')

                if not_in_battle:
                    self.not_in_battle_times += 1
                else:
                    self.not_in_battle_times = 0

                if self.not_in_battle_times >= 10:
                    self.ctx.auto_battle_context.stop_auto_battle()
                    return self.round_success('识别需移动交互')

                return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)
        else:  # 当前不在战斗画面
            if (self.last_screenshot_time - self.last_check_finish_time >= 1  # 1秒识别一次
                    or (self.not_in_battle_times > 0 and self.last_screenshot_time - self.last_check_finish_time >= 0.1)  # 之前也识别到脱离战斗 0.1秒识别一次
            ):
                self.last_check_finish_time = self.last_screenshot_time

                # 部分情况刚好战斗结束站在交互点上
                interact_result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')

                not_in_battle_screen_name_list = [
                    '迷失之地-武备选择', '迷失之地-通用选择',
                    '迷失之地-挑战结果',
                    '迷失之地-战斗失败'
                ]
                screen_name = self.check_and_update_current_screen(self.last_screenshot, not_in_battle_screen_name_list)

                # 以下情况会出现确认对话框
                # 1. 所有战术棱镜均已升级
                confirm_result = self.round_by_find_and_click_area(
                    screen=self.last_screenshot,
                    screen_name='迷失之地-大世界',
                    area_name='按钮-挑战-确认',
                )

                if screen_name in not_in_battle_screen_name_list or interact_result.is_success or confirm_result.is_success:
                    self.not_in_battle_times += 1
                else:
                    self.not_in_battle_times = 0

                if self.not_in_battle_times >= 3:
                    self.ctx.auto_battle_context.stop_auto_battle()
                    self.not_in_battle_times = 0

                    if screen_name == '迷失之地-战斗失败':
                        return self.round_success(screen_name)
                    else:
                        self.interact_target = LostVoidInteractTarget(name='战斗后', icon='战斗后', after_battle=True)
                        log.info('识别正在交互')
                        return self.round_success('识别正在交互')

                return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

        return self.round_wait(wait_round_time=self.ctx.battle_assistant_config.screenshot_interval)

    @node_from(from_name='交互后处理', status='挑战结果-确定')
    @operation_node(name='挑战结果处理确定')
    def handle_challenge_result_confirm(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(screen_name='迷失之地-挑战结果', area_name='按钮-确定',
                                                   until_not_find_all=[('迷失之地-挑战结果', '按钮-确定')],
                                                   success_wait=1, retry_wait=1)
        if result.is_success:
            return self.round_success(LostVoidRunLevel.STATUS_NEXT_LEVEL, data=LostVoidRegionType.FRIENDLY_TALK.value.value)
        else:
            return result

    @node_from(from_name='交互后处理', status='挑战结果-完成')
    @operation_node(name='挑战结果处理完成')
    def handle_challenge_result_finish(self) -> OperationRoundResult:
        # 由于有动画效果 这里需要识别很多轮 只要有一轮识别到就算有
        result = self.round_by_find_area(self.last_screenshot, '迷失之地-挑战结果', '奖励-零号业绩')
        if result.is_success:
            self.reward_eval_found = True
        result = self.round_by_find_area(self.last_screenshot, '迷失之地-挑战结果', '奖励-丁尼')
        if result.is_success:
            self.reward_dn_found = True

        result = self.round_by_find_and_click_area(screen=self.last_screenshot, screen_name='迷失之地-挑战结果', area_name='按钮-完成',
                                                   until_not_find_all=[('迷失之地-挑战结果', '按钮-完成')],
                                                   success_wait=1, retry_wait=1)
        if result.is_success:
            if self.reward_eval_found:
                # 有业绩点 说明两个都没达成
                self.run_record.eval_point_complete = False
                self.run_record.period_reward_complete = False
            else:
                self.run_record.eval_point_complete = True
                self.run_record.period_reward_complete = not self.reward_dn_found

            if self.run_record.period_reward_complete:
                if self.ctx.env_config.is_debug:
                    self.save_screenshot(prefix='period_reward_complete')

            return self.round_success(LostVoidRunLevel.STATUS_COMPLETE, data=LostVoidRegionType.FRIENDLY_TALK.value.value)
        else:
            return result

    @node_from(from_name='非战斗画面识别', success=False, status=Operation.STATUS_TIMEOUT)
    @node_from(from_name='战斗中', success=False, status=Operation.STATUS_TIMEOUT)
    @node_from(from_name='战斗中', success=False, status=STATUS_AGENT_DEAD)
    @node_notify(when=NotifyTiming.PREVIOUS_DONE, detail=True)
    @operation_node(name='处理寻路失败或阵亡')
    def handle_find_target_fail(self) -> OperationRoundResult:
        interact_class_name = LostVoidDetector.CLASS_INTERACT[5:]
        if (self.region_type == LostVoidRegionType.ENTRY
                and len(self.entry_gear_name_list) > 0
                and interact_class_name not in self.had_been_list):
            # 入口层完成过武备选择后的超时 大多是剩余感叹号被桌子/栅栏遮挡走不到
            # 先放弃感叹号直接找下层入口 不消耗重开次数; 门也走不到会再次超时 走下面的重开
            # 一个武备都没选到的超时保持重开(重摇布局比绕路更划算)
            self.had_been_list.append(interact_class_name)
            self.attempt_start_time = time.time()
            log.info('入口层超时且完成过武备选择 本层放弃感叹号 直接前往下层入口')
            return self.round_success(status='准备重试')

        if self.restart_count < 3:
            self.restart_count += 1
            log.info(f'寻路失败或阵亡，开始第 {self.restart_count} 次重试')
            op = RestartInBattle(self.ctx)
            op_result = op.execute()
            if op_result.success:
                # 重开后重新计时 否则超时导致的重试会立刻再次超时
                self.attempt_start_time = time.time()
                # 重开后回到最初状态 重置本层交互相关状态
                self.had_been_list.clear()
                self.interacted_target_key_list.clear()
                self.entry_gear_name_list.clear()
                self.entry_gear_repeat_times = 0
                self.entry_gear_interact_done = False
                self.entry_door_block_times = 0
                self.ao_fei_li_ya_talked = False
                # 重开后角色位置重置 卡住计数也重新开始 否则上一轮的累计次数会让新一轮直接放弃寻路
                self.stuck_state = LostVoidStuckState()
                # 重试时 按进入下一层的逻辑处理
                return self.round_success(status='准备重试')
            else:
                return self.round_fail(op_result.status)
        else:
            log.info('重试次数已达上限，准备退出挑战')
            return self.round_success('准备最终退出')

    @node_from(from_name='处理寻路失败或阵亡', status='准备最终退出')
    @node_notify(when=NotifyTiming.CURRENT_DONE, detail=True)
    @operation_node(name='保存错误信息')
    def push_error(self) -> OperationRoundResult:
        status = f'{self.previous_node.name}: {self.previous_node.status}'
        # 打开菜单保存现场
        result = self.round_by_find_and_click_area(screen_name='迷失之地-大世界', area_name='迷失之地-TAB')
        time.sleep(1)
        if result.is_success:
            self.screenshot()
            return self.round_fail(status)
        return self.round_retry(f'{status}（打开tab页面失败）')

    @node_from(from_name='保存错误信息', success=False)
    @operation_node(name='失败退出空洞')
    def fail_exit_lost_void(self) -> OperationRoundResult:
        self.ctx.auto_battle_context.stop_auto_battle()
        op = ExitInBattle(self.ctx, '迷失之地-挑战结果', '按钮-完成')
        return self.round_by_op_result(op.execute())

    @node_from(from_name='战斗中', status='迷失之地-战斗失败')
    @node_notify(when=NotifyTiming.PREVIOUS_DONE, detail=True)
    @operation_node(name='处理战斗失败')
    def handle_battle_fail(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(screen_name='迷失之地-战斗失败', area_name='按钮-撤退',
                                                 until_not_find_all=[('迷失之地-战斗失败', '按钮-撤退')],
                                                 success_wait=1, retry_wait=1)

    @node_from(from_name='失败退出空洞')
    @node_from(from_name='处理战斗失败')
    @operation_node(name='点击失败退出完成')
    def handle_fail_exit(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(screen_name='迷失之地-挑战结果', area_name='按钮-完成',
                                                   until_not_find_all=[('迷失之地-挑战结果', '按钮-完成')],
                                                   success_wait=1, retry_wait=1)

        if result.is_success:
            return self.round_success(LostVoidRunLevel.STATUS_COMPLETE, data=LostVoidRegionType.ENTRY.value.value)
        else:
            return result

    def handle_pause(self) -> None:
        ZOperation.handle_pause(self)
        self.ctx.auto_battle_context.stop_auto_battle()

    def handle_resume(self) -> None:
        ZOperation.handle_resume(self)
        if self.current_node.node is not None and self.current_node.node.cn == '战斗中':
            self.ctx.auto_battle_context.resume_auto_battle()


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.lost_void.init_before_run()
    ctx.run_context.start_running()
    ctx.auto_battle_context.init_auto_op(
        sub_dir='auto_battle',
        op_name=ctx.lost_void.get_auto_op_name(),
    )
    op = LostVoidRunLevel(ctx, LostVoidRegionType.ENTRY)
    op.execute()


if __name__ == '__main__':
    __debug()
