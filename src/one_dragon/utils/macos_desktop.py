"""macOS 桌面应用的启动、语言和系统剪贴板。"""

import io
import subprocess
import sys
from pathlib import Path


def start_desktop_app(project_root: Path, *, restart: bool = False) -> None:
    """打开该项目登记的 Finder 应用，沿用它的 Conda 环境和系统权限。"""
    gui_path = project_root / '.install' / 'macos' / 'gui-path'
    bundle = Path(gui_path.read_text().strip())
    if not bundle.is_absolute() or not bundle.is_dir():
        raise FileNotFoundError(f'找不到已安装的一条龙桌面应用 {bundle}')
    # 普通 open 会激活当前窗口，重启时要先成功打开一个新实例。
    args = ['/usr/bin/open', '-n', str(bundle)] if restart else ['/usr/bin/open', str(bundle)]
    subprocess.run(args, check=True)
    if restart:
        from PySide6.QtCore import QCoreApplication

        if QCoreApplication.instance() is None:
            sys.exit(0)
        QCoreApplication.quit()


def preferred_language() -> str | None:
    from Foundation import NSLocale

    return next(iter(NSLocale.preferredLanguages()), None)


def copy_image_to_clipboard(image) -> bool:
    from AppKit import NSPasteboard, NSPasteboardTypePNG
    from Foundation import NSData
    from PIL import Image

    with io.BytesIO() as output:
        Image.fromarray(image).save(output, format='PNG')
        png = output.getvalue()
    data = NSData.dataWithBytes_length_(png, len(png))
    pasteboard = NSPasteboard.generalPasteboard()
    pasteboard.clearContents()
    return bool(pasteboard.setData_forType_(data, NSPasteboardTypePNG))
