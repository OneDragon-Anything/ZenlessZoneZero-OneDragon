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
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface
from zzz_od.application.battle_assistant.auto_battle_config import (
    get_auto_battle_op_config_list,
)
from zzz_od.application.world_patrol import world_patrol_const
from zzz_od.application.world_patrol.world_patrol_config import WorldPatrolConfig
from zzz_od.application.world_patrol.world_patrol_run_record import WorldPatrolRunRecord

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


class WorldPatrolSettingInterface(VerticalScrollInterface, GroupIdMixin):

    def __init__(self, ctx: ZContext):
        super().__init__(
            content_widget=None,
            object_name="world_patrol_setting_interface",
            nav_text_cn="锄大地配置",
        )

        self.ctx: ZContext = ctx
        self.config: WorldPatrolConfig | None = None
        self.run_record: WorldPatrolRunRecord | None = None

    def get_content_widget(self) -> QWidget:
        widget = QWidget(self)
        col_layout = QHBoxLayout(widget)
        col_layout.setContentsMargins(0, 0, 0, 0)
        widget.setLayout(col_layout)

        # 将左侧和右侧的 widget 添加到主布局中，并均分空间
        col_layout.addWidget(self._get_left_opts(widget), stretch=1)
        col_layout.addWidget(self._get_right_opts(widget), stretch=1)

        return widget

    def _get_left_opts(self, parent: QWidget) -> QWidget:
        # 创建左侧的垂直布局容器
        widget = QWidget(parent)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        widget.setLayout(layout)

        self.help_opt = HelpCard(url='https://one-dragon.com/zzz/zh/feat/feat_one_dragon/world_patrol.html', parent=widget)
        layout.addWidget(self.help_opt)

        self.auto_battle_opt = ComboBoxSettingCard(icon=FluentIcon.GAME, title='自动战斗', parent=widget)
        layout.addWidget(self.auto_battle_opt)

        self.ui_disappear_seconds_opt = SpinBoxSettingCard(
            icon=FluentIcon.STOP_WATCH,
            title='界面消失预警时间',
            content='UI完全消失持续到该秒数后判定为卡电梯',
            maximum=999,
            parent=widget,
        )
        layout.addWidget(self.ui_disappear_seconds_opt)

        self.route_retry_times_opt = SpinBoxSettingCard(
            icon=FluentIcon.SYNC,
            title='单条路线重试上限',
            content='单条路线累计重试次数，超限后跳过该路线',
            parent=widget,
        )
        layout.addWidget(self.route_retry_times_opt)

        self.daily_loop_count_opt = SpinBoxSettingCard(
            icon=FluentIcon.CALENDAR,
            title='锄地每日循环次数',
            content='一次任务执行内总共执行的轮数',
            parent=widget,
        )
        layout.addWidget(self.daily_loop_count_opt)

        layout.addStretch(1)
        return widget

    def _get_right_opts(self, parent: QWidget) -> QWidget:
        # 创建右侧的垂直布局容器
        widget = QWidget(parent)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        widget.setLayout(layout)

        self.run_record_opt = PushSettingCard(
            icon=FluentIcon.HISTORY,
            title='运行记录',
            text='重置记录',
            parent=widget,
        )
        self.run_record_opt.setFixedHeight(50)
        self.run_record_opt.clicked.connect(self._on_reset_record_clicked)
        layout.addWidget(self.run_record_opt)

        self.route_list_opt = ComboBoxSettingCard(icon=FluentIcon.MENU, title='路线名单', parent=widget)
        layout.addWidget(self.route_list_opt)

        self.ui_disappear_action_opt = ComboBoxSettingCard(
            icon=FluentIcon.POWER_BUTTON,
            title='界面消失处理方式',
            content='判定为疑似卡电梯后的处理方式',
            parent=widget,
        )
        layout.addWidget(self.ui_disappear_action_opt)

        self.route_retry_action_opt = ComboBoxSettingCard(
            icon=FluentIcon.ROTATE,
            title='路线重试处理方式',
            content='路线脱困失败，重试后再次卡住时的处理方式',
            parent=widget,
        )
        layout.addWidget(self.route_retry_action_opt)

        self.loop_interval_seconds_opt = SpinBoxSettingCard(
            icon=FluentIcon.QUIET_HOURS,
            title='每轮最少占用时长（敌人刷新时间）',
            content='每轮跑完：不足则补等到该秒数，超过则立即开始下一轮',
            minimum=0,
            maximum=86400,
            parent=widget,
        )
        layout.addWidget(self.loop_interval_seconds_opt)

        layout.addStretch(1)
        return widget

    def on_interface_shown(self) -> None:
        super().on_interface_shown()

        self.config = self.ctx.run_context.get_config(
            app_id=world_patrol_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=self.group_id,
        )
        self.run_record = self.ctx.run_context.get_run_record(
            app_id=world_patrol_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
        )

        config_list = [
            ConfigItem(i.name)
            for i in self.ctx.world_patrol_service.get_world_patrol_route_lists()
        ]
        self.route_list_opt.set_options_by_list(
            [ConfigItem('全部', value='')]
            +
            config_list
        )
        self.route_list_opt.init_with_adapter(get_prop_adapter(self.config, 'route_list'))

        self.auto_battle_opt.set_options_by_list(get_auto_battle_op_config_list('auto_battle'))
        self.auto_battle_opt.init_with_adapter(get_prop_adapter(self.config, 'auto_battle'))

        self.ui_disappear_action_opt.set_options_by_list(
            [
                ConfigItem('静默失败', WorldPatrolConfig.UI_DISAPPEAR_SILENT_FAIL),
                ConfigItem('重开游戏并跳过路线', WorldPatrolConfig.UI_DISAPPEAR_RESTART_SKIP),
                ConfigItem('重开游戏并重试路线', WorldPatrolConfig.UI_DISAPPEAR_RESTART_RETRY),
            ]
        )
        self.ui_disappear_action_opt.init_with_adapter(get_prop_adapter(self.config, 'ui_disappear_action'))
        self.ui_disappear_seconds_opt.init_with_adapter(get_prop_adapter(self.config, 'ui_disappear_seconds'))

        self.route_retry_times_opt.init_with_adapter(get_prop_adapter(self.config, 'route_retry_times'))

        self.route_retry_action_opt.set_options_by_list(
            [
                ConfigItem('若再次卡住则跳过脱困', WorldPatrolConfig.ROUTE_RETRY_ACTION_SKIP),
                ConfigItem('若再次卡住仍尝试脱困', WorldPatrolConfig.ROUTE_RETRY_ACTION_RETRY),
            ]
        )
        self.route_retry_action_opt.init_with_adapter(get_prop_adapter(self.config, 'route_retry_action'))

        self.daily_loop_count_opt.init_with_adapter(get_prop_adapter(self.config, 'daily_loop_count'))
        self.loop_interval_seconds_opt.init_with_adapter(get_prop_adapter(self.config, 'loop_interval_seconds'))

        self._update_run_record_display()

    def _update_run_record_display(self) -> None:
        """刷新「运行记录」卡片的副标题，显示当日进度。"""
        if self.run_record is None:
            return
        total = self.config.daily_loop_count if self.config is not None else 1
        # 当日已完成的整数轮数 + 当前轮已完成路线占整轮的小数部分
        per_round = self.run_record.routes_per_round
        # finished 满额代表该轮已结束并已计入 completed_rounds，取模避免与整轮重复计数
        partial = (len(self.run_record.finished) % per_round) / per_round if per_round > 0 else 0.0
        progress = min(self.run_record.completed_rounds + partial, total)
        content = f'当日进度 {progress:.2f}/{total}'
        self.run_record_opt.setContent(content)

    def _on_reset_record_clicked(self) -> None:
        if self.run_record is None:
            log.warning('运行记录未初始化')
            return
        self.run_record.reset_record()
        log.info('已重置记录')
        self._update_run_record_display()
