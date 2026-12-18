from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIcon, PushSettingCard

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils.log_utils import log
from one_dragon_qt.services.app_setting.app_setting_provider import GroupIdMixin
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.row import Row
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.setting_card.setting_card_column import SettingCardColumn
from one_dragon_qt.widgets.setting_card.spin_box_setting_card import SpinBoxSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface
from zzz_od.application.hollow_zero.lost_void import lost_void_const
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    get_all_lost_void_challenge_config_names,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_config import (
    LostVoidConfig,
    LostVoidTaskEnum,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_run_record import (
    LostVoidRunRecord,
)

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


class LostVoidSettingInterface(VerticalScrollInterface, GroupIdMixin):

    def __init__(self, ctx: ZContext):
        super().__init__(
            content_widget=None,
            object_name="lost_void_setting_interface",
            nav_text_cn="迷失之地配置",
        )

        self.ctx: ZContext = ctx

    def get_content_widget(self) -> QWidget:
        content = Row(self)
        content.add_widget(self._get_left_opts(), stretch=1, alignment=Qt.AlignmentFlag.AlignTop)
        content.add_widget(self._get_right_opts(), stretch=1, alignment=Qt.AlignmentFlag.AlignTop)
        return content

    def _get_left_opts(self) -> SettingCardColumn:
        left_widget = SettingCardColumn(self)

        self.help_opt = HelpCard(url='https://one-dragon.com/zzz/zh/feat/feat_one_dragon/lost_void.html')
        left_widget.add_widget(self.help_opt)

        self.mission_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME,  # 选择与挑战相关的图标
            title='挑战副本',
            content='选择副本',
        )
        left_widget.add_widget(self.mission_opt)

        self.task_type_opt = ComboBoxSettingCard(
            icon=FluentIcon.CALENDAR,  # 选择与时间相关的图标
            title='刷取目标',
            options_enum=LostVoidTaskEnum
        )
        self.task_type_opt.value_changed.connect(self._update_run_record_display)
        left_widget.add_widget(self.task_type_opt)

        self.weekly_plan_times_opt = SpinBoxSettingCard(
            icon=FluentIcon.CALENDAR,  # 选择与时间相关的图标
            title='每周进入次数',
        )
        self.weekly_plan_times_opt.setVisible(False)
        left_widget.add_widget(self.weekly_plan_times_opt)

        left_widget.add_stretch(1)
        return left_widget

    def _get_right_opts(self) -> SettingCardColumn:
        right_widget = SettingCardColumn(self)

        self.run_record_opt = PushSettingCard(
            icon=FluentIcon.SYNC,
            title='运行记录',
            text='重置记录'
        )
        self.run_record_opt.clicked.connect(self._on_reset_record_clicked)
        right_widget.add_widget(self.run_record_opt)

        self.challenge_config_opt = ComboBoxSettingCard(
            icon=FluentIcon.SETTING,  # 选择与设置相关的图标
            title='挑战配置', content='选择角色、鸣徽和事件',
        )
        right_widget.add_widget(self.challenge_config_opt)

        self.daily_plan_times_opt = SpinBoxSettingCard(
            icon=FluentIcon.CALENDAR,
            title='每天进入次数',
            content='分摊到每天运行',
        )
        right_widget.add_widget(self.daily_plan_times_opt)

        right_widget.add_stretch(1)
        return right_widget

    def on_interface_shown(self) -> None:
        """
        子界面显示时 进行初始化
        :return:
        """
        super().on_interface_shown()
        self.config: LostVoidConfig = self.ctx.run_context.get_config(
            app_id=lost_void_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=self.group_id,
        )
        self.run_record: LostVoidRunRecord = self.ctx.run_context.get_run_record(
            instance_idx=self.ctx.current_instance_idx,
            app_id=lost_void_const.APP_ID,
        )

        self._update_mission_options()
        self._update_challenge_config_options()
        self.challenge_config_opt.init_with_adapter(get_prop_adapter(self.config, 'challenge_config'))

        self.mission_opt.init_with_adapter(get_prop_adapter(self.config, 'mission_name'))
        self._update_run_record_display()

        self.daily_plan_times_opt.init_with_adapter(get_prop_adapter(self.config, 'daily_plan_times'))
        self.task_type_opt.init_with_adapter(get_prop_adapter(self.config, 'extra_task'))
        self.weekly_plan_times_opt.init_with_adapter(get_prop_adapter(self.config, 'weekly_plan_times'))

    def _update_run_record_display(self) -> None:
        if self.run_record.bounty_commission_complete:
            content = '已完成悬赏委托 如错误可重置'
        elif self.run_record.period_reward_complete:
            content = '已完成刷取周期奖励 如错误可重置'
        elif self.run_record.eval_point_complete:
            content = '已完成刷取业绩 如错误可重置'
        else:
            content = f'通关次数 本日: {self.run_record.daily_run_times}, 本周: {self.run_record.weekly_run_times}'
        self.run_record_opt.setContent(content)
        self.weekly_plan_times_opt.setVisible(self.config.extra_task == LostVoidTaskEnum.WEEKLY_PLAN_TIMES.value.value)

    def _update_mission_options(self) -> None:
        self.mission_opt.blockSignals(True)
        mission_list: list[str] = self.ctx.compendium_service.get_lost_void_mission_name_list()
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
        config_names: list[str] = get_all_lost_void_challenge_config_names()
        opt_list = [
            ConfigItem(config_name, config_name)
            for config_name in config_names
        ]
        self.challenge_config_opt.set_options_by_list(opt_list)

    def _on_reset_record_clicked(self) -> None:
        self.run_record.reset_record()
        self.run_record.reset_for_weekly()
        log.info('重置成功')
        self._update_run_record_display()
