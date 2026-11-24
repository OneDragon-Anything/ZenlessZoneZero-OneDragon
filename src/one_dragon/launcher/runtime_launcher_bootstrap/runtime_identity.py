import sys
import sysconfig


def get_runtime_id() -> str:
    """返回内置源码快照绑定的 Python 运行时标识。"""
    python_version = f'{sys.version_info.major}.{sys.version_info.minor}'
    # sysconfig 反映解释器自身的平台，platform.machine() 反映宿主系统（ARM64 Windows 上跑 x64 Python 时不同）。
    platform_tag = sysconfig.get_platform().lower() or 'unknown'
    return f'{sys.implementation.name}-{python_version}-{sys.platform}-{platform_tag}'
