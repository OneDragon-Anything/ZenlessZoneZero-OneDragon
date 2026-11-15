"""绝区零集成启动器恢复模式入口，只提供项目信息，窗口由公共恢复宿主管理。"""

import os

from one_dragon.launcher.runtime_launcher_bootstrap import runtime_layout
from one_dragon.utils.app_utils import start_one_dragon
from one_dragon.version import __version__
from one_dragon_qt.windows.recovery_window import run_recovery_app
from zzz_od.context.recovery_context import RecoveryContext


def main(launcher_version: str) -> int:
    """启动恢复窗口，返回 Qt 事件循环退出码。"""
    return run_recovery_app(
        ctx=RecoveryContext(),
        application_name='绝区零 一条龙',
        launcher_version=launcher_version,
        restart_callback=lambda: start_one_dragon(restart=True),
    )


if __name__ == '__main__':
    os.environ.setdefault(
        runtime_layout.RUNTIME_MODE_ENV,
        runtime_layout.RUNTIME_MODE_RECOVERY,
    )
    raise SystemExit(main(__version__))
