"""问题反馈弹窗

展示现存归档和本次启动的故障记录，引导用户向正确的维护者反馈。
- 插件应用：优先跳转已核实的插件仓库 Issue 入口；来源未知时不冒充主仓，只保留复制摘要与频道反馈。
- 内置应用：指向主仓 Issue 入口。
- 两者均可打开项目 QQ 频道，并明确提示「QQ 频道反馈不保证有人跟进处理」。
禁止自动上传、发帖或把日志原文拼进 URL；导出动作只打开本地归档目录。

标题栏只统计当前进程的故障。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QProcess, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    InfoBar,
    MessageBoxBase,
    PrimaryPushButton,
    PushButton,
    RoundMenu,
    ScrollArea,
    SimpleCardWidget,
    SubtitleLabel,
)

from one_dragon.base.debug.fault_records import FeedbackHistory
from one_dragon.base.debug.fault_records import list_faults as _list_faults
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.row import Row
from one_dragon_qt.windows.window import PhosTitleBar
from zzz_od.context.zzz_context import ZContext

_ACTIVE_INTERVAL_MS = 2000
_IDLE_INTERVAL_MS = 5000
_GITHUB_HOSTS = ('github.com', 'www.github.com')
# 与 FluentSystemColor 的 critical 配色一致，避免新增 qfluentwidgets 导入触发旧运行时兼容性检查。
_CRITICAL_FOREGROUND = '#c42b1c'
_CRITICAL_BACKGROUND = '#fde7e9'

# run_result 展示口径：running/success/fail/stopped
_RUN_RESULT_LABELS = {
    'running': '运行中',
    'success': '已完成',
    'fail': '失败',
    'stopped': '已停止',
}

# state 展示口径：collecting/packing/ready/failed
_STATE_LABELS = {
    'collecting': '任务结束后生成反馈文件',
    'packing': '打包中',
    'ready': '可导出',
    'failed': '打包失败',
    'partial': '已保存日志，缺少截图',
}


@dataclass(frozen=True)
class FaultView:
    """界面渲染用的故障视图，字段全部为展示字符串。"""

    fault_id: str
    app_display: str
    version: str
    occurred_at: str
    reason: str
    node: str
    state: str
    run_result: str
    archive_path: str
    is_plugin: bool
    issue_url: str  # 核实过的 Issue 入口；空串表示来源未知、不给跳转
    source_host: str  # 来源主机，用于展示问题归属
    source_missing: bool  # 插件但来源无法核实


def _parse_repo_url(url: str) -> tuple[str, str]:
    """校验来源 URL，返回 (owner/repo, 主机)；不合法时返回空。

    只接受 https 协议、主机为 github.com、路径首两段为合法仓库段的地址；
    容忍主页带 `.git` 后缀或 `/tree/...` 等深路径，段为 `.` / `..` 视为不合法。
    """
    if not url or not url.lower().startswith('https://'):
        return '', ''
    parts = urlsplit(url)
    if parts.netloc.lower() not in _GITHUB_HOSTS:
        return '', ''
    segments = [s for s in parts.path.split('/') if s]
    if len(segments) < 2:
        return '', ''
    owner = segments[0][:-4] if segments[0].endswith('.git') else segments[0]
    repo = segments[1][:-4] if segments[1].endswith('.git') else segments[1]
    if not owner or not repo or owner in ('.', '..') or repo in ('.', '..'):
        return '', ''
    return f'{owner}/{repo}', parts.netloc


def to_fault_view(record: Any, main_repo_issues: str) -> FaultView:
    """后端 FaultRecord -> 界面视图。所有字段按 str 容错处理，缺省为空串。

    后端语义（fault_records._verified_repo_url）：插件的 source_url 是
    校验归一化后的仓库根地址（https://github.com/<owner>/<repo>），来源
    未知时为空；内置应用的 source_url 是主仓 homepage 或空。Issue 入口由
    界面侧校验后按仓库根拼 /issues；未知来源不冒充主仓。
    """

    def _s(name: str) -> str:
        value = getattr(record, name, '')
        return value if isinstance(value, str) else ''

    is_plugin = bool(getattr(record, 'is_plugin', False))
    repo, host = _parse_repo_url(_s('source_url'))
    if is_plugin:
        if repo:
            # 归一化重建，避免后端之外来源带上任意路径后缀
            issue_url = f'https://{host}/{repo}/issues'
            source_missing = False
        else:
            # 插件来源未知时不冒充主仓，只留复制摘要与频道入口
            issue_url = ''
            source_missing = True
    else:
        issue_url = main_repo_issues
        host = urlsplit(main_repo_issues).netloc
        source_missing = False
    return FaultView(
        fault_id=_s('fault_id'),
        app_display=_s('app_name') or _s('app_id'),
        version=_s('version'),
        occurred_at=_s('occurred_at'),
        reason=_s('reason'),
        node=_s('node'),
        state='partial' if _s('state') == 'failed' and _s('archive_path') else _s('state'),
        run_result=_s('run_result'),
        archive_path=_s('archive_path'),
        is_plugin=is_plugin,
        issue_url=issue_url,
        source_host=host,
        source_missing=source_missing,
    )


class FaultCard(SimpleCardWidget):
    """单条故障记录卡片：概要 + 详情 + 反馈操作。"""

    def __init__(self, view: FaultView, qq_link: str, parent: QWidget | None = None):
        SimpleCardWidget.__init__(self, parent)
        self._view = view

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(6)

        row = Row(spacing=8)
        app_name = view.app_display or gt('任务')
        title = BodyLabel(f'{app_name} - {view.node}' if view.node else app_name)
        title.setWordWrap(True)
        row.h_layout.addWidget(title, 1)
        if view.archive_path:
            locate = PushButton(gt('打开文件位置'), icon=FluentIcon.FOLDER)
            locate.setToolTip(Path(view.archive_path).name)
            locate.clicked.connect(self._open_archive_dir)
            row.add_widget(locate)
        if view.issue_url:
            label = gt('向插件作者反馈') if view.is_plugin else gt('去反馈')
            feedback = PrimaryPushButton(label)
            feedback.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(view.issue_url)))
            row.add_widget(feedback)

        # 使用已有控件和菜单，避免新增冻结运行时未打包的 qfluentwidgets 符号。
        more = PushButton(gt('更多') if view.issue_url else gt('反馈方式'))
        menu = RoundMenu(parent=more)
        menu.addAction(Action(FluentIcon.COPY, gt('复制问题描述'), triggered=self._copy_summary))
        if qq_link:
            menu.addAction(Action(FluentIcon.MESSAGE, gt('QQ 频道（不保证有人跟进）'),
                                  triggered=lambda: self._open_qq_channel(qq_link)))
        more.clicked.connect(lambda: menu.exec(more.mapToGlobal(more.rect().bottomLeft())))
        row.add_widget(more)
        layout.addWidget(row)

        timestamp = view.occurred_at[:19].replace('T', ' ')
        details = [timestamp[11:] if view.run_result == 'running' else timestamp]
        if view.run_result == 'success':
            details.append(gt('已恢复并完成'))
        elif view.run_result == 'fail':
            details.append(gt('任务未完成'))
        elif not view.run_result:
            details.append(gt('历史记录'))
        elif view.run_result in _RUN_RESULT_LABELS:
            details.append(gt(_RUN_RESULT_LABELS[view.run_result]))
        layout.addWidget(CaptionLabel(' - '.join(filter(None, details))))
        if view.state in ('partial', 'failed', 'packing', 'collecting'):
            more.setToolTip(gt(_STATE_LABELS[view.state]))

    def build_summary(self) -> str:
        """脱敏摘要：仅结构化字段，不含日志原文与凭据。"""
        v = self._view
        lines = [
            f'{gt("应用")}：{v.app_display}' + (f'（v{v.version}）' if v.version else ''),
            f'{gt("发生时间")}：{v.occurred_at or gt("未知")}',
            f'{gt("错误原因")}：{v.reason or gt("未知")}',
            f'{gt("出错节点")}：{v.node or gt("未知")}',
            f'{gt("任务结果")}：{_RUN_RESULT_LABELS.get(v.run_result, v.run_result or gt("未知"))}',
            f'{gt("归档状态")}：{_STATE_LABELS.get(v.state, v.state)}',
        ]
        if v.issue_url:
            lines.append(f'{gt("反馈入口")}：{v.issue_url}')
        elif v.is_plugin and v.source_missing:
            lines.append(gt('来源未知，无法给出仓库反馈入口'))
        if v.archive_path:
            lines.append(f'{gt("归档文件")}：{Path(v.archive_path).name}')
        return '\n'.join(lines)

    def _copy_summary(self) -> None:
        QGuiApplication.clipboard().setText(self.build_summary())
        InfoBar.success(gt('已复制'), gt('问题描述已复制'), duration=2000, parent=self.window())

    def _open_archive_dir(self) -> None:
        """打开归档所在目录（仅本地目录操作，不上传）。"""
        archive = Path(self._view.archive_path).absolute()
        if not archive.is_file():
            InfoBar.warning(gt('未找到文件'), gt('文件可能已被移动或删除'), parent=self.window())
            return
        started, _ = QProcess.startDetached('explorer.exe', ['/select,', str(archive)])
        if not started:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(archive.parent)))

    def _open_qq_channel(self, qq_link: str) -> None:
        if qq_link:
            QDesktopServices.openUrl(QUrl(qq_link))


class FeedbackController(QObject):
    """标题栏保留未读状态，弹窗仅在用户查看时创建。"""

    def __init__(self, ctx: ZContext, title_bar: PhosTitleBar) -> None:
        super().__init__(title_bar)
        self.ctx = ctx
        self._bar = title_bar
        self._dialog: FeedbackDialog | None = None
        self._read_ids: set[str] = set()
        button = title_bar.questionButton
        self._label = button.text()
        button.clicked.disconnect(title_bar.open_github)
        button.clicked.connect(self._open)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(_IDLE_INTERVAL_MS)
        self._refresh()

    def _refresh(self) -> None:
        try:
            records = list(_list_faults())
        except Exception:
            # 快照暂时不可用时保留上次显示的记录和未读数。
            return
        ids = {r.fault_id for r in records if not r.archive_path or Path(r.archive_path).is_file()}
        if self._dialog is not None:
            try:
                visible = self._dialog.history.merge(records)
            except OSError:
                visible = [r for r in records if r.fault_id in ids]
            self._dialog.render(visible)
            self._read_ids = ids
        count = len(ids - self._read_ids)
        # 高亮反映本次启动是否出现过错误，只有计数随查看清零。
        button = self._bar.questionButton
        style = (
            f'color: {_CRITICAL_FOREGROUND}; background-color: {_CRITICAL_BACKGROUND}; border-radius: 5px;'
            if records else ''
        )
        if button.styleSheet() != style:
            button.setStyleSheet(style)
        button.setText(f'{self._label} ({count})' if count else self._label)

    def _open(self) -> None:
        if self._dialog is not None:
            return
        dialog = FeedbackDialog(self.ctx, self._bar)
        self._dialog = dialog
        self._timer.setInterval(_ACTIVE_INTERVAL_MS)
        self._refresh()
        dialog.finished.connect(self._closed)
        dialog.open()

    def _closed(self) -> None:
        if self._dialog is not None:
            self._dialog.deleteLater()
            self._dialog = None
        self._timer.setInterval(_IDLE_INTERVAL_MS)


class FeedbackDialog(MessageBoxBase):
    """现存反馈记录与通用反馈入口。"""

    def __init__(self, ctx: ZContext, title_bar: PhosTitleBar) -> None:
        parent = title_bar.window()
        super().__init__(parent)
        self.ctx = ctx
        self.history = FeedbackHistory()
        self._last_views: list[FaultView] | None = None
        self.widget.setFixedSize(min(840, parent.width() - 48), min(640, parent.height() - 48))
        self._header = SubtitleLabel(gt('问题反馈'))
        self.viewLayout.addWidget(self._header)
        self._hint = CaptionLabel(gt('分享文件前，记得检查截图中的个人信息。'))
        self._hint.setWordWrap(True)
        self.viewLayout.addWidget(self._hint)
        self._content_layout = Column(spacing=10)
        scroll = ScrollArea(self.widget)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._content_layout)
        scroll.enableTransparentBackground()
        self.viewLayout.addWidget(scroll, 1)
        self.yesButton.setText(gt('关闭'))
        self.hideCancelButton()
        issues = self._issues = PushButton(gt('去反馈'), icon=FluentIcon.LINK)
        issues.clicked.connect(title_bar.open_github)
        self.buttonLayout.insertWidget(0, issues)

    def render(self, records: list[Any]) -> None:
        main_issues = f'{self.ctx.project_config.github_homepage.rstrip("/")}/issues'
        qq_link = self.ctx.project_config.qq_link
        # 最新的记录排在前面。
        views = [to_fault_view(r, main_issues) for r in reversed(records)]
        if views == self._last_views:
            # 视图无变化不重建卡片，避免周期性销毁控件丢掉悬停/焦点状态
            return
        self._last_views = views

        self.widget.setFixedSize(min(740 if views else 420, self.width() - 48),
                                 min(600, 210 + len(views) * 100 if views else 205, self.height() - 48))
        self._hint.setVisible(bool(views))
        self._issues.setText(gt('反馈其他问题') if views else gt('去反馈'))
        self._content_layout.clear_widgets()
        if not views:
            self._content_layout.add_widget(CaptionLabel(gt('遇到问题或有建议？欢迎告诉我们。')))
            self._header.setText(gt('问题反馈'))
            self._content_layout.add_stretch(1)
            return
        for view in views:
            self._content_layout.add_widget(FaultCard(view, qq_link))
        self._content_layout.add_stretch(1)
        self._header.setText(f'{gt("问题反馈")}（{len(views)}）')
