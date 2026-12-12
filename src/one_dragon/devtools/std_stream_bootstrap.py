"""打包为无控制台程序时的标准流兜底。

窗口模式的 exe 没有控制台，``sys.stdout`` / ``sys.stderr`` 是 ``None``，
任何 ``print`` 都会直接抛异常。这里在最早时机把标准流接好：

- 被父进程以管道方式调用（如版本查询）时，直接接管已有的管道句柄；
- 双击运行等没有管道的情况，重定向到空设备，日志仍写文件。

这样既能彻底消除控制台黑框，也保证 ``--version`` 的输出仍能被读取。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import sys

_ATTACH_PARENT_PROCESS = 0xFFFFFFFF


def bootstrap_standard_streams() -> None:
    """确保 ``sys.stdout`` / ``sys.stderr`` 可用。"""
    if sys.stdout is not None and sys.stderr is not None:
        return

    for name, fd, mode in (('stdout', 1, 'w'), ('stderr', 2, 'w')):
        if getattr(sys, name) is not None:
            continue
        stream = _open_fd(fd, mode)
        if stream is None:
            # 空设备要一直开着供整个进程生命周期使用，不能交给 with 管理
            stream = open(os.devnull, mode, encoding='utf-8')  # noqa: SIM115
        setattr(sys, name, stream)


def stdout_is_redirected() -> bool:
    """标准输出是否指向某个有效句柄（管道或文件重定向）。

    ``bootstrap_standard_streams`` 在句柄可用时会接管 fd 1，接不到才退到空设备，
    所以 ``os.fstat(1)`` 能通过就说明输出已经有人接，不该再改成控制台。
    """
    try:
        os.fstat(1)
    except OSError:
        return False
    return True


def attach_console() -> bool:
    """窗口子系统的构建按需取一个控制台，并把标准流改绑到它上面。

    优先挂到父 shell 的控制台（从 cmd / PowerShell 启动），拿不到就新建一个
    （双击、计划任务）。成功后 ``print`` 才会出现在屏幕上而不是空设备里。

    注意这里换的是 ``sys.stdout`` 对象而不是重开 fd 1：窗口子系统的进程根本没有
    可用的标准句柄，``bootstrap_standard_streams`` 早就把它接到空设备了。
    """
    if sys.platform != 'win32':
        return False

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    if not kernel32.AttachConsole(_ATTACH_PARENT_PROCESS):
        if not kernel32.AllocConsole():
            return False

    for name, target, mode in (
        ('stdin', 'CONIN$', 'r'),
        ('stdout', 'CONOUT$', 'w'),
        ('stderr', 'CONOUT$', 'w'),
    ):
        with contextlib.suppress(OSError):
            # 行缓冲：关掉它用户会盯着空白控制台，直到进程结束才一次刷出来
            # 控制台流要一直开着供整个进程生命周期使用，不能交给 with 管理
            stream = open(  # noqa: SIM115
                target, mode, encoding='utf-8', errors='replace',
                buffering=1 if mode == 'w' else -1,
            )
            setattr(sys, name, stream)
    return True


def _open_fd(fd: int, mode: str):
    """接管已存在的标准输出句柄；句柄无效时返回 None。"""
    try:
        # 管道或重定向场景下这个文件描述符是有效的
        return open(fd, mode, encoding='utf-8', errors='replace', closefd=False)
    except OSError:
        return None
