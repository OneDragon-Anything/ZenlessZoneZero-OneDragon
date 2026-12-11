from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from one_dragon.devtools.std_stream_bootstrap import attach_console
from one_dragon.launcher.launcher_base import LauncherBase
from one_dragon.launcher.splash import console_utils

if TYPE_CHECKING:
    from one_dragon.launcher.splash.renderer import SplashRendererFactory


class ExeLauncher(LauncherBase):
    """EXE启动器基类"""

    def __init__(self, description: str, version: str):
        LauncherBase.__init__(self, description)
        self.version = version
        self.splash_enabled: bool = True
        self.attach_console: bool = False

    def add_custom_arguments(self, parser: argparse.ArgumentParser) -> None:
        """添加自定义参数"""
        parser.add_argument("-v", "--version", action="store_true", help="显示版本号")
        parser.add_argument("-o", "--onedragon", action="store_true", help="一条龙运行")
        parser.add_argument(
            "--console",
            "--no-splash",
            dest="console",
            action="store_true",
            help="仅使用命令行输出，不显示启动加载窗口",
        )

    def get_splash_title(self) -> str:
        """加载窗标题，具体游戏子类可覆写为品牌名。"""
        return self.description

    def create_splash_renderer_factory(self) -> SplashRendererFactory | None:
        """返回具体游戏的加载窗渲染器工厂；返回 None 时使用框架默认样式。"""
        return None

    def show_version(self) -> None:
        """显示版本信息"""
        # 版本号会被其他程序读取，固定 UTF-8 写出；不改控制台代码页。
        sys.stdout.reconfigure(encoding='utf-8')
        print(f"{self.description} {self.version}")
        sys.exit(0)

    def build_launch_args(self, args) -> list[str]:
        """构建启动参数列表"""
        launch_args = []
        if args.instance:
            launch_args.extend(["--instance", args.instance])
        if args.close_game:
            launch_args.append("--close-game")
        if args.shutdown:
            launch_args.extend(["--shutdown", str(args.shutdown)])
        if args.hibernate:
            launch_args.append("--hibernate")
        if args.sleep:
            launch_args.append("--sleep")

        return launch_args

    def run_onedragon_mode(self, launch_args) -> None:
        """运行一条龙模式，子类实现"""
        pass

    def run_gui_mode(self) -> None:
        """运行GUI模式，子类实现"""
        pass

    def main(self, args) -> None:
        """执行主要逻辑"""
        if args.version:
            self.show_version()

        # 窗口子系统的构建没有自带控制台，--onedragon / --console 这两条要看输出的
        # 路径得自己取一个，否则 show_console_window() 只会作用在零句柄上
        if (args.onedragon or args.console) and not console_utils.get_console_hwnd():
            attach_console()

        if not args.onedragon and (args.close_game or args.shutdown or args.hibernate or args.sleep or args.instance):
            console_utils.show_console_window()
            print("错误：参数 --close-game, --shutdown, --hibernate, --sleep, --instance 只能在指定 --onedragon 时使用")
            sys.exit(1)

        if not console_utils.is_user_admin():
            hide_elevated = not args.onedragon and not args.console
            if not console_utils.elevate_self(sys.argv, hide_window=hide_elevated):
                print("已取消管理员权限申请，启动中止")
                sys.exit(1)
            sys.exit(0)

        if args.onedragon:
            if console_utils.owns_console():
                console_utils.show_console_window()
            launch_args = self.build_launch_args(args)
            self.run_onedragon_mode(launch_args)
            return

        owns = console_utils.owns_console()
        inherited_console = console_utils.get_console_hwnd() != 0 and not owns
        self.attach_console = bool(args.console or inherited_console)
        self.splash_enabled = not args.console
        if not self.splash_enabled:
            if owns:
                console_utils.show_console_window()
        elif owns:
            console_utils.hide_console_window()

        self.run_gui_mode()
