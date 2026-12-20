from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon

from one_dragon.base.config.one_dragon_config import AfterDoneOpEnum
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.one_dragon_finalizer import (
    AfterDoneRequest,
    execute_after_done,
)
from one_dragon.utils import cmd_utils
from one_dragon.utils.log_utils import log
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.view.app_run_interface import AppRunInterface
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.row import Row
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.setting_card.key_setting_card import KeySettingCard
from one_dragon_qt.widgets.setting_card.spin_box_setting_card import (
    DoubleSpinBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from zzz_od.application.battle_assistant.auto_battle_config import (
    get_auto_battle_op_config_list,
)
from zzz_od.application.commission_assistant import commission_assistant_const
from zzz_od.application.commission_assistant.commission_assistant_config import (
    CommissionAssistantConfig,
    DialogOptionEnum,
    StoryMode,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext


class CommissionAssistantRunInterface(AppRunInterface):

    def __init__(self,
                 ctx: ZContext,
                 parent=None):
        self.ctx: ZContext = ctx
        self.app: ZApplication | None = None

        AppRunInterface.__init__(
            self,
            ctx=ctx,
            app_id=commission_assistant_const.APP_ID,
            object_name='commission_assistant_run_interface',
            nav_text_cn='委托助手',
            parent=parent,
        )
        self.config: CommissionAssistantConfig | None = None
        self._runner_finished_connected: bool = False

    def get_widget_at_top(self) -> QWidget:
        layout = Column()
        content = Row()
        left_layout = QVBoxLayout()
        right_layout = QVBoxLayout()
        content.h_layout.addLayout(left_layout)
        content.h_layout.addLayout(right_layout)
        layout.add_widget(content)

        self.help_opt = HelpCard(url='https://one-dragon.com/zzz/zh/feat/feat_game_assistant.html')
        left_layout.addWidget(self.help_opt)

        self.pause_in_background_opt = SwitchSettingCard(
            icon=FluentIcon.GAME, title='游戏在后台时暂停'
        )
        right_layout.addWidget(self.pause_in_background_opt)

        self.task_hosting_mode_opt = SwitchSettingCard(
            icon=FluentIcon.ROBOT,
            title='任务托管模式',
            content='追踪任务后自动传送、寻路交互、推进对话与自动战斗，直至任务完成',
        )
        self.task_hosting_mode_opt.value_changed.connect(self._on_task_hosting_mode_changed)
        left_layout.addWidget(self.task_hosting_mode_opt)

        self.hdd_hard_sweep_mode_opt = SwitchSettingCard(
            icon=FluentIcon.PLAY,
            title='HDD困难委托扫荡',
            content='进入HDD从第一章起依次扫荡所有未通关的剧情委托（困难模式），沿用默认编队',
        )
        self.hdd_hard_sweep_mode_opt.value_changed.connect(self._on_hdd_hard_sweep_mode_changed)
        left_layout.addWidget(self.hdd_hard_sweep_mode_opt)

        self.dialog_option_opt = ComboBoxSettingCard(
            icon=FluentIcon.CHAT, title='对话选项优先级', options_enum=DialogOptionEnum,
        )
        right_layout.addWidget(self.dialog_option_opt)

        self.dialog_click_interval_opt = DoubleSpinBoxSettingCard(icon=FluentIcon.DATE_TIME, title='对话点击间隔(秒)')
        self.dialog_click_interval_opt.spin_box.setSingleStep(0.05)
        left_layout.addWidget(self.dialog_click_interval_opt)

        self.story_mode_opt = ComboBoxSettingCard(icon=FluentIcon.PLAY, title='剧情模式', options_enum=StoryMode)
        right_layout.addWidget(self.story_mode_opt)

        self.sleep_after_empty_screen_opt = DoubleSpinBoxSettingCard(
            icon=FluentIcon.DATE_TIME, title='无内容时等待时间(秒)', content='当画面检测不到任何内容时, 开启下一轮检测的等待时间')
        self.sleep_after_empty_screen_opt.spin_box.setSingleStep(0.5)
        left_layout.addWidget(self.sleep_after_empty_screen_opt)

        self.dodge_config_opt = ComboBoxSettingCard(icon=FluentIcon.GAME, title='自动闪避')
        left_layout.addWidget(self.dodge_config_opt)

        self.dodge_switch_opt = KeySettingCard(icon=FluentIcon.GAME, title='自动闪避开关', content='按键后，进入/退出自动闪避')
        right_layout.addWidget(self.dodge_switch_opt)

        self.auto_battle_opt = ComboBoxSettingCard(icon=FluentIcon.GAME, title='自动战斗')
        left_layout.addWidget(self.auto_battle_opt)

        self.auto_battle_switch_opt = KeySettingCard(icon=FluentIcon.GAME, title='自动战斗开关', content='按键后，进入/退出自动战斗')
        right_layout.addWidget(self.auto_battle_switch_opt)

        self.after_done_opt = ComboBoxSettingCard(
            icon=FluentIcon.POWER_BUTTON,
            title='结束后',
            content='任务托管完成当前任务后自动执行（无/关闭游戏/关机/休眠/睡眠）',
            options_enum=AfterDoneOpEnum,
        )
        self.after_done_opt.value_changed.connect(self._on_after_done_changed)
        right_layout.addWidget(self.after_done_opt)

        return layout

    def on_interface_shown(self) -> None:
        AppRunInterface.on_interface_shown(self)
        if not self._runner_finished_connected:
            self.app_runner.finished.connect(self._on_app_runner_finished)
            self._runner_finished_connected = True
        self.config = self.ctx.run_context.get_config(
            app_id=commission_assistant_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

        self.pause_in_background_opt.init_with_adapter(get_prop_adapter(self.config, 'pause_in_background'))
        self.task_hosting_mode_opt.init_with_adapter(get_prop_adapter(self.config, 'task_hosting_mode'))
        self.hdd_hard_sweep_mode_opt.init_with_adapter(get_prop_adapter(self.config, 'hdd_hard_sweep_mode'))

        self.dialog_click_interval_opt.init_with_adapter(get_prop_adapter(self.config, 'dialog_click_interval'))
        self.dialog_option_opt.init_with_adapter(get_prop_adapter(self.config, 'dialog_option'))
        self.story_mode_opt.init_with_adapter(get_prop_adapter(self.config, 'story_mode'))

        self.dodge_config_opt.set_options_by_list(get_auto_battle_op_config_list('dodge'))
        self.dodge_config_opt.init_with_adapter(get_prop_adapter(self.config, 'dodge_config'))
        self.dodge_switch_opt.init_with_adapter(get_prop_adapter(self.config, 'dodge_switch'))

        self.auto_battle_opt.set_options_by_list(get_auto_battle_op_config_list('auto_battle'))
        self.auto_battle_opt.init_with_adapter(get_prop_adapter(self.config, 'auto_battle'))
        self.auto_battle_switch_opt.init_with_adapter(get_prop_adapter(self.config, 'auto_battle_switch'))
        self.sleep_after_empty_screen_opt.init_with_adapter(get_prop_adapter(self.config, 'sleep_after_empty_screen'))
        self.after_done_opt.blockSignals(True)
        self.after_done_opt.setValue(self.config.after_done)
        self.after_done_opt.blockSignals(False)

    def _on_task_hosting_mode_changed(self, enabled: bool) -> None:
        if enabled and self.config is not None and self.config.hdd_hard_sweep_mode:
            self.config.hdd_hard_sweep_mode = False
            self.hdd_hard_sweep_mode_opt.setValue(False, emit_signal=False)

    def _on_hdd_hard_sweep_mode_changed(self, enabled: bool) -> None:
        if enabled and self.config is not None and self.config.task_hosting_mode:
            self.config.task_hosting_mode = False
            self.task_hosting_mode_opt.setValue(False, emit_signal=False)

    def _on_after_done_changed(self, idx: int, value: str) -> None:
        if self.config is not None:
            self.config.after_done = value
        if value != AfterDoneOpEnum.SHUTDOWN.value.value:
            log.info('已取消关机计划')
            cmd_utils.cancel_shutdown_sys()

    def _on_app_runner_finished(self) -> None:
        if self.config is None:
            return
        after_done = self.config.after_done
        if after_done == AfterDoneOpEnum.NONE.value.value:
            return
        execute_after_done(
            self.ctx,
            self.app_runner.run_result,
            AfterDoneRequest(
                close_game=after_done == AfterDoneOpEnum.CLOSE_GAME.value.value,
                shutdown_seconds=(
                    60 if after_done == AfterDoneOpEnum.SHUTDOWN.value.value else None
                ),
                hibernate=after_done == AfterDoneOpEnum.HIBERNATE.value.value,
                sleep=after_done == AfterDoneOpEnum.SLEEP.value.value,
            ),
        )

    def on_interface_hidden(self) -> None:
        AppRunInterface.on_interface_hidden(self)
