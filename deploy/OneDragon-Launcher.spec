# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyInstaller.building.api import EXE, PYZ
    from PyInstaller.building.build_main import Analysis

    SPECPATH: str

SPEC_DIR = Path(SPECPATH)
REPO_ROOT = SPEC_DIR.parent
SRC_DIR = REPO_ROOT / 'src'
HOOKS_DIR = SPEC_DIR / 'hooks'

a = Analysis(
    [str(SRC_DIR / 'zzz_od' / 'win_exe' / 'launcher.py')],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=[
        (str(REPO_ROOT / 'config' / 'project.yml'), 'resources/config'),
        (str(REPO_ROOT / 'config' / 'repository.yml'), 'resources/config'),
    ],
    hiddenimports=[],
    hookspath=[str(HOOKS_DIR)],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='OneDragon-Launcher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=False,
    icon=[str(REPO_ROOT / 'assets' / 'ui' / 'logo.ico')],
)
