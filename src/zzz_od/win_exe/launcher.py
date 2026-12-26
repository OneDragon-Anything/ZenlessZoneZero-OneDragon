from __future__ import annotations

from typing import TYPE_CHECKING

from one_dragon.launcher.console_utils import bootstrap_standard_streams
from one_dragon.launcher.exe_launcher import ExeLauncher
from one_dragon.version import __version__

# detached 无控制台启动时 sys.stdout/stderr 为 None，先把标准流接好避免后续 print 崩
bootstrap_standard_streams()

if TYPE_CHECKING:
    from one_dragon.launcher.splash.renderer import SplashRendererFactory


class ZLauncher(ExeLauncher):
    """绝区零启动器"""

    def __init__(self) -> None:
        ExeLauncher.__init__(self, "绝区零 一条龙 启动器", __version__)

    def get_splash_title(self) -> str:
        return "绝区零 一条龙"

    def create_splash_renderer_factory(self) -> SplashRendererFactory | None:
        from zzz_od.win_exe.zzz_splash_renderer import ZzzSplashRenderer

        return ZzzSplashRenderer

    def run_onedragon_mode(self, launch_args: list[str]) -> None:
        from one_dragon.devtools import python_launcher

        python_launcher.run_python(
            ["zzz_od", "application", "zzz_application_launcher"],
            no_windows=False,
            args=launch_args,
            piped=True,
        )

    def run_gui_mode(self) -> None:
        from one_dragon.devtools import python_launcher

        python_launcher.run_python(
            ["zzz_od", "gui", "app"],
            no_windows=True,
            show_splash=self.splash_enabled,
            attach_console=self.attach_console,
            splash_title=self.get_splash_title(),
            splash_renderer_factory=self.create_splash_renderer_factory(),
        )


if __name__ == '__main__':
    launcher = ZLauncher()
    launcher.run()
