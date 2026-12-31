from collections.abc import Callable
from typing import Generic, TypeVar

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    BodyLabel,
    FluentIcon,
    FluentThemeColor,
    MessageBox,
    PlainTextEdit,
    PushButton,
    ToolButton,
)

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.combo_box import ComboBox
from one_dragon_qt.widgets.row import Row
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface
from zzz_od.context.zzz_context import ZContext
from zzz_od.hollow_zero.challenge_config import ChallengeConfig

ConfigT = TypeVar('ConfigT', bound=ChallengeConfig)


class ChallengeConfigInterface(VerticalScrollInterface, Generic[ConfigT]):
    """共用挑战配置的选择、复制、改名和删除操作。"""

    def __init__(
        self,
        ctx: ZContext,
        config_type: type[ConfigT],
        object_name: str,
        nav_text_cn: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            content_widget=None,
            object_name=object_name,
            nav_text_cn=nav_text_cn,
            parent=parent,
        )
        self.ctx = ctx
        self.config_type = config_type
        self.chosen_config: ConfigT | None = None

    def _init_config_header(self, widget: Column) -> None:
        btn_row = Row()
        widget.add_widget(btn_row)

        self.existed_yml_btn = ComboBox()
        self.existed_yml_btn.setPlaceholderText(gt('选择已有'))
        self.existed_yml_btn.currentIndexChanged.connect(self._on_choose_existed_yml)
        btn_row.add_widget(self.existed_yml_btn)

        self.create_btn = PushButton(text=gt('新建'))
        self.create_btn.clicked.connect(self._on_create_clicked)
        btn_row.add_widget(self.create_btn)

        self.copy_btn = PushButton(text=gt('复制'))
        self.copy_btn.clicked.connect(self._on_copy_clicked)
        btn_row.add_widget(self.copy_btn)

        self.delete_btn = ToolButton(FluentIcon.DELETE)
        self.delete_btn.clicked.connect(self._on_delete_clicked)
        btn_row.add_widget(self.delete_btn)

        self.cancel_btn = PushButton(text=gt('关闭'))
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        btn_row.add_widget(self.cancel_btn)
        btn_row.add_stretch(1)

        self.error_message = BodyLabel(text='')
        self.error_message.setTextColor(FluentThemeColor.RED.value)
        widget.add_widget(self.error_message)

        self.name_opt = TextSettingCard(
            icon=FluentIcon.GAME, title='配置名称', content='默认配置复制后可修改'
        )
        self.name_opt.value_changed.connect(self._on_name_changed)
        widget.add_widget(self.name_opt)

    def _update_whole_display(self) -> None:
        raise NotImplementedError

    def _update_config_header(self, load_configs: Callable[[], list[ConfigT]]) -> None:
        config = self.chosen_config
        with QSignalBlocker(self.existed_yml_btn):
            self.existed_yml_btn.clear()
            if config is None:
                for item in load_configs():
                    self.existed_yml_btn.addItem(text=item.module_name, userData=item)
            self.existed_yml_btn.setCurrentIndex(-1)
            self.existed_yml_btn.setPlaceholderText(gt('选择已有'))

        self.existed_yml_btn.setEnabled(config is None)
        self.create_btn.setEnabled(config is None)
        self.copy_btn.setEnabled(config is not None)
        self.cancel_btn.setEnabled(config is not None)
        editable = config is not None and not config.is_sample
        self.delete_btn.setEnabled(editable)
        self.name_opt.setEnabled(editable)
        self.name_opt.setValue(config.module_name if config else '', emit_signal=False)
        self._update_error_message(
            '当前为默认配置，点击复制后可修改' if config and config.is_sample else ''
        )

    @staticmethod
    def _set_plain_text(widget: PlainTextEdit, text: str) -> None:
        # 回填配置不应触发 textChanged 自动保存。
        with QSignalBlocker(widget):
            widget.setPlainText(text)

    def _on_choose_existed_yml(self, idx: int) -> None:
        if idx < 0:
            return
        self.chosen_config = self.existed_yml_btn.itemData(idx)
        self._update_whole_display()

    def _on_create_clicked(self) -> None:
        if self.chosen_config is not None:
            return
        try:
            self.chosen_config = self.config_type.create_new()
        except OSError as exc:
            self._update_error_message(f'新建配置失败，{exc}')
            return
        self._update_whole_display()

    def _on_copy_clicked(self) -> None:
        if self.chosen_config is None:
            return
        try:
            self.chosen_config = self.chosen_config.copy_new()
        except OSError as exc:
            self._update_error_message(f'复制配置失败，{exc}')
            return
        self._update_whole_display()

    def _on_name_changed(self, value: str) -> None:
        if (
            self.chosen_config is None
            or self.chosen_config.is_sample
            or self.chosen_config.module_name == value
        ):
            return
        try:
            self.chosen_config.update_module_name(value)
        except (ValueError, OSError) as exc:
            self.name_opt.setValue(self.chosen_config.module_name, emit_signal=False)
            self._update_error_message(f'改名失败，{exc}')
            return
        self._update_error_message('')

    def _on_delete_clicked(self) -> None:
        if self.chosen_config is None or self.chosen_config.is_sample:
            return
        box = MessageBox(gt('删除确认'), gt('即将删除该配置'), self)
        box.yesButton.setText(gt('确定'))
        box.cancelButton.setText(gt('取消'))
        if not box.exec():
            return
        try:
            self.chosen_config.delete()
        except OSError as exc:
            self._update_error_message(f'删除配置失败，{exc}')
            return
        self._on_cancel_clicked()

    def _on_cancel_clicked(self) -> None:
        self.chosen_config = None
        self._update_whole_display()

    def _update_error_message(self, msg: str) -> None:
        self.error_message.setText(msg)
        self.error_message.setVisible(bool(msg))
