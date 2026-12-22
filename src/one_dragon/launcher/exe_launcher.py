import argparse
import sys

import pyuac

from one_dragon.launcher.launcher_base import LauncherBase


class ExeLauncher(LauncherBase):
    """EXE启动器基类"""

    def __init__(self, description: str, version: str):
        LauncherBase.__init__(self, description)
        self.version = version

    def add_custom_arguments(self, parser: argparse.ArgumentParser) -> None:
        """添加自定义参数"""
        parser.add_argument("-v", "--version", action="store_true", help="显示版本号")
        parser.add_argument("-o", "--onedragon", action="store_true", help="一条龙运行")

    def show_version(self) -> None:
        """显示版本信息"""
        # 版本号会被其他程序读取，固定 UTF-8 写出；不改控制台代码页。
        sys.stdout.reconfigure(encoding='utf-8')
        print(f"{self.description} {self.version}")
        sys.exit(0)

    def build_launch_args(self, args: argparse.Namespace) -> list[str]:
        """构建启动参数列表"""
        launch_args = []
        if args.instance or (args.result is not None and args.instance is not None):
            launch_args.extend(["--instance", args.instance])
        if args.close_game:
            launch_args.append("--close-game")
        if args.shutdown:
            launch_args.extend(["--shutdown", str(args.shutdown)])
        if args.hibernate:
            launch_args.append("--hibernate")
        if args.sleep:
            launch_args.append("--sleep")
        if args.result is not None:
            launch_args.extend(["--result", str(args.result.absolute())])

        return launch_args

    def run_onedragon_mode(self, launch_args: list[str]) -> None:
        """运行一条龙模式，子类实现"""
        pass

    def run_gui_mode(self) -> None:
        """运行GUI模式，子类实现"""
        pass

    def main(self, args: argparse.Namespace) -> None:
        """执行主要逻辑"""
        if args.version:
            self.show_version()

        if not args.onedragon and (
            args.close_game or args.shutdown or args.hibernate or args.sleep or args.instance or args.result is not None
        ):
            print("错误：参数 --close-game, --shutdown, --hibernate, --sleep, --instance, --result 只能在指定 --onedragon 时使用")
            sys.exit(1)

        launch_args = self.build_launch_args(args) if args.onedragon else []
        if not pyuac.isUserAdmin():
            command = sys.argv
            if args.result is not None:
                # 提权后的工作目录可能不同，沿用首个进程解析出的绝对报告路径。
                command = [sys.executable]
                if not getattr(sys, 'frozen', False):
                    # 保留原来的 Python 调用方式，包括 -m 和模块名。
                    launcher_arg_count = len(sys.argv) - 1
                    command.extend(sys.orig_argv[1:-launcher_arg_count])
                command.extend(['--onedragon', *launch_args])
            pyuac.runAsAdmin(command, wait=False)
            sys.exit(0)
        else:
            if args.onedragon:
                self.run_onedragon_mode(launch_args)
            else:
                self.run_gui_mode()
