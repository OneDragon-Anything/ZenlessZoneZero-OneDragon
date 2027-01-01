"""
遥测管理器
仅在用户主动开启后统计启动与关闭事件，附带版本信息。
"""
import platform
import time
import uuid
from datetime import UTC, datetime
from threading import RLock
from typing import TYPE_CHECKING

from one_dragon.utils.log_utils import log
from zzz_od.telemetry.aliyun_web_tracking import AliyunWebTrackingClient
from zzz_od.telemetry.telemetry_config import TelemetryConfig

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

ALIYUN_WEB_TRACKING_ENDPOINT = (
    "https://zzz-od-1.cn-hangzhou.log.aliyuncs.com/logstores/zzz-od-1/track"
    "?APIVersion=0.6.0"
)


# 同一次安装共用配置文件。仅保护本进程中的配置读改写和会话切换。
_consent_lock = RLock()


class TelemetryManager:
    """遥测管理器"""

    def __init__(self, context: "ZContext") -> None:
        self.ctx: ZContext = context
        self._disabled_for_session: bool = False
        self._revision = 0
        self._session_id: str = ""
        self._session_start: float = 0

        self._user_id: str = ""
        self._app_version: str = ""
        self._commit_version: str = ""
        self._launcher_version: str = ""
        self._aliyun_client: AliyunWebTrackingClient | None = None

    # ---- 公开接口 ----

    def initialize(self) -> bool:
        """用户主动开启后，每次会话只发送一次启动事件。"""
        try:
            with _consent_lock:
                if self._disabled_for_session or not self.is_opted_in():
                    self._aliyun_client = None
                    return False
                if self.is_enabled():
                    return True
                revision = self._revision

            app_version = self._get_app_version()
            commit_version = self._get_commit_version()
            launcher_version = self._get_launcher_version()
            with _consent_lock:
                # 不跨版本查询保留配置快照，避免写入安装标识时覆盖用户刚保存的开关。
                config = TelemetryConfig()
                if revision != self._revision or not config.enabled:
                    return False
                user_id = config.get_or_create_install_id()

            client = AliyunWebTrackingClient(ALIYUN_WEB_TRACKING_ENDPOINT)
            with _consent_lock:
                # 撤回后重新开启也不能让旧的初始化继续提交。
                if revision != self._revision or not self.is_opted_in():
                    return False
                if self.is_enabled():
                    return True
                self._user_id = user_id
                self._session_id = str(uuid.uuid4())
                self._session_start = time.monotonic()
                self._app_version = app_version
                self._commit_version = commit_version
                self._launcher_version = launcher_version
                payload = self._event_payload()
                self._aliyun_client = client
            client.send("app_launched", payload)
            return True
        except Exception as e:
            log.debug("使用统计未启动，初始化失败 %s", type(e).__name__)
            return False

    def shutdown(self) -> None:
        """关闭遥测，发送 app_shutdown"""
        try:
            with _consent_lock:
                self._revision += 1
                client = self._aliyun_client
                self._aliyun_client = None
                if client is None or not self.is_opted_in():
                    return
                payload = self._event_payload()
                payload["session_duration_seconds"] = time.monotonic() - self._session_start
            client.send("app_shutdown", payload)
        except Exception as e:
            log.debug("关闭使用统计失败 %s", type(e).__name__)

    def is_enabled(self) -> bool:
        """当前会话是否已启动统计。"""
        return self._aliyun_client is not None

    @staticmethod
    def is_opted_in() -> bool:
        """读取安装级开关。无法读取时保持关闭。"""
        try:
            with _consent_lock:
                return TelemetryConfig().enabled
        except OSError:
            return False

    def set_enabled(self, enabled: bool) -> bool:
        """开启后从下一次初始化起生效，关闭立即停止当前会话。返回配置是否保存成功。"""
        with _consent_lock:
            if not enabled:
                self._revision += 1
                self._disabled_for_session = True
                self._aliyun_client = None
            try:
                TelemetryConfig().enabled = enabled
                self._disabled_for_session = not enabled
                return True
            except (OSError, ValueError) as e:
                log.warning("无法保存使用统计开关 %s", type(e).__name__)
                return False

    # ---- 内部方法 ----

    def _event_payload(self) -> dict[str, str | float]:
        return {
            "session_id": self._session_id,
            "app_version": self._app_version,
            "commit_version": self._commit_version,
            "launcher_version": self._launcher_version,
            "user_id": self._user_id,
            "platform": platform.system(),
            "timestamp": datetime.now(UTC).isoformat(),
        }

    def _get_app_version(self) -> str:
        try:
            version = getattr(self.ctx.project_config, "version", None)
            if version:
                return version
        except Exception:
            pass
        return "unknown"

    def _get_commit_version(self) -> str:
        """通过 git_service 获取当前 HEAD 的短 commit hash"""
        return self.ctx.git_service.get_head_commit_id(short=True) or "unknown"

    @staticmethod
    def _get_launcher_version() -> str:
        try:
            from one_dragon.utils.app_utils import get_launcher_version
            v = get_launcher_version()
            return v if v else "unknown"
        except Exception:
            return "unknown"
