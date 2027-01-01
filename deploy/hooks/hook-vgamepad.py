"""PyInstaller hook for vgamepad.

vgamepad 通过 ctypes.CDLL 按模块相对路径加载 ViGEmClient.dll，静态分析无法追踪。
仅收集与当前 Python 架构匹配的 DLL，不携带异构二进制和 .msi 安装包。
"""

import platform
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs

_target_arch = 'x64' if platform.architecture()[0] == '64bit' else 'x86'
binaries = [
    (src, dst)
    for src, dst in collect_dynamic_libs('vgamepad')
    if Path(dst).name.lower() == _target_arch
]
