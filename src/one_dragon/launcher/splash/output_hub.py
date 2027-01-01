from __future__ import annotations

import contextlib
import datetime
import logging
import re
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path

from one_dragon.launcher.splash.models import SplashLogEntry, SplashLogLevel

_ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
# 匹配 python_launcher.print_message 前缀: "2026-12-09 03:16:26,123 | INFO | ..."
_LAUNCHER_PREFIX_RE = re.compile(
    r'^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}[.,]\d{3}\s*\|\s*[A-Z]+\s*\|\s*'
)
# 匹配 framework log_utils 前缀: "[03:16:26.123] [git_service.py 1228] [INFO]: ..."
_FRAMEWORK_PREFIX_RE = re.compile(
    r'^\[\d{2}:\d{2}:\d{2}\.\d{3}\]\s*\[[^\]]+\]\s*\[[A-Z]+\]:\s*'
)
# 用于保留关键尾部信息的分段正则（进度百分比、路径文件名+括号体积/状态、HTTP/错误码、末尾文件名或冒号后原因）
_IMPORTANT_TAIL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r'(\d+(?:\.\d+)?%[^\r\n]*)$'),
    re.compile(r'([\\/][^\\/]{3,42}\s*\([^)]{2,26}\))$'),
    re.compile(r'(\((?:HTTP\s+\d+[^)]*|[\d.]+\s*[KMG]i?B|[\d.]+m?s|[^)]{2,26})\))$'),
    re.compile(r'([\\/](?:[^\\/]{3,36}))$'),
    re.compile(r'([：:]\s*[^：:]{4,36})$'),
)


def strip_ansi(text: str) -> str:
    """移除 ANSI 颜色转义序列。"""
    return _ANSI_ESCAPE_RE.sub('', text)


def normalize_cli_text(raw: str) -> str:
    """规范化命令行单行文本：去 ANSI、处理 \\r 覆盖、去除多余前缀。"""
    cleaned = strip_ansi(str(raw or ''))
    if '\r' in cleaned:
        segments = [seg for seg in cleaned.split('\r') if seg.strip()]
        cleaned = segments[-1] if segments else ''
    cleaned = cleaned.replace('\t', ' ').strip()
    cleaned = _LAUNCHER_PREFIX_RE.sub('', cleaned)
    cleaned = _FRAMEWORK_PREFIX_RE.sub('', cleaned)
    return cleaned.strip()


# 匹配长 URL 中的中间路径段，在宽度不足时优先折叠中间目录保留域名与末尾文件名
_LONG_URL_RE = re.compile(r'(https?://[^/\s]+)/(?:[^/\s]+/)+([^/\s]+)')


def _compact_urls(text: str) -> str:
    """将长 URL 的中间路径折叠为 ``host/…/filename``，保留域名与目标文件名。"""
    return _LONG_URL_RE.sub(r'\1/…/\2', text)


def smart_elide_text(
    text: str,
    max_width: float,
    measure_fn: Callable[[str], float],
    ellipsis: str = '…',
) -> str:
    """按像素宽度智能截断文本，优先保留头部意图与尾部关键信息（进度/错误码/文件名）。

    适用于默认收起态的 2 行命令行摘要，避免普通右截断把关键的百分比、文件名或报错原因裁掉。
    """
    if not text or max_width <= 0:
        return ''
    if measure_fn(text) <= max_width:
        return text

    compacted = _compact_urls(text)
    if compacted != text:
        text = compacted
        if measure_fn(text) <= max_width:
            return text

    ellipsis_width = measure_fn(ellipsis)
    if ellipsis_width >= max_width:
        return ellipsis

    budget = max_width - ellipsis_width

    # 识别尾部高价值语义段（如进度百分比、HTTP 错误、末尾路径、冒号后错误说明）
    preferred_tail = ''
    prefer_tail_head = False
    for idx, pattern in enumerate(_IMPORTANT_TAIL_PATTERNS):
        match = pattern.search(text)
        if match:
            candidate = match.group(1).strip()
            if candidate and candidate != text:
                preferred_tail = candidate
                # 进度类匹配（idx == 0）最关键的信息在左端百分比，超长时裁右侧速率而非裁掉百分比
                prefer_tail_head = idx == 0
                break

    if preferred_tail:
        tail = preferred_tail
        if measure_fn(tail) > budget * 0.78 and prefer_tail_head:
            tail = _fit_prefix(tail, budget * 0.72, measure_fn)
        if tail and measure_fn(tail) <= budget * 0.78:
            head_budget = budget - measure_fn(tail)
            head_source = text[: len(text) - len(preferred_tail)].rstrip()
            head = _fit_prefix(head_source, head_budget, measure_fn)
            if head:
                return f'{head}{ellipsis}{tail}'
            return f'{ellipsis}{tail}' if not prefer_tail_head else f'{tail}{ellipsis}'

    tail_budget = budget * 0.56
    tail = _fit_suffix_raw(text, tail_budget, measure_fn)
    remaining_for_head = budget - measure_fn(tail)
    head_limit = len(text) - len(tail)
    head = _fit_prefix(text[:head_limit].rstrip(), remaining_for_head, measure_fn)
    if not head:
        return f'{ellipsis}{tail}' if tail else ellipsis
    if not tail:
        return f'{head}{ellipsis}'
    return f'{head}{ellipsis}{tail}'


def _fit_prefix(text: str, max_width: float, measure_fn: Callable[[str], float]) -> str:
    """二分查找不超过 max_width 的最长前缀。"""
    if not text or max_width <= 0:
        return ''
    if measure_fn(text) <= max_width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure_fn(text[:mid]) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip()


def _fit_suffix_raw(text: str, max_width: float, measure_fn: Callable[[str], float]) -> str:
    """二分查找不超过 max_width 的最长后缀。"""
    if not text or max_width <= 0:
        return ''
    if measure_fn(text) <= max_width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure_fn(text[-mid:]) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[-lo:].lstrip() if lo > 0 else ''


class _SplashLoggingHandler(logging.Handler):
    """临时挂载到框架 logger 的桥接 Handler，将日志转发到 LauncherOutputHub。"""

    def __init__(self, hub: LauncherOutputHub) -> None:
        super().__init__(level=logging.INFO)
        self._hub = hub

    def emit(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(Exception):
            message = record.getMessage()
            if not message or not message.strip():
                return
            self._hub.append(
                message,
                level=SplashLogLevel.from_name(record.levelname),
                write_file=False,
            )


class LauncherOutputHub:
    """启动器命令行输出多路中枢。

    负责把启动期日志同步写入环形缓冲（供加载窗渲染与复制）与可选持久化日志文件，
    同时支持 ``\\r`` 原地进度刷新行，避免下载百分比把日志区刷屏。
    """

    def __init__(
        self,
        max_entries: int = 500,
        log_file_path: Path | None = None,
        on_update: Callable[[], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._entries: deque[SplashLogEntry] = deque(maxlen=max(10, int(max_entries)))
        self._log_file_path: Path | None = log_file_path
        self._on_update: Callable[[], None] | None = on_update
        self._last_was_transient: bool = False
        self._attached_logger: logging.Logger | None = None
        self._attached_handler: logging.Handler | None = None

    @property
    def log_file_path(self) -> Path | None:
        return self._log_file_path

    def append(
        self,
        raw_text: str,
        level: SplashLogLevel | str = SplashLogLevel.INFO,
        *,
        replace_last: bool = False,
        write_file: bool = True,
    ) -> SplashLogEntry | None:
        """追加一条命令行输出；``replace_last=True`` 用于 ``\\r`` 百分比原地更新。"""
        compact = normalize_cli_text(raw_text)
        if not compact:
            return None

        resolved_level = (
            level if isinstance(level, SplashLogLevel) else SplashLogLevel.from_name(level)
        )
        now_str = datetime.datetime.now().strftime('%H:%M:%S')
        entry = SplashLogEntry(
            level=resolved_level,
            raw_text=strip_ansi(str(raw_text)).strip(),
            compact_text=compact,
            timestamp=now_str,
        )

        with self._lock:
            if replace_last and self._last_was_transient and self._entries:
                self._entries[-1] = entry
            else:
                self._entries.append(entry)
            self._last_was_transient = replace_last
            callback = self._on_update

        if write_file and not replace_last and self._log_file_path is not None:
            self._append_to_file(entry)

        if callback is not None:
            with contextlib.suppress(Exception):
                callback()

        return entry

    def append_multiline(
        self,
        text: str,
        level: SplashLogLevel | str = SplashLogLevel.INFO,
        *,
        write_file: bool = True,
    ) -> None:
        """拆分多行文本（如异常堆栈或子进程输出）逐行写入。"""
        for line in str(text or '').splitlines():
            if line.strip():
                self.append(line, level=level, write_file=write_file)

    def snapshot_entries(self) -> tuple[SplashLogEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def format_full_log_text(self) -> str:
        with self._lock:
            lines = [
                f'[{e.timestamp}] [{e.level.value}] {e.compact_text}'
                for e in self._entries
            ]
        return '\n'.join(lines)

    def attach_logger(self, logger: logging.Logger) -> None:
        """临时挂载到指定 logger（集成启动器启动期桥接用），幂等。"""
        with self._lock:
            if self._attached_handler is not None:
                return
            handler = _SplashLoggingHandler(self)
            logger.addHandler(handler)
            self._attached_logger = logger
            self._attached_handler = handler

    def detach_logger(self) -> None:
        """卸载临时 logger handler，避免主界面运行期间留存启动期回调。"""
        with self._lock:
            logger = self._attached_logger
            handler = self._attached_handler
            self._attached_logger = None
            self._attached_handler = None
        if logger is not None and handler is not None:
            with contextlib.suppress(Exception):
                logger.removeHandler(handler)
                handler.close()

    def _append_to_file(self, entry: SplashLogEntry) -> None:
        if self._log_file_path is None:
            return
        with contextlib.suppress(OSError):
            self._log_file_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_file_path.open('a', encoding='utf-8') as f:
                f.write(
                    f'[{entry.timestamp}] [{entry.level.value}] {entry.compact_text}\n'
                )
