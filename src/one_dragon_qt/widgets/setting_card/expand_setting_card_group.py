from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget
from qfluentwidgets import ExpandSettingCard, FluentIconBase
from qfluentwidgets.components.settings.expand_setting_card import GroupSeparator
from shiboken6 import isValid

from one_dragon.utils.i18_utils import gt


class ExpandSettingCardGroup(ExpandSettingCard):
    """可展开设置卡片组（手风琴式）

    与 SettingCardGroup 有一致的 addSettingCard API。
    """

    def __init__(
        self,
        icon: FluentIconBase | QIcon | str,
        title: str,
        content: str | None = None,
        initial_expand: bool = False,
        content_wrap: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(icon, gt(title), parent=parent)
        if content:
            self.card.setContent(gt(content))
        if content_wrap:
            self._enable_content_wrap()
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.viewLayout.setSpacing(0)
        self._card_sep_pairs: list[tuple[QWidget, GroupSeparator | None]] = []
        self._content_loaded: bool = True
        self._content_loader: Callable[[], None] | None = None
        self._separators_scheduled: bool = False
        self._view_size_scheduled: bool = False

        if initial_expand:
            self.setExpand(True)

    def set_lazy_loader(self, loader: Callable[[], None]) -> None:
        """设置首次展开时才执行的子卡片构建回调。"""
        self._content_loaded = False
        self._content_loader = loader

    def setExpand(self, isExpand: bool) -> None:
        if self.isExpand == isExpand:
            return
        if isExpand and not self._content_loaded:
            self._content_loaded = True
            loader = self._content_loader
            self._content_loader = None
            if loader is not None:
                loader()

        self.isExpand = isExpand
        self.setProperty('isExpand', isExpand)
        self.setStyle(QApplication.style())
        self.verticalScrollBar().setValue(0)
        self._adjustViewSize()
        header_height = self.card.height()
        content_height = self.viewLayout.sizeHint().height()
        self.setFixedHeight(header_height + content_height if isExpand else header_height)
        self.card.expandButton.setExpand(isExpand)
        self._sync_parent_layout()

    def _enable_content_wrap(self) -> None:
        """让说明文字换行显示，避免窗口变窄时被裁掉。

        qfluentwidgets 的说明标签默认单行且靠左对齐，宽度跟着文字走，
        容器窄于文字时多出来的部分直接看不见。这里放开宽度、允许换行。
        """
        label = self.card.contentLabel
        label.setWordWrap(True)
        label.setMaximumWidth(16777215)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.card.vBoxLayout.setAlignment(Qt.AlignmentFlag(0))
        self.card.vBoxLayout.setAlignment(label, Qt.AlignmentFlag(0))
        self.card.hBoxLayout.setStretchFactor(self.card.vBoxLayout, 100)

    def addHeaderWidget(self, widget: QWidget) -> None:
        """在头部 expandButton 左侧添加操作组件"""
        self.card.addWidget(widget)

    def addSettingCard(self, card: QWidget) -> None:
        """添加设置卡片（自动插入分隔线，去除子卡自身边框）"""
        self._attach_setting_card(card)
        if self.isExpand:
            self._adjustViewSize()

    def addSettingCards(self, cards: list[QWidget]) -> None:
        """批量添加设置卡片"""
        for card in cards:
            self._attach_setting_card(card)
        if self.isExpand and cards:
            self._adjustViewSize()

    def _attach_setting_card(self, card: QWidget) -> None:
        sep: GroupSeparator | None = None
        if self._card_sep_pairs:
            sep = GroupSeparator(self.view)
            self.viewLayout.addWidget(sep)

        def paint_event_override(_e) -> None:
            return None

        paint_event_override_any: Any = paint_event_override
        card.paintEvent = paint_event_override_any
        card.setParent(self.view)
        self.viewLayout.addWidget(card)
        # 懒加载首次展开时新建卡片处于隐藏态，首帧按隐藏卡量高得到 0，
        # 下一帧才补上导致展开区域跳变；只补 show 不覆盖调用方显式隐藏的卡片
        if not card.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide):
            card.show()
        self._card_sep_pairs.append((card, sep))
        card.installEventFilter(self)

    def eventFilter(self, arg__1: QObject, arg__2: QEvent) -> bool:
        if arg__2.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            self._schedule_separators_update()
        elif arg__2.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self._schedule_refresh_view_size()
        return super().eventFilter(arg__1, arg__2)

    def _schedule_separators_update(self) -> None:
        if self._separators_scheduled:
            return
        self._separators_scheduled = True
        QTimer.singleShot(0, self._run_separators_update)

    def _run_separators_update(self) -> None:
        self._separators_scheduled = False
        self._update_separators()

    def _schedule_refresh_view_size(self) -> None:
        if self._view_size_scheduled:
            return
        self._view_size_scheduled = True
        QTimer.singleShot(0, self._run_refresh_view_size)

    def _run_refresh_view_size(self) -> None:
        self._view_size_scheduled = False
        self._refresh_view_size()

    def _update_separators(self) -> None:
        """根据卡片可见性更新分隔线：仅当当前卡片可见且前面存在可见卡片时才显示分隔线"""
        if not isValid(self):
            return
        has_visible_before = False
        for card, sep in self._card_sep_pairs:
            if not isValid(card):
                continue
            if sep is not None:
                sep.setVisible(card.isVisible() and has_visible_before)
            if card.isVisible():
                has_visible_before = True
        self._refresh_view_size()

    def _refresh_view_size(self) -> None:
        """同步重算展开区域尺寸，确保子卡高度变化能传递到手风琴容器。"""
        if not isValid(self):
            return
        self._adjustViewSize()
        self._sync_parent_layout()

    def _sync_parent_layout(self, *_args: Any) -> None:
        """展开或收起后同步父布局，避免手风琴底部与后续卡片之间出现瞬时 gap/重叠。"""
        self.updateGeometry()

        parent = self.parentWidget()
        while parent is not None:
            parent.updateGeometry()
            layout = parent.layout()
            if layout is not None:
                layout.activate()
            parent = parent.parentWidget()
