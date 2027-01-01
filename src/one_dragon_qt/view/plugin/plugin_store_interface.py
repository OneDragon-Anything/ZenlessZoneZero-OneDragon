"""插件商店页。

列出来自插件商店站点的全部插件，未安装的可以订阅（安装），已安装的显示订阅
状态与更新入口。点卡片进入插件详情，可以看说明与更新日志。
"""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QResizeEvent
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CheckBox,
    FluentIcon,
    LineEdit,
    PushButton,
)

from one_dragon.base.operation.application.plugin_info import PluginInfo
from one_dragon.base.operation.application.plugin_market import (
    MarketPlugin,
    MarketSnapshot,
)
from one_dragon.base.operation.one_dragon_context import OneDragonContext
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.services.plugin_cover_service import PluginCoverService
from one_dragon_qt.view.plugin.plugin_operation_mixin import PluginOperationMixin
from one_dragon_qt.widgets.label import StrongBodyLabel
from one_dragon_qt.widgets.plugin_card import (
    BADGE_INSTALLED,
    BADGE_NONE,
    BADGE_SUBSCRIBED,
    BADGE_UPDATE,
    PluginCard,
    PluginCardGrid,
    PluginPager,
)
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface


class PluginStoreInterface(PluginOperationMixin, VerticalScrollInterface):
    """插件商店页：市场上可订阅的插件。"""

    def __init__(
        self,
        ctx: OneDragonContext,
        cover_service: PluginCoverService,
        parent: QWidget | None = None,
    ) -> None:
        self.init_plugin_operation(ctx, cover_service)
        self._cards_ready: bool = False
        self._cards_signature: tuple | None = None
        self._store_entries: list[MarketPlugin] = []
        self._filtered_entries: list[MarketPlugin] = []
        self._installed_map: dict[str, PluginInfo] = {}

        VerticalScrollInterface.__init__(
            self,
            object_name='plugin_store_interface',
            content_widget=None,
            parent=parent,
            nav_text_cn='插件商店',
        )
        self.connect_cover_signal()

    # ------------------------------------------------------------------
    # 布局
    # ------------------------------------------------------------------

    def get_fixed_top_widget(self) -> QWidget:
        """顶部固定的搜索与刷新栏。"""
        top = QWidget(self)
        layout = QHBoxLayout(top)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(8)

        self.search_edit = LineEdit(top)
        self.search_edit.setPlaceholderText(gt('搜索插件商店'))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search_changed)
        layout.addWidget(self.search_edit, 1)

        self.notify_check = CheckBox(gt('启动时提示插件更新'), top)
        self.notify_check.setChecked(self.ctx.env_config.plugin_update_notify)
        self.notify_check.stateChanged.connect(self._on_notify_changed)
        layout.addWidget(self.notify_check)

        self.refresh_btn = PushButton(FluentIcon.SYNC, gt('刷新'), top)
        self.refresh_btn.clicked.connect(self._on_refresh_clicked)
        layout.addWidget(self.refresh_btn)

        return top

    def get_content_widget(self) -> QWidget:
        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.risk_label = CaptionLabel(
            gt('商店中的第三方插件未经官方审查，订阅前请确认来源可信，风险自负'),
            content,
        )
        self.risk_label.setTextColor('#c42b1c', '#ff99a4')
        self.risk_label.setWordWrap(True)
        layout.addWidget(self.risk_label)

        self.status_label = CaptionLabel(content)
        self.status_label.setTextColor('#8a8a8a', '#9a9a9a')
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)

        self.featured_label = StrongBodyLabel(gt('本期推荐'), content)
        self.featured_label.pixelFontSize = 16
        self.featured_label.setVisible(False)
        layout.addWidget(self.featured_label)

        self.featured_grid = PluginCardGrid(content)
        self.featured_grid.setVisible(False)
        layout.addWidget(self.featured_grid)

        self.list_label = StrongBodyLabel(gt('全部插件'), content)
        self.list_label.pixelFontSize = 16
        self.list_label.setVisible(False)
        layout.addWidget(self.list_label)

        self.card_grid = PluginCardGrid(content)
        layout.addWidget(self.card_grid)

        self.pager = PluginPager(content)
        layout.addWidget(self.pager, 0, Qt.AlignmentFlag.AlignHCenter)

        layout.addStretch(1)
        self.init_paging(self.card_grid, self.pager)
        self._content_layout = layout
        return content

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def on_interface_shown(self) -> None:
        VerticalScrollInterface.on_interface_shown(self)
        snapshot = self.market_snapshot
        # fetched_at 为 0 表示上次读取失败且没有缓存，再进页面时自动重试
        if snapshot is None or snapshot.fetched_at == 0:
            self.load_market()
        else:
            # 订阅状态/忽略版本可能在别的页面或详情弹窗里改过，签名未变时 refresh_cards 直接返回
            self.refresh_cards()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.close_plugin_operation()
        super().closeEvent(event)

    def on_market_loading(self) -> None:
        self._set_status(gt('正在读取插件商店…'))

    def on_market_loaded(self, snapshot: MarketSnapshot) -> None:
        if snapshot.fetched_at == 0:
            self._set_status(gt('插件商店读取失败，请检查网络后点击刷新'))
        elif not self._listed_entries():
            self._set_status(gt('插件商店暂时没有可订阅的插件'))

    # ------------------------------------------------------------------
    # 卡片
    # ------------------------------------------------------------------

    def _listed_entries(self) -> list[MarketPlugin]:
        snapshot = self.market_snapshot
        if snapshot is None:
            return []
        entries = [entry for entry in snapshot.plugins if entry.is_listed]
        # 运营置顶的单独一行展示，这里保持置顶在前便于分组
        return sorted(entries, key=lambda entry: not entry.pinned)

    def _card_signature(self) -> tuple:
        """卡片展示内容依赖的数据签名，用于判断是否需要重建。"""
        snapshot = self.market_snapshot
        entries = self._listed_entries()
        installed_map = self.installed_market_map()
        rows: list[tuple] = []
        for entry in entries:
            plugin_info = installed_map.get(entry.plugin_id)
            subscribed = plugin_info is not None and self.is_subscribed(plugin_info)
            update_version = (
                self.pending_update_version(plugin_info, entry)
                if subscribed and plugin_info is not None else ''
            )
            rows.append((
                entry.plugin_id,
                entry.name,
                entry.latest_version,
                entry.author_name,
                entry.cover_url,
                entry.pinned,
                entry.stale,
                plugin_info.app_id if plugin_info is not None else '',
                plugin_info.version if plugin_info is not None else '',
                str(plugin_info.plugin_dir or '') if plugin_info is not None else '',
                subscribed,
                update_version,
            ))
        return (
            snapshot.fetched_at if snapshot is not None else 0,
            snapshot.from_cache if snapshot is not None else False,
            tuple(rows),
        )

    def refresh_cards(self) -> None:
        """重建商店卡片。置顶插件单独一行，其余按分页显示。"""
        signature = self._card_signature()
        if self._cards_signature == signature:
            return
        self.card_grid.clear()
        self.featured_grid.clear()
        self.reset_card_registry()

        entries = self._listed_entries()
        installed_map = self.installed_market_map()
        self._installed_map = installed_map

        featured_cards = [
            self._make_card(entry, self.featured_grid, installed_map)
            for entry in entries if entry.pinned
        ]
        self.set_fixed_cards(featured_cards)
        has_featured = bool(featured_cards)
        self.featured_label.setVisible(has_featured)
        self.featured_grid.setVisible(has_featured)

        self._store_entries = [entry for entry in entries if not entry.pinned]
        has_regular = bool(self._store_entries)
        # 只有推荐区和普通列表同时存在时才需要分区标注
        self.list_label.setVisible(has_featured and has_regular)

        if entries:
            snapshot = self.market_snapshot
            text = gt('商店共 {count} 个插件').format(count=len(entries))
            if snapshot is not None and snapshot.from_cache:
                text += gt('（来自缓存）')
            self._set_status(text)
        self.set_card_filter(self._keyword)
        # 推荐区显示或隐藏后必须让父布局重排，否则会保留 0 高度不显示卡片
        self._content_layout.invalidate()
        QTimer.singleShot(0, self._reflow_after_featured)
        self._cards_ready = True
        self._cards_signature = signature

    def set_card_filter(self, keyword: str) -> None:
        """按关键字过滤商店条目并只创建当前页卡片。"""
        self._keyword = (keyword or '').strip()
        text = self._keyword.casefold()
        if not text:
            self._filtered_entries = list(self._store_entries)
        else:
            self._filtered_entries = [
                entry for entry in self._store_entries
                if text in entry.name.casefold()
            ]
        self._page_index = 0
        self._apply_fixed_visibility()
        self.update_paging()

    def update_paging(self) -> None:
        """按当前页创建/复用卡片，其余页不提前创建。"""
        if not hasattr(self, '_pager'):
            return
        self._page_size = self._calc_page_size()
        page_count = max(
            1,
            (len(self._filtered_entries) + self._page_size - 1) // self._page_size,
        )
        self._page_index = max(0, min(self._page_index, page_count - 1))
        self._pager.set_page_count(page_count)
        self._pager.set_current_page(self._page_index)

        start = self._page_index * self._page_size
        page_cards = [
            self._ensure_store_card(entry)
            for entry in self._filtered_entries[start:start + self._page_size]
        ]
        self._card_grid.apply_visible(page_cards)

    def _ensure_store_card(self, entry: MarketPlugin) -> PluginCard:
        """首次翻到包含该插件的页时才创建卡片。"""
        card = self._cards_by_key.get(entry.plugin_id)
        if card is not None:
            return card
        return self._make_card(entry, self._card_grid, self._installed_map)

    def _make_card(
        self,
        entry: MarketPlugin,
        parent: QWidget,
        installed_map: dict[str, PluginInfo],
    ) -> PluginCard:
        """按市场条目造一张卡片，订阅状态、封面与失联标记一并处理。"""
        plugin_info = installed_map.get(entry.plugin_id)
        subscribed = plugin_info is not None and self.is_subscribed(plugin_info)
        update_version = (
            self.pending_update_version(plugin_info, entry)
            if subscribed and plugin_info is not None else ''
        )
        if plugin_info is None:
            badge_text = gt('未订阅')
            badge_kind = BADGE_NONE
        elif update_version:
            badge_text = gt('可更新 v{version}').format(version=update_version)
            badge_kind = BADGE_UPDATE
        elif subscribed:
            badge_text = gt('已订阅')
            badge_kind = BADGE_SUBSCRIBED
        else:
            badge_text = gt('已安装')
            badge_kind = BADGE_INSTALLED

        meta_parts = []
        if entry.latest_version:
            meta_parts.append(f'v{entry.latest_version}')
        if entry.author_name:
            meta_parts.append(entry.author_name)

        card = self.make_card(
            title=entry.name,
            meta_text=' · '.join(meta_parts),
            seed=entry.plugin_id,
            cover=self.cover_for(entry.plugin_id, entry.cover_url, plugin_info),
            badge_text=badge_text,
            badge_kind=badge_kind,
            on_click=partial(self.open_market_detail, entry),
            parent=parent,
        )
        self.remember_card(card, entry.plugin_id, entry.cover_url)
        if entry.stale:
            card.set_warning(gt('仓库失联'))
        # 写任务期间翻页/搜索或刷新新建的卡片需继承当前忙碌状态
        card.set_enabled_state(not self._import_busy)
        parent.add_card(card)
        return card

    def _reflow_after_featured(self) -> None:
        """推荐区显示状态变化后，等一轮事件再把父布局重排一次。"""
        self.featured_grid.updateGeometry()
        self._content_layout.invalidate()

    def set_controls_enabled(self, enabled: bool) -> None:
        self.refresh_btn.setEnabled(enabled)
        for card in self._cards_by_key.values():
            card.set_enabled_state(enabled)
        for card in self._fixed_cards:
            card.set_enabled_state(enabled)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.update_paging()

    def _on_notify_changed(self, _state: int) -> None:
        """把复选框状态写入全局的插件更新提示设置。

        Args:
            _state: 复选框状态，实际取值以控件当前勾选为准。
        """
        self.ctx.env_config.plugin_update_notify = self.notify_check.isChecked()

    def _on_search_changed(self, text: str) -> None:
        self.set_card_filter(text)

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))

    def _on_refresh_clicked(self) -> None:
        if self._import_busy:
            return
        self.load_market(force=True)
