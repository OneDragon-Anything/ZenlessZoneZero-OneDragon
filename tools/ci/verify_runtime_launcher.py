"""构建后校验 OneDragon-RuntimeLauncher 冻结产物完整性与全量依赖加载。"""

from __future__ import annotations

import argparse
import marshal
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

_CI_DIR = Path(__file__).resolve().parent
if str(_CI_DIR) not in sys.path:
    sys.path.insert(0, str(_CI_DIR))

import check_runtime_compatibility as _compat  # noqa: E402

REPO_ROOT = _CI_DIR.parents[1]
QML_SMOKE_FILE = REPO_ROOT / 'src' / 'one_dragon_qt' / 'overlay' / 'overlay_hud.qml'


def verify_pyz_archive(pyz_path: Path) -> int:
    """逐条解压并反序列化 PYZ 归档内的全部模块。"""
    pyz = pyz_path.read_bytes()
    toc_offset = struct.unpack_from('!i', pyz, 8)[0]
    table = marshal.loads(pyz[toc_offset:])

    verified = 0
    for name, (item_type, offset, length) in table:
        # PEP 420 命名空间包（PYZ_ITEM_NSPKG = 3）无字节码负载，与 pyimod01_archive.extract 一致
        if item_type == _compat.PYZ_ITEM_NAMESPACE:
            continue
        raw = pyz[offset:offset + length]
        if len(raw) != length:
            raise RuntimeError(f'PYZ entry out of bounds: {name}')
        try:
            code_bytes = zlib.decompress(raw)
            if item_type in (_compat.PYZ_ITEM_MODULE, _compat.PYZ_ITEM_PACKAGE):
                marshal.loads(code_bytes)
        except Exception as exc:
            raise RuntimeError(f'PYZ entry corrupted: {name} ({exc})') from exc
        verified += 1

    return verified


def verify_executable_version(executable_path: Path) -> str:
    """执行 --version 验证 bootloader 与冻结版本模块可正常启动。"""
    env = os.environ.copy()
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    result = subprocess.run(
        [str(executable_path), '--version'],
        cwd=str(executable_path.parent),
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )
    stdout = result.stdout.decode('utf-8', errors='replace').strip()
    stderr = result.stderr.decode('utf-8', errors='replace').strip()
    if result.returncode != 0 or not stdout:
        raise RuntimeError(
            f'--version failed (exit={result.returncode}): stdout={stdout!r}, stderr={stderr!r}'
        )
    return stdout


def _write_probe_script(
    probe_path: Path,
    runtime_dir: Path,
    pyz_path: Path,
    importer_dir: Path,
    qml_smoke_file: Path | None,
) -> None:
    """生成隔离冻结环境下的依赖加载探针脚本。"""
    qml_literal = repr(str(qml_smoke_file.resolve())) if qml_smoke_file is not None else 'None'
    probe_path.write_text(
        f'''import os
import struct
import sys
from pathlib import Path

RUNTIME_DIR = Path(r"{runtime_dir.resolve()}")
PYZ_PATH = Path(r"{pyz_path.resolve()}")
IMPORTER_DIR = Path(r"{importer_dir.resolve()}")
QML_SMOKE_FILE = {qml_literal}

dll_directory_handle = os.add_dll_directory(str(RUNTIME_DIR))
sys.path[:] = [str(RUNTIME_DIR / "base_library.zip"), str(IMPORTER_DIR), str(RUNTIME_DIR)]
sys.frozen = True
sys._MEIPASS = str(RUNTIME_DIR)
sys._pyinstaller_pyz = str(PYZ_PATH)

import pyimod02_importers
import pyimod03_ctypes
import pyimod04_pywin32

pyimod02_importers.install()
pyimod03_ctypes.install()
pyimod04_pywin32.install()

import ast
import importlib
import io

imports: set[tuple[str, str]] = set()
for node in ast.walk(ast.parse((RUNTIME_DIR / "module_manifest.py").read_bytes())):
    if isinstance(node, ast.Import):
        imports.update((alias.name, "") for alias in node.names)
    elif isinstance(node, ast.ImportFrom) and node.module:
        imports.add((node.module, ""))
        imports.update((node.module, alias.name) for alias in node.names)

normal_imports: list[tuple[str, str]] = []
# soundcard 导入时会初始化多线程 COM，放在 Qt/QML 离屏加载后执行避免同进程 COM 冲突
deferred_imports: list[tuple[str, str]] = []
for module_name, import_name in sorted(imports):
    # vgamepad 顶层导入会直接连接 ViGEmBus 驱动，无驱动 CI 机改为直接导入 vigem_client 验 DLL 加载
    if module_name == "vgamepad" or module_name.startswith("vgamepad."):
        normal_imports.append(("vgamepad.win.vigem_client", ""))
    elif module_name == "soundcard" or module_name.startswith("soundcard."):
        deferred_imports.append((module_name, import_name))
    else:
        normal_imports.append((module_name, import_name))

normal_imports = list(dict.fromkeys(normal_imports))
failures: list[str] = []


def check_import(module_name: str, import_name: str) -> None:
    try:
        module = importlib.import_module(module_name)
        if import_name and not hasattr(module, import_name):
            importlib.import_module(f"{{module_name}}.{{import_name}}")
    except Exception as exc:
        target = f"{{module_name}}.{{import_name}}" if import_name else module_name
        failures.append(f"import {{target}} failed: {{type(exc).__name__}}: {{exc}}")


for item in normal_imports:
    check_import(*item)

try:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color=(12, 34, 56)).save(buf, format="PNG")
    buf.seek(0)
    with Image.open(buf) as decoded:
        decoded.load()
        assert decoded.size == (2, 2)
except Exception as exc:
    failures.append(f"PIL PNG encode/decode failed: {{type(exc).__name__}}: {{exc}}")

if QML_SMOKE_FILE is not None:
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlApplicationEngine

        # 仅提取业务 QML 的 import 语句，校验精简后的 QML 插件集合而不耦合页面上下文变量
        qml_imports = [
            line.strip()
            for line in Path(QML_SMOKE_FILE).read_text(encoding="utf-8").splitlines()
            if line.strip().startswith("import ")
        ]
        qml_doc = "\\n".join(qml_imports) + "\\nWindow {{ visible: false; Item {{ Rectangle {{ width: 10; height: 10 }} }} }}\\n"

        app = QGuiApplication.instance() or QGuiApplication([])
        qml_warnings: list[str] = []
        engine = QQmlApplicationEngine()
        engine.warnings.connect(lambda warns: qml_warnings.extend(w.toString() for w in warns))
        engine.loadData(qml_doc.encode("utf-8"), QUrl.fromLocalFile(QML_SMOKE_FILE))
        if not engine.rootObjects() or qml_warnings:
            raise RuntimeError(f"roots={{len(engine.rootObjects())}}, warnings={{qml_warnings}}")
        del engine
    except Exception as exc:
        failures.append(f"PySide6 QML offscreen load failed: {{type(exc).__name__}}: {{exc}}")

for item in deferred_imports:
    check_import(*item)

if failures:
    for msg in failures:
        print(msg, file=sys.stderr)
    raise SystemExit(1)

print(f"Frozen environment check passed: manifest imports={{len(imports)}}, qml_smoke={{QML_SMOKE_FILE is not None}}")
''',
        encoding='utf-8',
    )


def verify_runtime_launcher(runtime_root: Path) -> None:
    """对构建出的 OneDragon-RuntimeLauncher 目录执行完整冒烟校验。"""
    runtime_root = runtime_root.resolve()
    executable_path = runtime_root / 'OneDragon-RuntimeLauncher.exe'
    runtime_dir = runtime_root / '.runtime'

    missing = [
        str(p)
        for p in (
            executable_path,
            runtime_dir / 'python311.dll',
            runtime_dir / 'base_library.zip',
            runtime_dir / 'module_manifest.py',
        )
        if not p.is_file()
    ]
    if missing:
        raise RuntimeError(f'RuntimeLauncher output is missing required files: {", ".join(missing)}')

    if (runtime_root / 'src').is_dir():
        print(f'Launcher version output: {verify_executable_version(executable_path)}', flush=True)

    qml_smoke_file = QML_SMOKE_FILE if QML_SMOKE_FILE.is_file() else None
    with tempfile.TemporaryDirectory(prefix='od-verify-runtime-') as tmp:
        work_dir = Path(tmp)
        executable_bytes = executable_path.read_bytes()
        pyz_path = work_dir / 'PYZ.pyz'
        importer_dir = work_dir / 'pyinstaller_importers'

        _compat._extract_pyz(executable_bytes, pyz_path)
        _compat._extract_bootstrap_modules(executable_bytes, importer_dir)

        verified_entries = verify_pyz_archive(pyz_path)
        print(f'PYZ archive check passed: {verified_entries} entries', flush=True)

        probe_path = work_dir / 'verify_runtime_probe.py'
        _write_probe_script(probe_path, runtime_dir, pyz_path, importer_dir, qml_smoke_file)

        system_root = os.environ.get('SYSTEMROOT', r'C:\Windows')
        env = {
            'SYSTEMROOT': system_root,
            'WINDIR': os.environ.get('WINDIR', system_root),
            'TEMP': os.environ.get('TEMP', str(work_dir)),
            'TMP': os.environ.get('TMP', str(work_dir)),
            # 隔离宿主 .venv，仅保留 .runtime 与 Windows 系统目录（ctypes.util.find_library 依赖 PATH 找系统 DLL）
            'PATH': os.pathsep.join([str(runtime_dir), str(Path(system_root) / 'System32'), system_root]),
            'PYTHONPATH': '',
            'PYTHONHOME': '',
            'PYTHONDONTWRITEBYTECODE': '1',
            'QT_QPA_PLATFORM': 'offscreen',
        }
        result = subprocess.run(
            # -I -S 禁止加载宿主 .venv 的 site-packages 与 .pth（如 pywin32.pth），避免掩盖缺包
            [sys.executable, '-X', 'utf8', '-I', '-S', str(probe_path.resolve())],
            cwd=str(runtime_root),
            capture_output=True,
            env=env,
            timeout=180,
            check=False,
        )
        for stream in (result.stdout, result.stderr):
            text = stream.decode('utf-8', errors='replace').strip()
            if text:
                print(text, flush=True)
        if result.returncode != 0:
            raise RuntimeError(f'Frozen environment smoke check failed (exit={result.returncode})')


def main() -> int:
    parser = argparse.ArgumentParser(description='构建后校验 OneDragon-RuntimeLauncher 产物完整性。')
    parser.add_argument(
        '--runtime-dir',
        type=Path,
        default=Path('deploy/dist/OneDragon-RuntimeLauncher'),
        help='PyInstaller 生成的 OneDragon-RuntimeLauncher 目录',
    )
    args = parser.parse_args()
    verify_runtime_launcher(args.runtime_dir)
    return 0


if __name__ == '__main__':
    # 非 UTF-8 控制台（如 cp1252）无法编码中文诊断内容，转义而不是抛编码异常
    sys.stdout.reconfigure(errors='backslashreplace')
    sys.stderr.reconfigure(errors='backslashreplace')
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Error: {error}', flush=True)
        raise SystemExit(1) from error
