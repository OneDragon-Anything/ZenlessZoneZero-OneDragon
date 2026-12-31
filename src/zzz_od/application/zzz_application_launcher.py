import sys
from argparse import Namespace

from one_dragon.launcher.application_launcher import ApplicationLauncher
from one_dragon.launcher.instance_lock import InstanceLockError, single_instance
from one_dragon.utils.log_utils import log
from zzz_od.context.zzz_context import ZContext


class ZApplicationLauncher(ApplicationLauncher):
    """绝区零应用启动器"""

    def __init__(self):
        ApplicationLauncher.__init__(self)

    def create_context(self):
        return ZContext()

    def main(self, args: Namespace) -> None:
        """参数解析完成后，与主界面互斥执行一条龙任务。"""
        try:
            with single_instance():
                super().main(args)
        except InstanceLockError as exc:
            log.error('%s', exc)
            raise SystemExit(1) from exc


def main(args: list[str] | None = None) -> None:
    if args is not None:
        sys.argv = [sys.argv[0]] + args
    launcher = ZApplicationLauncher()
    launcher.run()


if __name__ == '__main__':
    main()
