import argparse

from one_dragon.launcher import launch_options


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
        launch_options.add_common_arguments(parser)

    def run(self) -> None:
        """运行启动器"""
        self.setup_parser()
        self.main(self.args)

    def main(self, args) -> None:
        """执行主要逻辑，子类实现"""
        pass
