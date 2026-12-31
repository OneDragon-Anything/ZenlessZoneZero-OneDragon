"""应用运行追踪、错误现场截图与故障归档。

对外提供一次应用运行的边界（begin_run / end_run / current_run_id）、
日志与截图的故障冻结（on_log_record）、
故障触发（record_fault / report_stall）与归档状态查询（list_faults）。

归属一律由 ContextVar 中的 run_id 决定，不按“当前正在跑的应用”猜测；
独立线程调用 report_stall 时必须显式传 run_id，迟到线程带着旧 run_id
只会落入旧运行，旧运行结束后不再接收新记录。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import traceback
import uuid
import zipfile
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, suppress
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from one_dragon.utils import os_utils

# 主仓地址；未知来源不得回落到这里
_MAIN_REPO_URL = 'https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon'

STATE_PACKING = 'packing'
STATE_READY = 'ready'
STATE_FAILED = 'failed'
_RUN_RESULTS = ('running', 'success', 'fail', 'stopped')
_FINAL_RUN_RESULTS = ('success', 'fail', 'stopped')

_FRAME_WAIT_SECONDS = 30.0
_PACK_TIMEOUT_SECONDS = 60.0
_MAX_ARCHIVES_PER_APP = 3

_PROCESS_START = f'{datetime.now().strftime("%Y%m%d%H%M%S")}-{os.getpid()}'
_run_seq = 0
_fault_seq = 0

_context_run_id: ContextVar[str | None] = ContextVar(
    'one_dragon_fault_run_id', default=None
)
_last_fault: ContextVar[tuple[str, str] | None] = ContextVar('last_fault', default=None)
_lock = threading.RLock()
_diag_logger = logging.getLogger('OneDragon.FaultRecord')

_pack_executor = ThreadPoolExecutor(
    thread_name_prefix='od_fault_pack', max_workers=2
)
@dataclass(slots=True)
class FaultRecord:
    """一条故障记录的对外快照。

    全部字段为字符串；state 取 collecting / packing / ready / failed，
    run_result 取 running / success / fail / stopped。
    """

    fault_id: str
    run_id: str
    app_id: str
    app_name: str
    version: str
    source_url: str
    occurred_at: str
    reason: str
    node: str
    state: str
    archive_path: str
    run_result: str
    is_plugin: bool = False


@dataclass(slots=True)
class _RunState:
    run_id: str
    app_id: str
    app_name: str
    version: str
    source_url: str
    is_plugin: bool
    started_at: float
    temp_dir: Path
    result: str = 'running'
    finished: bool = False
    child_retry_exhausted: bool = False
    seq: int = 0
    screenshot_provider: Callable[[], Any] | None = None
    logs: list[str] = field(default_factory=list)
    fault_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _FaultSnapshot:
    """故障位置与截图在触发时确定，日志共享所属运行的列表，结束后只读。"""

    fault_id: str
    run_id: str
    app_id: str
    app_name: str
    version: str
    source_url: str
    is_plugin: bool
    occurred_at: str
    reason: str
    node: str
    cutoff_seq: int
    logs: list[str]
    exception_text: str
    screenshot: Future[tuple[Path, int, int]] | None
    run_temp_dir: Path | None
    warnings: list[str] = field(default_factory=list)
    source_exception: BaseException | None = field(default=None, repr=False)


_runs: dict[str, _RunState] = {}
_run_tokens: dict[str, tuple[int, Token]] = {}
_faults: dict[str, FaultRecord] = {}
_fault_order: list[str] = []
_snapshots: dict[str, _FaultSnapshot] = {}
_pack_futures: dict[str, Future] = {}


_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r'(?i)\b(authorization|proxy-authorization)\b\s*[:=]\s*'
            r'(?:bearer\s+)?[^\s,;]+'
        ),
        r'\1: ***',
    ),
    (
        re.compile(
            r'(?i)\b(token|access_token|corpsecret|password|passwd|secret|api[_-]?key|access[_-]?key|'
            r'cookie|session[_-]?id)\b\s*([:=])\s*[^\s,;]+'
        ),
        r'\1\2***',
    ),
    (re.compile(r'(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+'), r'\1 ***'),
    (
        re.compile(
            r'(?i)(https?://[^\s?#]+[?&](?:token|key|api_key|password)=)[^&\s]+'
        ),
        r'\1***',
    ),
)

_GITHUB_REPO_RE = re.compile(
    r'^https://github\.com/'
    r'([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)/'
    r'([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/?#].*)?$',
    re.IGNORECASE,
)


# ---------------------- 路径与脱敏 ----------------------


def get_fault_root_dir() -> Path:
    """故障归档根目录（工作目录下 .log/faults）。"""
    path = Path(os_utils.get_work_dir()) / '.log' / 'faults'
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_fault_temp_root_dir() -> Path:
    """临时材料根目录（工作目录下 .log/faults/.tmp）。"""
    path = get_fault_root_dir() / '.tmp'
    path.mkdir(parents=True, exist_ok=True)
    return path


def _archive_dir() -> Path:
    path = get_fault_root_dir() / 'archives'
    path.mkdir(parents=True, exist_ok=True)
    return path


def _material_dir(fault_id: str) -> Path:
    path = get_fault_temp_root_dir() / fault_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _run_temp_dir(run_id: str) -> Path:
    path = get_fault_temp_root_dir() / 'runs' / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_run_temp_dir(run_id: str) -> Path | None:
    """测试与排查用：查看某次运行的隔离临时目录。"""
    with _lock:
        run = _runs.get(run_id)
    return run.temp_dir if run is not None else None


def get_fault_material_dir(fault_id: str) -> Path | None:
    """测试与排查用：查看某条故障的冻结材料目录。"""
    with _lock:
        if fault_id not in _snapshots:
            return None
    return _material_dir(fault_id)


def sanitize_text(text: str) -> str:
    """在采集源脱敏凭据；打包前所有文本都经过这里。"""
    if not text:
        return ''
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


# ---------------------- 运行边界 ----------------------


def _next_run_id() -> str:
    global _run_seq
    _run_seq += 1
    return f'{_PROCESS_START}-run{_run_seq:03d}'


def _next_fault_id() -> str:
    global _fault_seq
    _fault_seq += 1
    stamp = datetime.now().strftime('%Y%m%d%H%M%S')
    return f'{stamp}_{_fault_seq:03d}_{uuid.uuid4().hex[:6]}'


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _builtin_version() -> str:
    """内置应用与系统错误使用的版本，读不到时为空串。"""
    try:
        from one_dragon.version import __version__

        if __version__ and __version__ != 'v0.0.0':
            return __version__
    except Exception:
        pass
    try:
        pyproject = Path(os_utils.get_work_dir()) / 'pyproject.toml'
        if pyproject.is_file():
            for line in pyproject.read_text(encoding='utf-8').splitlines():
                if line.strip().startswith('version ='):
                    return line.split('=', 1)[1].strip().strip('\'"')
    except Exception:
        pass
    try:
        from one_dragon.version import __version__

        return __version__
    except Exception:
        return ''


def _verified_repo_url(homepage: str) -> str:
    """校验插件 homepage 是否是 GitHub 仓库并归一化为仓库根地址。

    前端按仓库根拼 `/issues`，所以这里不返回 issue 地址本身。
    """
    if not homepage:
        return ''
    match = _GITHUB_REPO_RE.match(homepage.strip())
    if match is None:
        return ''
    owner, repo = match.group(1), match.group(2)
    if repo in ('.', '..'):
        return ''
    return f'https://github.com/{owner}/{repo}'


def begin_application_run(
    ctx: Any,
    app_id: str,
    app_name: str = '',
) -> str:
    """从应用上下文解析维护者信息并开始一次运行。

    内置应用指向主仓；第三方插件只接受校验过的 GitHub 仓库；
    来源未知时 source_url 留空，不冒充主仓。
    """
    info: Any = None
    try:
        factory_manager = getattr(ctx, 'factory_manager', None)
        if factory_manager is not None:
            info = factory_manager.get_plugin_info(app_id)
    except Exception:
        info = None

    if info is not None:
        name = getattr(info, 'app_name', '') or app_name or app_id
        source = getattr(info, 'source', None)
        source_value = getattr(source, 'value', str(source or ''))
        is_plugin = bool(getattr(info, 'is_third_party', False))
        if source_value == 'builtin':
            version = _builtin_version()
            source_url = _MAIN_REPO_URL
        elif is_plugin:
            version = getattr(info, 'version', '') or ''
            source_url = _verified_repo_url(getattr(info, 'homepage', '') or '')
        else:
            version = getattr(info, 'version', '') or _builtin_version()
            source_url = ''
    else:
        name = app_name or app_id
        is_plugin = False
        version = _builtin_version()
        source_url = ''

    def capture_error_screen() -> Any:
        # 独立截图不改变业务截图历史，使用控制器既有的 UID 遮罩。
        controller = ctx.controller
        screen = controller.get_screenshot(independent=True)
        return controller.fill_uid_black(screen) if screen is not None else None

    return begin_run(
        screenshot_provider=capture_error_screen,
        app_id=app_id,
        app_name=name,
        version=version,
        source_url=source_url,
        is_plugin=is_plugin,
    )


def begin_run(
    app_id: str,
    app_name: str = '',
    version: str = '',
    source_url: str = '',
    is_plugin: bool = False,
    screenshot_provider: Callable[[], Any] | None = None,
) -> str:
    """开始一次应用执行并返回 run_id；重跑新建。"""
    run_id = _next_run_id()
    temp_dir = _run_temp_dir(run_id)
    state = _RunState(
        run_id=run_id,
        app_id=app_id,
        app_name=app_name or app_id,
        version=version,
        source_url=source_url,
        is_plugin=bool(is_plugin),
        started_at=time.time(),
        screenshot_provider=screenshot_provider,
        temp_dir=temp_dir,
    )
    with _lock:
        _runs[run_id] = state
    token = _context_run_id.set(run_id)
    with _lock:
        _run_tokens[run_id] = (threading.get_ident(), token)
    return run_id


def current_fault_id() -> str | None:
    """仅查询当前执行链已记录的最后一次错误，供上层失败汇总去重。"""
    last = _last_fault.get()
    return last[1] if last and last[0] == current_run_id() else None


def current_run_id() -> str | None:
    """当前线程绑定的运行标识；独立线程未绑定时返回 None。"""
    return _context_run_id.get()


@contextmanager
def bind_run_context(run_id: str) -> Iterator[None]:
    """把当前线程临时绑定到指定运行，供线程池包装或测试使用。"""
    token = _context_run_id.set(run_id)
    try:
        yield
    finally:
        _context_run_id.reset(token)


def mark_child_retry_exhausted() -> None:
    """异常轮次可能只写警告，因此直接从重试判定处接收信号。"""
    with _lock:
        run = _runs.get(current_run_id() or '')
        if run is not None and not run.finished:
            run.child_retry_exhausted = True


def end_run(run_id: str, run_result: str, *, stopped_by_user: bool = False) -> None:
    """应用失败或子操作重试超限后用户停止时，才发布一次反馈。"""
    if run_result not in _FINAL_RUN_RESULTS:
        raise ValueError(
            f'end_run 的 run_result 只能是 {_FINAL_RUN_RESULTS}，收到 {run_result!r}'
        )
    with _lock:
        run = _runs.get(run_id)
        if run is None or run.finished:
            return
        publish = run_result == 'fail' or (
            run_result == 'stopped' and stopped_by_user and run.child_retry_exhausted
        )
        if publish and not run.fault_ids:
            reason = '应用执行失败' if run_result == 'fail' else '子操作重试超限后手动停止'
            fallback = _record_fault_internal(reason, '', run_id, '', None)
            # 兜底没有原始现场，不在运行结束时补拍。
            _snapshots[fallback].screenshot = None
        run.result = run_result
        run.finished = True
        for fault_id in run.fault_ids:
            if not publish:
                _snapshots.pop(fault_id, None)
                _faults.pop(fault_id, None)
                continue
            record = _faults.get(fault_id)
            if record is not None:
                record.run_result = run_result
        if publish:
            _fault_order.append(run.fault_ids[0])
            _submit_archive_locked(tuple(run.fault_ids))
        token_info = _run_tokens.get(run_id)

    # 恢复嵌套 run 的父级上下文；token 只能由创建线程 reset
    if token_info is not None:
        if token_info[0] == threading.get_ident():
            with suppress(ValueError):
                _context_run_id.reset(token_info[1])
        with _lock:
            _run_tokens.pop(run_id, None)

    if not publish:
        _cleanup_run(run_id)


# ---------------------- 日志采集 ----------------------


def on_log_record(record: logging.LogRecord) -> None:
    """由 logging handler 调用；任何异常都不能影响业务日志。"""
    with suppress(Exception):
        fault_id = _capture_log_record(record)
        if fault_id:
            _capture_fault_screen(fault_id)


def _capture_log_record(record: logging.LogRecord) -> str | None:
    name = record.name or ''
    if name.startswith('one_dragon.base.debug.fault_records') or name == 'OneDragon.FaultRecord':
        return
    run_id = current_run_id()
    if run_id is None:
        return

    # 错误行与异常栈必须在同一个锁内写入并冻结故障，避免 end_run 清理插队丢记录
    with _lock:
        run = _runs.get(run_id)
        if run is None or run.finished:
            return
        run.seq += 1
        seq = run.seq
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        message = sanitize_text(message)
        exc_text = ''
        if record.exc_info and record.exc_info[0] is not None:
            try:
                exc_text = sanitize_text(''.join(traceback.format_exception(*record.exc_info)))
            except Exception:
                exc_text = ''
        elif record.exc_text:
            exc_text = sanitize_text(str(record.exc_text))
        ts = datetime.fromtimestamp(record.created).astimezone().isoformat(
            timespec='milliseconds'
        )
        line = f'[{seq:06d}] [{ts}] [{record.levelname}] [{name}] {message}'
        if record.stack_info:
            line += '\n' + sanitize_text(str(record.stack_info))
        if exc_text:
            line += '\n' + exc_text
        run.logs.append(line)
        levelno = record.levelno
        exc_value = (
            record.exc_info[1]
            if record.exc_info and record.exc_info[0] is not None
            else None
        )
        if levelno >= logging.ERROR and not getattr(record, 'fault_summary', False):
            return _record_fault_internal(
                reason=message,
                node=sanitize_text(str(getattr(record, 'fault_node', ''))),
                run_id=run_id,
                exception_text=exc_text or None,
                exc_value=exc_value,
                from_log=True,
            )


def _capture_fault_screen(fault_id: str) -> None:
    """锁外立即取图，避免截图驱动写入的日志再次触发故障。"""
    with _lock:
        snapshot = _snapshots.get(fault_id)
        if snapshot is None or snapshot.screenshot is None:
            return
        target = snapshot.screenshot
        if target.done() or target.running() or not target.set_running_or_notify_cancel():
            return
        run = _runs[snapshot.run_id]
        provider = run.screenshot_provider
        path = run.temp_dir / f'{fault_id}.png'
    token = _context_run_id.set(None)
    try:
        image = provider() if provider is not None else None
        if image is None:
            raise RuntimeError('现场截图不可用')
        # 运行目录只在开始时创建，迟到的截图不能重建已丢弃的运行。
        width, height = _save_screen(image, path)
        target.set_result((path, width, height))
    except Exception as exc:
        target.set_exception(RuntimeError(sanitize_text(str(exc))))
    finally:
        _context_run_id.reset(token)
        with _lock:
            discarded = fault_id not in _snapshots
        if discarded:
            # Windows 写文件期间可能阻止目录清理，关闭句柄后再回收。
            with suppress(OSError):
                path.unlink(missing_ok=True)
                path.parent.rmdir()


# ---------------------- 故障冻结与打包 ----------------------


def record_fault(
    reason: str,
    node: str = '',
    run_id: str | None = None,
    exception_text: str | None = None,
) -> str:
    """登记一次故障，应用结束时统一打包，返回 fault_id；找不到归属运行返回空串。

    在 except 块内调用时会自动附带当前异常栈并用异常对象去重，
    同一次异常经日志入口与显式入口只生成一条记录。
    """
    exc_value = None
    exc_info = sys.exc_info()
    if exc_info[0] is not None:
        exc_value = exc_info[1]
        if exception_text is None:
            exception_text = ''.join(traceback.format_exception(*exc_info))
    fault_id = _record_fault_internal(
        reason=reason,
        node=node,
        run_id=run_id,
        exception_text=exception_text,
        exc_value=exc_value,
    )
    _capture_fault_screen(fault_id)
    return fault_id


def _record_fault_internal(
    reason: str,
    node: str,
    run_id: str | None,
    exception_text: str | None,
    exc_value: BaseException | None,
    from_log: bool = False,
) -> str:
    resolved_run_id = run_id if run_id is not None else current_run_id()
    reason = sanitize_text(reason or '未提供原因')
    node = node or ''
    exception_safe = sanitize_text(exception_text) if exception_text else ''

    with _lock:
        run = _runs.get(resolved_run_id) if resolved_run_id else None
        if run is None:
            # 启动阶段等无归属错误单列为系统错误，不混入任何应用包
            if resolved_run_id is not None:
                return ''
            return _register_system_fault_locked(reason, node, exception_safe)

        if exc_value is not None:
            for existing_id in run.fault_ids:
                existing = _snapshots.get(existing_id)
                if existing is not None and existing.source_exception is exc_value:
                    # 同一次异常的显式与日志入口合并；顺带补上缺失的节点名
                    if node and not existing.node:
                        existing.node = node
                        record = _faults.get(existing_id)
                        if record is not None and not record.node:
                            record.node = node
                    return existing_id

        if run.finished:
            return ''

        # 显式入口（异常/卡死/失败兜底）在冻结前补写触发行与栈，保证归档日志完整
        if not from_log:
            run.seq += 1
            trigger_seq = run.seq
            trigger_line = (
                f'[{trigger_seq:06d}] [{_now_iso()}] [ERROR] [FaultRecord] '
                f'触发故障: {reason}'
            )
            if exception_safe:
                trigger_line += '\n' + exception_safe
            run.logs.append(trigger_line)

        cutoff_seq = run.seq
        fault_id = _next_fault_id()
        occurred_at = _now_iso()
        record = FaultRecord(
            fault_id=fault_id,
            run_id=run.run_id,
            app_id=run.app_id,
            app_name=run.app_name,
            version=run.version,
            source_url=run.source_url,
            occurred_at=occurred_at,
            reason=reason,
            node=node,
            state='collecting',
            archive_path='',
            run_result=run.result,
            is_plugin=run.is_plugin,
        )
        snapshot = _FaultSnapshot(
            fault_id=fault_id,
            run_id=run.run_id,
            app_id=run.app_id,
            app_name=run.app_name,
            version=run.version,
            source_url=run.source_url,
            is_plugin=run.is_plugin,
            occurred_at=occurred_at,
            reason=reason,
            node=node,
            cutoff_seq=cutoff_seq,
            logs=run.logs,
            exception_text=exception_safe,
            screenshot=Future() if run.screenshot_provider is not None else None,
            run_temp_dir=run.temp_dir,
            warnings=list(run.warnings),
            source_exception=exc_value,
        )
        _faults[fault_id] = record
        _snapshots[fault_id] = snapshot
        run.fault_ids.append(fault_id)
        if current_run_id() == run.run_id:
            _last_fault.set((run.run_id, fault_id))
    return fault_id


def record_system_fault(reason: str, node: str = '') -> str:
    """登记无应用归属的启动失败，单列为系统错误，不混入任何应用包。

    只在确实没有当前 run 上下文的启动失败位置调用（如等待初始化超时、
    应用未注册、控制器启动失败、创建应用异常）。
    """
    exception_text = ''
    exc_info = sys.exc_info()
    if exc_info[0] is not None:
        exception_text = ''.join(traceback.format_exception(*exc_info))
    reason_safe = sanitize_text(reason or '启动失败')
    exception_safe = sanitize_text(exception_text) if exception_text else ''
    with _lock:
        return _register_system_fault_locked(
            reason_safe,
            node or '',
            exception_safe,
        )


def record_fault_if_none(
    reason: str,
    node: str = '',
    run_id: str | None = None,
) -> str:
    """运行内还没有任何故障时才登记一条，返回故障 id。

    应用最终失败等路径用它兜底：已有异常或错误日志触发过故障时不重复生成。
    """
    resolved_run_id = run_id if run_id is not None else current_run_id()
    with _lock:
        run = _runs.get(resolved_run_id) if resolved_run_id else None
        if run is None:
            return ''
        if run.fault_ids:
            return run.fault_ids[0]
    return record_fault(reason=reason, node=node, run_id=resolved_run_id)


def _register_system_fault_locked(
    reason: str,
    node: str,
    exception_text: str,
) -> str:
    fault_id = _next_fault_id()
    occurred_at = _now_iso()
    record = FaultRecord(
        fault_id=fault_id,
        run_id='',
        app_id='',
        app_name='系统',
        version=_builtin_version(),
        source_url='',
        occurred_at=occurred_at,
        reason=reason,
        node=node,
        state=STATE_PACKING,
        archive_path='',
        run_result='fail',
        is_plugin=False,
    )
    trigger_line = (
        f'[000001] [{occurred_at}] [ERROR] [FaultRecord] 系统启动失败: {reason}'
    )
    if exception_text:
        trigger_line += '\n' + exception_text
    snapshot = _FaultSnapshot(
        fault_id=fault_id,
        run_id='',
        app_id='',
        app_name='系统',
        version=record.version,
        source_url='',
        is_plugin=False,
        occurred_at=occurred_at,
        reason=reason,
        node=node,
        cutoff_seq=1,
        logs=[trigger_line],
        exception_text=exception_text,
        screenshot=None,
        run_temp_dir=None,
    )
    _faults[fault_id] = record
    _fault_order.append(fault_id)
    _snapshots[fault_id] = snapshot
    _submit_archive_locked((fault_id,))
    return fault_id


def report_stall(run_id: str, node: str, reason: str) -> bool:
    """只按故障登记的实际结果报告成功，已结束的运行不再留证。"""
    return bool(run_id and record_fault(reason or '检测到卡死', node=node, run_id=run_id))


def _submit_archive_locked(ids: tuple[str, ...]) -> None:
    """同一次运行只调度一个任务，每个事件 ID 都能等到同一份结果。"""
    for fid in ids:
        _faults[fid].state = STATE_PACKING
    future = _pack_executor.submit(_pack_fault, ids)
    for fid in ids:
        _pack_futures[fid] = future


def _save_screen(image: Any, path: Path) -> tuple[int, int]:
    """将已遮罩的 RGB(A) 现场保存为 PNG，避免运行期间累计原始像素。"""
    import cv2

    if image.ndim == 3:
        color = cv2.COLOR_RGBA2BGRA if image.shape[2] == 4 else cv2.COLOR_RGB2BGR
        image = cv2.cvtColor(image, color)
    ok, encoded = cv2.imencode('.png', image)
    if not ok:
        raise RuntimeError('现场截图编码失败')
    path.write_bytes(encoded.tobytes())
    return image.shape[1], image.shape[0]


def _pack_fault(ids: tuple[str, ...]) -> None:
    fault_id = ids[0]
    try:
        with _lock:
            events = [_snapshots[fid] for fid in ids]
            run_result = _faults[fault_id].run_result
        snapshot = events[0]
        material_dir = _material_dir(fault_id)
        material_dir.mkdir(parents=True, exist_ok=True)
        missing: list[dict[str, str]] = []
        frame_index: list[dict[str, Any]] = []
        images: dict[str, Path] = {}
        errors: list[dict[str, Any]] = []
        for index, event in enumerate(events, start=1):
            frame_id = 'error' if index == 1 else f'error_{index:03d}'
            errors.append({
                'fault_id': event.fault_id, 'occurred_at': event.occurred_at,
                'node': event.node, 'reason': event.reason, 'log_seq': event.cutoff_seq,
                'frame_id': frame_id if event.screenshot is not None else None,
            })
            if event.screenshot is None:
                continue
            try:
                filename = f'images/{frame_id}.png'
                path, width, height = event.screenshot.result(timeout=_FRAME_WAIT_SECONDS)
                if not path.is_file():
                    raise FileNotFoundError('现场截图文件丢失')
                images[filename] = path
                frame_index.append({'frame_id': frame_id, 'file': filename, 'missing': False,
                                    'width': width, 'height': height})
            except Exception as exc:
                error = sanitize_text(f'{type(exc).__name__}: {exc}')
                missing.append({'frame_id': frame_id, 'error': error})
                frame_index.append({'frame_id': frame_id, 'missing': True, 'error': error})

        occurred_dt = _parse_local_stamp(snapshot.occurred_at)
        summary: dict[str, Any] = {
            'schema': 2,
            'run_result': run_result,
            'errors': errors,
            'fault': {
                'fault_id': snapshot.fault_id,
                'run_id': snapshot.run_id,
                'app_id': snapshot.app_id,
                'app_name': snapshot.app_name,
                'version': snapshot.version,
                'source_url': snapshot.source_url,
                'is_plugin': snapshot.is_plugin,
                'occurred_at': snapshot.occurred_at,
                'reason': snapshot.reason,
                'node': snapshot.node,
            },
            'log_cutoff_seq': len(snapshot.logs),
            'log_line_count': len(snapshot.logs),
            'frames': frame_index,
            'missing_frames': missing,
            'complete': len(missing) == 0,
            'warnings': list(snapshot.warnings),
        }

        summary_path = material_dir / 'summary.json'
        log_path = material_dir / 'app_log.txt'
        exception_path = material_dir / 'exception.txt'
        frames_path = material_dir / 'frames.json'

        summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8'
        )
        log_path.write_text('\n'.join(snapshot.logs), encoding='utf-8')
        exception_path.write_text(
            '\n\n'.join(f'[{e.fault_id}] {e.reason}\n{e.exception_text or "无异常栈"}' for e in events),
            encoding='utf-8',
        )
        frames_path.write_text(
            json.dumps(frame_index, ensure_ascii=False, indent=2), encoding='utf-8'
        )

        safe_app = re.sub(r'[^A-Za-z0-9_.-]', '_', snapshot.app_id or 'system')[:40]
        if not safe_app:
            safe_app = 'system'
        archive_name = (
            f'{occurred_dt.strftime("%Y%m%d_%H%M%S")}_{safe_app}_{snapshot.fault_id}.zip'
        )
        part_path = material_dir / f'{archive_name}.part'
        final_path = _archive_dir() / archive_name

        missing_path = material_dir / 'MISSING_FRAMES.txt'
        if missing:
            missing_path.write_text(
                '\n'.join(f'{item["frame_id"]}: {item["error"]}' for item in missing),
                encoding='utf-8',
            )

        with zipfile.ZipFile(part_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.write(summary_path, 'summary.json')
            zf.write(log_path, 'app_log.txt')
            zf.write(exception_path, 'exception.txt')
            zf.write(frames_path, 'frames.json')
            if missing:
                zf.write(missing_path, 'MISSING_FRAMES.txt')
            # PNG 已压缩，ZIP 再压缩只耗 CPU；文本条目仍按默认 DEFLATED
            for filename, png in images.items():
                zf.write(png, filename, compress_type=zipfile.ZIP_STORED)

        with zipfile.ZipFile(part_path) as zf:
            bad_name = zf.testzip()
            names = set(zf.namelist())
        if not images.keys() <= names:
            raise ValueError('ZIP 缺少现场截图')
        if bad_name is not None:
            raise ValueError(f'ZIP 校验失败: {bad_name}')
        for required in ('summary.json', 'app_log.txt', 'exception.txt', 'frames.json'):
            if required not in names:
                raise ValueError(f'ZIP 缺少必需条目: {required}')

        final_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(part_path), str(final_path))

        with _lock:
            for fid in ids:
                record = _faults[fid]
                record.state = STATE_FAILED if missing else STATE_READY
                record.archive_path = str(final_path)
                _snapshots.pop(fid, None)
        try:
            _prune_app_archives(snapshot.app_id)
        except Exception:
            _diag_logger.warning('清理历史故障归档失败 app_id=%s', snapshot.app_id, exc_info=True)
        shutil.rmtree(material_dir, ignore_errors=True)
        if snapshot.run_id:
            _cleanup_run(snapshot.run_id)
    except Exception as exc:
        with _lock:
            for fid in ids:
                _faults[fid].state = STATE_FAILED
        _mark_pack_failed(fault_id, exc)


def _mark_pack_failed(fault_id: str, exc: BaseException) -> None:
    error_text = sanitize_text(f'{type(exc).__name__}: {exc}')
    with _lock:
        record = _faults.get(fault_id)
        if record is not None:
            record.state = STATE_FAILED
    try:
        material_dir = _material_dir(fault_id)
        material_dir.mkdir(parents=True, exist_ok=True)
        (material_dir / 'pack_error.txt').write_text(error_text, encoding='utf-8')
    except Exception:
        pass
    with suppress(Exception):
        _diag_logger.warning('故障归档失败 fault_id=%s: %s', fault_id, error_text)


def retry_fault(fault_id: str) -> bool:
    """对失败的故障重试打包；冻结材料仍在时可用。"""
    with _lock:
        record = _faults.get(fault_id)
        snapshot = _snapshots.get(fault_id)
        if record is None or snapshot is None:
            return False
        if record.state != STATE_FAILED:
            return False
        run = _runs.get(snapshot.run_id)
        _submit_archive_locked(tuple(run.fault_ids) if run is not None else (fault_id,))
    return True


def _cleanup_run(run_id: str) -> None:
    """仅在无需归档或整包已发布时释放运行数据，失败时保留原始现场。"""
    with _lock:
        run = _runs.pop(run_id, None)
    if run is None:
        return
    shutil.rmtree(run.temp_dir, ignore_errors=True)
    with suppress(OSError):
        run.temp_dir.parent.rmdir()
    with _lock:
        for fid in run.fault_ids:
            _pack_futures.pop(fid, None)


def _parse_local_stamp(iso_text: str) -> datetime:
    try:
        return datetime.fromisoformat(iso_text).astimezone()
    except Exception:
        return datetime.now()


# ---------------------- 查询与等待 ----------------------


def _prune_archives(archives: dict[Path, FaultRecord]) -> None:
    """每个应用只保留最近 3 份归档，按发生时间与故障 ID 取最新记录。"""
    by_app: dict[str, list[tuple[str, str, Path]]] = {}
    for path, record in archives.items():
        by_app.setdefault(record.app_id, []).append((record.occurred_at, record.fault_id, path))
    for items in by_app.values():
        items.sort(key=lambda item: (item[0], item[1]), reverse=True)
        for _, _, path in items[_MAX_ARCHIVES_PER_APP:]:
            with suppress(OSError):
                path.unlink()


def _read_archive_summary(path: Path) -> FaultRecord:
    """只读取摘要。历史包冻结于出错时，不能推断之后的任务结果。"""
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo('summary.json')
        if info.file_size > 1024 * 1024:
            raise ValueError('反馈摘要过大')
        summary = json.loads(archive.read(info))
    if not isinstance(summary, dict) or not isinstance(summary.get('fault'), dict):
        raise ValueError('反馈摘要格式错误')
    fault = summary['fault']

    def text(key: str) -> str:
        value = fault.get(key)
        return value if isinstance(value, str) else ''

    if not text('fault_id') or not text('occurred_at'):
        raise ValueError('反馈摘要缺少标识或时间')
    return FaultRecord(
        fault_id=text('fault_id'), run_id=text('run_id'), app_id=text('app_id'),
        app_name=text('app_name'), version=text('version'),
        source_url=_verified_repo_url(text('source_url')), is_plugin=fault.get('is_plugin') is True,
        occurred_at=text('occurred_at'), reason=text('reason'), node=text('node'),
        state=STATE_FAILED if summary.get('missing_frames') else STATE_READY,
        archive_path=str(path), run_result=summary.get('run_result') if summary.get('run_result') in _FINAL_RUN_RESULTS else '',
    )


def _prune_app_archives(app_id: str) -> None:
    """按应用重新扫描归档目录并执行保留上限，供新包发布后立即生效。"""
    archives: dict[Path, FaultRecord] = {}
    for path in _archive_dir().glob('*.zip'):
        try:
            record = _read_archive_summary(path)
        except Exception:
            continue
        if record.app_id == app_id:
            archives[path] = record
    _prune_archives(archives)


class FeedbackHistory:
    """缓存仅供反馈弹窗使用。每次按目录重建可见集合，清理 ZIP 后不保留旧条目。"""

    def __init__(self) -> None:
        self._cache: dict[Path, tuple[int, int, FaultRecord]] = {}

    def merge(self, current: list[FaultRecord]) -> list[FaultRecord]:
        loaded: dict[Path, FaultRecord] = {}
        cache: dict[Path, tuple[int, int, FaultRecord]] = {}
        for path in _archive_dir().glob('*.zip'):
            try:
                stat = path.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                cached = self._cache.get(path)
                record = cached[2] if cached and cached[:2] == stamp else _read_archive_summary(path)
            except Exception:
                # 单个包损坏或在扫描中被移走，不应遮住其余报告。
                continue
            cache[path] = (*stamp, record)
            loaded[path] = record
        _prune_archives(loaded)
        self._cache = {path: value for path, value in cache.items() if path.is_file()}
        records = {record.fault_id: record for _, _, record in self._cache.values()}
        for live in current:
            if not live.archive_path or Path(live.archive_path).is_file():
                records[live.fault_id] = live
        return sorted(records.values(), key=lambda r: (r.occurred_at, r.fault_id))


def list_faults() -> list[FaultRecord]:
    """返回本进程每次有错运行的首条记录和独立系统故障。"""
    with _lock:
        return [replace(_faults[fid]) for fid in _fault_order if fid in _faults]


def get_fault(fault_id: str) -> FaultRecord | None:
    """按 fault_id 取单条故障快照；不存在返回 None。"""
    with _lock:
        record = _faults.get(fault_id)
        return replace(record) if record is not None else None


def wait_for_fault(fault_id: str, timeout: float = _PACK_TIMEOUT_SECONDS) -> FaultRecord:
    """等待某条故障打包结束并返回最新记录；超时抛出 TimeoutError。"""
    with _lock:
        future = _pack_futures.get(fault_id)
    if future is not None:
        future.result(timeout=timeout)
    record = get_fault(fault_id)
    if record is None:
        raise KeyError(f'未找到故障记录 {fault_id}')
    return record


def wait_for_all_faults(timeout: float = _PACK_TIMEOUT_SECONDS) -> list[FaultRecord]:
    """等待当前所有故障打包结束并返回快照列表。"""
    with _lock:
        futures = list(_pack_futures.items())
    for _, future in futures:
        try:
            future.result(timeout=timeout)
        except TimeoutError:
            raise
        except Exception:
            pass
    return list_faults()
