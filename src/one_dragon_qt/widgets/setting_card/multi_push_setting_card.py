from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import FluentIconBase

from one_dragon_qt.utils.layout_utils import IconSize, Margins
from one_dragon_qt.widgets.setting_card.setting_card_base import SettingCardBase

_DEFAULT_ICON_SIZE = IconSize(16, 16)
_DEFAULT_MARGINS = Margins(16, 16, 0, 16)


class MultiPushSettingCard(SettingCardBase):
    """带多个按钮的设置卡片类"""

    def __init__(
        self,
        icon: str | QIcon | FluentIconBase,
        title: str,
        content: str | None = None,
        icon_size: IconSize = _DEFAULT_ICON_SIZE,
        margins: Margins = _DEFAULT_MARGINS,
        btn_list: list[QWidget] | None = None,
        parent: QWidget | None = None,
    ):

        SettingCardBase.__init__(
            self,
            icon=icon,
            title=title,
            content=content,
            icon_size=icon_size,
            margins=margins,
            parent=parent
        )

        # 初始化按钮布局
        self.btn_layout = QHBoxLayout()
        self.btn_layout.setSpacing(16)
        self.btn_layout.addStretch(1)
        for btn in btn_list or []:
            self.btn_layout.addWidget(btn, alignment=Qt.AlignmentFlag.AlignRight)
        self.btn_layout.addSpacing(16)

        # 将按钮布局添加到卡片的主布局中
        self.hBoxLayout.addLayout(self.btn_layout, 1)

    def add_button(self, btn: QWidget) -> None:
        """追加右侧按钮，保持在尾部间距之前。"""
        btn.setParent(self)
        self.btn_layout.insertWidget(
            self.btn_layout.count() - 1,
            btn,
            alignment=Qt.AlignmentFlag.AlignRight,
        )


class MultiLineSettingCard(SettingCardBase):
    """带多行按钮的设置卡片类"""

    def __init__(
        self,
        icon: str | QIcon | FluentIconBase,
        title: str,
        content: str | None = None,
        icon_size: IconSize = _DEFAULT_ICON_SIZE,
        margins: Margins = _DEFAULT_MARGINS,
        line_list: list[list[QWidget]] | None = None,
        parent: QWidget | None = None,
    ):

        SettingCardBase.__init__(
            self,
            icon=icon,
            title=title,
            content=content,
            icon_size=icon_size,
            margins=margins,
            parent=parent
        )

        # 初始化纵向布局
        v_layout = QVBoxLayout()
        v_layout.setSpacing(5)
        self.hBoxLayout.addLayout(v_layout)

        # 创建每一行的按钮布局
        for line in line_list:
            h_layout = QHBoxLayout()
            h_layout.setSpacing(16)
            v_layout.addLayout(h_layout)
            h_layout.addStretch(1)
            for btn in line:
                h_layout.addWidget(btn, alignment=Qt.AlignmentFlag.AlignRight)
            h_layout.addSpacing(16)

        # 根据按钮行数调整卡片的高度
        self.setFixedHeight(60 + (len(line_list) - 1) * 30)
