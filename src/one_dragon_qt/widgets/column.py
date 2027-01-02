from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from one_dragon_qt.utils.layout_utils import LayoutSpacing, Margins


class Column(QWidget):
    """
    垂直布局容器组件，用于将多个组件在垂直方向上排列。

    Usage:
        column = Column(spacing=8, margins=Margins(10, 5, 10, 5))
        column.add_widget(button1)
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        spacing: int = LayoutSpacing.SM,
        margins: Margins | None = None,
    ):
        QWidget.__init__(self, parent=parent)

        self.v_layout = QVBoxLayout(self)
        self.v_layout.setContentsMargins(0, 0, 0, 0)

        self.v_layout.setSpacing(spacing)

        if margins is not None:
            self.v_layout.setContentsMargins(margins.left, margins.top, margins.right, margins.bottom)

    def add_widget(self, widget: QWidget, stretch: int = 0, alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignTop):
        self.v_layout.addWidget(widget, stretch=stretch, alignment=alignment)

    def remove_widget(self, widget: QWidget):
        self.v_layout.removeWidget(widget)

    def add_stretch(self, stretch: int):
        self.v_layout.addStretch(stretch)

    def clear_widgets(self) -> None:
        while self.v_layout.count():
            child = self.v_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()


class PageColumn(Column):
    """页面根容器，统一区块间距，并把多余高度留在底部。

    默认在末尾保留弹性占位：视口高于内容时，多余高度全部由占位吸收，
    不会像逐项对齐那样分摊成随内容高度变化的区块间距。
    页面本身有需要撑满剩余空间的子项（显式 stretch=1）时传 tail_stretch=False，
    由该子项分配剩余空间。
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        margins: Margins | None = None,
        *,
        tail_stretch: bool = True,
    ):
        super().__init__(parent=parent, spacing=LayoutSpacing.PAGE, margins=margins)
        self._tail_stretch: bool = tail_stretch
        if tail_stretch:
            self.v_layout.addStretch(1)

    def add_widget(
        self,
        widget: QWidget,
        stretch: int = 0,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignTop,
    ):
        if not self._tail_stretch:
            super().add_widget(widget, stretch=stretch, alignment=alignment)
            return
        # 尾部弹簧没有子控件，视为末项；外部 removeWidget/deleteLater 后下标仍成立
        self.v_layout.insertWidget(max(0, self.v_layout.count() - 1), widget, stretch=stretch, alignment=alignment)

    def add_stretch(self, stretch: int):
        if not self._tail_stretch:
            super().add_stretch(stretch)
            return
        self.v_layout.insertStretch(max(0, self.v_layout.count() - 1), stretch)

    def clear_widgets(self) -> None:
        if not self._tail_stretch:
            super().clear_widgets()
            return
        while self.v_layout.count() > 1:
            child = self.v_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
