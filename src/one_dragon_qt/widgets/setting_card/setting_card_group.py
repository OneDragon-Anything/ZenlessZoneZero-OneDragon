from __future__ import annotations

from PySide6.QtWidgets import QWidget
from qfluentwidgets import SettingCardGroup as FluentSettingCardGroup

from one_dragon_qt.utils.layout_utils import LayoutSpacing


class SettingCardGroup(FluentSettingCardGroup):
    """统一同级设置卡片间距的卡片分组。"""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(title, parent=parent)
        self.cardLayout.setSpacing(LayoutSpacing.CARD_STACK)
