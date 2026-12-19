from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    LineEdit,
)

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils.i18_utils import get_default_lang, gt
from one_dragon_qt.utils.layout_utils import Margins
from one_dragon_qt.view.app_run_interface import SplitAppRunInterface
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.combo_box import ComboBox
from one_dragon_qt.widgets.dwm_dialog import MessageBox
from one_dragon_qt.widgets.editable_combo_box import EditableComboBox
from one_dragon_qt.widgets.setting_card.push_setting_card import PushSettingCard
from one_dragon_qt.widgets.setting_card.setting_card_base import SettingCardBase
from zzz_od.application.battle_assistant.auto_battle_config import (
    get_auto_battle_op_config_list,
)
from zzz_od.application.game_config_checker.predefined_team_checker import (
    predefined_team_checker_const,
)
from zzz_od.config.team_config import PredefinedTeamInfo
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.agent import AgentEnum

_AGENT_OPTIONS: list[ConfigItem] = (
    [ConfigItem(label='代理人', value='unknown')]
    + [ConfigItem(label=i.value.agent_name, value=i.value.agent_id) for i in AgentEnum]
)

_TEAM_CARD_HEIGHT: int = 96
_TEAM_VIEWPORT_BUFFER: int = 120


class TeamCardPlaceholder(QWidget):
    """懒创建编队卡片前的占位控件，需提供与真实卡片一致的宽度提示，避免左侧栏被压缩。"""

    def __init__(self, card_width: int):
        super().__init__()
        self._card_width: int = card_width
        self.setFixedHeight(_TEAM_CARD_HEIGHT)
        self.setMinimumWidth(card_width)

    def sizeHint(self) -> QSize:
        return QSize(self._card_width, _TEAM_CARD_HEIGHT)


class TeamNameValidator(QValidator):
    """限制编队名称：中文最多 7 个 / 英文最多 14 个（混合按宽度计）"""

    MAX_WIDTH = 14

    def validate(self, input_str: str, pos: int) -> tuple[QValidator.State, str, int]:
        input_width = sum(2 if ord(c) > 127 else 1 for c in input_str)
        if input_width <= self.MAX_WIDTH:
            return QValidator.State.Acceptable, input_str, pos
        return QValidator.State.Invalid, input_str, pos


class TeamSettingCard(SettingCardBase):
    changed = Signal(PredefinedTeamInfo)

    def __init__(self, only_agents: bool = False):
        SettingCardBase.__init__(
            self, icon=FluentIcon.PEOPLE, title='',
            margins=Margins(16, 0, 0, 16),
        )
        self.team_info: PredefinedTeamInfo | None = None
        self.only_agents: bool = only_agents

        self.titleLabel.hide()
        self.contentLabel.hide()

        # 两行内容布局
        v_layout = QVBoxLayout()
        v_layout.setSpacing(8)
        self.hBoxLayout.addLayout(v_layout)

        # 第一行：编队名称 + 战斗策略
        if only_agents:
            self.name_input = None
            self.auto_battle_btn = None
        else:
            self.setFixedHeight(96)

            row1 = QHBoxLayout()
            row1.setSpacing(10)
            self.name_input = LineEdit()
            self.name_input.setValidator(TeamNameValidator(self.name_input))
            self.name_input.textChanged.connect(self.on_name_changed)
            self.name_input.setFixedWidth(130)
            row1.addWidget(self.name_input)
            row1.addSpacing(13)

            auto_battle_label = CaptionLabel(gt('战斗配置'))
            row1.addWidget(auto_battle_label)

            self.auto_battle_btn = ComboBox()
            self.auto_battle_btn.currentIndexChanged.connect(self.on_auto_battle_changed)
            row1.addWidget(self.auto_battle_btn, stretch=1)
            row1.addSpacing(16)
            v_layout.addLayout(row1)

        # 第二行：三个代理人
        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.agent_1_btn = EditableComboBox()
        self.agent_1_btn.currentIndexChanged.connect(self.on_agent_1_changed)
        self.agent_1_btn.setFixedWidth(130)
        row2.addWidget(self.agent_1_btn)
        self.agent_2_btn = EditableComboBox()
        self.agent_2_btn.currentIndexChanged.connect(self.on_agent_2_changed)
        self.agent_2_btn.setFixedWidth(130)
        row2.addWidget(self.agent_2_btn)
        self.agent_3_btn = EditableComboBox()
        self.agent_3_btn.currentIndexChanged.connect(self.on_agent_3_changed)
        self.agent_3_btn.setFixedWidth(130)
        row2.addWidget(self.agent_3_btn)
        row2.addSpacing(16)
        v_layout.addLayout(row2)

    def init_setting_card(self, auto_battle_list: list[ConfigItem], team: PredefinedTeamInfo) -> None:
        self.team_info = team

        if not self.only_agents:
            self.name_input.blockSignals(True)
            self.name_input.setText(self.team_info.name)
            self.name_input.blockSignals(False)

            self.auto_battle_btn.set_items(auto_battle_list, team.auto_battle)

        self.agent_1_btn.set_items(_AGENT_OPTIONS, team.agent_id_list[0])
        self.agent_2_btn.set_items(_AGENT_OPTIONS, team.agent_id_list[1])
        self.agent_3_btn.set_items(_AGENT_OPTIONS, team.agent_id_list[2])

    def setEnabled(self, enabled: bool):
        if not self.only_agents:
            self.name_input.setEnabled(enabled)
            self.auto_battle_btn.setEnabled(enabled)

        self.agent_1_btn.setEnabled(enabled)
        self.agent_2_btn.setEnabled(enabled)
        self.agent_3_btn.setEnabled(enabled)

    def setDisabled(self, disabled: bool):
        self.setEnabled(not disabled)

    def on_name_changed(self, value: str) -> None:
        if self.team_info is None:
            return

        self.team_info.name = value
        self.changed.emit(self.team_info)

    def on_auto_battle_changed(self, idx: int) -> None:
        if self.team_info is None:
            return

        self.team_info.auto_battle = self.auto_battle_btn.itemData(idx)
        self.changed.emit(self.team_info)

    def on_agent_1_changed(self, idx: int) -> None:
        if self.team_info is None:
            return

        self.team_info.agent_id_list[0] = self.agent_1_btn.itemData(idx)
        self.changed.emit(self.team_info)

    def on_agent_2_changed(self, idx: int) -> None:
        if self.team_info is None:
            return

        self.team_info.agent_id_list[1] = self.agent_2_btn.itemData(idx)
        self.changed.emit(self.team_info)

    def on_agent_3_changed(self, idx: int) -> None:
        if self.team_info is None:
            return

        self.team_info.agent_id_list[2] = self.agent_3_btn.itemData(idx)
        self.changed.emit(self.team_info)


class PredefinedTeamInterface(SplitAppRunInterface):

    def __init__(self, ctx: ZContext, parent=None):
        SplitAppRunInterface.__init__(
            self,
            ctx=ctx,
            app_id=predefined_team_checker_const.APP_ID,
            object_name='predefined_team_interface',
            nav_text_cn='预备编队',
            parent=parent,
            left_stretch=0,
        )
        self._displayed_card_signature: tuple | None = None
        self._displayed_auto_battle_list: list[ConfigItem] = []
        self.team_opt_list: list[TeamSettingCard | None] = []
        self._team_placeholders: list[QWidget | None] = []
        self._left_column: Column | None = None
        self._team_scroll_connected: bool = False

    def get_widget_at_top(self) -> QWidget:
        top = Column()
        help_card = PushSettingCard(
            icon=FluentIcon.HELP,
            title='预备编队识别',
            text='使用说明',
        )
        help_card.clicked.connect(self._on_help_clicked)
        top.add_widget(help_card)
        return top

    def get_left_widget(self) -> QWidget:
        left_widget = Column(margins=Margins(0, 0, 16, 0))
        self._left_column = left_widget
        self.team_opt_list = []
        self._team_placeholders = []
        team_count = len(self.ctx.team_config.team_list)
        probe_card = TeamSettingCard()
        card_width = max(probe_card.sizeHint().width(), probe_card.minimumSizeHint().width())
        probe_card.deleteLater()
        for _ in range(team_count):
            placeholder = TeamCardPlaceholder(card_width)
            left_widget.add_widget(placeholder)
            self._team_placeholders.append(placeholder)
            self.team_opt_list.append(None)
        left_widget.add_stretch(1)
        return left_widget

    def _on_help_clicked(self) -> None:
        content = (
            '▎编队名称\n\n'
            '请确保编队名称与游戏内完全一致，顺序随意，\n'
            '名称不匹配会导致无法识别。\n\n'
            '不建议使用默认的数字命名编队，\n'
            'OCR 识别数字容易出错，建议使用中文名称。\n\n'
            '▎自动识别\n\n'
            '点击「开始」后将自动打开游戏内预备编队页面，\n'
            '通过截图识别各编队中的代理人并填入左侧配置。'
        )
        w = MessageBox(gt('使用说明'), content, self.window())
        w.cancelButton.hide()
        w.yesButton.setText(gt('确认'))
        w.exec()

    def _cards_signature(self, auto_battle_list: list[ConfigItem], team_list: list[PredefinedTeamInfo]) -> tuple:
        return (
            get_default_lang(),
            tuple((team.idx, team.name, team.auto_battle, tuple(team.agent_id_list)) for team in team_list),
            tuple((item.label, item.value) for item in auto_battle_list),
        )

    def on_interface_shown(self) -> None:
        SplitAppRunInterface.on_interface_shown(self)

        if not self._team_scroll_connected:
            scroll_bar = self.left_scroll_area.verticalScrollBar()
            scroll_bar.valueChanged.connect(self._on_team_scroll_changed)
            scroll_bar.rangeChanged.connect(self._on_team_scroll_range_changed)
            self._team_scroll_connected = True

        auto_battle_list = get_auto_battle_op_config_list('auto_battle')
        team_list = self.ctx.team_config.team_list
        self._displayed_auto_battle_list = auto_battle_list
        signature = self._cards_signature(auto_battle_list, team_list)
        if signature != self._displayed_card_signature:
            for card, team in zip(self.team_opt_list, team_list, strict=False):
                if card is not None:
                    card.init_setting_card(auto_battle_list, team)
            self._displayed_card_signature = signature

        # 首次显示时布局尚未完成，等事件循环分配完几何后再按视口创建卡片
        QTimer.singleShot(0, self._ensure_visible_team_cards)

    def _on_team_scroll_changed(self, _value: int) -> None:
        self._ensure_visible_team_cards()

    def _on_team_scroll_range_changed(self, _min: int, _max: int) -> None:
        self._ensure_visible_team_cards()

    def _ensure_visible_team_cards(self) -> None:
        if self._left_column is None or not self._team_placeholders:
            return

        viewport_height = self.left_scroll_area.viewport().height()
        if viewport_height <= 0:
            return

        layout = self._left_column.v_layout
        layout.activate()
        scroll_value = self.left_scroll_area.verticalScrollBar().value()
        view_top = scroll_value - _TEAM_VIEWPORT_BUFFER
        view_bottom = scroll_value + viewport_height + _TEAM_VIEWPORT_BUFFER

        visible_indices: list[int] = []
        for i, placeholder in enumerate(self._team_placeholders):
            if placeholder is None:
                continue
            top = placeholder.y()
            if top + placeholder.height() < view_top or top > view_bottom:
                continue
            visible_indices.append(i)
        for i in visible_indices:
            self._create_team_card(i)

    def _create_team_card(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.team_opt_list) or self.team_opt_list[idx] is not None:
            return
        team_list = self.ctx.team_config.team_list
        if idx >= len(team_list):
            return

        card = TeamSettingCard()
        card.changed.connect(self._on_team_info_changed)
        card.init_setting_card(self._displayed_auto_battle_list, team_list[idx])

        if self._left_column is None:
            return
        layout = self._left_column.v_layout
        placeholder = self._team_placeholders[idx]
        if placeholder is not None:
            placeholder_idx = layout.indexOf(placeholder)
            if placeholder_idx >= 0:
                layout.insertWidget(placeholder_idx, card, 0, Qt.AlignmentFlag.AlignTop)
            else:
                layout.addWidget(card, 0, Qt.AlignmentFlag.AlignTop)
            layout.removeWidget(placeholder)
            placeholder.deleteLater()
        else:
            layout.addWidget(card, 0, Qt.AlignmentFlag.AlignTop)

        self._team_placeholders[idx] = None
        self.team_opt_list[idx] = card

    def _on_team_info_changed(self, team: PredefinedTeamInfo) -> None:
        self.ctx.team_config.update_team(team)
        self._displayed_card_signature = self._cards_signature(
            self._displayed_auto_battle_list,
            self.ctx.team_config.team_list,
        )

    def on_context_state_changed(self) -> None:
        """运行状态变化时刷新编队卡片。"""
        super().on_context_state_changed()
        if self.ctx.run_context.is_context_stop:
            self._refresh_team_cards()

    def _refresh_team_cards(self) -> None:
        """根据当前配置刷新已创建的编队卡片，未创建的占位卡片在滚动到视口时再按最新配置创建。"""
        auto_battle_list = get_auto_battle_op_config_list('auto_battle')
        team_list = self.ctx.team_config.team_list
        self._displayed_auto_battle_list = auto_battle_list
        for card, team in zip(self.team_opt_list, team_list, strict=False):
            if card is not None:
                card.init_setting_card(auto_battle_list, team)
        self._displayed_card_signature = self._cards_signature(auto_battle_list, team_list)
