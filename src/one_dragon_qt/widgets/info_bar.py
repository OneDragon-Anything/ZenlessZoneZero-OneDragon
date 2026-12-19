from enum import Enum

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    FluentIconBase,
    FluentStyleSheet,
    InfoBarIcon,
    InfoBarManager,
    InfoBarPosition,
    Theme,
)
from qfluentwidgets import (
    InfoBar as _InfoBar,
)
from qfluentwidgets.common.style_sheet import StyleSheetBase, setStyleSheet


class _NormalWeightInfoBarSheet(StyleSheetBase):
    """去掉 qfluentwidgets InfoBar 标题的 font-weight: bold。"""

    def path(self, theme: Theme = Theme.AUTO) -> str:
        return FluentStyleSheet.INFO_BAR.path(theme)

    def content(self, theme: Theme = Theme.AUTO) -> str:
        return super().content(theme).replace('font-weight: bold;', '')


class InfoBar(_InfoBar):
    """项目统一 InfoBar：标题不做粗体渲染，层级靠字号与颜色区分。"""

    def _InfoBar__setQss(self) -> None:
        self.titleLabel.setObjectName('titleLabel')
        self.contentLabel.setObjectName('contentLabel')
        if isinstance(self.icon, Enum):
            self.setProperty('type', self.icon.value)
        setStyleSheet(self, _NormalWeightInfoBarSheet())

    @classmethod
    def new(
        cls,
        icon: InfoBarIcon | FluentIconBase | QIcon | str,
        title: str,
        content: str,
        orient: Qt.Orientation = Qt.Orientation.Horizontal,
        isClosable: bool = True,
        duration: int = 1000,
        position: InfoBarPosition = InfoBarPosition.TOP_RIGHT,
        parent: QWidget | None = None,
    ) -> _InfoBar:
        w = cls(icon, title, content, orient, isClosable, duration, position, parent)
        w.show()
        return w


__all__ = ['InfoBar', 'InfoBarIcon', 'InfoBarManager', 'InfoBarPosition']
