from __future__ import annotations

import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from packaging import version

from one_dragon.base.web.common_downloader import (
    CommonDownloaderParam,
    ResourceDownloadProgress,
)
from one_dragon.base.web.zip_downloader import ZipDownloader
from one_dragon.envs.git_service import GitTagError, WorkingDirectorySnapshot
from one_dragon.envs.launcher_asset_probe import LauncherAssetNotFoundError
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext


@dataclass(frozen=True)
class RecoveryChannelVersions:
    """各通道可用的最新版本标签，没有可用版本时为空字符串。"""

    stable: str = ''
    beta: str = ''


class RecoveryRepairChannel(StrEnum):
    """恢复重装使用的版本通道。"""

    STABLE = 'stable'
    BETA = 'beta'


class RecoveryRepairStage(StrEnum):
    """恢复重装的阶段。"""

    CHECKING_ASSET = 'checking_asset'
    DOWNLOADING = 'downloading'
    VERIFYING = 'verifying'
    WAITING_FORCE_CONFIRM = 'waiting_force_confirm'
    SYNCING_CODE = 'syncing_code'
    COMMITTING = 'committing'
    APPLYING = 'applying'
    CANCELLING = 'cancelling'
    SUCCEEDED = 'succeeded'
    FAILED = 'failed'
    CANCELLED = 'cancelled'


@dataclass(frozen=True, slots=True)
class RecoveryRepairEvent:
    """恢复重装状态变化。"""

    stage: RecoveryRepairStage
    progress: float = 0.0
    source_id: str = ''
    message: str = ''
    error: str = ''
    tag: str = ''


RecoveryEventCallback = Callable[[RecoveryRepairEvent], None]


class RecoveryRepairError(Exception):
    """恢复重装中可预期的失败，消息直接展示给用户。"""


class RecoveryTargetUnavailableError(RecoveryRepairError):
    """所选通道没有可用的版本或启动器安装包。"""


class RecoveryRepairService:
    """不依赖 Qt 的恢复模式一键重装流程。"""

    def __init__(
        self,
        ctx: OneDragonEnvContext,
        event_callback: RecoveryEventCallback | None = None,
        restart_callback: Callable[[], None] | None = None,
    ) -> None:
        """创建恢复重装服务。"""
        self.ctx: OneDragonEnvContext = ctx
        self._event_callback: RecoveryEventCallback | None = event_callback
        self._restart_callback: Callable[[], None] | None = restart_callback
        self._worker: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._commit_started: bool = False
        self._force_decision: bool | None = None
        self._force_decision_event = threading.Event()
        self._progress_signal: dict[str, str | None] | None = None
        self._state_lock = threading.Lock()
        self._target: str = ''
        self._tag: str = ''
        self._progress: float = 0.0

    def set_event_callback(self, callback: RecoveryEventCallback | None) -> None:
        """设置状态回调。"""
        self._event_callback = callback

    def start(self, target: str) -> bool:
        """按版本通道开始恢复重装。"""
        with self._state_lock:
            if self.is_active():
                return False
            if not target:
                self._emit(RecoveryRepairEvent(
                    RecoveryRepairStage.FAILED,
                    message=gt('未选择版本通道'),
                    error=gt('未选择版本通道'),
                ))
                return False
            self._target = target
            self._tag = ''
            self._progress = 0.0
            self._cancel_event.clear()
            self._commit_started = False
            self._force_decision = None
            self._force_decision_event.clear()
            self._worker = threading.Thread(
                target=self._run,
                name='recovery-repair',
                daemon=True,
            )
            self._worker.start()
            return True

    def cancel(self) -> None:
        """在写入工作区前请求协作式取消。"""
        with self._state_lock:
            if not self.is_active():
                return
            if self._commit_started:
                can_cancel = False
            else:
                can_cancel = True
                self._cancel_event.set()
                if self._progress_signal is not None:
                    self._progress_signal['signal'] = 'cancel'
        if not can_cancel:
            self._emit(RecoveryRepairEvent(
                RecoveryRepairStage.COMMITTING,
                progress=self._progress,
                tag=self._tag,
                message=gt('正在完成代码与启动器替换，当前阶段不能取消'),
            ))
            return
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.CANCELLING,
            progress=self._progress,
            tag=self._tag,
            message=gt('正在取消'),
        ))

    def respond_force_confirmation(self, approved: bool) -> None:
        """回应工作区覆盖确认。"""
        with self._state_lock:
            self._force_decision = approved
            self._force_decision_event.set()

    def is_active(self) -> bool:
        """返回重装线程是否仍在运行。"""
        return self._worker is not None and self._worker.is_alive()

    def _run(self) -> None:
        """按选版本、下载校验、检出代码、替换启动器的顺序执行重装。"""
        try:
            initial_snapshot = self._get_workspace_snapshot()
            self._ensure_workspace_confirmation(initial_snapshot)

            self._tag, urls = self._select_repair_target()
            staging_dir = self._download_and_validate_launcher(urls)
            commit_id = self._fetch_selected_tag()
            checkout_force = self._confirm_commit(initial_snapshot)
            self._checkout_selected_commit(commit_id, checkout_force)
            self._apply_launcher(staging_dir)
            self._emit(RecoveryRepairEvent(
                RecoveryRepairStage.SUCCEEDED,
                progress=1.0,
                tag=self._tag,
                message=gt('重装完成'),
            ))
            if self._restart_callback is not None:
                self._restart_callback()
        except _RecoveryCancelled:
            self._emit_cancelled()
        except RecoveryRepairError as error:
            log.error(f'恢复模式一键重装失败: {error}')
            self._emit_failure(str(error))
        except Exception as error:
            log.error('恢复模式一键重装失败', exc_info=True)
            self._emit_failure(str(error))
        finally:
            with self._state_lock:
                self._progress_signal = None
                self._worker = None

    def _select_repair_target(self) -> tuple[str, dict[str, str]]:
        """选择可下载的版本，并返回标签和下载地址。"""
        self._check_cancelled()
        candidates = self._get_candidate_tags()
        tag, urls = self._select_available_tag(candidates)
        self._check_cancelled()
        return tag, urls

    def _download_and_validate_launcher(
        self,
        urls: dict[str, str],
    ) -> Path:
        """下载并校验暂存启动器，返回暂存目录。"""
        staging_dir = self.ctx.update_service.get_launcher_staging_dir(
            'runtime', self._tag,
        )
        # 清理上次取消或失败残留的暂存文件，避免旧文件混入新 .runtime
        shutil.rmtree(staging_dir, ignore_errors=True)
        param = self.ctx.update_service.get_launcher_download_param(
            'runtime',
            self._tag,
            staging=True,
            download_urls=urls,
        )
        self._download(param)
        self._check_cancelled()
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.VERIFYING,
            progress=0.55,
            tag=self._tag,
            message=gt('正在校验启动器安装包'),
        ))
        self.ctx.update_service.validate_staged_launcher('runtime', staging_dir)
        # 提交阶段会先换代码再换启动器，替换不可行时必须在动代码之前失败。
        self.ctx.update_service.ensure_launcher_replaceable('runtime', staging_dir)
        self._check_cancelled()
        return staging_dir

    def _fetch_selected_tag(self) -> str:
        """拉取选定版本，返回提交 ID；这一步不改动工作区。"""
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.SYNCING_CODE,
            progress=0.6,
            tag=self._tag,
            message=f'{gt("正在同步代码")} {self._tag}',
        ))
        try:
            commit_id = self.ctx.git_service.fetch_tag(
                self._tag,
                progress_callback=self._on_git_progress,
            )
        except GitTagError as error:
            raise RecoveryRepairError(str(error)) from error
        self._check_cancelled()
        return commit_id

    def _confirm_commit(self, confirmed_snapshot: WorkingDirectorySnapshot) -> bool:
        """真正写入工作区前再次比对快照，变化时重新确认，然后进入不可取消阶段。

        Args:
            confirmed_snapshot: 用户最近一次确认过的工作区快照。

        Returns:
            检出时是否覆盖未提交改动。
        """
        while True:
            self._check_cancelled()
            current_snapshot = self._get_workspace_snapshot()
            if current_snapshot != confirmed_snapshot:
                self._ensure_workspace_confirmation(current_snapshot)
                confirmed_snapshot = current_snapshot
                continue
            with self._state_lock:
                if self._cancel_event.is_set():
                    raise _RecoveryCancelled
                self._commit_started = True
            self._emit(RecoveryRepairEvent(
                RecoveryRepairStage.COMMITTING,
                progress=0.8,
                tag=self._tag,
                message=gt('正在切换代码版本并替换启动器，请勿关闭'),
            ))
            # HEAD 未出生（如 WithRuntime.zip 尚未完成首次同步）时，目录已有预置源码，
            # 必须以强制检出覆盖，避免 SAFE 策略把预置文件当成冲突拒绝检出。
            return bool(current_snapshot) or self.ctx.git_service.get_head_commit_id() is None

    def _checkout_selected_commit(self, commit_id: str, force: bool) -> None:
        """检出选定版本；进入此步后不再响应取消。"""
        try:
            self.ctx.git_service.checkout_commit(commit_id, force=force)
        except GitTagError as error:
            raise RecoveryRepairError(str(error)) from error

    def _apply_launcher(self, staging_dir: Path) -> None:
        """用已校验的暂存目录替换当前启动器。"""
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.APPLYING,
            progress=0.9,
            tag=self._tag,
            message=gt('正在替换启动器'),
        ))
        self.ctx.update_service.apply_staged_launcher_update(
            'runtime',
            staging_dir,
        )

    def _emit_cancelled(self) -> None:
        """发送已取消事件。"""
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.CANCELLED,
            tag=self._tag,
            message=gt('已取消'),
        ))

    def query_channel_versions(self) -> RecoveryChannelVersions:
        """查询各通道可用的最新版本，用于恢复页展示；查询失败时抛出异常。"""
        tags = self.ctx.git_service.get_version_tags_list()
        stable_tags, beta_tags, _ = self._classify_tags(tags)
        return RecoveryChannelVersions(
            stable=stable_tags[0] if stable_tags else '',
            beta=beta_tags[0] if beta_tags else '',
        )

    @staticmethod
    def _classify_tags(tags: list[str]) -> tuple[list[str], list[str], bool]:
        """拆分正式版和测试版标签，返回正式版、可用测试版、是否存在任何测试版。

        测试版必须高于最新正式版，否则装上去相当于回退到更旧的代码。
        """
        stable_tags: list[str] = []
        beta_versions: list[tuple[str, version.Version]] = []
        latest_stable: version.Version | None = None
        for tag in tags:
            try:
                parsed = version.parse(tag)
            except version.InvalidVersion:
                continue
            if parsed.is_prerelease:
                beta_versions.append((tag, parsed))
            else:
                stable_tags.append(tag)
                if latest_stable is None or parsed > latest_stable:
                    latest_stable = parsed
        beta_tags = [
            tag for tag, parsed in beta_versions
            if latest_stable is None or parsed > latest_stable
        ]
        return stable_tags, beta_tags, bool(beta_versions)

    def _get_candidate_tags(self) -> list[str]:
        """按通道返回从新到旧的候选标签。"""
        try:
            tags = self.ctx.git_service.get_version_tags_list()
        except GitTagError as error:
            raise RecoveryRepairError(str(error)) from error
        stable_tags, beta_tags, has_any_beta = self._classify_tags(tags)

        if self._target == RecoveryRepairChannel.BETA.value:
            candidates = beta_tags + stable_tags if beta_tags else []
            missing_message = (
                gt('测试版低于最新正式版，不允许使用，请选择正式版')
                if has_any_beta
                else gt('没有可用的测试版标签')
            )
        else:
            candidates = stable_tags
            missing_message = gt('没有可用的正式版标签')
        if not candidates:
            raise RecoveryTargetUnavailableError(missing_message)
        return candidates

    def _select_available_tag(
        self,
        candidates: list[str],
    ) -> tuple[str, dict[str, str]]:
        """顺序检查附件，明确不存在时尝试下一标签。"""
        for tag in candidates:
            self._check_cancelled()
            self._tag = tag
            self._emit(RecoveryRepairEvent(
                RecoveryRepairStage.CHECKING_ASSET,
                progress=0.05,
                tag=tag,
                message=f'{gt("正在检查启动器安装包")} {tag}',
            ))
            try:
                urls = self.ctx.update_service.check_launcher_asset('runtime', tag)
            except LauncherAssetNotFoundError:
                log.info(f'{tag} 没有集成启动器安装包，尝试下一版本')
                continue
            return tag, urls

        raise RecoveryTargetUnavailableError(
            gt('没有可下载的测试版集成启动器安装包')
            if self._target == RecoveryRepairChannel.BETA.value
            else gt('没有可下载的正式版集成启动器安装包')
        )

    def _download(self, param: CommonDownloaderParam) -> None:
        """下载并解压启动器；用户取消时抛出取消异常。"""
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.DOWNLOADING,
            progress=0.1,
            tag=self._tag,
            message=gt('正在下载启动器'),
        ))
        env_config = self.ctx.env_config
        downloader = ZipDownloader(param)
        progress_signal: dict[str, str | None] = {'signal': None}
        with self._state_lock:
            if self._cancel_event.is_set():
                raise _RecoveryCancelled
            self._progress_signal = progress_signal
        success = downloader.download(
            source_order=env_config.get_resource_source_order(),
            proxy_url=env_config.personal_proxy if env_config.is_personal_proxy else None,
            ghproxy_url=env_config.gh_proxy_url if env_config.is_gh_proxy else None,
            skip_if_existed=False,
            progress_signal=progress_signal,
            status_callback=self._on_download_progress,
            on_source_success=env_config.mark_resource_source_success,
            on_source_failure=env_config.mark_resource_source_failure,
            fallback_on_slow=env_config.is_resource_source_auto,
        )
        with self._state_lock:
            self._progress_signal = None
        if self._cancel_event.is_set() or progress_signal.get('signal') == 'cancel':
            raise _RecoveryCancelled
        if not success:
            raise RecoveryRepairError(gt('启动器下载或解压失败'))

    def _get_workspace_snapshot(self) -> WorkingDirectorySnapshot:
        """返回当前工作区快照；无法检查时视为重装失败。"""
        snapshot = self.ctx.git_service.get_uncommitted_changes_snapshot()
        if snapshot is None:
            raise RecoveryRepairError(gt('无法检查代码工作区'))
        return snapshot

    def _ensure_workspace_confirmation(
        self,
        snapshot: WorkingDirectorySnapshot,
    ) -> None:
        """工作区有未提交改动时等待用户确认；拒绝或取消时抛出 _RecoveryCancelled。"""
        if not snapshot:
            return
        with self._state_lock:
            self._force_decision = None
            self._force_decision_event.clear()
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.WAITING_FORCE_CONFIRM,
            progress=self._progress,
            tag=self._tag,
            message=gt('代码工作区有未提交改动，等待确认'),
        ))
        while not self._force_decision_event.wait(0.1):
            if self._cancel_event.is_set():
                raise _RecoveryCancelled
        with self._state_lock:
            approved = self._force_decision
        if not approved:
            raise _RecoveryCancelled

    def _check_cancelled(self) -> None:
        """已请求取消时中断当前步骤。"""
        if self._cancel_event.is_set():
            raise _RecoveryCancelled

    def _on_download_progress(self, progress: ResourceDownloadProgress) -> None:
        """把下载进度转换成恢复页事件。"""
        if self._cancel_event.is_set():
            return
        stage = RecoveryRepairStage.DOWNLOADING
        if progress.phase == 'extracting':
            stage = RecoveryRepairStage.VERIFYING
        self._emit(RecoveryRepairEvent(
            stage,
            progress=0.1 + progress.progress * 0.4,
            source_id=progress.source_id,
            message=progress.message,
            tag=self._tag,
        ))

    def _on_git_progress(self, progress: float, message: str) -> None:
        """把代码同步进度转换成恢复页事件。"""
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.SYNCING_CODE,
            progress=0.6 + progress * 0.25,
            message=message,
            tag=self._tag,
        ))

    def _emit_failure(self, message: str) -> None:
        """发送失败事件。"""
        self._emit(RecoveryRepairEvent(
            RecoveryRepairStage.FAILED,
            tag=self._tag,
            message=message,
            error=message,
        ))

    def _emit(self, event: RecoveryRepairEvent) -> None:
        """把状态事件交给外部回调。"""
        if event.progress > 0:
            self._progress = event.progress
        callback = self._event_callback
        if callback is not None:
            callback(event)


class _RecoveryCancelled(Exception):
    """恢复流程被用户取消。"""
