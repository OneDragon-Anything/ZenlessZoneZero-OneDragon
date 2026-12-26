# -*- mode: python ; coding: utf-8 -*-

import importlib.util
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyInstaller.building.api import COLLECT, EXE, PYZ
    from PyInstaller.building.build_main import Analysis

    SPECPATH: str

SPEC_DIR = Path(SPECPATH)
REPO_ROOT = SPEC_DIR.parent
SRC_DIR = REPO_ROOT / 'src'
HOOKS_DIR = SPEC_DIR / 'hooks'

# 保留的模块树
# NOTE: 修改此列表新增不同顶层包前缀时，需同步更新 hook_path_inject.py 中的 __path__ 扩展
KEEP_TREES = [
    'one_dragon.launcher',
    'one_dragon.version',
]

# 导入 generate_module_manifest 模块以生成 module_manifest.py 并获取源码包列表
GEN_PATH = SPEC_DIR / 'generate_module_manifest.py'
_gen_spec = importlib.util.spec_from_file_location('generate_module_manifest', str(GEN_PATH))
if _gen_spec is None or _gen_spec.loader is None:
    raise FileNotFoundError(f'无法加载模块: {GEN_PATH}')
generate_module_manifest = importlib.util.module_from_spec(_gen_spec)
_gen_spec.loader.exec_module(generate_module_manifest)

# 生成外部依赖清单，同时获取 src/ 下的顶层源码包名
src_packages = generate_module_manifest.main()

# 静态枚举 src/ 下所有模块（含无 __init__.py 的 PEP 420 命名空间包），
# 相比 collect_submodules 不会触发子进程导入，也不会遗漏命名空间子包。
all_src_modules: set[str] = set()
exclude_dirnames = generate_module_manifest.EXCLUDE_DIRNAMES
for package in src_packages:
    pkg_dir = SRC_DIR / package
    all_src_modules.add(package)
    for py_file in pkg_dir.rglob('*.py'):
        if any(part in exclude_dirnames for part in py_file.parts):
            continue
        rel = py_file.relative_to(SRC_DIR).with_suffix('')
        parts = rel.parts[:-1] if rel.name == '__init__' else rel.parts
        if not parts:
            continue
        for i in range(1, len(parts) + 1):
            all_src_modules.add('.'.join(parts[:i]))

# 收集需要保留的模块：KEEP_TREES 及其所有父包和子模块
keep_modules: set[str] = set()
for tree_path in KEEP_TREES:
    keep_modules.add(tree_path)
    parts = tree_path.split('.')
    for i in range(1, len(parts)):
        keep_modules.add('.'.join(parts[:i]))
    keep_modules.update(m for m in all_src_modules if m.startswith(tree_path + '.'))

# numpy/scipy 含对 matplotlib 与 pytest 的可选导入，构建环境装有 dev 组时会将其误拉入生产包
DEV_ONLY_EXCLUDES = ['matplotlib', 'mpl_toolkits', 'pytest']

excludes = sorted((all_src_modules - keep_modules) | set(DEV_ONLY_EXCLUDES))

a = Analysis(
    [
        str(SRC_DIR / 'zzz_od' / 'win_exe' / 'runtime_launcher.py'),
        str(SPEC_DIR / 'module_manifest.py'),
    ],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=[
        (str(SPEC_DIR / 'module_manifest.py'), '.'),
        (str(REPO_ROOT / 'config' / 'project.yml'), 'resources/config'),
        (str(REPO_ROOT / 'config' / 'repository.yml'), 'resources/config'),
    ],
    hiddenimports=[],
    hookspath=[str(HOOKS_DIR)],
    hooksconfig={},
    runtime_hooks=[str(SPEC_DIR / 'hook_path_inject.py')],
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
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=False,
    icon=[str(REPO_ROOT / 'assets' / 'ui' / 'logo.ico')],
    contents_directory='.runtime',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='OneDragon-RuntimeLauncher',
)
