from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class SplashMode(StrEnum):
    SOURCE = 'source'
    RUNTIME = 'runtime'

    @property
    def badge_label(self) -> str:
        return '集成' if self is SplashMode.RUNTIME else '源码'


class SplashLogLevel(StrEnum):
    DEBUG = 'DEBUG'
    INFO = 'INFO'
    PASS = 'PASS'
    WARNING = 'WARNING'
    ERROR = 'ERROR'

    @classmethod
    def from_name(cls, level_name: str) -> SplashLogLevel:
        name = str(level_name or 'INFO').strip().upper()
        if name in ('PASS', 'SUCCESS', 'OK'):
            return cls.PASS
        if name in ('WARN', 'WARNING'):
            return cls.WARNING
        if name in ('ERR', 'ERROR', 'CRITICAL', 'FATAL'):
            return cls.ERROR
        if name == 'DEBUG':
            return cls.DEBUG
        return cls.INFO


class SplashStageStatus(StrEnum):
    PENDING = 'pending'
    CURRENT = 'current'
    DONE = 'done'
    ERROR = 'error'


@dataclass(frozen=True, slots=True)
class SplashStage:
    label: str
    status: SplashStageStatus = SplashStageStatus.PENDING


@dataclass(frozen=True, slots=True)
class SplashLogEntry:
    level: SplashLogLevel
    raw_text: str
    compact_text: str
    timestamp: str


@dataclass(frozen=True, slots=True)
class ButtonHitBox:
    """加载窗交互控件的逻辑像素命中区（以卡片左上角为原点，不含外阴影）。"""

    action: str
    x: float
    y: float
    w: float
    h: float

    def contains(self, lx: float, ly: float) -> bool:
        return self.x <= lx <= (self.x + self.w) and self.y <= ly <= (self.y + self.h)


@dataclass(frozen=True, slots=True)
class SplashConfig:
    """游戏无关的启动加载窗配置。"""

    title: str = 'OneDragon'
    subtitle: str = 'LAUNCHER'
    mode: SplashMode = SplashMode.SOURCE
    version: str = ''
    stages: tuple[str, ...] = (
        '01 环境核验',
        '02 代码同步',
        '03 依赖检查',
        '04 拉起面板',
    )
    log_file_path: Path | None = None
    # persist_log_file=False 用于框架 logger 自身已落盘的场景（如 RuntimeLauncher 写 log.txt），避免重复写文件
    persist_log_file: bool = True
    can_toggle_console: bool = False
    max_log_entries: int = 500


@dataclass(frozen=True, slots=True)
class SplashSnapshot:
    """渲染线程按帧消费的不可变状态快照。"""

    title: str
    subtitle: str
    mode_tag: str
    # stage_index: stages 元组的 0 基下标，取值时机为状态更新期快照
    stage_index: int
    stage_title: str
    stage_detail: str
    progress: float
    stages: tuple[SplashStage, ...]
    logs: tuple[SplashLogEntry, ...]
    expanded: bool
    # scroll_offset: 相对 logs 末尾向上回溯的行数（0 为贴底最新行），取值时机为交互期快照
    scroll_offset: int
    is_error: bool
    error_title: str
    is_done: bool
    can_toggle_console: bool
    console_visible: bool
    toast_text: str
    toast_until: float
