"""exe 启动器、集成启动器和一条龙应用共用的命令行参数。

本模块属于冻结启动内核，只能依赖标准库。
"""

import argparse
import sys

ONEDRAGON_ONLY_ERROR = (
    '错误：参数 --close-game, --shutdown, --hibernate, --sleep, --instance '
    '只能在指定 --onedragon 时使用'
)


def add_launcher_arguments(parser: argparse.ArgumentParser) -> None:
    """添加 exe 启动器特有的版本和运行模式参数。"""
    parser.add_argument('-v', '--version', action='store_true', help='显示版本号')
    parser.add_argument('-o', '--onedragon', action='store_true', help='一条龙运行')


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    """添加一条龙运行参数，关机、休眠和睡眠三选一。"""
    parser.add_argument('-c', '--close-game', action='store_true', help='运行后关闭游戏')
    power_group = parser.add_mutually_exclusive_group()
    power_group.add_argument(
        '-s',
        '--shutdown',
        type=int,
        nargs='?',
        const=60,
        help='运行后关机，可指定延迟秒数，默认60秒',
    )
    power_group.add_argument('--hibernate', action='store_true', help='运行后休眠电脑')
    power_group.add_argument('--sleep', action='store_true', help='运行后让电脑进入睡眠状态')
    parser.add_argument(
        '-i',
        '--instance',
        type=str,
        help='指定运行的账号实例，多个用英文逗号分隔，如：1,2',
    )


def has_onedragon_only_arguments(args: argparse.Namespace) -> bool:
    """返回是否使用了只能配合 --onedragon 的参数。"""
    return bool(
        args.close_game
        or args.shutdown
        or args.hibernate
        or args.sleep
        or args.instance
    )


def build_launch_args(args: argparse.Namespace) -> list[str]:
    """把启动器收到的一条龙参数转成一条龙应用的命令行参数。"""
    launch_args: list[str] = []
    if args.instance:
        launch_args.extend(['--instance', args.instance])
    if args.close_game:
        launch_args.append('--close-game')
    if args.shutdown:
        launch_args.extend(['--shutdown', str(args.shutdown)])
    if args.hibernate:
        launch_args.append('--hibernate')
    if args.sleep:
        launch_args.append('--sleep')
    return launch_args


def print_version(description: str, version: str) -> None:
    """输出版本号。

    版本号会被其他程序读取，固定 UTF-8 写出；不改控制台代码页。
    """
    sys.stdout.reconfigure(encoding='utf-8')
    print(f'{description} {version}')
