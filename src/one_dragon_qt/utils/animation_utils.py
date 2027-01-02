import ctypes
import math
import sys
from pathlib import Path
from typing import Any

from PySide6.QtGui import QGuiApplication

# Qt 的 QAbstractAnimation 文档写明更新频率通常为 60 次/秒：
# qabstractanimation.cpp 中 QUnifiedTimer 以 DEFAULT_TIMER_INTERVAL=16ms 初始化，
# 驱动 QDefaultAnimationDriver 的精确计时器也直接用该字段。高刷屏上需要改写这个
# 线程局部周期；120 fps 以上的收益有限，统一封顶到 120。
_MAX_ANIMATION_FPS: int = 120
_DEFAULT_INTERVAL_MS: int = 16


def _calc_animation_interval_ms() -> int:
    """按主屏刷新率计算动画计时周期，小于默认 16 ms 时才调整。"""
    screen = QGuiApplication.primaryScreen()
    refresh_rate = screen.refreshRate() if screen is not None else 0.0
    if refresh_rate <= 0:
        refresh_rate = 60.0
    target_fps = min(refresh_rate, _MAX_ANIMATION_FPS)
    interval = max(8, math.ceil(1000.0 / target_fps))
    return min(_DEFAULT_INTERVAL_MS, interval)


def _load_unified_timer_setter() -> tuple[Any, Any] | None:
    """解析 Windows 版 Qt6Core.dll 中 QUnifiedTimer 的私有导出符号。"""
    if sys.platform != 'win32':
        return None

    try:
        import PySide6

        qtcore = ctypes.WinDLL(str(Path(PySide6.__file__).parent / 'Qt6Core.dll'))
        instance_fn = getattr(qtcore, '?instance@QUnifiedTimer@@SAPEAV1@_N@Z')
        instance_fn.restype = ctypes.c_void_p
        instance_fn.argtypes = [ctypes.c_bool]
        set_interval_fn = getattr(qtcore, '?setTimingInterval@QUnifiedTimer@@QEAAXH@Z')
        set_interval_fn.restype = None
        set_interval_fn.argtypes = [ctypes.c_void_p, ctypes.c_int]
        return instance_fn, set_interval_fn
    except (OSError, AttributeError):
        return None


def configure_animation_timing() -> int:
    """把当前 GUI 线程的 Qt 动画计时周期对齐到显示器刷新率（最高 120 fps）。

    必须在主线程创建 QApplication 之后调用；QUnifiedTimer 按线程存储，只影响
    当前线程的 QPropertyAnimation / QVariantAnimation 等动画。符号不可用时
    保持 Qt 默认的 16 ms。

    Returns:
        实际设置的周期（毫秒）；未修改时返回 0。
    """
    interval = _calc_animation_interval_ms()
    if interval >= _DEFAULT_INTERVAL_MS:
        return 0

    loader = _load_unified_timer_setter()
    if loader is None:
        return 0
    instance_fn, set_interval_fn = loader

    try:
        timer = instance_fn(True)
        if not timer:
            return 0
        set_interval_fn(timer, interval)
        return interval
    except (OSError, ctypes.ArgumentError):
        return 0
