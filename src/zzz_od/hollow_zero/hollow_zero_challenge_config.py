import os
from enum import Enum

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils import os_utils
from one_dragon.utils.log_utils import log
from zzz_od.hollow_zero.challenge_config import ChallengeConfig


class HollowZeroChallengePathFinding(Enum):
    DEFAULT = ConfigItem('默认', desc='默认的寻路方式')
    ONLY_BOSS = ConfigItem('速通', desc='途经呼叫增援和业绩考察点 避免战斗')
    CUSTOM = ConfigItem('自定义', desc='自己在下边填吧 名称可以看游戏图鉴')


class HollowZeroChallengeConfig(ChallengeConfig):
    config_dir = 'hollow_zero_challenge'

    @property
    def auto_battle(self) -> str:
        return self.get('auto_battle', '全配队通用')

    @auto_battle.setter
    def auto_battle(self, new_value: str):
        self.update('auto_battle', new_value)

    @property
    def resonium_priority(self) -> list[str]:
        return self.get('resonium_priority', [])

    @resonium_priority.setter
    def resonium_priority(self, new_value: list[str]):
        self.update('resonium_priority', new_value)

    @property
    def resonium_priority_str(self) -> str:
        return '\n'.join(self.resonium_priority)

    @property
    def event_priority(self) -> list[str]:
        return self.get('event_priority', [])

    @event_priority.setter
    def event_priority(self, new_value: list[str]):
        self.update('event_priority', new_value)

    @property
    def event_priority_str(self) -> str:
        return '\n'.join(self.event_priority)

    @property
    def target_agents(self) -> list[str]:
        return self.get('target_agents', [None, None, None])

    @target_agents.setter
    def target_agents(self, new_value: list[str]):
        self.update('target_agents', new_value)

    @property
    def path_finding(self) -> str:
        return self.get(
            'path_finding', HollowZeroChallengePathFinding.DEFAULT.value.value
        )

    @path_finding.setter
    def path_finding(self, new_value: str):
        self.update('path_finding', new_value)

    @property
    def go_in_1_step(self) -> list[str]:
        """
        一步可达时前往
        :return:
        """
        return self.get('go_in_1_step', [])

    @go_in_1_step.setter
    def go_in_1_step(self, new_value: list[str]):
        self.update('go_in_1_step', new_value)

    @property
    def waypoint(self) -> list[str]:
        """
        途经点
        :return:
        """
        return self.get('waypoint', [])

    @waypoint.setter
    def waypoint(self, new_value: list[str]):
        self.update('waypoint', new_value)

    @property
    def avoid(self) -> list[str]:
        """
        避免
        :return:
        """
        return self.get('avoid', [])

    @avoid.setter
    def avoid(self, new_value: list[str]):
        self.update('avoid', new_value)

    @property
    def buy_only_priority(self) -> bool:
        """
        只购买优先级中的内容
        :return:
        """
        return self.get('buy_only_priority', True)

    @buy_only_priority.setter
    def buy_only_priority(self, new_value: bool):
        self.update('buy_only_priority', new_value)


def get_all_hollow_zero_challenge_config(
    with_sample: bool = True,
) -> list[HollowZeroChallengeConfig]:
    config_list: list[HollowZeroChallengeConfig] = []
    dir_path = os_utils.get_path_under_work_dir('config', 'hollow_zero_challenge')
    config_name_list = os.listdir(dir_path)
    existed_module_set = set()
    for config_name in config_name_list:
        if not config_name.endswith('.yml'):
            continue
        if config_name.endswith('.sample.yml'):
            if not with_sample:
                continue
            module_name = config_name[:-11]
        else:
            module_name = config_name[:-4]

        if module_name in existed_module_set:
            continue
        existed_module_set.add(module_name)

        try:
            config = HollowZeroChallengeConfig(module_name)
            config_list.append(config)
        except Exception:
            log.error('配置文件读取错误 跳过 %s', config_name)
    return config_list
