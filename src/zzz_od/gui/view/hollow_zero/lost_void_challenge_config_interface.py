from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    FluentIcon,
    PlainTextEdit,
    SubtitleLabel,
)

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.row import Row
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from zzz_od.application.battle_assistant.auto_battle_config import (
    get_auto_battle_op_config_list,
)
from zzz_od.application.hollow_zero.lost_void.lost_void_challenge_config import (
    LostVoidChallengeConfig,
    LostVoidPeriodBuffNo,
    get_all_lost_void_challenge_config,
)
from zzz_od.config.team_config import PredefinedTeamInfo
from zzz_od.context.zzz_context import ZContext
from zzz_od.gui.view.hollow_zero.challenge_config_interface import (
    ChallengeConfigInterface,
)
from zzz_od.gui.view.one_dragon.predefined_team_interface import TeamSettingCard


class LostVoidChallengeConfigInterface(
    ChallengeConfigInterface[LostVoidChallengeConfig]
):
    def __init__(self, ctx: ZContext, parent: QWidget | None = None) -> None:
        super().__init__(
            ctx,
            LostVoidChallengeConfig,
            object_name='lost_void_challenge_config_interface',
            parent=parent,
            nav_text_cn='挑战配置-迷',
        )

    def get_content_widget(self) -> QWidget:
        content_widget = Row()

        content_widget.add_widget(self._init_left_part(), stretch=1)
        content_widget.add_widget(self._init_right_part(), stretch=1)

        return content_widget

    def _init_left_part(self) -> QWidget:
        widget = Column()

        self._init_config_header(widget)

        self.predefined_team_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME, title='预备编队'
        )
        widget.add_widget(self.predefined_team_opt)

        self.priority_team_opt = SwitchSettingCard(
            icon=FluentIcon.GAME,
            title='当期UP代理人',
            content='每周第1次 优先选择包含当期UP的编队',
        )
        self.priority_team_opt.value_changed.connect(self.on_priority_team_changed)
        widget.add_widget(self.priority_team_opt)

        self.manually_choose_agent_opt = SwitchSettingCard(
            icon=FluentIcon.PEOPLE,
            title='矩阵行动 - 手动选择代理人',
            content='需要在下框配置代理人 可用试用角色（矩阵行动无法保存默认配队）',
        )
        self.manually_choose_agent_opt.value_changed.connect(
            self.on_manually_choose_agent_changed
        )
        widget.add_widget(self.manually_choose_agent_opt)

        self.team_info_card = TeamSettingCard(only_agents=True)
        self.team_info_card.changed.connect(self._on_team_info_changed)
        widget.add_widget(self.team_info_card)

        self.auto_battle_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME,
            title='自动战斗',
            content='预备编队使用游戏内配队时生效',
        )
        self.auto_battle_opt.value_changed.connect(self._on_auto_battle_config_changed)
        widget.add_widget(self.auto_battle_opt)

        self.chase_new_mode_opt = SwitchSettingCard(
            icon=FluentIcon.TAG,
            title='追新模式',
            content='优先选择未满级的调查战略，开启后将禁用下方的调查战略选项',
        )
        self.chase_new_mode_opt.value_changed.connect(self._on_chase_new_mode_toggled)
        widget.add_widget(self.chase_new_mode_opt)

        self.investigation_strategy_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME, title='调查战略', options_enum=LostVoidPeriodBuffNo
        )
        widget.add_widget(self.investigation_strategy_opt)

        self.period_buff_no_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME, title='周期增益', options_enum=LostVoidPeriodBuffNo
        )
        widget.add_widget(self.period_buff_no_opt)

        self.store_gold_opt = SwitchSettingCard(
            icon=FluentIcon.GAME,
            title='商店-使用金币购买',
            content='想不买东西速刷时或在刷取成就:「空洞金融大亨」时关闭',
        )
        widget.add_widget(self.store_gold_opt)

        self.store_blood_opt = SwitchSettingCard(
            icon=FluentIcon.GAME,
            title='商店-使用血量购买',
            content='练度低情况下 仅建议绝境武备开启',
        )
        widget.add_widget(self.store_blood_opt)

        self.store_blood_min_opt = TextSettingCard(
            icon=FluentIcon.GAME,
            title='商店-使用血量购买',
            content='血量 ≥ x% 时 才会进行购买',
        )
        widget.add_widget(self.store_blood_min_opt)

        self.priority_new_opt = SwitchSettingCard(
            icon=FluentIcon.GAME,
            title='优先选择NEW!藏品',
            content='最高优先级 但不保证识别正确',
        )
        widget.add_widget(self.priority_new_opt)

        self.buy_only_priority_2_opt = TextSettingCard(
            icon=FluentIcon.GAME,
            title='x次内只买高优先级',
            content='到达第 x 轮（已刷新 x-1 次）后 才购买高优先级之外的藏品',
        )
        widget.add_widget(self.buy_only_priority_2_opt)

        widget.add_stretch(1)
        return widget

    def _init_right_part(self) -> QWidget:
        widget = Column()

        artifact_priority_widget = Column()
        widget.add_widget(artifact_priority_widget)
        artifact_priority_title = SubtitleLabel(text=gt('藏品第一优先级'))
        artifact_priority_widget.v_layout.addWidget(artifact_priority_title)
        self.artifact_priority_input = PlainTextEdit()
        self.artifact_priority_input.textChanged.connect(
            self._on_artifact_priority_changed
        )
        artifact_priority_widget.v_layout.addWidget(self.artifact_priority_input)

        artifact_priority_widget_2 = Column()
        widget.add_widget(artifact_priority_widget_2)
        artifact_priority_title_2 = SubtitleLabel(
            text=gt('藏品第二优先级 (无刷新时考虑)')
        )
        artifact_priority_widget.v_layout.addWidget(artifact_priority_title_2)
        self.artifact_priority_input_2 = PlainTextEdit()
        self.artifact_priority_input_2.textChanged.connect(
            self._on_artifact_priority_2_changed
        )
        artifact_priority_widget.v_layout.addWidget(self.artifact_priority_input_2)

        region_priority_widget = Column()
        widget.add_widget(region_priority_widget)
        region_priority_title = SubtitleLabel(text=gt('区域类型优先级'))
        region_priority_widget.v_layout.addWidget(region_priority_title)
        self.region_type_priority_input = PlainTextEdit()
        self.region_type_priority_input.textChanged.connect(
            self._on_region_type_priority_changed
        )
        region_priority_widget.v_layout.addWidget(self.region_type_priority_input)

        widget.add_stretch(1)

        return widget

    def on_interface_shown(self) -> None:
        """
        子界面显示时 进行初始化
        :return:
        """
        super().on_interface_shown()
        self.ctx.lost_void.load_artifact_data()
        self.ctx.lost_void.load_investigation_strategy()
        self._update_whole_display()

    def _update_whole_display(self) -> None:
        disabled = self.chosen_config is None or self.chosen_config.is_sample

        self._update_config_header(get_all_lost_void_challenge_config)
        team_config_list = [ConfigItem('游戏内配队', -1)] + [
            ConfigItem(team.name, team.idx) for team in self.ctx.team_config.team_list
        ]
        self.predefined_team_opt.set_options_by_list(team_config_list)
        self.auto_battle_opt.set_options_by_list(
            get_auto_battle_op_config_list('auto_battle')
        )
        self.investigation_strategy_opt.set_options_by_list(
            [
                ConfigItem(i.strategy_name)
                for i in self.ctx.lost_void.investigation_strategy_list
            ]
        )

        if self.chosen_config is not None:
            self.predefined_team_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('predefined_team_idx')
            )
            self.priority_team_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('choose_team_by_priority')
            )
            self.manually_choose_agent_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('manually_choose_agent')
            )
            self.team_info_card.init_setting_card(
                [], PredefinedTeamInfo(-1, '', '', self.chosen_config.team_info)
            )
            self.auto_battle_opt.setValue(
                self.chosen_config.auto_battle, emit_signal=False
            )
            self.chase_new_mode_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('chase_new_mode')
            )
            self.investigation_strategy_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('investigation_strategy')
            )
            self.period_buff_no_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('period_buff_no')
            )
            self.store_gold_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('store_gold')
            )
            self.store_blood_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('store_blood')
            )
            self.store_blood_min_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter(
                    'store_blood_min', getter_convert='str', setter_convert='int'
                )
            )
            self.priority_new_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter('artifact_priority_new')
            )
            self.buy_only_priority_2_opt.init_with_adapter(
                self.chosen_config.get_prop_adapter(
                    'buy_only_priority_2', getter_convert='str', setter_convert='int'
                )
            )

            self._set_plain_text(
                self.artifact_priority_input, self.chosen_config.artifact_priority_str
            )

            self._set_plain_text(
                self.artifact_priority_input_2,
                self.chosen_config.artifact_priority_2_str,
            )

            self._set_plain_text(
                self.region_type_priority_input,
                self.chosen_config.region_type_priority_str,
            )

            # 根据加载后的追新模式状态 更新调查战略的禁用情况
            self._on_chase_new_mode_toggled(self.chase_new_mode_opt.btn.isChecked())

        # 设置完选项值之后再设置禁用情况
        self.predefined_team_opt.setDisabled(
            disabled
            or self.chosen_config.choose_team_by_priority
            or self.chosen_config.manually_choose_agent
        )
        self.priority_team_opt.setDisabled(
            disabled or self.chosen_config.manually_choose_agent
        )
        self.manually_choose_agent_opt.setDisabled(
            disabled or self.chosen_config.choose_team_by_priority
        )
        self.team_info_card.setDisabled(
            disabled or not self.chosen_config.manually_choose_agent
        )
        self.auto_battle_opt.setDisabled(disabled)
        self.chase_new_mode_opt.setDisabled(disabled)
        self.investigation_strategy_opt.setDisabled(
            disabled or self.chosen_config.chase_new_mode
        )
        self.period_buff_no_opt.setDisabled(disabled)
        self.store_gold_opt.setDisabled(disabled)
        self.store_blood_opt.setDisabled(disabled)
        self.store_blood_min_opt.setDisabled(disabled)
        self.priority_new_opt.setDisabled(disabled)
        self.buy_only_priority_2_opt.setDisabled(disabled)
        self.artifact_priority_input.setDisabled(disabled)
        self.artifact_priority_input_2.setDisabled(disabled)
        self.region_type_priority_input.setDisabled(disabled)

    def _on_auto_battle_config_changed(self, index, value) -> None:
        if self.chosen_config is None:
            return

        self.chosen_config.auto_battle = value

    def _on_artifact_priority_changed(self) -> None:
        if self.chosen_config is None:
            return

        value = self.artifact_priority_input.toPlainText()
        entry_list, err_msg = self.ctx.lost_void.check_artifact_priority_input(value)
        self._update_error_message(err_msg)

        self.chosen_config.artifact_priority = entry_list

    def _on_artifact_priority_2_changed(self) -> None:
        if self.chosen_config is None:
            return

        value = self.artifact_priority_input_2.toPlainText()
        entry_list, err_msg = self.ctx.lost_void.check_artifact_priority_input(value)
        self._update_error_message(err_msg)

        self.chosen_config.artifact_priority_2 = entry_list

    def _on_region_type_priority_changed(self) -> None:
        if self.chosen_config is None:
            return

        value = self.region_type_priority_input.toPlainText()
        entry_list, err_msg = self.ctx.lost_void.check_region_type_priority_input(value)
        self._update_error_message(err_msg)

        self.chosen_config.region_type_priority = entry_list

    def _on_chase_new_mode_toggled(self, checked: bool) -> None:
        """
        追新模式切换
        """
        if self.chosen_config is None:
            return

        is_sample = self.chosen_config.is_sample
        self.investigation_strategy_opt.setDisabled(is_sample or checked)

    def on_priority_team_changed(self, value: bool) -> None:
        self.predefined_team_opt.setDisabled(
            self.chosen_config.choose_team_by_priority
            or self.chosen_config.choose_team_by_priority
        )
        self.manually_choose_agent_opt.setDisabled(value)

    def on_manually_choose_agent_changed(self, value: bool) -> None:
        self.predefined_team_opt.setDisabled(
            self.chosen_config.choose_team_by_priority
            or self.chosen_config.choose_team_by_priority
        )
        self.predefined_team_opt.setDisabled(value)
        self.priority_team_opt.setDisabled(value)
        self.team_info_card.setEnabled(value)

    def _on_team_info_changed(self, team: PredefinedTeamInfo) -> None:
        """
        更新手动选取的配队
        """
        if self.chosen_config is None:
            return
        self.chosen_config.team_info = team.agent_id_list
