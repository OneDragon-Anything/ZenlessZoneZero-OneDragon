from collections.abc import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
)
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QDialog, QWidget
from qfluentwidgets import MaskDialogBase as _MaskDialogBase
from qfluentwidgets import MessageBox as _MessageBox
from qfluentwidgets import MessageBoxBase as _MessageBoxBase


class _DwmMaskDialogMixin:
    """把全屏遮罩对话框改为原生窗口，透明度动画交给 DWM 合成。

    qfluentwidgets 的 MaskDialogBase 通过去掉 Window 标志把对话框变成父窗口内的子控件，
    再用 QGraphicsOpacityEffect 对整窗逐帧离屏合成；全屏遮罩每帧重绘整个窗口，开销很大。
    改为原生顶层窗口后，windowOpacity 由系统合成器过渡，Qt 只需处理少量事件。
    """

    _FADE_IN_MS = 200
    _FADE_OUT_MS = 100

    _anchor: QWidget | None
    _owner_window: QWidget | None
    _opacity_anim: QPropertyAnimation | None
    _closing: bool
    _pending_done_code: int | None
    _dwm_ready: bool

    def _prepare_dwm(self, parent: QWidget | None) -> None:
        self._anchor = parent
        self._owner_window = parent.window() if parent is not None else None
        self._opacity_anim = None
        self._closing = False
        self._pending_done_code = None
        self._dwm_ready = False

    def _setup_dwm_window(self) -> None:
        # MaskDialogBase 只设置 FramelessWindowHint 会清掉 Window 标志；
        # 补回 Dialog 类型才能成为独立顶层窗口，windowOpacity 才会生效。
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        if self._anchor is not None and self._anchor is not self._owner_window:
            self._anchor.installEventFilter(self)
        self._dwm_ready = True
        self._sync_geometry()

    def _sync_geometry(self) -> None:
        if self._anchor is None:
            return
        self.setGeometry(QRect(self._anchor.mapToGlobal(QPoint(0, 0)), self._anchor.size()))

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if self._dwm_ready and (obj is self._anchor or obj is self._owner_window):
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
                self._sync_geometry()
        return super().eventFilter(obj, event)

    def _stop_opacity_anim(self) -> None:
        if self._opacity_anim is not None:
            self._opacity_anim.stop()
            self._opacity_anim.deleteLater()
            self._opacity_anim = None

    def _animate_opacity(
        self,
        end: float,
        duration: int,
        easing: QEasingCurve.Type,
        on_finished: Callable[[], None] | None = None,
    ) -> None:
        self._stop_opacity_anim()
        anim = QPropertyAnimation(self, b'windowOpacity', self)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(end)
        anim.setDuration(duration)
        anim.setEasingCurve(easing)
        if on_finished is not None:
            anim.finished.connect(on_finished)
        anim.start()
        self._opacity_anim = anim

    def showEvent(self, event: QShowEvent) -> None:
        self._closing = False
        self._pending_done_code = None
        self._stop_opacity_anim()
        self.setWindowOpacity(0.0)
        QDialog.showEvent(self, event)
        self._animate_opacity(1.0, self._FADE_IN_MS, QEasingCurve.Type.InSine)

    def _finish_close(self) -> None:
        code = self._pending_done_code
        if code is None:
            return
        # 先复位状态再 done：done 会触发 hideEvent，避免重入时重复提交
        self._pending_done_code = None
        self._closing = False
        QDialog.done(self, code)

    def done(self, code: int) -> None:
        if self._closing:
            return
        self._closing = True
        self._pending_done_code = code
        if not self.isVisible():
            self._finish_close()
            return
        self._animate_opacity(
            0.0,
            self._FADE_OUT_MS,
            QEasingCurve.Type.Linear,
            self._finish_close,
        )

    def hideEvent(self, event: QHideEvent) -> None:
        # 淡出动画被 stop() 不会发出 finished，错过补交会让 exec() 永久阻塞
        self._stop_opacity_anim()
        self._finish_close()
        QDialog.hideEvent(self, event)


class MaskDialogBase(_DwmMaskDialogMixin, _MaskDialogBase):
    def __init__(self, parent: QWidget | None = None) -> None:
        self._prepare_dwm(parent)
        super().__init__(parent=parent)
        self._setup_dwm_window()


class MessageBoxBase(_DwmMaskDialogMixin, _MessageBoxBase):
    def __init__(self, parent: QWidget | None = None) -> None:
        self._prepare_dwm(parent)
        super().__init__(parent=parent)
        self._setup_dwm_window()


class MessageBox(_DwmMaskDialogMixin, _MessageBox):
    def __init__(self, title: str, content: str, parent: QWidget | None = None) -> None:
        self._prepare_dwm(parent)
        super().__init__(title, content, parent)
        self._setup_dwm_window()
        # 顶层化后 self.window() 指向自身，基类按 self.window() 判断的缩放回调失效
        if self._owner_window is not None:
            self._owner_window.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if (
            self._dwm_ready
            and self._owner_window is not None
            and obj is self._owner_window
            and event.type() == QEvent.Type.Resize
        ):
            self._adjustText()
        return super().eventFilter(obj, event)
