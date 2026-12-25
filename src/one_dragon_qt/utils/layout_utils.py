from typing import NamedTuple

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget


class LayoutSpacing:
    """Fluent 2 布局间距（4px 基准网格）。

    官方全局间距阶梯为 0/2/4/6/8/10/12/16/20/24/28/32/36/40/48/52/56，
    项目只收口常用档位，并按语义别名统一页面选择，避免各页自写散值。
    """

    NONE = 0
    XXS = 2
    XS = 4
    SM = 8
    MD = 12
    LG = 16
    XL = 20
    XXL = 24

    # WinUI SettingsCardGroup 堆叠卡片原生间距为 2px；独立卡片列表用紧凑 4px；横向并排卡片沿用同一 2px 卡片网格间距
    CARD_STACK = XXS
    CARD_LIST = XS
    CARD_ROW = XXS
    PAGE = SM
    GROUP = LG
    SECTION = XXL


class Margins(NamedTuple):
    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0


class IconSize(NamedTuple):
    width: int = 0
    height: int = 0


def apply_shadow(widget: QWidget, blur: int = 5, offset_x: int = 0, offset_y: int = 0, alpha: int = 255) -> None:
    """为控件添加阴影效果"""
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(blur)
    shadow.setOffset(offset_x, offset_y)
    shadow.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(shadow)
