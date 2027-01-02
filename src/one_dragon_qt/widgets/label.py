from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QLabel
from qfluentwidgets import (
    BodyLabel as _BodyLabel,
)
from qfluentwidgets import (
    CaptionLabel as _CaptionLabel,
)
from qfluentwidgets import (
    DisplayLabel as _DisplayLabel,
)
from qfluentwidgets import (
    LargeTitleLabel as _LargeTitleLabel,
)
from qfluentwidgets import (
    StrongBodyLabel as _StrongBodyLabel,
)
from qfluentwidgets import (
    SubtitleLabel as _SubtitleLabel,
)
from qfluentwidgets import (
    TitleLabel as _TitleLabel,
)
from qfluentwidgets import (
    getFont,
)


class CaptionLabel(_CaptionLabel):
    def getFont(self) -> QFont:
        return getFont(12, QFont.Weight.Normal)


class BodyLabel(_BodyLabel):
    def getFont(self) -> QFont:
        return getFont(14, QFont.Weight.Normal)


class StrongBodyLabel(_StrongBodyLabel):
    def getFont(self) -> QFont:
        return getFont(14, QFont.Weight.DemiBold)


class SubtitleLabel(_SubtitleLabel):
    def getFont(self) -> QFont:
        return getFont(20, QFont.Weight.DemiBold)


class TitleLabel(_TitleLabel):
    def getFont(self) -> QFont:
        return getFont(28, QFont.Weight.DemiBold)


class LargeTitleLabel(_LargeTitleLabel):
    def getFont(self) -> QFont:
        return getFont(40, QFont.Weight.DemiBold)


class DisplayLabel(_DisplayLabel):
    def getFont(self) -> QFont:
        return getFont(68, QFont.Weight.DemiBold)


class EllipsisLabel(QLabel):
    def __init__(self, text="", parent=None):
        QLabel.__init__(self, parent)
        self._text = text
        self.setText(text)

    def setText(self, text):
        self._text = text
        self.updateText()

    def resizeEvent(self, event):
        QLabel.resizeEvent(self, event)
        self.updateText()

    def updateText(self):
        metrics = QFontMetrics(self.font())
        elided = metrics.elidedText(self._text, Qt.TextElideMode.ElideRight, self.width())
        QLabel.setText(self, elided)
