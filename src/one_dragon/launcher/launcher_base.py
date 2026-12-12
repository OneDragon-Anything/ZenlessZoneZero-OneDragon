import argparse
import sys

from one_dragon.devtools.std_stream_bootstrap import (
    attach_console,
    stdout_is_redirected,
)
from one_dragon.launcher.splash import console_utils


class LauncherBase:
    """基础启动器类"""

    def __init__(self, description: str = "应用启动器"):
        self.description = description
        self.parser = None
        self.args = None

    def setup_parser(self) -> None:
        """创建参数解析器"""
        self.parser = argparse.ArgumentParser(description=self.description, add_help=False)
        self.parser.add_argument("-h", "--help", action="help", help="显示帮助信息")
        self.add_custom_arguments(self.parser)
        self.add_common_arguments(self.parser)
        self.args = self.parser.parse_args()

    def add_custom_arguments(self, parser: argparse.ArgumentParser) -> None:
        """添加自定义参数，子类实现"""
        pass

    def add_common_arguments(self, parser: argparse.ArgumentParser) -> None:
        """添加通用参数"""
        parser.add_argument("-c", "--close-game", action="store_true", help="运行后关闭游戏")
        power_group = parser.add_mutually_exclusive_group()
        power_group.add_argument("-s", "--shutdown", type=int, nargs='?', const=60, help="运行后关机，可指定延迟秒数，默认60秒")
        power_group.add_argument("--hibernate", action="store_true", help="运行后休眠电脑")
        power_group.add_argument("--sleep", action="store_true", help="运行后让电脑进入睡眠状态")
        parser.add_argument("-i", "--instance", type=str, help="指定运行的账号实例，多个用英文逗号分隔，如：1,2")

    def run(self) -> None:
        """运行启动器"""
        self._ensure_console_for_argv()
        self.setup_parser()
        self.main(self.args)

    def _ensure_console_for_argv(self) -> None:
        """带参数启动时按需取一个控制台。

        窗口子系统的构建（打包时的 ``console=False``）默认没有控制台，
        ``--version`` / ``--help`` 这类直接 print 的功能会把内容写进空设备。
        但外部程序用管道读输出时不能改绑，否则对方读不到，所以先看是否已重定向。
        """
        if len(sys.argv) <= 1:
            return
        if console_utils.get_console_hwnd():
            return
        if stdout_is_redirected():
            return
        attach_console()

    def main(self, args) -> None:
        """执行主要逻辑，子类实现"""
        pass
