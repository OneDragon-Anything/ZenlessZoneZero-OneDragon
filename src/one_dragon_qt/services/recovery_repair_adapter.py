from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
from one_dragon.envs.recovery_repair_service import (
    RecoveryChannelVersions,
    RecoveryRepairService,
)
from one_dragon.utils.log_utils import log


class RecoveryRepairQtAdapter(QObject):
    """把恢复重装服务的回调转成 Qt 信号。"""

    event_received = Signal(object)
    restart_requested = Signal()
    channel_versions_loaded = Signal(object)

    def __init__(
        self,
        ctx: OneDragonEnvContext,
        restart_callback: Callable[[], None],
        parent: QObject | None = None,
    ) -> None:
        """创建恢复服务和 Qt 信号之间的适配器。"""
        super().__init__(parent)
        self._restart_callback: Callable[[], None] = restart_callback
        # 重装在工作线程里完成；队列连接保证重启回调在主线程执行。
        self.restart_requested.connect(
            self._on_restart_requested,
            Qt.ConnectionType.QueuedConnection,
        )
        self.service = RecoveryRepairService(
            ctx,
            event_callback=self.event_received.emit,
            restart_callback=self.restart_requested.emit,
        )

    def _on_restart_requested(self) -> None:
        """主线程：执行重装完成后的重启回调。"""
        self._restart_callback()

    def load_channel_versions(self) -> None:
        """在后台查询各通道最新版本，结果通过信号返回；查询失败时返回空版本。"""
        threading.Thread(
            target=self._load_channel_versions,
            name='RecoveryChannelVersions',
            daemon=True,
        ).start()

    def _load_channel_versions(self) -> None:
        """后台线程：查询版本并发出信号。"""
        try:
            versions = self.service.query_channel_versions()
        except Exception:
            log.error('查询恢复通道版本失败', exc_info=True)
            versions = RecoveryChannelVersions()
        self.channel_versions_loaded.emit(versions)

    def start(self, target: str) -> bool:
        """按版本通道开始一键重装。"""
        return self.service.start(target)

    def cancel(self) -> None:
        """请求取消。"""
        self.service.cancel()

    def respond_force_confirmation(self, approved: bool) -> None:
        """回应工作区覆盖确认。"""
        self.service.respond_force_confirmation(approved)

    def is_active(self) -> bool:
        """返回重装是否仍在执行。"""
        return self.service.is_active()
