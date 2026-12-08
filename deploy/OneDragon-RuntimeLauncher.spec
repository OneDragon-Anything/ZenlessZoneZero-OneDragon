# -*- mode: python ; coding: utf-8 -*-

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

if TYPE_CHECKING:
    from PyInstaller.building.api import COLLECT, EXE, PYZ
    from PyInstaller.building.build_main import Analysis

# 将源码目录添加到 sys.path,以便 collect_submodules 能找到模块
REPO_ROOT = Path.cwd().parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# 保留的模块树
# NOTE: 修改此列表新增不同顶层包前缀时，需同步更新 hook_path_inject.py 中的 __path__ 扩展
KEEP_TREES = [
    "one_dragon.launcher",
    "one_dragon.version",
]

# 导入 generate_module_manifest 模块以生成 module_manifest.py 并获取源码包列表
GEN_PATH = Path.cwd() / "generate_module_manifest.py"
spec = importlib.util.spec_from_file_location("generate_module_manifest", str(GEN_PATH))
if spec is None or spec.loader is None:
    raise FileNotFoundError(f"无法加载模块: {GEN_PATH}")
generate_module_manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generate_module_manifest)

# 这里顺便生成了 module_manifest.py
src_packages = generate_module_manifest.main()

# 收集所有源码包的所有子模块
all_src_modules = set()
for package in src_packages:
    all_src_modules.update(collect_submodules(package))

# 收集需要保留的模块：KEEP_TREES 及其所有父包和子模块
keep_modules = set()

for tree_path in KEEP_TREES:
    # 添加路径本身
    keep_modules.add(tree_path)

    # 添加所有父包（one_dragon.launcher → one_dragon）
    parts = tree_path.split(".")
    for i in range(1, len(parts)):
        keep_modules.add(".".join(parts[:i]))

    # 添加所有子模块
    keep_modules.update(m for m in all_src_modules if m.startswith(tree_path + "."))

# 排除所有不在保留列表中的模块
excludes = sorted(all_src_modules - keep_modules)

# vgamepad 在 import 时用 ctypes.CDLL 按模块文件同级的相对路径加载 ViGEmClient.dll，
# 这种加载方式 PyInstaller 静态分析发现不了；不显式收集，冻结后 import vgamepad 会因找不到 DLL 失败，
# 后台模式（虚拟手柄）不可用。
vgamepad_binaries = collect_dynamic_libs('vgamepad')


a = Analysis(
    ['..\\src\\zzz_od\\win_exe\\runtime_launcher.py', 'module_manifest.py'],
    pathex=[],
    binaries=vgamepad_binaries,
    datas=[
        ('module_manifest.py', '.'),
        ('../config/project.yml', 'resources/config'),
        ('../config/repository.yml', 'resources/config'),
    ],
    hiddenimports=['_cffi_backend'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['hook_path_inject.py'],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='OneDragon-RuntimeLauncher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=False,
    icon=['..\\assets\\ui\\logo.ico'],
    contents_directory='.runtime',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='OneDragon-RuntimeLauncher',
)
