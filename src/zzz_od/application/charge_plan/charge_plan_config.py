import uuid
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.config.yaml_config import YamlConfig
from one_dragon.base.operation.application.application_config import ApplicationConfig
from zzz_od.application.charge_plan import charge_plan_const


class CardNumEnum(Enum):
    DEFAULT = ConfigItem('默认数量')
    NUM_1 = ConfigItem('1张卡片', '1')
    NUM_2 = ConfigItem('2张卡片', '2')
    NUM_3 = ConfigItem('3张卡片', '3')
    NUM_4 = ConfigItem('4张卡片', '4')
    NUM_5 = ConfigItem('5张卡片', '5')


class RestoreChargeEnum(Enum):
    NONE = ConfigItem('不使用')
    BACKUP_ONLY = ConfigItem('使用储蓄电量')
    ETHER_ONLY = ConfigItem('使用以太电池')
    BOTH = ConfigItem('同时使用储蓄电量和以太电池')


@dataclass
class ChargePlanItem:
    tab_name: str = '训练'
    category_name: str = '实战模拟室'
    mission_type_name: str = '基础材料'
    mission_name: str | None = '调查专项'
    level: str = '默认等级'
    auto_battle_config: str = '全配队通用'
    run_times: int = 0
    plan_times: int = 1
    card_num: str = CardNumEnum.DEFAULT.value.value  # 实战模拟室的卡片数量
    predefined_team_idx: int = -1  # 预备配队下标 -1为使用当前配队
    notorious_hunt_buff_num: int = 1  # 恶名狩猎 选择的buff
    expert_challenge_burnout_on: bool = False  # 专业挑战室 是否开启燃竭模式
    plan_id: str | None = None  # 计划的唯一标识符
    skipped: bool = field(default=False, repr=False, metadata={'persist': False})  # 单次运行中是否跳过

    def __post_init__(self) -> None:
        if self.plan_id is None:
            self.plan_id = str(uuid.uuid4())

    @property
    def is_agent_plan(self) -> bool:
        return self.mission_type_name == '代理人方案培养'

    @property
    def uid(self) -> str:
        tab_name = self.tab_name or ''
        category_name = self.category_name or ''
        mission_type_name = self.mission_type_name or ''
        mission_name = self.mission_name or ''
        return f'{tab_name}_{category_name}_{mission_type_name}_{mission_name}'

    @property
    def estimated_charge_power(self) -> int:
        # 进本前只做体力预估；未知类型交给副本内流程再检查真实消耗
        if self.category_name == '实战模拟室':
            if self.card_num == CardNumEnum.DEFAULT.value.value:
                return 20
            return int(self.card_num) * 20
        if self.category_name == '区域巡防':
            return 60
        if self.category_name == '专业挑战室':
            # 燃竭模式双倍奖励也双倍消耗
            return 80 if self.expert_challenge_burnout_on else 40
        if self.category_name == '恶名狩猎':
            return 60
        if self.category_name == '合成电池':
            return 60
        return 0  # 未知类型，在副本内检查

    def to_dict(self) -> dict[str, str | int | None]:
        return {
            item.name: getattr(self, item.name)
            for item in fields(self)
            if item.metadata.get('persist', True)
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'ChargePlanItem':
        return cls(**data)


class ChargePlanConfig(ApplicationConfig):

    def __init__(self, instance_idx: int, group_id: str):
        ApplicationConfig.__init__(
            self,
            instance_idx=instance_idx,
            group_id=group_id,
            app_id=charge_plan_const.APP_ID,
        )

        self.plan_list: list[ChargePlanItem] = []

        for plan_item in self.data.get('plan_list', []):
            self.plan_list.append(ChargePlanItem(**plan_item))

        # TODO 迁移旧副本名 2026-12 删除
        self._migrate_legacy_mission_type_names()

    # 资源表改名后，已保存计划仍可能带着旧的合法名称。
    _LEGACY_MISSION_TYPE_NAMES: ClassVar[dict[str, str]] = {
        '迅雷与裂爪': '迅脊与裂爪',
    }

    def _migrate_legacy_mission_type_names(self) -> None:
        """把已保存计划中的旧副本名称改成当前名称并写回。"""
        modified = False
        for plan in self.plan_list:
            new_name = self._LEGACY_MISSION_TYPE_NAMES.get(plan.mission_type_name)
            if new_name is None:
                continue
            plan.mission_type_name = new_name
            modified = True
        if modified:
            self.save()

    def save(self):
        plan_list = []

        for plan_item in self.plan_list:
            plan_data = plan_item.to_dict()
            plan_list.append(plan_data)

        self.data['plan_list'] = plan_list

        YamlConfig.save(self)

    def add_plan(self, plan: ChargePlanItem) -> None:
        self.plan_list.append(plan)
        self.save()

    def delete_plan(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.plan_list):
            return
        self.plan_list.pop(idx)
        self.save()

    def update_plan(self, idx: int, plan: ChargePlanItem) -> None:
        if idx < 0 or idx >= len(self.plan_list):
            return
        self.plan_list[idx] = plan
        self.save()

    def move_up(self, idx: int) -> None:
        if idx <= 0 or idx >= len(self.plan_list):
            return

        tmp = self.plan_list[idx - 1]
        self.plan_list[idx - 1] = self.plan_list[idx]
        self.plan_list[idx] = tmp

        self.save()

    def move_top(self, idx: int) -> None:
        if idx <= 0 or idx >= len(self.plan_list):
            return

        tmp = self.plan_list[idx]
        self.plan_list.pop(idx)
        self.plan_list.insert(0, tmp)

        self.save()

    def reset_plans(self) -> None:
        """
        根据运行次数重置运行计划。
        普通计划按整轮扣减，已跳过的代理人计划在进入下一轮时清零。
        """
        if len(self.plan_list) == 0:
            return

        eligible = [p for p in self.plan_list if not (p.skipped and p.is_agent_plan) and p.plan_times > 0]
        skipped_agent_plans = [p for p in self.plan_list if p.skipped and p.is_agent_plan]
        modified = False

        if eligible:
            while True:
                if any(p.run_times < p.plan_times for p in eligible):
                    break

                for plan in eligible:
                    plan.run_times -= plan.plan_times
                modified = True

            if not modified:
                return

        for plan in skipped_agent_plans:
            if plan.run_times == 0:
                continue
            plan.run_times = 0
            modified = True

        if modified:
            self.save()

    def try_reset_plan_times_by_dt(self, current_dt: str) -> bool:
        """
        按游戏刷新日清零已运行次数

        Args:
            current_dt: 当前游戏刷新日

        Returns:
            是否执行了清零
        """
        if not self.daily_reset_plan_times:
            return False
        if self.last_daily_reset_dt == current_dt:
            return False

        for plan in self.plan_list:
            plan.run_times = 0
        self.update('last_daily_reset_dt', current_dt, save=False)
        self.save()
        return True

    def get_next_plan(
        self, last_tried_plan: ChargePlanItem | None = None
    ) -> ChargePlanItem | None:
        """
        获取下一个未完成的计划任务（跳过 skipped 的计划）。
        如果提供了 last_tried_plan，则从该任务之后开始查找。
        如果未提供，则从列表的开头查找第一个未完成任务。
        Args:
            last_tried_plan: 上次尝试的计划
        """
        if len(self.plan_list) == 0:
            return None

        start_index = 0
        if last_tried_plan is not None:
            # 1. 从上次尝试的计划之后开始查找
            last_tried_index = -1
            for i, plan in enumerate(self.plan_list):
                if self._is_same_plan(plan, last_tried_plan):
                    last_tried_index = i
                    break

            if last_tried_index != -1:
                start_index = last_tried_index + 1
                # 如果已到达列表末尾，返回 None
                if start_index >= len(self.plan_list):
                    return None
            else:
                # 2. 找不到上次计划则从头开始
                start_index = 0

        # 3. 从指定位置开始遍历查找符合条件的计划
        for i in range(start_index, len(self.plan_list)):
            plan = self.plan_list[i]
            if plan.skipped:
                continue
            if plan.run_times < plan.plan_times:
                return plan

        # 4. 检查完一轮都没找到合适的计划
        return None

    def all_plan_finished(self) -> bool:
        """
        是否全部计划已完成（跳过已标记跳过的代理人计划）
        """
        if self.plan_list is None:
            return True

        for plan in self.plan_list:
            if plan.skipped and plan.is_agent_plan:
                continue
            if plan.run_times < plan.plan_times:
                return False
        return True

    def add_plan_run_times(self, to_add: ChargePlanItem) -> None:
        """
        找到一个合适的计划 增加有一次运行次数
        """
        # 第一次 先找还没有完成的
        for plan in self.plan_list:
            if not self._is_same_plan(plan, to_add):
                continue
            if plan.run_times >= plan.plan_times:
                continue
            plan.run_times += 1
            self.save()
            return

        # 第二次 就随便加一个
        for plan in self.plan_list:
            if not self._is_same_plan(plan, to_add):
                continue
            plan.run_times += 1
            self.save()
            return

        # 不在计划列表中（如多倍活动的临时计划） 直接累加传入的计划
        to_add.run_times += 1

    def _is_same_plan(
        self, x: ChargePlanItem, y: ChargePlanItem, compare_plan_id: bool = True
    ) -> bool:
        if x is None or y is None:
            return False

        # 如果两个计划都有ID，直接比较ID
        if compare_plan_id and x.plan_id and y.plan_id:
            return x.plan_id == y.plan_id

        return x == y

    @property
    def loop(self) -> bool:
        return self.get('loop', True)

    @loop.setter
    def loop(self, new_value: bool) -> None:
        self.update('loop', new_value)

    @property
    def daily_reset_plan_times(self) -> bool:
        return self.get('daily_reset_plan_times', False)

    @daily_reset_plan_times.setter
    def daily_reset_plan_times(self, new_value: bool) -> None:
        self.update('daily_reset_plan_times', new_value)

    @property
    def last_daily_reset_dt(self) -> str:
        return self.get('last_daily_reset_dt', '')

    @last_daily_reset_dt.setter
    def last_daily_reset_dt(self, new_value: str) -> None:
        self.update('last_daily_reset_dt', new_value)

    @property
    def skip_plan(self) -> bool:
        return self.get('skip_plan', False)

    @skip_plan.setter
    def skip_plan(self, new_value: bool) -> None:
        self.update('skip_plan', new_value)

    @property
    def double_reward(self) -> bool:
        return self.get('double_reward', False)

    @double_reward.setter
    def double_reward(self, new_value: bool) -> None:
        self.update('double_reward', new_value)

    @property
    def combat_simulation_double_reward_config(self) -> ChargePlanItem:
        data = self.get('combat_simulation_double_reward_config', {})
        return ChargePlanItem.from_dict(data)

    @combat_simulation_double_reward_config.setter
    def combat_simulation_double_reward_config(self, new_value: ChargePlanItem) -> None:
        self.update('combat_simulation_double_reward_config', new_value.to_dict())

    @property
    def area_patrol_double_reward_config(self) -> ChargePlanItem:
        data = self.get('area_patrol_double_reward_config', {})
        return ChargePlanItem.from_dict(data)

    @area_patrol_double_reward_config.setter
    def area_patrol_double_reward_config(self, new_value: ChargePlanItem) -> None:
        self.update('area_patrol_double_reward_config', new_value.to_dict())

    @property
    def restore_charge(self) -> str:
        return self.get('restore_charge', RestoreChargeEnum.NONE.value.value)

    @restore_charge.setter
    def restore_charge(self, new_value: str) -> None:
        self.update('restore_charge', new_value)

    @property
    def is_restore_charge_enabled(self) -> bool:
        return self.restore_charge != RestoreChargeEnum.NONE.value.value

    # 运行态/身份字段(set_config 拒绝;详见 spec v5 _RO_FIELDS)
    _RO_FIELDS: ClassVar[set[str]] = {'plan_id', 'last_daily_reset_dt', 'skip_plan'}

    @classmethod
    def validate_item(cls, ctx: 'ZContext', item: 'ChargePlanItem') -> str | None:
        """校验 plan item 业务合法性:category / mission_type / mission_name 在 compendium 合法。

        合法返 None,非法返原因(含合法值)。供 MCP config 工具写入前校验。
        """
        categories = [c.value for c in ctx.compendium_service.get_charge_plan_category_list()]
        if item.category_name not in categories:
            return f'category {item.category_name} 不合法(合法: {categories})'
        mission_types = [m.value for m in ctx.compendium_service.get_charge_plan_mission_type_list(item.category_name)]
        if mission_types:
            # category 有 mission_type(常规副本):必须合法
            if item.mission_type_name not in mission_types:
                return f'mission_type {item.mission_type_name} 不合法(合法: {mission_types})'
        elif item.mission_type_name:
            # category 无 mission_type(合成电池等):必须为空
            return f'{item.category_name} 无 mission_type,mission_type_name 应为空(当前: {item.mission_type_name})'
        missions = [m.value for m in ctx.compendium_service.get_charge_plan_mission_list(item.category_name, item.mission_type_name)] if mission_types else []
        if missions and item.mission_name is None:
            return f'mission_name 必填(合法: {missions})'
        if item.mission_name is not None and item.mission_name not in missions:
            return f'mission {item.mission_name} 不合法(合法: {missions})'
        if not isinstance(item.expert_challenge_burnout_on, bool):
            # 外部传 "false" 这种字符串时 bool != "false" 恒为真，燃竭开关会被一直点
            return 'expert_challenge_burnout_on 必须为布尔值'
        return None
