from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import TYPE_CHECKING

from cv2.typing import MatLike

from one_dragon.base.conditional_operation.state_recorder import (
    StateRecord,
    StateRecorder,
)
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.utils import cal_utils, cv2_utils, thread_utils
from one_dragon.utils.log_utils import log
from zzz_od.auto_battle.agent_state import agent_state_checker
from zzz_od.auto_battle.auto_battle_state import BattleStateEnum
from zzz_od.game_data.agent import (
    Agent,
    AgentEnum,
    AgentStateCheckWay,
    AgentStateDef,
    CommonAgentStateEnum,
)

if TYPE_CHECKING:
    from one_dragon.base.geometry.rectangle import Rect
    from one_dragon.base.matcher.match_result import MatchResultList
    from one_dragon.base.screen.template_info import TemplateInfo
    from zzz_od.auto_battle.auto_battle_operator import AutoBattleOperator
    from zzz_od.context.zzz_context import ZContext

_battle_agent_context_executor = thread_utils.RunContextExecutor(thread_name_prefix='od_battle_agent_context', max_workers=16)

_AGENT_LIST_DIFF_SECONDS: float = 30.0  # 名单持续对不上这个时长就重新全量识别 太短会在换人换位的过渡期反复全量

# 战斗头像槽位的固定落位 = 头像模板左上角在槽位裁剪块内的坐标，1080p 下恒定。
# 前台槽位头像左对齐，但 avatar_1_ 有两套采集框（134x51 宽框 / 150x50 老尺寸宽框），
# 框宽不同起点就不同，必须按模板宽度分别给；后台槽位按槽位序号各给一个常量，
# 实测头像-3-2 落 10、头像-3-3 落 9、头像-2-2 落 9（843 张 1080p 战斗截图标定）。
_AVATAR_POSITION_FRONT: dict[int, tuple[int, int]] = {
    134: (24, 10),
    150: (10, 10),
}
# key 是 _check_agent_in_parallel 里的槽位序号：1=头像-3-2、2=头像-3-3、3=头像-2-2
_AVATAR_POSITION_BACK: dict[int, tuple[int, int]] = {
    1: (10, 10),
    2: (9, 10),
    3: (9, 10),
}

_agent_state_check_method: dict[AgentStateCheckWay, Callable] = {
    AgentStateCheckWay.COLOR_RANGE_CONNECT: agent_state_checker.check_cnt_by_color_range,
    AgentStateCheckWay.COLOR_RANGE_EXIST: agent_state_checker.check_exist_by_color_range,
    AgentStateCheckWay.BACKGROUND_GRAY_RANGE_LENGTH: agent_state_checker.check_length_by_background_gray,
    AgentStateCheckWay.FOREGROUND_GRAY_RANGE_LENGTH: agent_state_checker.check_length_by_foreground_gray,
    AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH: agent_state_checker.check_length_by_foreground_color,
    AgentStateCheckWay.TEMPLATE_NOT_FOUND: agent_state_checker.check_template_not_found,
    AgentStateCheckWay.TEMPLATE_FOUND: agent_state_checker.check_template_found,
    AgentStateCheckWay.COLOR_CHANNEL_MAX_RANGE_EXIST: agent_state_checker.check_exist_by_color_channel_max_range,
    AgentStateCheckWay.COLOR_CHANNEL_EQUAL_RANGE_CONNECT: agent_state_checker.check_cnt_by_color_channel_equal_range,
}


class AgentInfo:

    def __init__(self, agent: Agent | None, energy: int = 0,
                 special_ready: bool = False,
                 ultimate_ready: bool = False,
                 matched_template_id: str | None = None):
        self.agent: Agent = agent
        self.matched_template_id: str | None = matched_template_id  # 上次成功匹配的模板ID
        self.energy: int = energy  # 能量
        self.special_ready: bool = special_ready  # 特殊技
        self.ultimate_ready: bool = ultimate_ready  # 终结技


class TeamInfo:

    def __init__(self, agent_keys: list[str] | None = None):
        self.agent_list: list[AgentInfo] = []
        self._assist_order: tuple[str, ...] = ()
        self._assist_attempts: int = 0
        self.preset_agents: list[Agent] = []  # 预置候选代理人（仅作候选范围比对，不代表已确认上场）

        if agent_keys:
            for agent_key in agent_keys:
                if not agent_key or agent_key == 'unknown':
                    continue
                for agent_enum in AgentEnum:
                    if agent_key in (agent_enum.value.agent_name, agent_enum.value.agent_id):
                        self.preset_agents.append(agent_enum.value)
                        break

        self.should_check_all_agents: bool = len(self.preset_agents) == 0  # 是否应该检查所有角色
        self.preset_pending: bool = len(self.preset_agents) > 0  # 预置候选尚未在画面上完整确认
        self.preset_miss_count: int = 0  # 预置候选连续未完整匹配的次数
        self.agent_list_diff_since: float = 0  # 名单开始持续不一致的时间 0 表示还没开始计
        self.agent_count_max: int = 0  # 全量识别期间认到过的最多人数 用来识别残缺结果
        self.update_agent_lock = threading.Lock()
        self.agent_update_time: float = 0  # 识别角色的更新时间

    def update_agent_list(self,
                          current_agent_list: list[tuple[Agent, str | None]],
                          energy_list: list[int],
                          special_list: list[int],
                          ultimate_list: list[int],
                          update_time: float,) -> bool:
        """
        更新角色列表
        :param current_agent_list: 新的角色列表及匹配的模板ID
        :param energy_list: 能量列表
        :param special_list: 特殊技列表
        :param ultimate_list: 终结技列表
        :param update_time: 更新时间
        :return: 本次是否更新了
        """
        with self.update_agent_lock:
            if update_time < self.agent_update_time:  # 可能是过时的截图 不改变任何状态直接返回
                return False

            same_as_confirmed: bool = self.is_same_agent_list(current_agent_list)

            preset_just_confirmed: bool = False
            if self.should_check_all_agents:
                current_count: int = len(current_agent_list)
                if current_count > self.agent_count_max:
                    # 认出了更多位子 说明之前的结果更不完整 以这次为准
                    self.agent_count_max = current_count
                if current_count < self.agent_count_max:
                    # 比认出过的最多人数还少 说明这次有后台位子没配上
                    # 拿这种残缺名单当基准 全量会提前结束 之后只查这几位 后台就再也认不出来
                    return False

                if same_as_confirmed:
                    # 名单跟已确认的一致 说明认准了 直接退出全量
                    self.should_check_all_agents = False
                    self.preset_pending = False
                    log.debug("停止识别新角色")
            elif self.preset_pending:
                recognized_ids = {agent.agent_id for agent, _ in current_agent_list if agent is not None}
                if not recognized_ids:
                    return False
                preset_ids = {agent.agent_id for agent in self.preset_agents}
                if recognized_ids == preset_ids:
                    # 预置候选已在画面完整匹配（校验身份集合而非仅数量），退出预置待确认阶段并允许本次写入 agent_list
                    self.preset_pending = False
                    self.preset_miss_count = 0
                    preset_just_confirmed = True
                else:
                    self.preset_miss_count += 1
                    if self.preset_miss_count >= 2:
                        # 连续未完整匹配说明预置名单可能过期，立即回退全量识别、清空受限基准且不提交本次结果
                        self.should_check_all_agents = True
                        self.preset_pending = False
                        self.preset_miss_count = 0
                        self.agent_list = []
                        self.agent_list_diff_since = 0
                        self.agent_count_max = 0
                        log.info('预置编队名单与画面识别不一致，立即回退全量识别所有角色')
                        return False
                    # 首次部分识别：允许先写入已认出的角色（认出即用），同时保持 preset_pending 继续补齐后台
            else:
                if not same_as_confirmed:
                    if self.agent_list_diff_since == 0:
                        # 名单刚开始对不上 从这一轮开始计时
                        self.agent_list_diff_since = update_time
                    else:
                        diff_seconds = update_time - self.agent_list_diff_since
                        if diff_seconds >= _AGENT_LIST_DIFF_SECONDS:
                            self.should_check_all_agents = True
                            self.agent_list_diff_since = 0
                            self.agent_count_max = 0
                            log.warning('代理人名单持续 %.1f 秒对不上，下一次识别重新全量识别所有角色', diff_seconds)
                else:
                    self.agent_list_diff_since = 0

            if not self.should_check_all_agents and not self.preset_pending and not preset_just_confirmed and not same_as_confirmed:
                # 如果已经确定角色列表了 那识别出来的应该是一样的
                # 不一样的话 就不更新了
                return False

            all_none: bool = True
            for agent, _ in current_agent_list:
                if agent is not None:
                    all_none = False
                    break
            # 没有一个能识别到的话 也不更新
            if all_none:
                return False

            self.agent_update_time = update_time

            # log.debug('当前角色列表 %s', [
            #     i.agent.agent_name if i.agent is not None else 'none'
            #     for i in self.agent_list
            # ])

            self.agent_list = []
            for i in range(len(current_agent_list)):
                agent, matched_template_id = current_agent_list[i]
                energy = energy_list[i] if i < len(energy_list) else 0
                special_ready = (special_list[i] if i < len(special_list) else 0) > 0
                ultimate_ready = (ultimate_list[i] if i < len(ultimate_list) else 0) > 0
                self.agent_list.append(AgentInfo(agent, energy, special_ready, ultimate_ready, matched_template_id))

            # log.debug('更新后角色列表 %s 更新时间 %.4f',
            #           [i.agent.agent_name if i.agent is not None else 'none' for i in self.agent_list],
            #           update_time)

            return True

    def is_same_agent_list(self, current_agent_list: list[tuple[Agent | None, str | None]]) -> bool:
        """
        是否跟原来的角色列表一致 忽略顺序
        :param current_agent_list:
        :return:
        """
        if self.agent_list is None or current_agent_list is None:
            return False
        if len(self.agent_list) != len(current_agent_list):
            return False
        old_agent_ids = [i.agent.agent_id for i in self.agent_list if i.agent is not None]
        new_agent_ids = [agent.agent_id for agent, _ in current_agent_list if agent is not None]
        if len(old_agent_ids) != len(new_agent_ids):
            return False

        return all(old_agent_id in new_agent_ids for old_agent_id in old_agent_ids)

    def request_check_all_agents(self, update_time: float | None = None) -> None:
        """
        请求下一次识别时重新全量匹配所有角色
        """
        with self.update_agent_lock:
            if update_time is not None and update_time < self.agent_update_time:
                return
            self.should_check_all_agents = True
            self.preset_pending = False
            self.preset_miss_count = 0
            self.agent_list_diff_since = 0
            self.agent_count_max = 0

    def switch_next_agent(self, update_time: float) -> bool:
        """
        切换到下一个代理人
        :param update_time: 更新时间
        :return: 是否更新了代理人列表
        """
        with self.update_agent_lock:
            if update_time < self.agent_update_time:
                return False

            if self.agent_list is None or len(self.agent_list) == 0:
                return False
            self.agent_update_time = update_time

            not_none_agent_list = []
            none_cnt: int = 0
            for i in self.agent_list:
                if i.agent is None:
                    none_cnt += 1
                else:
                    not_none_agent_list.append(i)

            next_agent_list = []
            if len(not_none_agent_list) > 0:
                for i in range(1, len(not_none_agent_list)):
                    next_agent_list.append(not_none_agent_list[i])
                next_agent_list.append(not_none_agent_list[0])

            for _ in range(none_cnt):
                next_agent_list.append(AgentInfo(None, 0))

            self.agent_list = next_agent_list

            # log.debug('切换下一个 更新后角色列表 %s 更新时间 %.4f',
            #           [ i.agent.agent_name if i.agent is not None else 'none' for i in self.agent_list],
            #           update_time)

            return True

    def switch_prev_agent(self, update_time: float) -> bool:
        """
        切换到上一个代理人
        :param update_time: 更新时间
        :return: 是否更新了代理人列表
        """
        with self.update_agent_lock:
            if update_time < self.agent_update_time:
                return False

            if self.agent_list is None or len(self.agent_list) == 0:
                return False
            self.agent_update_time = update_time

            not_none_agent_list = []
            none_cnt: int = 0
            for i in self.agent_list:
                if i.agent is None:
                    none_cnt += 1
                else:
                    not_none_agent_list.append(i)

            next_agent_list = []
            if len(not_none_agent_list) > 0:
                next_agent_list.append(not_none_agent_list[-1])
                for i in range(0, len(not_none_agent_list)-1):
                    next_agent_list.append(not_none_agent_list[i])

            for _ in range(none_cnt):
                next_agent_list.append(AgentInfo(None, 0))
            self.agent_list = next_agent_list

            # log.debug('切换上一个 更新后角色列表 %s 更新时间 %.4f',
            #           [ i.agent.agent_name if i.agent is not None else 'none' for i in self.agent_list],
            #           update_time)

            return True

    def apply_quick_assist(self, target: Agent | None, update_time: float) -> tuple[int, str | None]:
        """按支援头像校正前台，返回轮转前的位置和第三次尝试的队序。"""
        with self.update_agent_lock:
            order = tuple(item.agent.agent_name if item.agent else '未知' for item in self.agent_list)
            if order != self._assist_order:
                self._assist_order = order
                self._assist_attempts = 0
            self._assist_attempts += 1
            report = (' → '.join(order) or '未知') if self._assist_attempts == 3 else None

            pos = self.get_agent_pos(target) if target else 0
            if pos:
                # 支援头像唯一指定入场角色，发键后的新截图仍可能显示旧前台。
                # 因此始终按支援目标轮转，仅用时间戳防止更新时间倒退。
                offset = pos - 1
                self.agent_list = self.agent_list[offset:] + self.agent_list[:offset]
                self.agent_update_time = max(self.agent_update_time, update_time)
            return pos, report

    def get_agent_pos(self, agent: Agent) -> int:
        """
        获取指定代理人在队伍当前的位置
        :return: 如果存在就返回1~3 不存在就返回0
        """
        for i in range(len(self.agent_list)):
            if self.agent_list[i].agent is None:
                continue
            if self.agent_list[i].agent.agent_id == agent.agent_id:
                return i + 1
        return 0

    def get_agent_pos_by_name(self, agent_name: str) -> int:
        """
        根据代理人名称 获取指定代理人在队伍当前的位置
        :return: 如果存在就返回1~3 不存在就返回0
        """
        switch_agent = None
        for agent_enum in AgentEnum:
            if agent_enum.value.agent_name == agent_name:
                switch_agent = agent_enum.value
                break
        if switch_agent is None:
            return 0

        return self.get_agent_pos(switch_agent)


class CheckAgentState:

    def __init__(self, state: AgentStateDef, total: int | None = None, pos: int | None = None):
        self.state: AgentStateDef = state
        self.total: int = total
        self.pos: int = pos


class AutoBattleAgentContext:

    def __init__(self, ctx: ZContext):
        self.ctx: ZContext = ctx
        self.team_info: TeamInfo = TeamInfo()

        # 识别锁 保证每种类型只有1实例在进行识别
        self._check_agent_lock = threading.Lock()

        # 识别区域 先读取出来 不要每次用的时候再读取
        self.area_agent_3_1: ScreenArea | None = None
        self.area_agent_3_2: ScreenArea | None = None
        self.area_agent_3_3: ScreenArea | None = None
        self.area_agent_2_2: ScreenArea | None = None

        # 识别间隔
        self._check_agent_interval: float = 0.5

        # 上一次识别的时间
        self._last_check_agent_time: float = 0
        self._last_switch_agent_time: float = 0
        self._last_ultimate_time: float = 0  # 上次释放终结技的时间

    def init_screen_area(self) -> None:
        # 识别区域 先读取出来 不要每次用的时候再读取
        self.area_agent_3_1: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '头像-3-1')
        self.area_agent_3_2: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '头像-3-2')
        self.area_agent_3_3: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '头像-3-3')
        self.area_agent_2_2: ScreenArea = self.ctx.screen_loader.get_area('战斗画面', '头像-2-2')

    def init_auto_op(
            self,
            auto_op: AutoBattleOperator,
    ) -> None:
        """
        加载自动战斗操作器时的动作
        """
        self._check_agent_interval = auto_op.check_agent_interval

    def init_battle_agent_context(
            self,
            agent_keys: list[str] | None = None,
    ) -> None:
        """
        自动战斗前的初始化
        """
        self.team_info: TeamInfo = TeamInfo(agent_keys=agent_keys)
        # 上一次识别的时间
        self._last_check_agent_time: float = 0
        self._last_switch_agent_time: float = 0

    def get_possible_agent_list(self) -> list[tuple[Agent, str | None]] | None:
        """
        获取用于匹配的候选角色列表
        """
        if self.team_info.should_check_all_agents:
            return [(agent_enum.value, None) for agent_enum in AgentEnum]
        if self.team_info.preset_pending:
            return [(agent, None) for agent in self.team_info.preset_agents]
        if self.team_info.agent_list is None or len(self.team_info.agent_list) == 0:
            return [(agent_enum.value, None) for agent_enum in AgentEnum]
        for i in self.team_info.agent_list:
            if i.agent is None:
                return [(agent_enum.value, None) for agent_enum in AgentEnum]
        return [(i.agent, i.matched_template_id) for i in self.team_info.agent_list if i.agent is not None]

    def check_agent_related(self, screen: MatLike, screenshot_time: float) -> None:
        """
        判断角色相关内容 并发送事件
        :return:
        """
        if not self._check_agent_lock.acquire(blocking=False):
            return

        try:
            if screenshot_time - self._last_check_agent_time < cal_utils.random_in_range(self._check_agent_interval):
                # 还没有达到识别间隔
                return
            self._last_check_agent_time = screenshot_time

            screen_agent_list = self._check_agent_in_parallel(screen)
            if self._should_force_check_all_agents(screen_agent_list):
                self.team_info.request_check_all_agents(update_time=screenshot_time)
                self._last_check_agent_time = 0

            # 尚未完成全量识别（没认全人）时跳过能量与角色状态扫描，集中资源先完成认人
            skip_skill_states = self.team_info.should_check_all_agents
            if skip_skill_states:
                energy_state_list, special_state_list, ultimate_state_list, other_state_list = [], [], [], []
            else:
                energy_state_list, special_state_list, ultimate_state_list, other_state_list = self._check_all_agent_state(screen, screenshot_time, screen_agent_list)

            update_state_record_list = []
            # 尝试更新代理人列表 成功的话 更新状态记录
            if self.team_info.update_agent_list(
                    screen_agent_list,
                    [(i.value if i is not None else 0) for i in energy_state_list],
                    [(i.value if i is not None else 0) for i in special_state_list],
                    [(i.value if i is not None else 0) for i in ultimate_state_list],
                    screenshot_time):

                for i in self._get_agent_state_records(screenshot_time, include_skill_states=not skip_skill_states):
                    update_state_record_list.append(i)

                # 只有代理人列表更新成功 本次识别的状态才可用
                for i in other_state_list:
                    update_state_record_list.append(i)

            self.ctx.auto_battle_context.state_record_service.batch_update_states(update_state_record_list)
        except Exception:
            log.error('识别画面角色失败', exc_info=True)
        finally:
            self._check_agent_lock.release()

    def _should_force_check_all_agents(self, screen_agent_list: list[tuple[Agent | None, str | None]]) -> bool:
        """
        当前处于战斗画面，但一个角色都识别不到时，下一次强制重新全量识别。
        这样可以兼容战斗内队伍循环切换的新模式，同时避免常驻全量识别带来的性能压力。
        """
        if self.team_info.should_check_all_agents:
            return False

        for agent, _ in screen_agent_list:
            if agent is not None:
                return False

        log.debug('当前识别不到任何角色，下一次截图强制重新识别所有角色')
        return True

    def _check_agent_in_parallel(self, screen: MatLike) -> list[tuple[Agent, str | None]]:
        """
        并发识别角色
        :return:
        """
        area_rect = [
            self.area_agent_3_1.rect,
            self.area_agent_3_2.rect,
            self.area_agent_3_3.rect,
            self.area_agent_2_2.rect
        ]
        area_img = [cv2_utils.crop_image_only(screen, rect) for rect in area_rect]

        possible_agents = self.get_possible_agent_list()

        result_agent_list: list[tuple[Agent | None, str | None]] = []
        future_list: list[Future | None] = []
        should_check: list[bool] = [True, False, False, False]

        if not self.team_info.should_check_all_agents:
            expected_count = len(self.team_info.preset_agents) if self.team_info.preset_pending else len(self.team_info.agent_list)
            if expected_count == 3:
                should_check[1] = True
                should_check[2] = True
            elif expected_count == 2:
                should_check[3] = True
        else:
            for i in range(4):
                should_check[i] = True

        for i in range(4):
            if should_check[i]:
                future_list.append(_battle_agent_context_executor.submit(self._match_agent_in, area_img[i], i == 0, possible_agents, area_rect[i], i))
            else:
                future_list.append(None)

        for future in future_list:
            if future is None:
                result_agent_list.append((None, None))
                continue
            try:
                result_agent, result_template_id = future.result()
                result_agent_list.append((result_agent, result_template_id))
            except Exception:
                log.error('识别角色头像失败', exc_info=True)
                result_agent_list.append((None, None))

        if result_agent_list[1][0] is not None and result_agent_list[2][0] is not None:  # 3人
            current_agent_list = result_agent_list[:3]
        elif result_agent_list[3][0] is not None:  # 2人
            current_agent_list = [result_agent_list[0], result_agent_list[3]]
        else:  # 1人
            current_agent_list = [result_agent_list[0]]

        return current_agent_list

    def _match_agent_in(
        self,
        img: MatLike,
        is_front: bool,
        possible_agents: list[tuple[Agent, str | None]],
        area_rect: Rect,
        slot_index: int,
    ) -> tuple[Agent | None, str | None]:
        """
        在候选列表中匹配角色
        Args:
            img: 裁剪好的头像图片
            is_front: 识别的是否前台角色
            possible_agents: 需要识别的代理人列表
            area_rect: 头像裁剪区域，用于 overlay 识别框坐标偏移
            slot_index: 槽位序号（0=前台、1=头像-3-2、2=头像-3-3、3=头像-2-2），用于查固定落位

        Returns:
            匹配命中的代理人和对应的皮肤模板
        """
        # 代理人和皮肤多了之后 容易有头像相似度高 因此需要匹配度最高的 见 issue #1695
        best_agent: Agent | None = None
        best_template_id: str | None = None
        best_confidence: float = 0

        prefix = "avatar_1_" if is_front else "avatar_2_"
        # 构造待匹配的模板列表
        # 1. 优先使用上次成功匹配的ID
        # 2. 其他所有可用的模板
        priority_list: list[list[tuple[Agent, str]]] = [[], []]
        for agent, specific_template_id in possible_agents:
            for idx, template_id in enumerate(agent.get_template_id_priority_list(specific_template_id)):
                priority_idx = 0 if specific_template_id is not None and idx == 0 else 1
                priority_list[priority_idx].append((agent, template_id))

        # 裁剪图匹配时设置 crop_offset，让 overlay 识别框坐标回到原图坐标系 见 crop_and_match_template_binary
        bus = getattr(self.ctx, 'debug_trace_bus', None)
        if bus is not None:
            bus.set_crop_offset(area_rect.x1, area_rect.y1)
        # 头像在槽位里的位置固定，不走滑窗：不搜索才能让 matchTemplate 走无掩码快路径
        try:
            # 按优先级进行匹配
            for agent_template_list in priority_list:
                for agent, template_id in agent_template_list:
                    template_name = prefix + template_id
                    template = self.ctx.template_loader.get_template('battle', template_name)
                    if template is None or template.raw is None:
                        continue
                    mrl = self._match_avatar(img, template_name, template, is_front, slot_index)
                    if mrl.max is None:
                        continue
                    if mrl.max.confidence < best_confidence:
                        continue

                    best_agent = agent
                    best_template_id = template_id
                    best_confidence = mrl.max.confidence

                if best_agent is not None:
                    return best_agent, best_template_id
        finally:
            if bus is not None:
                bus.reset_crop_offset()

        return None, None

    def _match_avatar(
        self,
        img: MatLike,
        template_name: str,
        template: TemplateInfo,
        is_front: bool,
        slot_index: int,
    ) -> MatchResultList:
        """
        在槽位的固定落位处匹配单个头像模板
        :param img: 裁剪好的头像区域
        :param template_name: 完整模板名
        :param template: 模板信息，用于按宽度选落位
        :param is_front: 是否前台头像
        :param slot_index: 槽位序号，后台按它取落位
        :return: 匹配结果
        """
        if is_front:
            position = _AVATAR_POSITION_FRONT.get(template.raw.shape[1])
        else:
            position = _AVATAR_POSITION_BACK.get(slot_index)
        if position is None:
            # 没见过的采集框宽度、或没标定过的槽位说明落位无从判断，退回滑窗，
            # 避免按错位置把角色判成别人
            return self.ctx.tm.match_template(img, 'battle', template_name, threshold=0.8)
        return self.ctx.tm.match_template_blackout(
            img, 'battle', template_name, position, threshold=0.8)

    def _check_agent_state_in_parallel(self, screen: MatLike, screenshot_time: float, agent_state_list: list[CheckAgentState]) -> list[StateRecord]:
        """
        并行识别多个角色状态
        :param screen: 游戏画面
        :param screenshot_time: 截图时间
        :param agent_state_list: 需要识别的状态列表
        :return:
        """
        future_list: list[Future] = []
        for state in agent_state_list:
            future_list.append(_battle_agent_context_executor.submit(self._check_agent_state, screen, screenshot_time, state))

        result_list: list[StateRecord | None] = []
        for future in future_list:
            try:
                record = future.result()
                if record is not None:
                    result_list.append(record)
            except Exception:
                log.error('识别角色状态失败', exc_info=True)

        return result_list

    def _check_agent_state(self, screen: MatLike, screenshot_time: float, to_check: CheckAgentState) -> StateRecord | None:
        """
        识别一个角色状态
        :param screen:
        :param screenshot_time:
        :param to_check: 需要识别的状态
        :return:
        """
        value: int = -1
        state = to_check.state
        check_method = _agent_state_check_method[state.check_way]
        value = check_method(ctx=self.ctx, screen=screen, state_def=state, total=to_check.total, pos=to_check.pos)

        if value > -1 and value >= state.min_value_trigger_state:
            # 对于切人-冷却和格挡破碎，值为0时视为清除信号
            should_clear = False
            if state.state_name in [CommonAgentStateEnum.SWITCH_BAN.value.state_name,
                                    CommonAgentStateEnum.GUARD_BREAK.value.state_name]:
                if value == 0:
                    should_clear = True

            return StateRecord(state.state_name, screenshot_time, value, is_clear=should_clear)

    def _check_all_agent_state(self, screen: MatLike, screenshot_time: float,
                               screen_agent_list: list[tuple[Agent, str | None]]
                               ) -> tuple[list[StateRecord], list[StateRecord], list[StateRecord], list[StateRecord]]:
        """
        识别所有需要的角色状态
        - 能量条
        - 角色独有状态
        - 血量扣减
        :param screen: 游戏画面
        :param screenshot_time: 截图时间
        :param screen_agent_list: 当前截图的角色列表
        :return: 三个状态记录 能量、终结技、角色状态
        """

        if screen_agent_list is None or len(screen_agent_list) == 0:
            return [], [], [], []

        total = len(screen_agent_list)
        to_check_list: list[CheckAgentState] = []

        # 能量、特殊技、终结技
        if total == 3:
            energy_state_list = [
                CommonAgentStateEnum.ENERGY_31.value,
                CommonAgentStateEnum.ENERGY_32.value,
                CommonAgentStateEnum.ENERGY_33.value,
            ]
            special_state_list = [
                CommonAgentStateEnum.SPECIAL_31.value,
                CommonAgentStateEnum.SPECIAL_32.value,
                CommonAgentStateEnum.SPECIAL_33.value,
            ]
            ultimate_state_list = [
                CommonAgentStateEnum.ULTIMATE_31.value,
                CommonAgentStateEnum.ULTIMATE_32.value,
                CommonAgentStateEnum.ULTIMATE_33.value,
            ]
        elif len(screen_agent_list) == 2:
            energy_state_list = [
                CommonAgentStateEnum.ENERGY_21.value,
                CommonAgentStateEnum.ENERGY_22.value,
            ]
            special_state_list = [
                CommonAgentStateEnum.SPECIAL_21.value,
                CommonAgentStateEnum.SPECIAL_22.value,
            ]
            ultimate_state_list = [
                CommonAgentStateEnum.ULTIMATE_21.value,
                CommonAgentStateEnum.ULTIMATE_22.value,
            ]
        else:
            energy_state_list = [CommonAgentStateEnum.ENERGY_21.value]
            special_state_list = [CommonAgentStateEnum.SPECIAL_31.value]
            ultimate_state_list = [CommonAgentStateEnum.ULTIMATE_31.value]

        for energy_state in energy_state_list:
            to_check_list.append(CheckAgentState(energy_state))

        for special_state in special_state_list:
            to_check_list.append(CheckAgentState(special_state))

        for ultimate_state in ultimate_state_list:
            to_check_list.append(CheckAgentState(ultimate_state))

        # 角色独有状态
        for idx in range(total):
            agent, _ = screen_agent_list[idx]
            if agent is None:
                continue
            if agent.state_list is None or len(agent.state_list) == 0:
                continue
            for state in agent.state_list:
                to_check_list.append(CheckAgentState(state, total, idx + 1))

        # 格挡破碎
        to_check_list.append(CheckAgentState(CommonAgentStateEnum.GUARD_BREAK.value))
        # 切人-冷却
        to_check_list.append(CheckAgentState(CommonAgentStateEnum.SWITCH_BAN.value))

        # 血量扣减
        if len(screen_agent_list) == 3:
            state = CommonAgentStateEnum.LIFE_DEDUCTION_31.value
        else:
            state = CommonAgentStateEnum.LIFE_DEDUCTION_21.value
        to_check_list.append(CheckAgentState(state))

        all_state_result_list = self._check_agent_state_in_parallel(screen, screenshot_time, to_check_list)
        energy_len = len(energy_state_list)
        special_len = len(special_state_list)
        ultimate_len = len(ultimate_state_list)

        energy_result_list = all_state_result_list[:energy_len]
        special_result_list = all_state_result_list[energy_len:energy_len + special_len]
        ultimate_result_list = all_state_result_list[energy_len + special_len:energy_len + special_len + ultimate_len]
        other_result_list = all_state_result_list[energy_len + special_len + ultimate_len:]

        return energy_result_list, special_result_list, ultimate_result_list, other_result_list

    def switch_next_agent(self, update_time: float, update_state: bool = True, check_agent: bool = False) -> list[StateRecord]:
        """
        代理人列表 切换下一个
        :param update_time: 更新时间
        :param update_state: 是否更新状态
        :param check_agent: 下一次截图是否需要识别代理人。普通切人场景可能会切错人（目标代理人还没有离场 没法再次切上场） 需要尽量快识别截图来更正代理人
        """
        if self.team_info.switch_next_agent(update_time):
            if check_agent:
                self._last_check_agent_time = 0
            records = self._get_agent_state_records(update_time, switch=True)
            if update_state:
                self.ctx.auto_battle_context.state_record_service.batch_update_states(records)
            return records
        return []

    def switch_prev_agent(self, update_time: float, update_state: bool = True, check_agent: bool = False) -> list[StateRecord]:
        """
        代理人列表 切换上一个
        :param update_time: 更新时间
        :param update_state: 是否更新状态
        :param check_agent: 下一次截图是否需要识别代理人。普通切人场景可能会切错人（目标代理人还没有离场 没法再次切上场） 需要尽量快识别截图来更正代理人
        """
        if self.team_info.switch_prev_agent(update_time):
            if check_agent:
                self._last_check_agent_time = 0
            records = self._get_agent_state_records(update_time, switch=True)
            if update_state:
                self.ctx.auto_battle_context.state_record_service.batch_update_states(records)
            return records
        return []

    def get_quick_assist_target(self) -> Agent | None:
        """使用最近一次支援头像决定预期前台，缺少头像时仍允许发键。"""
        switch_agent: Agent | None = None
        latest_recorder: StateRecorder | None = None
        for agent_enum in AgentEnum:
            agent = agent_enum.value
            state_name = f'快速支援-{agent.agent_name}'
            state_recorder = self.ctx.auto_battle_context.state_record_service.get_state_recorder(state_name)
            if state_recorder is None or state_recorder.last_record_time <= 0:
                continue

            if latest_recorder is None or state_recorder.last_record_time > latest_recorder.last_record_time:
                latest_recorder = state_recorder
                switch_agent = agent

        return switch_agent

    def chain_left(self, update_time: float, update_state: bool = True) -> list[StateRecord]:
        """
        连携技-左
        :return:
        """
        # 由于连携有邦布的存在 因此要特殊判断切换的角色
        chain_name_list = self.get_chain_name()

        # 没有识别到的情况 就默认使用上一个
        if len(chain_name_list) < 1:
            return self.switch_prev_agent(update_time, update_state=update_state)

        if chain_name_list[0] == '邦布':
            agent_name = chain_name_list[1]
        else:
            agent_name = chain_name_list[0]

        # 通过状态重构逻辑强制设置正确的角色状态
        states = self._force_reconstruct_agent_states(agent_name, update_time)

        if update_state:
            self.ctx.auto_battle_context.state_record_service.batch_update_states(states)

        return states

    def chain_right(self, update_time: float, update_state: bool = True) -> list[StateRecord]:
        """
        连携技-右
        :return:
        """
        # 由于连携有邦布的存在 因此要特殊判断切换的角色
        chain_name_list = self.get_chain_name()

        # 有识别到的情况 就默认使用上一个
        if len(chain_name_list) < 2:
            return self.switch_next_agent(update_time, update_state=update_state)

        if chain_name_list[1] == '邦布':
            agent_name = chain_name_list[0]
        else:
            agent_name = chain_name_list[1]

        # 通过状态重构逻辑强制设置正确的角色状态
        states = self._force_reconstruct_agent_states(agent_name, update_time)

        if update_state:
            self.ctx.auto_battle_context.state_record_service.batch_update_states(states)

        return states

    def get_chain_name(self) -> list[str]:
        """
        获取连携的名称
        :return:
        """
        result = []
        all_name_list = ['邦布'] + [agent_enum.value.agent_name for agent_enum in AgentEnum]
        for i in range(1, 3):
            target_name: str | None = None
            latest_recorder: StateRecorder | None = None
            for name in all_name_list:
                state_name = f'连携技-{i}-{name}'
                state_recorder = self.ctx.auto_battle_context.state_record_service.get_state_recorder(state_name)
                if state_recorder is None or state_recorder.last_record_time <= 0:
                    continue

                if latest_recorder is None or state_recorder.last_record_time > latest_recorder.last_record_time:
                    latest_recorder = state_recorder
                    target_name = name

            result.append(target_name)

        return result

    def switch_by_agent_name(self, agent_name: str, update_time: float, update_state: bool = True) -> tuple[int, list[StateRecord]]:
        """
        根据代理人名称进行切换
        :param agent_name:
        :param update_time:
        :param update_state:
        :return: 目标代理人的位置 切换导致的状态更新
        """
        switch_agent = None
        for agent_enum in AgentEnum:
            if agent_enum.value.agent_name == agent_name:
                switch_agent = agent_enum.value
                break
        if switch_agent is None:
            return 0, []

        target_agent_pos = self.team_info.get_agent_pos(switch_agent)
        if target_agent_pos == 2:  # 在下一个
            return target_agent_pos, self.switch_next_agent(update_time, update_state=update_state, check_agent=True)
        elif target_agent_pos == 3:  # 在上一个
            return target_agent_pos, self.switch_prev_agent(update_time, update_state=update_state, check_agent=True)
        else:
            return 0, []

    def _force_reconstruct_agent_states(self, new_front_agent_name: str, update_time: float) -> list[StateRecord]:
        """
        强制重构所有角色状态，确保前台角色状态绝对正确。
        这个方法会重排队伍列表，然后生成所有角色的状态。
        :param new_front_agent_name: 新前台角色的名称
        :param update_time: 更新时间
        :return: 需要应用的状态记录列表
        """
        with self.team_info.update_agent_lock:
            if not self.team_info.agent_list:
                return []

            # 如果目标已经是前台角色，则不进行任何操作
            if (self.team_info.agent_list[0].agent and
                    self.team_info.agent_list[0].agent.agent_name == new_front_agent_name):
                return []

            target_agent_info = None
            other_agent_infos = []
            # 找到目标角色，并将其余角色放入另一个列表
            for agent_info in self.team_info.agent_list:
                if agent_info.agent and agent_info.agent.agent_name == new_front_agent_name:
                    target_agent_info = agent_info
                else:
                    other_agent_infos.append(agent_info)

            # 如果没在队伍里找到目标角色，则不进行任何操作
            if target_agent_info is None:
                return []

            # 构建新的列表，目标角色在第一位
            self.team_info.agent_list = [target_agent_info] + other_agent_infos
            self.team_info.agent_update_time = update_time

        # 使用通用的状态生成函数来创建所有更新记录
        return self._get_agent_state_records(update_time, switch=True)

    def _get_agent_state_records(self, update_time: float, switch: bool = False, include_skill_states: bool = True) -> list[StateRecord]:
        """
        获取代理人相关的状态
        :param update_time:
        :param switch: 是否切换角色
        :param include_skill_states: 是否包含能量/特殊技/终结技状态（未扫描时跳过，避免误写为零）
        :return:
        """
        state_records = []
        for i in range(len(self.team_info.agent_list)):
            prefix = '前台-' if i == 0 else f'后台-{i}-'
            agent_info = self.team_info.agent_list[i]

            # 需要识别到角色的状态
            agent = agent_info.agent
            if agent is not None:
                state_records.append(StateRecord(prefix + agent.agent_name, update_time))
                state_records.append(StateRecord(prefix + agent.agent_type.value, update_time))

                if i > 0:
                    state_records.append(StateRecord(f'后台-{agent.agent_name}', update_time))
                if i == 0 and switch:
                    state_records.append(StateRecord(f'切换角色-{agent.agent_name}', update_time))
                    state_records.append(StateRecord(f'切换角色-{agent.agent_type.value}', update_time))
                    self._last_switch_agent_time = update_time

                if include_skill_states:
                    state_records.append(StateRecord(f'{agent.agent_name}-能量', update_time, agent_info.energy))

                    # 只有距离上次切换超过0.3秒才更新终结技和特殊技状态，防止丢失
                    if update_time - self._last_switch_agent_time >= 0.1:
                        state_records.append(StateRecord(f'{agent.agent_name}-终结技可用', update_time, is_clear=not agent_info.ultimate_ready))
                        state_records.append(StateRecord(f'{agent.agent_name}-特殊技可用', update_time, is_clear=not agent_info.special_ready))

            if include_skill_states:
                # 特殊技和终结技的按钮
                if i == 0:
                    state_records.append(StateRecord(BattleStateEnum.STATUS_SPECIAL_READY.value, update_time, is_clear=not agent_info.special_ready))
                    state_records.append(StateRecord(BattleStateEnum.STATUS_ULTIMATE_READY.value, update_time, is_clear=not agent_info.ultimate_ready))

                    # 自动释放终结技逻辑
                    if (agent_info.ultimate_ready and
                        self.ctx.auto_battle_context.auto_ultimate_enabled and
                        self.ctx.auto_battle_context.auto_op is not None and
                        self.ctx.auto_battle_context.auto_op.is_running):
                        # 前台角色终结技可用，且配置已开启，且自动战斗正在运行
                        if update_time - self._last_ultimate_time > 2.0:  # 冷却时间2秒，防止重复释放
                            log.info(f'检测到前台角色 {agent.agent_name} 终结技可用，增加状态[自定义-终结技被强制释放]')
                            state_records.append(StateRecord('自定义-终结技被强制释放', update_time, is_clear=False))
                            self._last_ultimate_time = update_time

                state_records.append(StateRecord(f'{prefix}能量', update_time, agent_info.energy))
                state_records.append(StateRecord(f'{prefix}特殊技可用', update_time, is_clear=not agent_info.special_ready))
                state_records.append(StateRecord(f'{prefix}终结技可用', update_time, is_clear=not agent_info.ultimate_ready))

        return state_records

    def after_app_shutdown(self) -> None:
        """
        App关闭后进行的操作 关闭一切可能资源操作
        """
        _battle_agent_context_executor.shutdown(wait=False, cancel_futures=True)


def _debug_check_agent_in_parallel():
    from one_dragon.utils import debug_utils
    screen = debug_utils.get_debug_image('517195536-d8b386c2-64bf-4261-8903-3a479af4661b')

    from zzz_od.context.zzz_context import ZContext
    ctx = ZContext()
    ctx.init()
    agent_context = AutoBattleAgentContext(ctx)
    agent_context.init_screen_area()
    agent_context.init_battle_agent_context()
    result_list = agent_context._check_agent_in_parallel(screen)
    print(result_list)
    import time
    agent_context.team_info.update_agent_list(result_list, [], [], [], time.time())
    agent_context.team_info.should_check_all_agents = False
    result_list = agent_context._check_agent_in_parallel(screen)
    print(result_list)


if __name__ == '__main__':
    _debug_check_agent_in_parallel()
