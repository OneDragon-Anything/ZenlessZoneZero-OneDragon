from enum import Enum

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.config.one_dragon_config import AfterDoneOpEnum
from one_dragon.base.operation.application.application_config import ApplicationConfig
from zzz_od.application.devtools.screenshot_helper import screenshot_helper_const


class DialogOptionEnum(Enum):

    FIRST = ConfigItem('第一个')
    LAST = ConfigItem('最后一个')


class StoryMode(Enum):

    CLICK = ConfigItem('自动点击')
    AUTO = ConfigItem('等待剧情自动播放')
    SKIP = ConfigItem('跳过剧情')


class CommissionAssistantConfig(ApplicationConfig):

    def __init__(self, instance_idx: int, group_id: str):
        ApplicationConfig.__init__(
            self,
            app_id=screenshot_helper_const.APP_ID,
            instance_idx=instance_idx,
            group_id=group_id,
        )

    @property
    def pause_in_background(self) -> bool:
        return self.get('pause_in_background', True)

    @pause_in_background.setter
    def pause_in_background(self, new_value: bool) -> None:
        self.update('pause_in_background', new_value)

    @property
    def dialog_click_interval(self) -> float:
        return self.get('dialog_click_interval', 0.5)

    @dialog_click_interval.setter
    def dialog_click_interval(self, new_value: float) -> None:
        self.update('dialog_click_interval', new_value)

    @property
    def story_mode(self):
        return self.get('story_mode', StoryMode.CLICK.value.value)

    @story_mode.setter
    def story_mode(self, new_value: str) -> None:
        self.update('story_mode', new_value)

    @property
    def dialog_option(self) -> str:
        return self.get('dialog_option', DialogOptionEnum.LAST.value.value)

    @dialog_option.setter
    def dialog_option(self, new_value: str) -> None:
        self.update('dialog_option', new_value)

    @property
    def dodge_config(self) -> str:
        return self.get('dodge_config', '闪避')

    @dodge_config.setter
    def dodge_config(self, new_value: str) -> None:
        self.update('dodge_config', new_value)

    @property
    def dodge_switch(self) -> str:
        return self.get('dodge_switch', '5')

    @dodge_switch.setter
    def dodge_switch(self, new_value: str) -> None:
        self.update('dodge_switch', new_value)

    @property
    def auto_battle(self) -> str:
        return self.get('auto_battle', '全配队通用')

    @auto_battle.setter
    def auto_battle(self, new_value: str) -> None:
        self.update('auto_battle', new_value)

    @property
    def auto_battle_switch(self) -> str:
        return self.get('auto_battle_switch', '6')

    @auto_battle_switch.setter
    def auto_battle_switch(self, new_value: str) -> None:
        self.update('auto_battle_switch', new_value)

    @property
    def sleep_after_empty_screen(self) -> float:
        return self.get('sleep_after_empty_screen', 0.5)

    @sleep_after_empty_screen.setter
    def sleep_after_empty_screen(self, new_value: float) -> None:
        self.update('sleep_after_empty_screen', new_value)

    @property
    def task_hosting_mode(self) -> bool:
        """是否开启任务托管模式（自动传送、追踪寻路、交互、对话与自动战斗直至任务完成）。"""
        return self.get('task_hosting_mode', False)

    @task_hosting_mode.setter
    def task_hosting_mode(self, new_value: bool) -> None:
        self.update('task_hosting_mode', new_value)

    @property
    def task_hosting_max_stuck_times(self) -> int:
        """任务托管模式下单次寻路允许的最大连续脱困次数。"""
        return self.get('task_hosting_max_stuck_times', 6)

    @task_hosting_max_stuck_times.setter
    def task_hosting_max_stuck_times(self, new_value: int) -> None:
        self.update('task_hosting_max_stuck_times', new_value)

    @property
    def hdd_hard_sweep_mode(self) -> bool:
        """HDD 困难委托扫荡模式：从第一章起依次扫荡所有未通关的剧情委托（困难模式），沿用默认编队。"""
        return self.get('hdd_hard_sweep_mode', False)

    @hdd_hard_sweep_mode.setter
    def hdd_hard_sweep_mode(self, new_value: bool) -> None:
        self.update('hdd_hard_sweep_mode', new_value)

    @property
    def after_done(self) -> str:
        """委托助手/任务托管运行完成后的动作（无/关闭游戏/关机/休眠/睡眠）。"""
        return self.get('after_done', AfterDoneOpEnum.NONE.value.value)

    @after_done.setter
    def after_done(self, new_value: str) -> None:
        self.update('after_done', new_value)
