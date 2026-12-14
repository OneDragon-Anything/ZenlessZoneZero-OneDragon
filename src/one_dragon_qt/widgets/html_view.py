"""只读富文本视图。

用来展示第三方提供的 HTML，例如插件 README 与更新日志：禁止加载远程资源，
链接只交给系统浏览器打开，高度随内容自动撑开。
"""

from __future__ import annotations

import re

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QResizeEvent
from PySide6.QtWidgets import QFrame, QWidget
from qfluentwidgets import TextBrowser, setCustomStyleSheet


class HtmlView(TextBrowser):
    """只做静态展示的富文本视图。

    插件 README 与更新日志来自第三方仓库，属于不可信内容：这里禁止加载远程
    资源，链接点击也只交给系统浏览器处理，不在应用内打开。
    """

    HTML_STYLE = (
        '<style>'
        'p { margin-top: 4px; margin-bottom: 4px; }'
        'li { margin-top: 2px; margin-bottom: 2px; }'
        'code { font-family: Consolas, monospace; }'
        'img { max-width: 100%; }'
        '</style>'
    )

    HEADING_TAG_PATTERN = re.compile(r'<(/?)h([1-6])([^>]*)>', re.IGNORECASE)
    """README 里的 h1~h6 会被换成同字号的小标题段落。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing_height: bool = False
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 说明文本只读展示：去掉 fluent 文本框的焦点底边，并让悬浮/焦点态与常态一致
        self.layer.hide()
        static_qss = (
            'TextBrowser, TextBrowser:hover, TextBrowser:focus '
            '{ background-color: transparent; border: none; }'
        )
        setCustomStyleSheet(self, static_qss, static_qss)
        self.anchorClicked.connect(self._on_anchor_clicked)
        self.document().documentLayout().documentSizeChanged.connect(self._sync_height)

    def set_html(self, html: str) -> None:
        self.setHtml(self.HTML_STYLE + self._flatten_headings(html))
        self._sync_height()

    @classmethod
    def _flatten_headings(cls, html: str) -> str:
        """把 h1~h6 换成小字号段落。

        QTextDocument 不认 <style> 里给标题设的字号，标题会以远大于正文的字号
        显示，这里直接在标签层面换掉。
        """

        def replace(match: re.Match) -> str:
            closing, _level, _attrs = match.groups()
            if closing:
                return '</p>'
            return '<p style="font-size: 13px; font-weight: 600;">'

        return cls.HEADING_TAG_PATTERN.sub(replace, html)

    def loadResource(self, resource_type: int, url: QUrl) -> object:
        # 一律不加载外部资源，避免插件 README 里的远程图片与样式
        return None

    def _sync_height(self, _size: QSize | None = None) -> None:
        if self._syncing_height:
            return
        self._syncing_height = True
        try:
            height = int(self.document().size().height()) + 8
            if height != self.height():
                self.setFixedHeight(max(40, height))
        finally:
            self._syncing_height = False

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._sync_height()

    def _on_anchor_clicked(self, url: QUrl) -> None:
        if url.scheme() in ('http', 'https'):
            QDesktopServices.openUrl(url)
