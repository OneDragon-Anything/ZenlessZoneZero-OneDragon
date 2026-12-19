from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QSizePolicy, QWidget
from qfluentwidgets import (
    SettingCardGroup as FluentSettingCardGroup,
)
from qfluentwidgets import (
    getFont,
)

from one_dragon_qt.utils.layout_utils import LayoutSpacing


class SettingCardGroup(FluentSettingCardGroup):
    """统一同级设置卡片间距和区块标题留白的卡片分组。"""

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        *,
        top_spacing: int = LayoutSpacing.LG,
    ) -> None:
        super().__init__(title, parent=parent)
        # 分组高度只跟随卡片内容，父布局多余空间留在外部，避免卡片与下一组标题之间被拉开
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        # qfluentwidgets 默认用 20px，明显大于 Fluent 区块标题；项目规范取 16px 且不用粗体
        self.titleLabel.setFont(getFont(16, QFont.Weight.Normal))
        self.titleLabel.adjustSize()
        # 标题归本组卡片所有：上方留出区块间距（父布局的 PAGE 再加上这里），下方紧跟卡片
        self.vBoxLayout.setContentsMargins(0, top_spacing, 0, 0)
        title_gap_index = next(
            (
                i
                for i in range(self.vBoxLayout.count())
                if self.vBoxLayout.itemAt(i).spacerItem() is not None
            ),
            1,
        )
        self.vBoxLayout.takeAt(title_gap_index)
        self.vBoxLayout.insertSpacing(title_gap_index, LayoutSpacing.SM)
        self.cardLayout.setSpacing(LayoutSpacing.CARD_STACK)
