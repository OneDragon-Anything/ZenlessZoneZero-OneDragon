from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    FluentIconBase,
    InfoBarIcon,
    InfoBarManager,
    InfoBarPosition,
)
from qfluentwidgets import (
    InfoBar as _InfoBar,
)


class InfoBar(_InfoBar):
    """项目统一 InfoBar。"""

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
