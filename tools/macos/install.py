"""从主仓读取通用依赖，为 Conda 环境选用原生推理库，校验并安装官方模型。"""

import argparse
import hashlib
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# 下载文件摘要来自 OneDragon-Env / OneDragon-YOLO 的 release 元数据。
MODELS = {
    'onnx_ocr': (
        'ppocrv6',
        'abe2ad83e8b684f4c905619e2271475d921683526dc3b6ab5448d8012f8e24c9',
        '8660dc2b60fd68bfe81cd29cefd41180b66b94e6ec5366fe80493b8123be10e8',
    ),
    'flash_classifier': (
        'yolov8n-640-flash-20250921',
        '7985899ad431d7841c5e9294d7ea7e516e0d2ee59f4c5b53d7c82424a44b964a',
        '9ad6e82130ed98c325ac5a92e18b35aec8516637e383e41fa5ab79be48871a83',
    ),
    'hollow_zero_event': (
        'yolov8s-736-hollow-zero-event-0126',
        'c5eac21a5a8810025c8595b3366a2c3f94e9bad4d50efa5d567ecc7564d6813c',
        '7eb9f0201a46748a600f9721443ac50147989158a8b345843c451d59c9523071',
    ),
    'lost_void_det': (
        'yolov26n-736-lost-void-det-20260630',
        '08170eb2ac3e167578c01700d9952c82f2b808f85e423bd1e4a3139a40c626b0',
        '88517a24b2fadb270d68d05fd1755d6fedf04c47353d34586cac123662cbc8dd',
    ),
}


def install_dependencies(dev: bool):
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    skip = {
        'pywin32',
        'vgamepad',
        'pyautogui',
        'soundcard',
    }
    deps = [
        s.replace('onnxruntime-directml', 'onnxruntime')
        for s in project['project']['dependencies']
        if re.split(r'[<>=!~; ]', s, maxsplit=1)[0].lower() not in skip
    ]
    deps.extend(
        [
            'pillow==13.0.0',
            'pyobjc-framework-Quartz==13.1',
            'pyobjc-framework-ApplicationServices==13.1',
        ]
    )
    if dev:
        deps.extend(
            s
            for s in project['dependency-groups']['dev']
            if s.startswith(('pytest', 'ruff', 'colorama', 'polib'))
        )
    subprocess.run(
        [sys.executable, '-m', 'pip', 'install', '--prefer-binary', *deps], check=True
    )
    subprocess.run([sys.executable, '-m', 'pip', 'check'], check=True)


APP_NAME = '绝区零一条龙.app'
BUNDLE_ID = 'com.onedragon.zzz.macos'


def _owned_gui(app: Path) -> bool:
    if app.is_symlink() or not app.is_dir():
        return False
    try:
        with (app / 'Contents' / 'Info.plist').open('rb') as file:
            info = plistlib.load(file)
        return (
            info.get('CFBundleIdentifier') == BUNDLE_ID
            and info.get('OneDragonProjectRoot') == str(ROOT)
        )
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def install_qt_plugins():
    """在工作区外创建可枚举的 Qt 插件链接，避免宿主反复添加 Finder 隐藏标记。"""
    from PySide6.QtCore import QLibraryInfo

    project_key = hashlib.sha256(os.fsencode(ROOT)).hexdigest()[:20]
    # /var 和 /private/var 可以指向同一个目录，计算相对路径时两端须使用物理路径。
    cache = (Path.home() / 'Library' / 'Caches' / BUNDLE_ID / project_key).resolve()
    visible = cache / 'qt-plugins'
    plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)).resolve()
    if not (plugins / 'platforms' / 'libqcocoa.dylib').is_file():
        raise RuntimeError(f'未找到 Qt 的 Cocoa 插件：{plugins}')
    for library in plugins.glob('*/*.dylib'):
        link = visible / library.relative_to(plugins)
        link.parent.mkdir(parents=True, exist_ok=True)
        target = Path(os.path.relpath(library, link.parent))
        if link.is_symlink():
            if link.readlink() == target and link.resolve(strict=True) == library.resolve(strict=True):
                continue
            link.unlink()
        link.symlink_to(target)
        if not link.samefile(library):
            raise RuntimeError(f'Qt 插件链接未指向当前环境：{link}')

    entry = ROOT / '.install' / 'macos' / 'qt-plugins'
    if entry.is_symlink():
        old_target = entry.resolve()
        if old_target == visible.resolve():
            return cache
        if not (
            old_target.parent.parent == cache.parent.resolve()
            and old_target.name == 'qt-plugins'
            and re.fullmatch('[0-9a-f]{20}', old_target.parent.name)
        ):
            raise RuntimeError(f'项目的 Qt 插件入口已指向其他目录：{entry}')
    elif entry.exists() and not entry.is_dir():
        raise RuntimeError(f'项目的 Qt 插件入口已被其他文件占用：{entry}')
    with tempfile.TemporaryDirectory(dir=entry.parent) as temp:
        staged = Path(temp) / 'plugins'
        staged.symlink_to(visible, target_is_directory=True)
        previous = Path(temp) / 'previous'
        if entry.is_dir() and not entry.is_symlink():
            # 仅迁移旧安装器创建的目录和插件链接，保留用户放入的其他文件。
            for item in entry.rglob('*'):
                if item.is_symlink():
                    if item.resolve() == (plugins / item.relative_to(entry)).resolve():
                        continue
                elif item.is_dir():
                    continue
                raise RuntimeError(f'插件目录包含其他文件，无法迁移：{item}')
            entry.rename(previous)
        try:
            staged.replace(entry)
        except OSError:
            if previous.exists():
                previous.rename(entry)
            raise
    print(f'本项目 Qt 插件链接缓存（卸载时可删除）  {cache}')
    return cache


def install_gui(app_dir: Path | None = None):
    """生成并签名原生启动器。隐私授权归属实际运行界面的 Mach-O 进程。"""
    from PIL import Image

    state = ROOT / '.install' / 'macos'
    legacy = state / APP_NAME
    user_dir = Path.home() / 'Applications'
    choices = [app_dir] if app_dir else [Path('/Applications'), user_dir]
    for directory in choices:
        directory.mkdir(parents=True, exist_ok=True)
        app = directory / APP_NAME
        old_link = app.is_symlink() and app.resolve() == legacy
        if os.access(directory, os.W_OK) and (
            not os.path.lexists(app) or old_link or _owned_gui(app)
        ):
            break
    else:
        raise RuntimeError('目标应用目录不可写或已有其他项目的同名应用。可用 --app-dir 指定目录。')

    install_qt_plugins()

    with tempfile.TemporaryDirectory(dir=directory, prefix='.onedragon-') as temp:
        staged = Path(temp) / APP_NAME
        contents = staged / 'Contents'
        executable = contents / 'MacOS' / 'onedragon'
        resources = contents / 'Resources'
        executable.parent.mkdir(parents=True)
        resources.mkdir()
        subprocess.run([
            '/usr/bin/xcrun', 'clang', '-fobjc-arc', '-Os', '-framework', 'AppKit',
            '-o', str(executable), str(ROOT / 'tools/macos/gui_main.m'),
        ], check=True)
        with Image.open(ROOT / 'assets/ui/logo.ico') as logo:
            logo.save(resources / 'onedragon.icns')
        with (contents / 'Info.plist').open('wb') as file:
            plistlib.dump({
                'CFBundleIdentifier': BUNDLE_ID,
                'CFBundleExecutable': executable.name,
                'CFBundleName': app.stem,
                'CFBundleDisplayName': app.stem,
                'CFBundlePackageType': 'APPL',
                'CFBundleVersion': '1',
                'CFBundleIconFile': 'onedragon.icns',
                'NSHighResolutionCapable': True,
                'OneDragonProjectRoot': str(ROOT),
            }, file)
        subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(staged)], check=True)
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(staged)], check=True)
        backup = Path(temp) / 'previous'
        if os.path.lexists(app):
            if not (_owned_gui(app) or (app.is_symlink() and app.resolve() == legacy)):
                raise RuntimeError(f'无法更新其他项目的应用 {app}')
            app.rename(backup)
        try:
            staged.rename(app)
        except OSError:
            if os.path.lexists(backup):
                backup.rename(app)
            raise

    target_file = state / 'gui-path'
    target_tmp = target_file.with_suffix('.tmp')
    target_tmp.write_text(str(app.resolve()))
    target_tmp.replace(target_file)
    previous_shortcut = user_dir / APP_NAME
    if not app_dir and previous_shortcut != app and previous_shortcut.is_symlink() and previous_shortcut.resolve() == legacy:
        previous_shortcut.unlink()
    print(f'桌面界面已安装  {app}')
    return app


def installed_digest(folder: Path, filenames: list[str]) -> str | None:
    """按发行包固定的文件顺序组合摘要，检查已安装模型是否完整。"""
    result = hashlib.sha256()
    for filename in filenames:
        if not (folder / filename).is_file():
            return None
        with (folder / filename).open('rb') as model_file:
            result.update(hashlib.file_digest(model_file, 'sha256').digest())
    return result.hexdigest()


def install_model(group: str, name: str, digest: str, expected_content: str):
    folder = ROOT / 'assets' / 'models' / group / name
    expected = (
        ['rec.onnx', 'det.onnx', 'cls.onnx', 'ppocrv6_dict.txt', 'simfang.ttf']
        if group == 'onnx_ocr'
        else ['model.onnx', 'labels.csv']
    )
    if installed_digest(folder, expected) == expected_content:
        return
    repo, tag = (
        ('OneDragon-Env', name)
        if group == 'onnx_ocr'
        else ('OneDragon-YOLO', 'zzz_model')
    )
    url = f'https://github.com/OneDragon-Anything/{repo}/releases/download/{tag}/{name}.zip'
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        dest = Path(temp) / 'model.zip'
        subprocess.run(
            ['curl', '-fL', '--retry', '3', url, '-o', str(dest)], check=True
        )
        with dest.open('rb') as download:
            if hashlib.file_digest(download, 'sha256').hexdigest() != digest:
                raise RuntimeError(f'{name} 摘要不符，未安装')
        with zipfile.ZipFile(dest) as archive:
            for filename in expected:
                archive.extract(filename, temp)
        folder.mkdir(exist_ok=True)
        for filename in expected:
            (Path(temp) / filename).replace(folder / filename)


if __name__ == '__main__':
    if not (Path(sys.prefix) / 'conda-meta').is_dir() or not (
        (3, 11, 9) <= sys.version_info < (3, 12)
    ):
        sys.exit('需要 Python 3.11.9 以上的 3.11 Conda 环境')
    parser = argparse.ArgumentParser()
    parser.add_argument('--dev', action='store_true', help='包含测试与静态检查工具')
    parser.add_argument('--app-dir', type=Path, help='桌面应用的目标目录')
    args = parser.parse_args()
    install_dependencies(args.dev)
    for group, spec in MODELS.items():
        install_model(group, *spec)
    install_gui(args.app_dir.resolve() if args.app_dir else None)
    print('运行 tools/macos/onedragon gui 打开界面，或运行 tools/macos/onedragon start 启动后台服务。')
