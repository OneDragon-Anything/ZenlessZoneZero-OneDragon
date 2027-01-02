from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIcon

from one_dragon.base.operation.application import application_const
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.utils.gamepad_hint import check_background_mode_available
from one_dragon_qt.view.app_run_interface import AppRunInterface
from one_dragon_qt.widgets.column import PageColumn
from one_dragon_qt.widgets.row import Row
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.setting_card.key_setting_card import KeySettingCard
from one_dragon_qt.widgets.setting_card.setting_card_column import SettingCardColumn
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

    def get_widget_at_top(self) -> QWidget:
        layout = PageColumn()
        content = Row()
        left_layout = SettingCardColumn()
        right_layout = SettingCardColumn()
        content.add_widget(left_layout, stretch=1, alignment=Qt.AlignmentFlag.AlignTop)
        content.add_widget(right_layout, stretch=1, alignment=Qt.AlignmentFlag.AlignTop)
        layout.add_widget(content)

        self.help_opt = HelpCard(url='https://one-dragon.com/zzz/zh/feat/feat_game_assistant.html')
        left_layout.add_widget(self.help_opt)

        self.pause_in_background_opt = SwitchSettingCard(
            icon=FluentIcon.GAME, title='游戏在后台时暂停'
        )
        right_layout.add_widget(self.pause_in_background_opt)

        self.dialog_option_opt = ComboBoxSettingCard(
            icon=FluentIcon.CHAT, title='对话选项优先级', options_enum=DialogOptionEnum,
        )
        right_layout.add_widget(self.dialog_option_opt)

        self.dialog_click_interval_opt = DoubleSpinBoxSettingCard(icon=FluentIcon.DATE_TIME, title='对话点击间隔(秒)')
        self.dialog_click_interval_opt.spin_box.setSingleStep(0.05)
        left_layout.add_widget(self.dialog_click_interval_opt)

        self.story_mode_opt = ComboBoxSettingCard(icon=FluentIcon.PLAY, title='剧情模式', options_enum=StoryMode)
        right_layout.add_widget(self.story_mode_opt)

        self.sleep_after_empty_screen_opt = DoubleSpinBoxSettingCard(
            icon=FluentIcon.DATE_TIME, title='无内容时等待时间(秒)', content='当画面检测不到任何内容时, 开启下一轮检测的等待时间')
        self.sleep_after_empty_screen_opt.spin_box.setSingleStep(0.5)
        left_layout.add_widget(self.sleep_after_empty_screen_opt)

        self.dodge_config_opt = ComboBoxSettingCard(icon=FluentIcon.GAME, title='自动闪避')
        left_layout.add_widget(self.dodge_config_opt)

        self.dodge_switch_opt = KeySettingCard(icon=FluentIcon.GAME, title='自动闪避开关', content='按键后，进入/退出自动闪避')
        right_layout.add_widget(self.dodge_switch_opt)

        self.auto_battle_opt = ComboBoxSettingCard(icon=FluentIcon.GAME, title='自动战斗')
        left_layout.add_widget(self.auto_battle_opt)

        self.auto_battle_switch_opt = KeySettingCard(icon=FluentIcon.GAME, title='自动战斗开关', content='按键后，进入/退出自动战斗')
        right_layout.add_widget(self.auto_battle_switch_opt)

        self._init_background_mode_ui(layout)
        return layout

    def on_interface_shown(self) -> None:
        AppRunInterface.on_interface_shown(self)
        self.config = self.ctx.run_context.get_config(
            app_id=commission_assistant_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

        self.pause_in_background_opt.init_with_adapter(get_prop_adapter(self.config, 'pause_in_background'))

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

        self.background_mode_opt.init_with_adapter(get_prop_adapter(self.config, 'background_mode'))
        self._on_background_mode_changed(self.config.background_mode)

    def _on_background_mode_changed(self, value: bool) -> None:
        if value and not check_background_mode_available(self):
            self.background_mode_opt.setValue(False, emit_signal=False)
            if self.background_mode_opt.adapter is not None:
                self.background_mode_opt.adapter.set_value(False)
            elif self.config is not None:
                self.config.background_mode = False
        self._update_pause_in_background_state()

    def _update_pause_in_background_state(self) -> None:
        local_bg = self.config.background_mode if self.config is not None else False
        global_bg = self.ctx.game_config.background_mode
        disabled = local_bg or global_bg
        self.pause_in_background_opt.btn.setEnabled(not disabled)
        self.pause_in_background_opt.titleLabel.setEnabled(not disabled)
        self.pause_in_background_hint_icon.setVisible(disabled)

    def _init_background_mode_ui(self, layout: QWidget) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor
        from qfluentwidgets import IconWidget, ToolTipFilter, ToolTipPosition

        self.pause_in_background_hint_icon = IconWidget(
            FluentIcon.INFO.colored(QColor('#d97706'), QColor('#fbbf24')),
            self.pause_in_background_opt,
        )
        self.pause_in_background_hint_icon.setFixedSize(16, 16)
        self.pause_in_background_hint_icon.setToolTip(gt('已被后台模式禁用'))
        self.pause_in_background_hint_icon.installEventFilter(
            ToolTipFilter(
                self.pause_in_background_hint_icon,
                showDelay=100,
                position=ToolTipPosition.TOP,
            )
        )
        self.pause_in_background_hint_icon.setVisible(False)
        btn_index = self.pause_in_background_opt.hBoxLayout.indexOf(self.pause_in_background_opt.btn)
        self.pause_in_background_opt.hBoxLayout.insertWidget(
            btn_index,
            self.pause_in_background_hint_icon,
            0,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )
        self.pause_in_background_opt.hBoxLayout.insertSpacing(btn_index + 1, 8)

        self.background_mode_opt = SwitchSettingCard(
            icon=FluentIcon.ROBOT,
            title='后台模式（专享版）',
            content='仅控制当前功能是否临时启用后台模式；相关配置请前往「设置 → 游戏设置」调整',
        )
        self.background_mode_opt.value_changed.connect(self._on_background_mode_changed)
        layout.add_widget(self.background_mode_opt)

    def on_interface_hidden(self) -> None:
        AppRunInterface.on_interface_hidden(self)
