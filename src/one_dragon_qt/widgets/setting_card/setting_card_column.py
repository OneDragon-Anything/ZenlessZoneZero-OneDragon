from __future__ import annotations

from PySide6.QtWidgets import QWidget

from one_dragon_qt.utils.layout_utils import LayoutSpacing, Margins
from one_dragon_qt.widgets.column import Column


class SettingCardColumn(Column):
    """纵向堆叠设置卡片的容器，统一卡片间距为设置分组的基础层级。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        margins: Margins | None = None,
    ) -> None:
        super().__init__(parent=parent, spacing=LayoutSpacing.CARD_STACK, margins=margins)
