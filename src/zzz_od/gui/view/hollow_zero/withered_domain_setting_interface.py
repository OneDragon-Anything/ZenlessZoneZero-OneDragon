from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon, PushSettingCard

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils.log_utils import log
from one_dragon_qt.services.app_setting.app_setting_provider import GroupIdMixin
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.setting_card.spin_box_setting_card import SpinBoxSettingCard
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface
from zzz_od.application.hollow_zero.withered_domain import withered_domain_const
from zzz_od.application.hollow_zero.withered_domain.withered_domain_config import (
    HollowZeroExtraExitEnum,
    HollowZeroExtraTask,
)
from zzz_od.hollow_zero.hollow_zero_challenge_config import (
    HollowZeroChallengeConfig,
    get_all_hollow_zero_challenge_config,
)

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


class WitheredDomainSettingInterface(VerticalScrollInterface, GroupIdMixin):

    def __init__(self, ctx: ZContext):
        super().__init__(
            content_widget=None,
            object_name="withered_domain_setting_interface",
            nav_text_cn="枯萎之都配置",
        )

        self.ctx: ZContext = ctx

    def get_content_widget(self) -> QWidget:
        # 创建一个容器 widget 用于水平排列
        col_widget = QWidget(self)
        col_layout = QHBoxLayout(col_widget)
        col_layout.setContentsMargins(0, 0, 0, 0)
        col_widget.setLayout(col_layout)

        # 将左侧和右侧的 widget 添加到主布局中，并均分空间
        col_layout.addWidget(self._get_left_opts(), stretch=1)
        col_layout.addWidget(self._get_right_opts(), stretch=1)

        return col_widget

    def _get_left_opts(self) -> QWidget:
        # 创建左侧的垂直布局容器
        left_widget = QWidget(self)
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_widget.setLayout(left_layout)

        self.help_opt = HelpCard(url='https://one-dragon.com/zzz/zh/feat/feat_one_dragon/withered_domain.html')
        left_layout.addWidget(self.help_opt)

        self.hosting_mode_opt = SwitchSettingCard(
            icon=FluentIcon.ROBOT,
            title='托管模式',
            content='开启后自动查找并通关所有未初次通关的副本与难度，直至全部完成',
        )
        self.hosting_mode_opt.value_changed.connect(self._on_hosting_mode_changed)
        left_layout.addWidget(self.hosting_mode_opt)

        # 创建一个组合框设置卡片，标题为“挑战副本”
        self.mission_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME,  # 选择与挑战相关的图标
            title='挑战副本',
            content='选择空洞及难度等级',
        )
        left_layout.addWidget(self.mission_opt)

        # 创建一个文本设置卡片
        self.weekly_plan_times_opt = SpinBoxSettingCard(
            icon=FluentIcon.CALENDAR,  # 选择与时间相关的图标
            title='每周基础次数',
            content='完整通关，用于完成委托任务'
        )
        left_layout.addWidget(self.weekly_plan_times_opt)

        self.daily_plan_times_opt = SpinBoxSettingCard(
            icon=FluentIcon.CALENDAR,  # 选择与时间相关的图标
            title='每天进入次数',
            content='将空洞分摊到每天运行',
        )
        left_layout.addWidget(self.daily_plan_times_opt)

        self.extra_task_opt = ComboBoxSettingCard(
            icon=FluentIcon.CALENDAR,  # 选择与时间相关的图标
            title='额外刷取',
            content='完成基础次数后，继续刷取',
            options_enum=HollowZeroExtraTask
        )
        left_layout.addWidget(self.extra_task_opt)

        left_layout.addStretch(1)
        return left_widget

    def _get_right_opts(self) -> QWidget:
        # 创建右侧的垂直布局容器
        right_widget = QWidget(self)
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_widget.setLayout(right_layout)

        self.run_record_opt = PushSettingCard(
            icon=FluentIcon.SYNC,
            title='运行记录',
            text='重置记录'
        )
        self.run_record_opt.clicked.connect(self._on_reset_record_clicked)
        right_layout.addWidget(self.run_record_opt)

        # 创建一个组合框设置卡片，标题为“挑战配置”
        self.challenge_config_opt = ComboBoxSettingCard(
            icon=FluentIcon.SETTING,  # 选择与设置相关的图标
            title='挑战配置', content='选择角色、鸣徽和事件',
        )
        right_layout.addWidget(self.challenge_config_opt)

        self.extra_exit_opt = ComboBoxSettingCard(
            icon=FluentIcon.CALENDAR,  # 选择与时间相关的图标
            title='额外刷取方式',
            content='额外刷取时，选择何时退出',
            options_enum=HollowZeroExtraExitEnum
        )
        right_layout.addWidget(self.extra_exit_opt)

        right_layout.addStretch(1)
        return right_widget

    def on_interface_shown(self) -> None:
        """
        子界面显示时 进行初始化
        :return:
        """
        super().on_interface_shown()

        self.config = self.ctx.run_context.get_config(
            app_id=withered_domain_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=self.group_id,
        )
        self.run_record = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=withered_domain_const.APP_ID,
        )

        self._update_mission_options()
        self.hosting_mode_opt.init_with_adapter(get_prop_adapter(self.config, 'hosting_mode'))
        self.mission_opt.init_with_adapter(get_prop_adapter(self.config, 'mission_name'))

        self._update_challenge_config_options()
        self.challenge_config_opt.init_with_adapter(self.config.challenge_config_adapter)

        self._update_run_record_display()

        self.weekly_plan_times_opt.init_with_adapter(get_prop_adapter(self.config, 'weekly_plan_times'))
        self.daily_plan_times_opt.init_with_adapter(get_prop_adapter(self.config, 'daily_plan_times'))
        self.extra_task_opt.init_with_adapter(get_prop_adapter(self.config, 'extra_task'))
        self.extra_exit_opt.init_with_adapter(get_prop_adapter(self.config, 'extra_exit'))
        self._update_hosting_mode_state(self.config.hosting_mode)

    def _on_hosting_mode_changed(self, enabled: bool) -> None:
        self._update_hosting_mode_state(enabled)

    def _update_hosting_mode_state(self, hosting_enabled: bool) -> None:
        """托管模式开启时禁用与托管冲突的常规副本/次数/额外刷取配置，保留挑战配置可用。"""
        normal_enabled = not hosting_enabled
        self.mission_opt.setEnabled(normal_enabled)
        self.weekly_plan_times_opt.setEnabled(normal_enabled)
        self.daily_plan_times_opt.setEnabled(normal_enabled)
        self.extra_task_opt.setEnabled(normal_enabled)
        self.extra_exit_opt.setEnabled(normal_enabled)

    def _update_run_record_display(self) -> None:
        if self.run_record.period_reward_complete:
            content = '已完成刷取周期性奖励 如错误可重置'
        elif self.run_record.no_eval_point:
            content = '已完成刷取业绩 如错误可重置'
        else:
            content = f'通关次数 本日: {self.run_record.daily_run_times}, 本周: {self.run_record.weekly_run_times}'
        self.run_record_opt.setContent(content)

    def _update_mission_options(self) -> None:
        self.mission_opt.blockSignals(True)
        mission_list: list[str] = self.ctx.compendium_service.get_hollow_zero_mission_name_list()
        opt_list = [
            ConfigItem(mission_name)
            for mission_name in mission_list
        ]
        self.mission_opt.set_options_by_list(opt_list)
        self.mission_opt.blockSignals(False)

    def _update_challenge_config_options(self) -> None:
        """
        更新已有的yml选项
        :return:
        """
        config_list: list[HollowZeroChallengeConfig] = get_all_hollow_zero_challenge_config()
        opt_list = [
            ConfigItem(config.module_name, config.module_name)
            for config in config_list
        ]
        self.challenge_config_opt.set_options_by_list(opt_list)

    def _on_reset_record_clicked(self) -> None:
        self.run_record.reset_for_weekly()
        log.info('重置成功')
        self._update_run_record_display()
