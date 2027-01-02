from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from functools import partial
from typing import Any, TypeVar

from one_dragon.utils.log_utils import log

T = TypeVar('T')


class RunContextExecutor(ThreadPoolExecutor):
    """每次提交独立复制上下文，工作线程复用时不继承上一个应用的运行与截图标识。"""

    def submit(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> Future[T]:
        return super().submit(copy_context().run, fn, *args, **kwargs)


def observe_result(future: Future) -> None:
    """任务返回时工作线程已退出上下文，异常回调需单独绑定注册方。"""
    future.add_done_callback(partial(copy_context().run, handle_future_result))


def handle_future_result(future: Future) -> None:
    if future.cancelled():
        return
    try:
        future.result()
    except Exception:
        log.error('异步执行失败', exc_info=True)
