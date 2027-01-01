"""PyInstaller hook for PySide6.QtQml.

内置 hook 会收集 PySide6/qml/ 下全部 QML 插件，顺带拉入 QtWebEngine 等未使用的
重型 Qt DLL。此处仅排除未使用的重型 QML 子系统，保留 QtQml/QtQuick 等核心 UI 插件。
"""

from pathlib import PurePath

from PyInstaller.utils.hooks.qt import add_qt6_dependencies, pyside6_library_info

_EXCLUDED_QML_ROOTS: frozenset[str] = frozenset({
    'Qt3D',
    'Qt5Compat',
    'QtCharts',
    'QtDataVisualization',
    'QtGraphs',
    'QtLocation',
    'QtMultimedia',
    'QtPdf',
    'QtPositioning',
    'QtQuick3D',
    'QtRemoteObjects',
    'QtScxml',
    'QtSensors',
    'QtTest',
    'QtTextToSpeech',
    'QtWebChannel',
    'QtWebEngine',
    'QtWebSockets',
    'QtWebView',
})


def _is_excluded_qml(dest_dir: str) -> bool:
    parts = PurePath(dest_dir).parts
    try:
        qml_index = parts.index('qml')
    except ValueError:
        return False
    return qml_index + 1 < len(parts) and parts[qml_index + 1] in _EXCLUDED_QML_ROOTS


hiddenimports, binaries, datas = add_qt6_dependencies(__file__)
_qml_binaries, _qml_datas = pyside6_library_info.collect_qtqml_files()
binaries += [(src, dst) for src, dst in _qml_binaries if not _is_excluded_qml(dst)]
datas += [(src, dst) for src, dst in _qml_datas if not _is_excluded_qml(dst)]
