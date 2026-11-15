import argparse
import sys

import pyuac

from one_dragon.launcher import launch_options
from one_dragon.launcher.launcher_base import LauncherBase


class ExeLauncher(LauncherBase):
    """EXE启动器基类"""

    def __init__(self, description: str, version: str):
        LauncherBase.__init__(self, description)
        self.version = version

    def add_custom_arguments(self, parser: argparse.ArgumentParser) -> None:
        """添加自定义参数"""
        launch_options.add_launcher_arguments(parser)

    def show_version(self) -> None:
        """显示版本信息"""
        launch_options.print_version(self.description, self.version)
        sys.exit(0)

    def build_launch_args(self, args) -> list[str]:
        """构建启动参数列表"""
        return launch_options.build_launch_args(args)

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

        if not args.onedragon and launch_options.has_onedragon_only_arguments(args):
            print(launch_options.ONEDRAGON_ONLY_ERROR)
            sys.exit(1)

        if not pyuac.isUserAdmin():
            pyuac.runAsAdmin(sys.argv, wait=False)
            sys.exit(0)
        else:
            if args.onedragon:
                launch_args = self.build_launch_args(args)
                self.run_onedragon_mode(launch_args)
            else:
                self.run_gui_mode()
