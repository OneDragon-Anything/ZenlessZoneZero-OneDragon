"""资源更新日志弹窗。

统一更新弹窗里点「更新日志」后弹出，按版本从新到旧列出本次更新跨过的各版本日志。
日志正文可能来自第三方插件仓库，统一交给 HtmlView 按不可信内容展示。
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, MessageBoxBase, StrongBodyLabel, SubtitleLabel

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.services.download_queue_service import (
    ResourceChangelogEntry,
    ResourceDownloadSpec,
)
from one_dragon_qt.widgets.fast_scroll_area import FastScrollArea
from one_dragon_qt.widgets.html_view import HtmlView

DIALOG_WIDTH = 620
CONTENT_MAX_HEIGHT = 380
"""日志内容区的最大高度，内容更短时随内容缩小，更长时滚动。"""


class _AutoHeightScrollArea(FastScrollArea):
    """高度随内容变化的滚动区，最高 max_height，超出后滚动。"""

    def __init__(self, content: QWidget, max_height: int, parent: QWidget | None = None) -> None:
        super().__init__(orient=Qt.Orientation.Vertical, parent=parent)
        self.max_height: int = max_height
        self.viewport().setAutoFillBackground(False)
        self.setWidget(content)
        content.installEventFilter(self)
        self._fit_content()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """内容重新布局或改变尺寸后，按内容高度重新设置自身高度。"""
        if obj is self.widget() and event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize):
            self._fit_content()
        return super().eventFilter(obj, event)

    def _fit_content(self) -> None:
        content = self.widget()
        if content is None or content.layout() is None:
            return
        height = content.layout().sizeHint().height()
        self.setFixedHeight(max(40, min(height, self.max_height)))


class ResourceChangelogDialog(MessageBoxBase):
    """展示一项资源本次更新跨过的各版本日志。"""

    def __init__(self, spec: ResourceDownloadSpec, parent: QWidget) -> None:
        super().__init__(parent)
        entries = spec.changelog

        self.viewLayout.addWidget(SubtitleLabel(gt('{title} · 更新日志').format(title=spec.title)))
        self.viewLayout.addWidget(CaptionLabel(
            gt('{current} → {target}，共 {count} 个版本').format(
                current=spec.current_version or gt('未安装'),
                target=spec.target_version,
                count=len(entries),
            )
        ))
        self.viewLayout.addSpacing(4)
        self.viewLayout.addWidget(
            _AutoHeightScrollArea(self._build_content(entries), CONTENT_MAX_HEIGHT, self.widget)
        )

        self.yesButton.setText(gt('返回'))
        self.cancelButton.hide()
        self.widget.setFixedWidth(DIALOG_WIDTH)

    def _build_content(self, entries: list[ResourceChangelogEntry]) -> QWidget:
        """按版本堆叠：小标题「v版本 · 发布日期」加只读日志正文。"""
        content = QWidget(self.widget)
        content.setStyleSheet('background-color: transparent;')
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 12, 0)
        layout.setSpacing(10)
        for entry in entries:
            title = StrongBodyLabel(content)
            date = entry.published_at[:10]
            title.setText(f'v{entry.version}' + (f' · {date}' if date else ''))
            layout.addWidget(title)
            if entry.html:
                view = HtmlView(content)
                view.set_html(entry.html)
                layout.addWidget(view)
            else:
                placeholder = CaptionLabel(gt('该版本没有更新说明'), content)
                placeholder.setTextColor('#8a8a8a', '#9a9a9a')
                layout.addWidget(placeholder)
        return content
