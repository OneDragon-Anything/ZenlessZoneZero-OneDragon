from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QColor, QIcon, QPainter, QPaintEvent
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from qfluentwidgets import Theme, isDarkTheme, setTheme

from one_dragon.utils import os_utils, runtime_source
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.services.recovery_repair_adapter import RecoveryRepairQtAdapter
from one_dragon_qt.services.styles_manager import OdQtStyleSheet
from one_dragon_qt.view.recovery_repair_interface import RecoveryRepairInterface
from one_dragon_qt.windows.window import PhosFluentWindowBase, PhosTitleBar

if TYPE_CHECKING:
    from collections.abc import Callable

    from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext


class RecoveryWindow(PhosFluentWindowBase):
    """集成启动器恢复模式窗口，关闭前先取消或等待一键重装任务。"""

    titleBar: PhosTitleBar

    def __init__(
        self,
        ctx: OneDragonEnvContext,
        launcher_version: str,
        application_name: str,
        restart_callback: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        self._isMicaEnabled: bool = False
        self._lightBackgroundColor: QColor = QColor(248, 249, 252)
        self._darkBackgroundColor: QColor = QColor(39, 39, 39)
        super().__init__(parent)
        self.ctx: OneDragonEnvContext = ctx
        self.launcher_version: str = launcher_version
        self._closing_after_cancel: bool = False
        self._close_retry_timer: QTimer = QTimer(self)
        self._close_retry_timer.setInterval(50)
        self._close_retry_timer.setSingleShot(True)
        self._close_retry_timer.timeout.connect(self._continue_close_after_cancel)
        self.recovery_adapter: RecoveryRepairQtAdapter = RecoveryRepairQtAdapter(
            ctx,
            restart_callback=restart_callback,
            parent=self,
        )
        self.recovery_adapter.event_received.connect(self._on_adapter_event)

        # 恢复窗口无左侧导航栏，标题栏从 x=0 起始，恢复 SplitTitleBar 默认的 12px 左侧留白
        self.setTitleBar(PhosTitleBar(self, left_spacing=12))
        self.titleBar.setObjectName('TitleBar')
        self.titleBar.setProperty('homeMode', False)
        self.titleBar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        OdQtStyleSheet.TITLE_BAR.apply(self.titleBar)
        self.titleBar.issue_url = f'{ctx.project_config.github_homepage}/issues'
        self.titleBar.downloadQueueButton.hide()
        self.titleBar.setLauncherVersion(launcher_version)
        self.setWindowTitle(f'{application_name} {gt("恢复模式")} {launcher_version}')
        self.setWindowIcon(
            QIcon(
                os_utils.get_resource_path(
                    'assets', 'ui', 'logo.ico', prefer_bundled=True
                )
            )
        )
        self.resize(1000, 760)

        self.content_layout: QVBoxLayout = QVBoxLayout(self)
        self.content_layout.setContentsMargins(0, self.titleBar.height(), 0, 0)
        self.content_layout.setSpacing(0)

        self.recovery_interface: RecoveryRepairInterface = RecoveryRepairInterface(
            ctx,
            self.recovery_adapter,
            parent=self,
        )
        self.content_layout.addWidget(self.recovery_interface)
        self.recovery_interface.on_interface_shown()

    def _normalBackgroundColor(self) -> QColor:
        """返回与当前 Fluent 主题一致的窗口背景色。"""
        if isDarkTheme():
            return self._darkBackgroundColor
        return self._lightBackgroundColor

    def paintEvent(self, event: QPaintEvent) -> None:
        """绘制与当前主题一致的窗口背景。"""
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.backgroundColor)
        painter.drawRect(self.rect())

    def _on_adapter_event(self, _event: object) -> None:
        """恢复服务状态变化后，若正在等待任务结束则继续关闭。"""
        self._continue_close_after_cancel()

    def _continue_close_after_cancel(self) -> None:
        """等待取消完成或不可取消的提交阶段结束后关闭窗口。"""
        if not self._closing_after_cancel:
            return
        if self.recovery_interface.has_recovery_active_task():
            self._close_retry_timer.start()
            return
        self._closing_after_cancel = False
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        """关闭窗口前先取消任务；不能取消时继续等待，不中断文件替换。"""
        if self.recovery_interface.has_recovery_active_task():
            self.recovery_interface.cancel_recovery_task()
            self._closing_after_cancel = True
            self._close_retry_timer.start()
            event.ignore()
            return
        self.recovery_interface.on_interface_hidden()
        super().closeEvent(event)


def run_recovery_app(
    ctx: OneDragonEnvContext,
    application_name: str,
    launcher_version: str,
    restart_callback: Callable[[], None],
) -> int:
    """运行恢复窗口，并在退出或初始化失败后释放上下文。

    中断的启动器替换事务已由启动内核在加载本模块前处理，这里不再重复。

    Args:
        ctx: 恢复用的轻量环境上下文。
        application_name: 窗口标题中的应用名称。
        launcher_version: 当前启动器版本。
        restart_callback: 重装完成后重启应用的操作。

    Returns:
        Qt 事件循环的退出码。
    """
    try:
        if not runtime_source.is_recovery_mode():
            raise RuntimeError('恢复界面只能由集成启动器恢复模式启动')
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication([sys.argv[0]])
        app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
        setTheme(Theme.AUTO)
        window = RecoveryWindow(
            ctx, launcher_version, application_name, restart_callback,
        )
        window.show()
        window.activateWindow()
        return app.exec()
    finally:
        ctx.after_app_shutdown()
