from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.conditional_operation.state_recorder import StateRecord
from one_dragon.base.config.auto_battle_accel_config import is_auto_battle_accel_enabled
from one_dragon.base.debug.debug_trace_bus import TimelineTraceItem
from one_dragon.base.matcher.match_result import MatchResult
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_utils import FindAreaResultEnum
from one_dragon.utils import cal_utils, cv2_utils, gpu_executor, str_utils, thread_utils
from one_dragon.utils.log_utils import log
from zzz_od.auto_battle.atomic_op.atomic_op_factory import AtomicOpFactory
from zzz_od.auto_battle.auto_battle_agent_context import AutoBattleAgentContext
from zzz_od.auto_battle.auto_battle_custom_context import AutoBattleCustomContext
from zzz_od.auto_battle.auto_battle_dodge_context import AutoBattleDodgeContext
from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
from zzz_od.auto_battle.auto_battle_state import BattleStateEnum
from zzz_od.auto_battle.auto_battle_state_record_service import (
    AutoBattleStateRecordService,
)
from zzz_od.auto_battle.auto_battle_target_context import AutoBattleTargetContext
from zzz_od.game_data.agent import Agent, AgentEnum

if TYPE_CHECKING:
    from one_dragon.base.geometry.rectangle import Rect
    from zzz_od.context.zzz_context import ZContext


_battle_state_check_executor = ThreadPoolExecutor(thread_name_prefix='od_battle_state_check', max_workers=16)

BTN_BAN_CHECK_INTERVAL: float = 0.02  # 按键禁用的识别间隔秒

# 快速支援头像在槽位裁剪块内的固定落位（模板左上角），1080p 下恒定。
# 槽位 96×96 比模板 76×76 大 20px 且头像居中，实测落位就是正中 (10,10)：
# 843 张 1080p 战斗截图里命中 6 帧，落位全部一致。
_QUICK_AVATAR_POSITION: tuple[int, int] = (10, 10)

# 判定为连携条的最小连通像素数（红条行 + 下方黑条同列同时满足）。
# 实测真连携条帧连通 204~352；必杀技全红无黑条，同列同满足为 0
CHAIN_BAR_MIN_LENGTH: int = 200
# 红条行往下多少像素是黑条（1080p 下红条 y=895，黑条 y=899~901）
CHAIN_BAR_BLACK_OFFSET: int = 4
# 黑条判定：下方 4~6px 三行取最亮通道 V 的最大值，黑条极限 150（必杀技同位置 V >= 236）
CHAIN_BAR_BLACK_V_MAX: int = 150

# 连携头像优先缓存最多保留的最近命中模板数（按角色 + 具体皮肤模板去重）
_CHAIN_AVATAR_CACHE_SIZE: int = 6


class AutoBattleContext:

    def __init__(self, ctx: ZContext):
        self.ctx: ZContext = ctx
        self.agent_context: AutoBattleAgentContext = AutoBattleAgentContext(self.ctx)
        self.dodge_context: AutoBattleDodgeContext = AutoBattleDodgeContext(self.ctx)
        self.custom_context: AutoBattleCustomContext = AutoBattleCustomContext(self.ctx)
        self.target_context: AutoBattleTargetContext = AutoBattleTargetContext(self.ctx)
        self.atomic_op_factory: AtomicOpFactory = AtomicOpFactory(self)
        self.state_record_service: AutoBattleStateRecordService = AutoBattleStateRecordService()

        self.auto_op: AutoBattleOperator | None = None
        self._op_cache: dict[str, AutoBattleOperator] = {}  # 缓存自动战斗配置

        # 识别区域
        self._check_distance_area: ScreenArea | None = None

        # 识别锁 保证每种类型只有1实例在进行识别
        self._check_chain_lock = threading.Lock()
        self._check_quick_lock = threading.Lock()
        self._check_switch_backup_lock = threading.Lock()
        self._check_end_lock = threading.Lock()
        self._check_distance_lock = threading.Lock()

        # 识别间隔
        self._check_chain_interval: float | list[float] = 0
        self._check_quick_interval: float | list[float] = 0
        self._check_switch_backup_interval: float | list[float] = 1
        self._check_end_interval: float | list[float] = 5
        self._check_distance_interval: float | list[float] = 5

        # 上一次识别的时间
        self._last_check_chain_time: float = 0
        self._last_check_quick_time: float = 0
        self._last_check_switch_backup_time: float = 0
        self._last_check_end_time: float = 0
        self._last_check_distance_time: float = 0
        self._last_chain_front_correction_time: float = 0  # 上一次连携前台角色修正的时间
        self._last_chain_agent_desc: str = ''  # 上一次打印的连携角色信息
        self._recent_chain_avatars: list[tuple[Agent, str]] = []  # 本场连携识别命中过的头像模板，最近的在前

        # 识别结果
        self.last_check_in_battle: bool = False  # 是否在战斗画面
        self.last_check_end_result: str | None = None  # 最后一次识别的结束结果
        self.last_check_distance: float = -1  # 最后一次识别的距离
        self.without_distance_times: int = 0  # 没有显示距离的次数
        self.with_distance_times: int = 0  # 有显示距离的次数

        # 自动释放终结技开关
        self.auto_ultimate_enabled: bool = True  # 是否在终结技可用时自动释放

        # 按键禁用状态的首次识别时间 禁用期间不刷新 用于判断已经禁用了多久
        self._btn_ban_first_time: dict[str, float] = {}
        self._last_btn_ban_time: float = 0
        self._last_btn_ban_result: dict[str, bool] = {}

    def init_auto_op(
        self,
        op_name: str,
        sub_dir: str = 'auto_battle'
    ) -> None:
        """
        加载自动战斗指令

        Args:
            sub_dir: 子文件夹
            op_name: 模板名称
        """
        # 先设置为空 防止中途错误又保留了旧的值
        self.auto_op = None

        key = f'{sub_dir}-{op_name}'
        # 只有是从合并文件读取 才使用缓存
        read_from_merged = self.ctx.battle_assistant_config.use_merged_file
        if read_from_merged and key in self._op_cache:
            self.auto_op = self._op_cache[key]
        else:
            self.auto_op = AutoBattleOperator(
                ctx=self,
                sub_dir=sub_dir,
                template_name=op_name,
                read_from_merged=read_from_merged,
            )
            success, msg = self.auto_op.init_before_running()
            if not success:
                raise Exception(msg)

        if read_from_merged and key not in self._op_cache:
            self._op_cache[key] = self.auto_op

        # 识别间隔
        self._check_chain_interval = self.auto_op.check_chain_interval
        self._check_quick_interval = self.auto_op.check_quick_interval
        self._check_switch_backup_interval = 1
        self._check_end_interval = self.auto_op.check_end_interval
        self._check_distance_interval = 5

        # 初始化其它相关内容
        self.agent_context.init_auto_op(auto_op=self.auto_op)
        self.dodge_context.init_auto_op(auto_op=self.auto_op)
        self.target_context.init_auto_op(auto_op=self.auto_op)

    def start_auto_battle(self) -> None:
        """
        开始自动战斗
        """
        if self.auto_op is not None:
            # 清空之前检测到的状态
            self.auto_ultimate_enabled = True  # 默认每次开启自动战斗时 开启自动终结技

            self.init_battle_context()
            self.auto_op.start_running_async()
            self.start_context_async()
            self.clear_all_states()

    def resume_auto_battle(self) -> None:
        """
        恢复自动战斗
        """
        if self.auto_op is not None:
            # 清空之前检测到的状态

            self.auto_op.start_running_async()
            self.start_context_async()
            self.clear_all_states()

    def clear_all_states(self) -> None:
        """
        清空所有之前检测到的状态
        """
        # 获取当前策略实际使用的状态ID，而不是所有可能的状态
        if self.auto_op is None:
            return
        usage_states = self.auto_op.usage_states

        # 禁用状态重新计时 避免状态被重置后仍按旧时间判断
        self._btn_ban_first_time = {}

        # 遍历所有当前策略使用的状态，并将其重置为初始状态
        log.info(f"正在清空 {len(usage_states)} 个状态...")
        for state_id in usage_states:
            recorder = self.state_record_service.get_state_recorder(state_id)
            if recorder is not None:
                recorder.reset_to_initial()
        log.info("所有状态已重置为初始值。")

    def stop_auto_battle(self) -> None:
        """
        停止自动战斗
        Returns:
            None
        """
        if self.auto_op is not None:
            self.auto_op.stop_running()
        self.stop_context()

    def init_battle_context(
            self,
    ) -> None:
        """
        初始化自动战斗上下文 在进入一个新的战斗时调用
        """
        self.agent_context.init_battle_agent_context()
        self.dodge_context.init_battle_dodge_context()

        # 上一次识别的时间
        self._last_check_chain_time: float = 0
        self._last_check_quick_time: float = 0
        self._last_check_switch_backup_time: float = 0
        self._last_check_end_time: float = 0
        self._last_check_distance_time: float = 0
        self._last_chain_front_correction_time: float = 0  # 上一次连携前台角色修正的时间
        self._last_chain_agent_desc = ''
        self._recent_chain_avatars = []

        # 识别结果
        self.last_check_end_result: str | None = None  # 识别战斗结束的结果
        self.without_distance_times: int = 0  # 没有显示距离的次数
        self.with_distance_times: int = 0  # 有显示距离的次数
        self.last_check_distance = -1

        # 新一场战斗 禁用状态重新计时
        self._btn_ban_first_time = {}

    def init_screen_area(self) -> None:
        """
        初始化识别区域 不要每次用的时候再读取
        """
        self._check_distance_area = self.ctx.screen_loader.get_area('战斗画面', '距离显示区域')

        self.area_btn_normal: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-普通攻击')
        # 特殊攻击的禁用图标暂时不检测 要用时取消这行和 ban_check_list 里的注释
        # self.area_btn_special: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-特殊攻击')
        self.area_btn_ultimate: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-终结技')
        self.area_btn_switch: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-切换角色')
        self.area_btn_switch_backup_mark: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-切换后援标记')
        self.area_btn_switch_backup_gray: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '按键-切换后援灰度区域')

        self.area_chain_1: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '连携技-1')
        self.area_chain_2: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '连携技-2')
        self.area_chain_bar: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '连携条')

        self.agent_context.init_screen_area()

    def after_app_shutdown(self) -> None:
        """
        App关闭后进行的操作 关闭一切可能资源操作
        """
        self.stop_auto_battle()
        _battle_state_check_executor.shutdown(wait=False, cancel_futures=True)

        self.agent_context.after_app_shutdown()
        self.dodge_context.after_app_shutdown()
        self.target_context.after_app_shutdown()

    def dodge(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_DODGE.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_DODGE.value + '-松开'
        else:
            e = BattleStateEnum.BTN_DODGE.value

        self.ctx.controller.dodge(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    def switch_next(self, press: bool = False, press_time: float | None = None, release: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_SWITCH_NEXT.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_SWITCH_NEXT.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_NEXT.value
            update_agent = True

        # 切换角色前先松开所有按键，避免按键冲突（系统只能同时按下3个按键）
        if update_agent and not release:
            self._release_keys()

        start_time = time.time()
        self.ctx.controller.switch_next(press=press, press_time=press_time, release=release)

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent:
            # 切换角色的状态时间应该是按键开始时间
            agent_records = self.agent_context.switch_next_agent(start_time, False, check_agent=True)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    def switch_prev(self, press: bool = False, press_time: float | None = None, release: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_SWITCH_PREV.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_SWITCH_PREV.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_PREV.value
            update_agent = True

        # 切换角色前先松开所有按键，避免按键冲突（系统只能同时按下3个按键）
        if update_agent and not release:
            self._release_keys()

        start_time = time.time()
        self.ctx.controller.switch_prev(press=press, press_time=press_time, release=release)

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent:
            # 切换角色的状态时间应该是按键开始时间
            agent_records = self.agent_context.switch_prev_agent(start_time, False, check_agent=True)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    def switch_backup(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_SWITCH_BACKUP.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_SWITCH_BACKUP.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_BACKUP.value

        self.ctx.controller.switch_backup(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    def normal_attack(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_SWITCH_NORMAL_ATTACK.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_SWITCH_NORMAL_ATTACK.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_NORMAL_ATTACK.value

        self.ctx.controller.normal_attack(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    def special_attack(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_SWITCH_SPECIAL_ATTACK.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_SWITCH_SPECIAL_ATTACK.value + '-松开'
        else:
            e = BattleStateEnum.BTN_SWITCH_SPECIAL_ATTACK.value

        self.ctx.controller.special_attack(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    def ultimate(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_ULTIMATE.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_ULTIMATE.value + '-松开'
        else:
            e = BattleStateEnum.BTN_ULTIMATE.value

        self.ctx.controller.ultimate(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))
        self._emit_debug_action(e)

    def chain_left(self, press: bool = False, press_time: float | None = None, release: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_CHAIN_LEFT.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_CHAIN_LEFT.value + '-松开'
        else:
            e = BattleStateEnum.BTN_CHAIN_LEFT.value
            update_agent = True

        start_time = time.time()
        self.ctx.controller.chain_left(press=press, press_time=press_time, release=release)

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent:
            # 切换角色的状态时间应该是按键开始时间
            # 使用正确的连携技逻辑，而不是简单的切换到上一个角色
            agent_records = self.agent_context.chain_left(start_time, False)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    def chain_right(self, press: bool = False, press_time: float | None = None, release: bool = False):
        update_agent = False
        if press:
            e = BattleStateEnum.BTN_CHAIN_RIGHT.value + '-按下'
            update_agent = True
        elif release:
            e = BattleStateEnum.BTN_CHAIN_RIGHT.value + '-松开'
        else:
            e = BattleStateEnum.BTN_CHAIN_RIGHT.value
            update_agent = True

        start_time = time.time()
        self.ctx.controller.chain_right(press=press, press_time=press_time, release=release)

        finish_time = time.time()
        state_records = [StateRecord(e, finish_time)]
        if update_agent:
            # 切换角色的状态时间应该是按键开始时间
            # 使用正确的连携技逻辑，而不是简单的切换到下一个角色
            agent_records = self.agent_context.chain_right(start_time, False)
            for i in agent_records:
                state_records.append(i)
        self.state_record_service.batch_update_states(state_records)
        self._emit_debug_action(e)

    def _emit_debug_action(self, action_name: str) -> None:
        bus = self.ctx.debug_trace_bus
        if not bus.enabled:
            return
        bus.add_timeline(
            TimelineTraceItem(
                category="action",
                title="auto_battle",
                detail=str(action_name),
                level="INFO",
            )
        )

    def move_w(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_W.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_W.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_W.value

        self.ctx.controller.move_w(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    def move_s(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_S.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_S.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_S.value

        self.ctx.controller.move_s(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    def move_a(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_A.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_A.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_A.value

        self.ctx.controller.move_a(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    def move_d(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_MOVE_D.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_MOVE_D.value + '-松开'
        else:
            e = BattleStateEnum.BTN_MOVE_D.value

        self.ctx.controller.move_d(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    def lock(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_LOCK.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_LOCK.value + '-松开'
        else:
            e = BattleStateEnum.BTN_LOCK.value

        self.ctx.controller.lock(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    def chain_cancel(self, press: bool = False, press_time: float | None = None, release: bool = False):
        if press:
            e = BattleStateEnum.BTN_CHAIN_CANCEL.value + '-按下'
        elif release:
            e = BattleStateEnum.BTN_CHAIN_CANCEL.value + '-松开'
        else:
            e = BattleStateEnum.BTN_CHAIN_CANCEL.value

        self.ctx.controller.chain_cancel(press=press, press_time=press_time, release=release)
        finish_time = time.time()
        self.state_record_service.update_state(StateRecord(e, finish_time))

    def quick_assist(self):
        # 切换角色的状态时间应该是按键开始时间
        start_time = time.time()
        pos, state_records = self.agent_context.switch_quick_assist(start_time, False)

        if pos == 2:
            self.ctx.controller.switch_next()
            btn_name = BattleStateEnum.BTN_SWITCH_NEXT.value
        elif pos == 3:
            self.ctx.controller.switch_prev()
            btn_name = BattleStateEnum.BTN_SWITCH_PREV.value
        else:
            return

        finish_time = time.time()
        state_records.append(StateRecord(btn_name, finish_time))
        self.state_record_service.batch_update_states(state_records)

    def switch_by_name(self, agent_name: str) -> None:
        """
        根据代理人名称 切换到指定的代理人
        :param agent_name: 代理人名称
        :return:
        """
        # 切换角色的状态时间应该是按键开始时间
        start_time = time.time()
        pos, state_records = self.agent_context.switch_by_agent_name(agent_name, update_time=start_time, update_state=False)

        if pos == 2:
            self.ctx.controller.switch_next()
            btn_name = BattleStateEnum.BTN_SWITCH_NEXT.value
        elif pos == 3:
            self.ctx.controller.switch_prev()
            btn_name = BattleStateEnum.BTN_SWITCH_PREV.value
        else:
            return

        finish_time = time.time()
        state_records.append(StateRecord(btn_name, finish_time))
        self.state_record_service.batch_update_states(state_records)

    def check_battle_state(
        self,
        screen: MatLike,
        screenshot_time: float,
        check_battle_end_normal_result: bool = False,
        check_battle_end_hollow_result: bool = False,
        check_battle_end_defense_result: bool = False,
        check_distance: bool = False,
        sync: bool = False
    ) -> bool:
        """
        识别战斗状态的总入口
        :return: 当前是否在战斗画面
        """
        normal_attack_available: bool = self.is_normal_attack_btn_available(screen)

        # 普通攻击和终结技各自判断 按钮禁用时中心显示灰白 X 只看圆心区域 外圈进度环不参与
        # 禁用的按钮图标变了 模板匹配不到 不能当成离开战斗 否则战斗结束识别会被误触发
        ban_check_list: list[tuple[str, ScreenArea, str]] = [
            (BattleStateEnum.STATUS_NORMAL_ATTACK_BAN.value, self.area_btn_normal, 'btn_ban_normal_attack'),
            # 特殊攻击的禁用图标暂时不检测 要用时取消下面的注释
            # (BattleStateEnum.STATUS_SPECIAL_BAN.value, self.area_btn_special, 'btn_ban_special_attack'),
            (BattleStateEnum.STATUS_ULTIMATE_BAN.value, self.area_btn_ultimate, 'btn_ban_ultimate'),
        ]

        ban_result: dict[str, bool] = self.check_btn_ban(screen, ban_check_list)
        in_battle: bool = normal_attack_available or ban_result.get(BattleStateEnum.STATUS_NORMAL_ATTACK_BAN.value, False)

        self.last_check_in_battle = in_battle
        if normal_attack_available:
            self.state_record_service.update_state(
                StateRecord(BattleStateEnum.STATUS_NORMAL_ATTACK_READY.value, screenshot_time))
        else:
            # 离开战斗(普攻按钮消失):立即清状态,不依赖默认时间窗口在战后自然失效,
            # 避免战后残留的"按键可用"让 速切模板-通用 兜底继续发普攻(#2157)
            self.state_record_service.update_state(
                StateRecord(BattleStateEnum.STATUS_NORMAL_ATTACK_READY.value, is_clear=True))

        ban_state_records = self._update_btn_ban_states(ban_result, screenshot_time)
        if len(ban_state_records) > 0:
            self.state_record_service.batch_update_states(ban_state_records)

        # 红条比连携头像早出现，必须每帧同步检测，不能排在头像识别后面
        bar_length = self._check_chain_bar(screen)
        if bar_length >= CHAIN_BAR_MIN_LENGTH:
            self.state_record_service.update_state(
                StateRecord('连携技-准备', screenshot_time, value=bar_length)
            )

        future_list: list[Future] = []

        # 终结技被禁用说明进入了首领封招阶段 这段交互对时间极度敏感 脚本慢 0.1 秒以上就格挡不到
        # 期间角色无法攻击 其他识别都没有意义 继续跑只会占住线程池和 GPU 把下一帧的普攻禁用检测推后
        # 所以只保留普攻可用和两个禁用状态的识别与写回 战斗结束检测在 else 分支 不受这里影响
        if in_battle and ban_result.get(BattleStateEnum.STATUS_ULTIMATE_BAN.value, False):
            return in_battle

        # 统一提交检测任务
        if in_battle:
            # 闪避相关
            audio_future = _battle_state_check_executor.submit(self.dodge_context.check_dodge_audio, screenshot_time)
            future_list.append(audio_future)
            if self.ctx.model_config.flash_classifier_gpu:
                future_list.append(gpu_executor.submit(self.dodge_context.check_dodge_flash, screen, screenshot_time, audio_future))
            else:
                future_list.append(_battle_state_check_executor.submit(self.dodge_context.check_dodge_flash, screen, screenshot_time, audio_future))

            # 角色状态
            future_list.append(_battle_state_check_executor.submit(self.agent_context.check_agent_related, screen, screenshot_time))

            # 目标状态
            future_list.append(_battle_state_check_executor.submit(self.target_context.run_all_checks, screen, screenshot_time))

            # 快速支援
            future_list.append(_battle_state_check_executor.submit(self.check_quick_assist, screen, screenshot_time))
            future_list.append(_battle_state_check_executor.submit(self.check_switch_backup, screen, screenshot_time))

            # 距离
            if check_distance:
                if self.ctx.model_config.ocr_use_gpu:
                    future_list.append(gpu_executor.submit(self._check_distance_with_lock, screen, screenshot_time))
                else:
                    future_list.append(_battle_state_check_executor.submit(self._check_distance_with_lock, screen, screenshot_time))
        else:
            # 连携
            future_list.append(_battle_state_check_executor.submit(self.check_chain_attack, screen, screenshot_time))

            # 战斗结束
            check_battle_end = check_battle_end_normal_result or check_battle_end_hollow_result or check_battle_end_defense_result
            if check_battle_end:
                if self.ctx.model_config.ocr_use_gpu:
                    executor = gpu_executor
                else:
                    executor = _battle_state_check_executor
                future_list.append(executor.submit(
                    self._check_battle_end,
                    screen, screenshot_time,
                    check_battle_end_normal_result, check_battle_end_hollow_result, check_battle_end_defense_result
                ))

        # 统一处理结果
        for future in future_list:
            future.add_done_callback(thread_utils.handle_future_result)

        if sync:
            for future in future_list:
                future.result()

        return in_battle

    def check_chain_attack(self, screen: MatLike, screenshot_time: float) -> None:
        """
        识别连携技
        """
        if not self._check_chain_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_chain_time < cal_utils.random_in_range(self._check_chain_interval):
                # 还没有达到识别间隔
                return
            self._last_check_chain_time = screenshot_time

            self._check_chain_attack_in_parallel(screen, screenshot_time)
        except Exception:
            log.error('识别连携技出错', exc_info=True)
        finally:
            self._check_chain_lock.release()

    def _check_chain_attack_in_parallel(self, screen: MatLike, screenshot_time: float):
        """
        并行识别连携技角色
        """
        c1 = cv2_utils.crop_image_only(screen, self.area_chain_1.rect)
        c2 = cv2_utils.crop_image_only(screen, self.area_chain_2.rect)

        possible_agents = self.agent_context.get_possible_agent_list()
        # 开加速时先尝试本场连携里已经识别出来的头像模板；都不达标再回退原版全量候选
        accel_enabled = is_auto_battle_accel_enabled()
        recent_avatars = tuple(self._recent_chain_avatars) if accel_enabled else ()

        # 连携技角色识别
        result_agent_list: list[Agent | None] = []
        matched_avatar_list: list[tuple[Agent, str] | None] = []
        future_list: list[Future] = []
        future_list.append(_battle_state_check_executor.submit(
            self._match_chain_avatar_in, c1, possible_agents, self.area_chain_1.rect, recent_avatars))
        future_list.append(_battle_state_check_executor.submit(
            self._match_chain_avatar_in, c2, possible_agents, self.area_chain_2.rect, recent_avatars))

        for future in future_list:
            try:
                future.add_done_callback(thread_utils.handle_future_result)
                result = future.result()
                matched_avatar_list.append(result)
                result_agent_list.append(None if result is None else result[0])
            except Exception:
                log.error('识别连携技角色头像失败', exc_info=True)
                matched_avatar_list.append(None)
                result_agent_list.append(None)

        if accel_enabled:
            self._remember_chain_avatars([m for m in matched_avatar_list if m is not None])

        state_records: list[StateRecord] = []
        chain_agent_names: set[str] = set()  # 连携技上的角色名称列表
        for i in range(len(result_agent_list)):
            if result_agent_list[i] is None:
                continue
            state_records.append(StateRecord(f'连携技-{i + 1}-{result_agent_list[i].agent_name}', screenshot_time))
            state_records.append(StateRecord(f'连携技-{i + 1}-{result_agent_list[i].agent_type.value}', screenshot_time))
            chain_agent_names.add(result_agent_list[i].agent_name)

        if len(state_records) > 0:
            # 检测到连携（失衡）时输出左右连携角色
            chain_desc = ' | '.join(
                f'连携技-{i + 1}={a.agent_name}({a.agent_type.value})' if a is not None else f'连携技-{i + 1}=未识别'
                for i, a in enumerate(result_agent_list)
            )
            if chain_desc != self._last_chain_agent_desc:
                self._last_chain_agent_desc = chain_desc
                log.info(f'检测到连携，左右连携：{chain_desc}')

            # 有其中一个能识别时 另一个不能识别的就是邦布
            for i in range(len(result_agent_list)):
                if result_agent_list[i] is not None:
                    continue
                state_records.append(StateRecord(f'连携技-{i + 1}-邦布', screenshot_time))

            state_records.append(StateRecord(BattleStateEnum.STATUS_CHAIN_READY.value, screenshot_time))
            self.state_record_service.batch_update_states(state_records)

            # 检查连携前台角色修正冷却（避免切人过程中重复检测导致误判）
            if screenshot_time - self._last_chain_front_correction_time < 1.0:
                return

            # 记录本次检测时间，无论是否需要切换都进入冷却
            self._last_chain_front_correction_time = screenshot_time

            # 从状态记录系统获取当前前台角色（与UI显示保持一致）
            front_agent_name = None
            for agent_enum in AgentEnum:
                agent_name = agent_enum.value.agent_name
                state_name = f'前台-{agent_name}'
                recorder = self.state_record_service.get_state_recorder(state_name)
                if recorder is not None and recorder.last_record_time > 0:
                    front_agent_name = agent_name
                    break

            # 检查前台角色是否在连携技列表中
            if front_agent_name and front_agent_name in chain_agent_names:
                # 前台角色在连携技列表中，找到第一个不在连携技列表中的后台角色
                team_info = self.agent_context.team_info
                if team_info.agent_list and len(team_info.agent_list) > 0:
                    for i in range(1, len(team_info.agent_list)):
                        back_agent = team_info.agent_list[i].agent
                        if back_agent and back_agent.agent_name not in chain_agent_names:
                            # 切换到这个后台角色
                            log.info(f'前台角色 {front_agent_name} 在连携技中，切换到 {back_agent.agent_name}')
                            self.switch_by_name(back_agent.agent_name)
                            break

    def _remember_chain_avatars(self, matched_avatars: list[tuple[Agent, str]]) -> None:
        """
        把本帧命中的连携头像模板移到最近使用列表最前，同一模板只保留一项。
        """
        recent = list(self._recent_chain_avatars)
        for agent, template_id in reversed(matched_avatars):
            recent = [
                (a, t) for a, t in recent
                if not (a.agent_id == agent.agent_id and t == template_id)
            ]
            recent.insert(0, (agent, template_id))
        self._recent_chain_avatars = recent[:_CHAIN_AVATAR_CACHE_SIZE]

    def _match_chain_agent_in(self, img: MatLike, possible_agents: list[tuple[Agent, str | None]] | None, area_rect: Rect) -> Agent | None:
        """
        在候选列表重匹配角色
        :param img: 裁剪好的连携技头像图片
        :param possible_agents: 候选角色列表
        :param area_rect: 裁剪区域，用于 overlay 识别框坐标偏移
        :return:
        """
        matched = self._match_chain_avatar_in(img, possible_agents, area_rect)
        return None if matched is None else matched[0]

    def _match_chain_avatar_in(
        self,
        img: MatLike,
        possible_agents: list[tuple[Agent, str | None]] | None,
        area_rect: Rect,
        recent_avatars: tuple[tuple[Agent, str], ...] = (),
    ) -> tuple[Agent, str] | None:
        """
        识别连携头像，同时返回命中的具体模板。
        加速开启且本场有已识别头像时，先把这些模板放在最前面并取其中最高分；
        最近命中的模板都达不到 0.8 时，按原版候选顺序全量扫描（已试过的模板不重复匹配）。
        加速关闭时不使用缓存，匹配顺序和返回值与上游原版一致。
        """
        prefix = 'avatar_chain_'
        accel_enabled = is_auto_battle_accel_enabled()
        checked_templates: set[tuple[str, str]] = set()
        bus = getattr(self.ctx, 'debug_trace_bus', None)
        if bus is not None:
            bus.set_crop_offset(area_rect.x1, area_rect.y1)
        try:
            if accel_enabled and recent_avatars:
                best_agent: Agent | None = None
                best_template_id: str | None = None
                best_confidence: float = 0.0
                for agent, template_id in recent_avatars:
                    key = (agent.agent_id, template_id)
                    if key in checked_templates:
                        continue
                    checked_templates.add(key)
                    template_to_check = prefix + template_id
                    if self.ctx.template_loader.get_template('battle', template_to_check) is None:
                        continue
                    mrl = self.ctx.tm.match_template(img, 'battle', template_to_check, threshold=0.8)
                    if mrl.max is not None and mrl.max.confidence > best_confidence:
                        best_agent = agent
                        best_template_id = template_id
                        best_confidence = mrl.max.confidence
                if best_agent is not None and best_template_id is not None:
                    return best_agent, best_template_id

            for agent, specific_template_id in possible_agents:
                for template_id in agent.get_template_id_priority_list(specific_template_id):
                    key = (agent.agent_id, template_id)
                    if key in checked_templates:
                        continue
                    checked_templates.add(key)
                    template_to_check = prefix + template_id
                    if self.ctx.template_loader.get_template('battle', template_to_check) is None:
                        continue
                    mrl = self.ctx.tm.match_template(img, 'battle', template_to_check, threshold=0.8)
                    if mrl.max is not None:
                        return agent, template_id
        finally:
            if bus is not None:
                bus.reset_crop_offset()

        return None

    def _check_chain_bar(self, screen: MatLike) -> int:
        """
        连携条判定：红条行 + 下方黑条同列同时满足，返回最长连通列数
        :return: 同时满足红色与下方黑条的最长连通列数，0 表示未命中
        """
        try:
            r = self.area_chain_bar.rect
            line = screen[r.y1:r.y2, r.x1:r.x2]
            if line.size == 0:
                return 0
            hsv = cv2.cvtColor(line, cv2.COLOR_RGB2HSV)
            h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
            # 阈值取框内红条像素的极限值：h 0~9 / 178~179、s >= 189、v >= 235
            red = (((h <= 9) | (h >= 178)) & (s >= 189) & (v >= 235)).reshape(-1)

            # 红条下方固定偏移处找黑条：必杀技全红无黑条，靠这条排除误判
            black_part = screen[r.y1 + CHAIN_BAR_BLACK_OFFSET:r.y1 + CHAIN_BAR_BLACK_OFFSET + 3, r.x1:r.x2]
            if black_part.shape[0] < 3:
                return 0
            black_v = cv2.cvtColor(black_part, cv2.COLOR_RGB2HSV)[..., 2].max(axis=0)
            black = black_v <= CHAIN_BAR_BLACK_V_MAX

            both = red & black
            longest = 0
            run = 0
            for x in both:
                if x:
                    run += 1
                    if run > longest:
                        longest = run
                else:
                    run = 0
            return longest
        except Exception:
            log.error('检测连携条失败', exc_info=True)
            return 0

    def check_quick_assist(self, screen: MatLike, screenshot_time: float) -> None:
        """
        识别快速支援
        """
        if not self._check_quick_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_quick_time < cal_utils.random_in_range(self._check_quick_interval):
                # 还没有达到识别间隔
                return
            self._last_check_quick_time = screenshot_time

            part = cv2_utils.crop_image_only(screen, self.area_btn_switch.rect)

            possible_agents = self.agent_context.get_possible_agent_list()

            agent = self._match_quick_assist_agent_in(part, possible_agents, self.area_btn_switch.rect)

            if agent is not None:
                state_records: list[StateRecord] = [
                    StateRecord(f'快速支援-{agent.agent_name}', screenshot_time),
                    StateRecord(f'快速支援-{agent.agent_type.value}', screenshot_time),
                    StateRecord(BattleStateEnum.STATUS_QUICK_ASSIST_READY.value, screenshot_time),
                ]
                self.state_record_service.batch_update_states(state_records)
        except Exception:
            log.error('识别快速支援失败', exc_info=True)
        finally:
            self._check_quick_lock.release()

    def check_switch_backup(self, screen: MatLike, screenshot_time: float) -> None:
        """
        识别切换后援按键是否可用
        """
        if not self._check_switch_backup_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_switch_backup_time < cal_utils.random_in_range(self._check_switch_backup_interval):
                # 还没有达到识别间隔
                return
            self._last_check_switch_backup_time = screenshot_time

            if self._is_switch_backup_ready(screen):
                self.state_record_service.update_state(
                    StateRecord(BattleStateEnum.STATUS_SWITCH_BACKUP_READY.value, screenshot_time)
                )
        except Exception:
            log.error('识别切换后援失败', exc_info=True)
        finally:
            self._check_switch_backup_lock.release()

    def _is_switch_backup_ready(self, screen: MatLike) -> bool:
        """
        通过后援按钮标记与灰度区域的颜色特征，判断当前是否可切换后援。
        """
        mark_part = cv2_utils.crop_image_only(screen, self.area_btn_switch_backup_mark.rect)
        gray_part = cv2_utils.crop_image_only(screen, self.area_btn_switch_backup_gray.rect)

        return self._is_switch_backup_mark_black(mark_part) and self._is_switch_backup_gray_area_colorful(gray_part)

    @staticmethod
    def _is_switch_backup_mark_black(part: MatLike) -> bool:
        """
        判断后援标记内部是否基本全黑。
        """
        if part is None or part.size == 0:
            return False

        hsv = cv2.cvtColor(part, cv2.COLOR_RGB2HSV)
        saturation = hsv[:, :, 1]
        value = hsv[:, :, 2]

        black_mask = (saturation <= 10) & (value <= 20)
        black_ratio = float(np.mean(black_mask))
        return black_ratio >= 0.9

    @staticmethod
    def _is_switch_backup_gray_area_colorful(part: MatLike) -> bool:
        """
        判断后援按钮灰度区域是否已经明显变成彩色。
        """
        if part is None or part.size == 0:
            return False

        hsv = cv2.cvtColor(part, cv2.COLOR_RGB2HSV)
        saturation = hsv[:, :, 1]
        value = hsv[:, :, 2]

        colorful_mask = (saturation >= 40) & (value >= 90)
        gray_mask = (saturation <= 10) & (np.abs(value.astype(np.int16) - 150) <= 20)

        colorful_ratio = float(np.mean(colorful_mask))
        gray_ratio = float(np.mean(gray_mask))

        if colorful_ratio < 0.5:
            return False

        return gray_ratio <= 0.2

    def _match_quick_assist_agent_in(self, img: MatLike, possible_agents: list[tuple[Agent, str | None]] | None, area_rect: Rect) -> Agent | None:
        """
        在候选列表重匹配角色
        :param img: 裁剪好的快速支援头像图片
        :param possible_agents: 候选角色列表
        :param area_rect: 裁剪区域，用于 overlay 识别框坐标偏移
        :return:
        """
        prefix = 'avatar_quick_'
        bus = getattr(self.ctx, 'debug_trace_bus', None)
        if bus is not None:
            bus.set_crop_offset(area_rect.x1, area_rect.y1)
        try:
            for agent, specific_template_id in possible_agents:
                for template_id in agent.get_template_id_priority_list(specific_template_id):
                    template_to_check = prefix + template_id
                    if self.ctx.template_loader.get_template('battle', template_to_check) is None:
                        continue
                    mrl = self.ctx.tm.match_template_blackout(
                        img, 'battle', template_to_check, _QUICK_AVATAR_POSITION,
                        threshold=0.8)
                    if mrl.max is not None:
                        return agent
        finally:
            if bus is not None:
                bus.reset_crop_offset()

        return None

    def _check_battle_end(self, screen: MatLike, screenshot_time: float,
                          check_battle_end_normal_result: bool,
                          check_battle_end_hollow_result: bool,
                          check_battle_end_defense_result: bool = False,) -> None:
        if not self._check_end_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_end_time < cal_utils.random_in_range(self._check_end_interval):
                # 还没有达到识别间隔
                return
            self._last_check_end_time = screenshot_time

            if check_battle_end_hollow_result:
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-战斗', area_name='挑战结果')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '零号空洞-挑战结果'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-事件', area_name='背包')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '零号空洞-背包'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-战斗', area_name='鸣徽-确定')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '鸣徽-确定'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='零号空洞-战斗', area_name='结算周期上限-确认')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '零号空洞-结算周期上限'
                    return

            if check_battle_end_defense_result:
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='式舆防卫战', area_name='战斗结束-退出')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '战斗结束-退出'
                    return

                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='式舆防卫战', area_name='战斗结束-撤退')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '战斗结束-撤退'
                    return

            if check_battle_end_normal_result:
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='战斗画面', area_name='战斗结果-完成')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '普通战斗-完成'
                    return
                result = screen_utils.find_area(ctx=self.ctx, screen=screen,
                                                screen_name='战斗画面', area_name='战斗结果-撤退')
                if result == FindAreaResultEnum.TRUE:
                    self.last_check_end_result = '普通战斗-撤退'
                    return

            self.last_check_end_result = None
        except Exception:
            log.error('识别战斗结束失败', exc_info=True)
        finally:
            self._check_end_lock.release()

    def _check_distance_with_lock(self, screen: MatLike, screenshot_time: float) -> None:
        if not self._check_distance_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_distance_time < cal_utils.random_in_range(self._check_distance_interval):
                # 还没有达到识别间隔
                return

            self._last_check_distance_time = screenshot_time

            self.check_battle_distance(screen)
        except Exception:
            log.error('识别距离失败', exc_info=True)
        finally:
            self._check_distance_lock.release()

    def check_battle_distance(self, screen: MatLike, last_distance: float | None = None) -> MatchResult:
        """
        识别画面上显示的距离
        :param screen:
        :param last_distance: 上一次使用的距离 极少数情况会出现多个距离 这个时候转动画面保持向特定的距离转动
        :return:
        """
        area = self._check_distance_area
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
        )

        distance: float | None = None
        mr: MatchResult | None = None
        for ocr_result in ocr_result_list:
            ocr_word = ocr_result.data
            last_idx = ocr_word.rfind('m')
            if last_idx == -1:
                continue
            pre_str = ocr_word[:last_idx]
            distance = str_utils.get_positive_float(pre_str, None)
            if distance is None:
                continue

            tmp_mr = MatchResult(
                ocr_result.confidence,
                ocr_result.x,
                ocr_result.y,
                ocr_result.w,
                ocr_result.h,
                data=distance
            )

            # 极少数情况下会出现多个距离
            mid_x = self.ctx.project_config.screen_standard_width // 2
            if mr is None:
                mr = tmp_mr
            elif last_distance is not None:
                # 有上一次记录时 需要继续使用上一次的
                if abs(tmp_mr.data - last_distance) < abs(mr.data - last_distance):
                    mr = tmp_mr
            elif abs(tmp_mr.center.x - mid_x) < abs(mr.center.x - mid_x):
                # 选离中间最近的
                mr = tmp_mr

        if mr is not None:
            self.without_distance_times = 0
            self.with_distance_times += 1
            self.last_check_distance = distance
            self._check_distance_interval = 1  # 识别到距离的话 减少识别间隔
        else:
            self.without_distance_times += 1
            self.with_distance_times = 0
            self.last_check_distance = -1
            self._check_distance_interval = 5

        return mr

    def is_normal_attack_btn_available(self, screen: MatLike) -> bool:
        """
        识别普通攻击按钮是否存在 用了粗略判断是否在战斗画面 2~3ms
        :param screen:
        :return:
        """
        mrl = self.ctx.tm.crop_and_match_template(
            screen, self.area_btn_normal.rect, 'battle', 'btn_normal_attack',
            threshold=0.9,
        )
        return mrl.max is not None

    def check_btn_ban(self, screen: MatLike,
                      ban_check_list: list[tuple[str, ScreenArea, str]]) -> dict[str, bool]:
        """
        识别按键是否处于禁用态 禁用时按钮中心显示灰白 X
        :param screen: 游戏画面
        :param ban_check_list: 需要识别的 (状态名, 按钮区域, 模板ID) 列表
        :return: 状态名 -> 是否禁用
        """
        now = time.time()
        if now - self._last_btn_ban_time < BTN_BAN_CHECK_INTERVAL:
            return self._last_btn_ban_result
        self._last_btn_ban_time = now

        future_list: list[Future] = []
        for _, area, template_id in ban_check_list:
            future_list.append(_battle_state_check_executor.submit(
                self._match_btn_ban_gray, screen, area, template_id,
            ))

        result: dict[str, bool] = {}
        for (state_name, _, _), future in zip(ban_check_list, future_list, strict=True):
            try:
                result[state_name] = future.result()
            except Exception:
                log.error('识别按键禁用状态失败 %s', state_name, exc_info=True)

        self._last_btn_ban_result = result
        return result

    def _match_btn_ban_gray(self, screen: MatLike, area: ScreenArea, template_id: str) -> bool:
        """
        灰度识别按键禁用图标
        禁用图标是灰白的 X 颜色不提供额外信息 灰度匹配比彩色快四倍 判定结果一致
        :param screen: 游戏画面
        :param area: 按钮区域
        :param template_id: 禁用图标模板ID
        :return: 是否命中禁用图标
        """
        part = cv2_utils.crop_image_only(screen, area.rect)
        part_gray = cv2.cvtColor(part, cv2.COLOR_RGB2GRAY)
        # 裁剪后的小图原点是 (0,0) 匹配前把区域左上角压进偏移 调试覆盖层才能把框画在真实位置
        bus = self.ctx.tm.debug_trace_bus
        if bus is not None:
            parent_x, parent_y = bus.crop_offset
            bus.set_crop_offset(parent_x + area.rect.x1, parent_y + area.rect.y1)
        try:
            mrl = self.ctx.tm.match_template(part_gray, 'battle', template_id,
                                             template_type='gray', threshold=0.9)
        finally:
            if bus is not None:
                bus.reset_crop_offset()
        return mrl.max is not None

    def _update_btn_ban_states(self, ban_result: dict[str, bool], screenshot_time: float) -> list[StateRecord]:
        """
        更新按键禁用状态
        禁用与可用是两套独立信号 可以同时成立
        本次没有识别的状态视为未禁用 会清掉禁用状态 这样禁用解除后能及时复位
        禁用期间只记录首次识别到的时间 不刷新 因此可以用 [状态, 时间下限, 时间上限] 判断已经禁用了多久
        :param ban_result: 状态名 -> 是否禁用
        :param screenshot_time: 截图时间
        :return: 需要投递的状态记录
        """
        state_records: list[StateRecord] = []
        for state_name in [BattleStateEnum.STATUS_NORMAL_ATTACK_BAN.value,
                           # 特殊攻击的禁用图标暂时不检测 要用时取消下面的注释
                           # BattleStateEnum.STATUS_SPECIAL_BAN.value,
                           BattleStateEnum.STATUS_ULTIMATE_BAN.value]:
            if ban_result.get(state_name, False):
                if state_name in self._btn_ban_first_time:
                    continue  # 已经在禁用中 不刷新时间
                self._btn_ban_first_time[state_name] = screenshot_time
                state_records.append(StateRecord(state_name, screenshot_time))
            elif state_name in self._btn_ban_first_time:
                del self._btn_ban_first_time[state_name]
                state_records.append(StateRecord(state_name, is_clear=True))

        return state_records

    def start_context_async(self) -> None:
        """
        启动上下文
        :return:
        """
        self.dodge_context.start_context_async()

    def stop_context(self) -> None:
        """
        暂停上下文
        :return:
        """
        self.dodge_context.stop_context()

        log.info('松开所有按键')
        self._release_keys()
        self.switch_next(release=True)
        self.switch_prev(release=True)
        self.switch_backup(release=True)
        self.lock(release=True)
        self.ultimate(release=True)
        self.chain_cancel(release=True)
        self.chain_left(release=True)
        self.chain_right(release=True)

    def _release_keys(self) -> None:
        """
        松开可能影响下一个角色的按键，避免按键冲突（系统只能同时按下3个按键）
        :return:
        """
        self.dodge(release=True)
        self.normal_attack(release=True)
        self.special_attack(release=True)
        self.move_w(release=True)
        self.move_s(release=True)
        self.move_a(release=True)
        self.move_d(release=True)
