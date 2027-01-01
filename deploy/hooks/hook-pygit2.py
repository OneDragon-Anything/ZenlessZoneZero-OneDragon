"""PyInstaller hook for pygit2.

_libgit2.pyd 在运行时通过 C API 隐式导入 _cffi_backend，静态分析无法穿透 .pyd 发现。
"""

hiddenimports = ['_cffi_backend']
