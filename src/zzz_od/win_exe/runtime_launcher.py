from __future__ import annotations

import contextlib
import ctypes
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from one_dragon.launcher.console_utils import bootstrap_standard_streams
from one_dragon.launcher.runtime_launcher import RuntimeLauncher
from one_dragon.version import __version__

# detached 无控制台启动时 sys.stdout/stderr 为 None，先把标准流接好避免后续 print 崩
bootstrap_standard_streams()

if TYPE_CHECKING:
    from one_dragon.launcher.splash.renderer import SplashRendererFactory

# src/ 目录检查
_SRC_DIR = Path(sys.executable).parent / "src"
if not _SRC_DIR.is_dir():
    ctypes.windll.user32.MessageBoxW(
        None,
        f"缺少 src 目录：\n{_SRC_DIR}\n\n请重新解压完整的 WithRuntime 压缩包。",
        "OneDragon 集成启动器",
        0x10,  # MB_ICONERROR
    )
    sys.exit(1)


class ZLauncher(RuntimeLauncher):
    """绝区零启动器"""

    def __init__(self) -> None:
        RuntimeLauncher.__init__(self, "绝区零 一条龙 启动器", __version__)

    def get_splash_title(self) -> str:
        return "绝区零 一条龙"

    def create_splash_renderer_factory(self) -> SplashRendererFactory | None:
        # 业务渲染器从磁盘 src/ 动态加载；缺失或首跑尚未同步时安全回退到框架默认样式
        with contextlib.suppress(Exception):
            from zzz_od.win_exe.zzz_splash_renderer import ZzzSplashRenderer

            return ZzzSplashRenderer
        return None

    def _do_run_onedragon(self, launch_args: list[str]) -> None:
        from zzz_od.application.zzz_application_launcher import main
        main(launch_args)

    def _do_run_gui(self) -> None:
        from zzz_od.gui.app import main
        main()


if __name__ == '__main__':
    launcher = ZLauncher()
    launcher.run()
