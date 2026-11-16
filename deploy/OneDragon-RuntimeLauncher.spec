import importlib.util
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from PyInstaller.utils.hooks import collect_submodules

if TYPE_CHECKING:
    from PyInstaller.building.api import COLLECT, EXE, PYZ
    from PyInstaller.building.build_main import Analysis

DEPLOY_DIR = Path(globals()['SPECPATH']).resolve()
REPO_ROOT = DEPLOY_DIR.parent
SRC_DIR = REPO_ROOT / 'src'
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from one_dragon.launcher.runtime_launcher_bootstrap.build import (  # noqa: E402
    load_runtime_launcher_build,
)

project_build = load_runtime_launcher_build(Path(os.environ.get(
    'ONE_DRAGON_RUNTIME_BUILD_CONFIG', str(DEPLOY_DIR / 'runtime_launcher_build.py'),
)))
project_profile = project_build.profile

# 生成第三方依赖种子，供 PyInstaller 收集外部源码所需运行时依赖，并取得第一方包名。
manifest_generator_path = DEPLOY_DIR / 'generate_module_manifest.py'
manifest_spec = importlib.util.spec_from_file_location(
    'generate_module_manifest',
    str(manifest_generator_path),
)
if manifest_spec is None or manifest_spec.loader is None:
    raise FileNotFoundError(f'无法加载模块: {manifest_generator_path}')
manifest_generator = importlib.util.module_from_spec(manifest_spec)
manifest_spec.loader.exec_module(manifest_generator)
first_party_packages: set[str] = set(manifest_generator.main())

# 冻结边界：只有 profile 声明的模块树（及其父包 __init__）可以进入 PYZ。
# 其余第一方模块全部排除，运行时从所选源码树（外部 src 或内置 builtin_src）加载。
frozen_trees = project_profile.frozen_module_trees
all_first_party_modules: set[str] = set()
for package in first_party_packages:
    all_first_party_modules.update(collect_submodules(package))


def _is_frozen_module(name: str) -> bool:
    """模块属于白名单模块树，或是白名单模块树的父包。"""
    for tree in frozen_trees:
        if name == tree or name.startswith(f'{tree}.') or tree.startswith(f'{name}.'):
            return True
    return False


def _is_first_party(name: str) -> bool:
    return name.split('.', 1)[0] in first_party_packages


excludes = sorted(name for name in all_first_party_modules if not _is_frozen_module(name))

analysis = Analysis(
    [
        str(project_build.entry_script),
        str(DEPLOY_DIR / 'module_manifest.py'),
    ],
    pathex=[str(SRC_DIR), str(DEPLOY_DIR)],
    binaries=[],
    datas=[
        (str(DEPLOY_DIR / 'module_manifest.py'), '.'),
        (str(REPO_ROOT / 'config' / 'project.yml'), 'resources/config'),
        (str(REPO_ROOT / 'config' / 'repository.yml'), 'resources/config'),
        # 没有外部 assets 目录时（如只解压 RuntimeLauncher.zip）恢复窗口仍需要应用图标
        (str(REPO_ROOT / 'assets' / 'ui' / 'logo.ico'), 'resources/assets/ui'),
    ],
    hiddenimports=['_cffi_backend'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# 构建断言：PYZ 中出现白名单外的第一方模块时直接失败，避免冻结边界悄悄扩大。
unexpected_modules = sorted(
    name for name, _path, _typecode in analysis.pure
    if _is_first_party(name) and not _is_frozen_module(name)
)
if unexpected_modules:
    print('以下第一方模块不在冻结白名单内，却进入了 PYZ:', file=sys.stderr)
    for name in unexpected_modules:
        print(f'  {name}', file=sys.stderr)
    raise SystemExit('集成启动器冻结边界检查失败')
frozen_first_party = sorted(
    name for name, _path, _typecode in analysis.pure if _is_first_party(name)
)
print(f'冻结进 PYZ 的第一方模块 ({len(frozen_first_party)}): {", ".join(frozen_first_party)}')

pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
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
    icon=[str(REPO_ROOT / 'assets' / 'ui' / 'logo.ico')],
    contents_directory='.runtime',
)
collection = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='OneDragon-RuntimeLauncher',
)
