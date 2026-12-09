import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from one_dragon.launcher.runtime_launcher_bootstrap import runtime_layout

SourceMode = runtime_layout.RuntimeMode


def get_source_mode() -> SourceMode:
    """返回当前进程使用外部源码还是内置恢复源码。"""
    mode = os.environ.get(
        runtime_layout.RUNTIME_MODE_ENV,
        runtime_layout.RUNTIME_MODE_EXTERNAL,
    )
    if mode == runtime_layout.RUNTIME_MODE_RECOVERY:
        return runtime_layout.RUNTIME_MODE_RECOVERY
    return runtime_layout.RUNTIME_MODE_EXTERNAL


def is_recovery_mode() -> bool:
    """当前进程是否处于内置源码恢复模式。"""
    return get_source_mode() == runtime_layout.RUNTIME_MODE_RECOVERY


@dataclass(frozen=True, slots=True)
class SourceSyncFailure:
    """本次启动源码同步失败、但继续使用现有源码时由启动内核传来的信息。"""

    stage: str
    reason: str
    target: str


def get_source_sync_failure() -> SourceSyncFailure | None:
    """返回本次启动的源码同步失败信息；源码方式运行或同步成功时返回 None。"""
    raw = os.environ.get(runtime_layout.SOURCE_SYNC_FAILURE_ENV, '').strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return SourceSyncFailure(
        stage=str(data.get('stage') or ''),
        reason=str(data.get('reason') or ''),
        target=str(data.get('target') or ''),
    )


def start_recovery_mode() -> None:
    """以恢复模式重新拉起当前集成启动器，方式与启动内核拉起恢复进程一致。"""
    executable = Path(sys.executable)
    env = os.environ.copy()
    # 独立拉起自身时必须重置 PyInstaller 环境并清除本次启动的源码状态。
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    for key in (
        runtime_layout.SOURCE_ROOT_ENV,
        runtime_layout.RUNTIME_MODE_ENV,
        runtime_layout.SOURCE_SYNC_FAILURE_ENV,
    ):
        env.pop(key, None)
    subprocess.Popen(
        [str(executable), runtime_layout.RECOVERY_ARGUMENT],
        cwd=executable.parent,
        env=env,
        close_fds=True,
    )
