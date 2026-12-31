"""同一工作目录内，主界面和命令行任务共用一个进程锁。"""

import errno
import importlib
import os
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from one_dragon.utils import os_utils

RESTART_ENV = 'ONE_DRAGON_RESTART'
# 退出清理会等待正在发送的推送。单个 Webhook 请求的超时为 15 秒。
_RESTART_WAIT_SECONDS = 20.0


class InstanceLockError(RuntimeError):
    """启动前无法独占当前工作目录。"""


class RestartTimeoutError(InstanceLockError):
    """主动重启时旧进程仍在清理，允许用户继续等待。"""


def _try_lock(fd: int) -> bool:
    """非阻塞地锁住文件，区分已占用与文件系统错误。"""
    try:
        if os.name == 'nt':
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            # 打包清单会收集所有静态导入，POSIX 专用模块不能成为 Windows 启动依赖。
            fcntl = importlib.import_module('fcntl')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN):
            return False
        raise
    return True


@contextmanager
def single_instance() -> Iterator[None]:
    """从初始化到退出一直持有文件句柄。异常退出也由系统释放，不靠删除文件解锁。"""
    with ExitStack() as stack:
        try:
            path = Path(os_utils.get_work_dir()) / '.temp' / 'one_dragon.lock'
            path.parent.mkdir(exist_ok=True)
            file = stack.enter_context(path.open('a+b'))
            file.seek(0)
            # 界面重启先创建新进程，父进程在创建成功后才退出。
            wait = _RESTART_WAIT_SECONDS if os.getenv(RESTART_ENV) == '1' else 0
            deadline = time.monotonic() + wait
            while not _try_lock(file.fileno()):
                if time.monotonic() >= deadline:
                    if wait:
                        raise RestartTimeoutError('上一次运行尚未结束。请稍后重试，或取消本次重启。')
                    raise InstanceLockError('此目录的一条龙已在运行，请先退出再试。')
                time.sleep(0.1)
        except OSError as exc:
            raise InstanceLockError('无法锁定一条龙工作目录，请检查 .temp 目录和写入权限。') from exc

        yield
