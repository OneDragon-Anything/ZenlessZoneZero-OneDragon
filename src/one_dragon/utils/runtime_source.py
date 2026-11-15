import os
from pathlib import Path

from one_dragon.launcher.runtime_launcher_bootstrap import runtime_layout
from one_dragon.utils import os_utils

SourceMode = runtime_layout.RuntimeMode


def get_source_root() -> Path:
    """返回当前进程唯一启用的业务源码根目录。"""
    configured = os.environ.get(runtime_layout.SOURCE_ROOT_ENV, '').strip()
    if configured:
        return Path(configured).resolve()
    return (
        Path(os_utils.get_work_dir()) / runtime_layout.EXTERNAL_SOURCE_DIR
    ).resolve()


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
