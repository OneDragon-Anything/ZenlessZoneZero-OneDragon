from PySide6.QtCore import Signal
from PySide6.QtGui import QIcon, Qt
from qfluentwidgets import FluentIconBase, PushButton, SettingCard

from one_dragon.base.controller.pc_button.pc_button_listener import PcButtonListener
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.utils.layout_utils import IconSize, Margins
from one_dragon_qt.widgets.adapter_init_mixin import AdapterInitMixin
from one_dragon_qt.widgets.setting_card.setting_card_base import SettingCardBase


class KeySettingCard(SettingCardBase, AdapterInitMixin):

    value_changed = Signal(str)
    _captured = Signal(object, str)

    def __init__(self,
                 icon: str | QIcon | FluentIconBase, title: str, content: str | None = None,
                 icon_size: IconSize | None = None,
                 margins: Margins | None = None,
                 parent=None):

        SettingCardBase.__init__(
            self,
            icon=icon,
            title=title,
            content=content,
            icon_size=icon_size or IconSize(16, 16),
            margins=margins or Margins(16, 16, 0, 16),
            parent=parent
        )
        AdapterInitMixin.__init__(self)

        # 初始化 PushButton
        self.value: str = ''
        self.btn = PushButton(text='', parent=self)
        self.btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn.clicked.connect(self._on_btn_clicked)

        self.button_listener: PcButtonListener | None = None
        self._captured.connect(self._on_key_signal, Qt.ConnectionType.QueuedConnection)

        # 布局处理
        self.hBoxLayout.addWidget(self.btn, 1, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)

    def _on_btn_clicked(self) -> None:
        """
        点击按钮后 开始监听按键事件
        :return:
        """
        if self.button_listener is None:
            listener = PcButtonListener(
                lambda key: self._captured.emit(listener, key), listen_keyboard=True, listen_mouse=True, ordered=True
            )
            listener.start()
            self.button_listener = listener
            self.destroyed.connect(listener.stop)
            self.btn.setText(gt('请按键'))
        else:
            self._stop_listener()
            self.btn.setText(self.value.upper())

    def _on_key_signal(self, listener: PcButtonListener, key: str) -> None:
        # 取消或重新录制后，旧订阅仍可能有信号排在 Qt 队列中。
        if listener is not self.button_listener:
            return
        self._stop_listener()
        self.setValue(key)

        if self.adapter is not None:
            self.adapter.set_value(key)

    def setContent(self, content: str) -> None:
        """
        更新左侧详细文本
        :param content: 文本 中文
        :return:
        """
        SettingCard.setContent(self, gt(content))

    def setValue(self, value: str, emit_signal: bool = True) -> None:
        """
        设置值
        :param value:
        :param emit_signal: 是否发送信号
        :return:
        """
        self.value = value
        self.btn.setText(value.upper())
        if emit_signal:
            self.value_changed.emit(value)

    def _stop_listener(self) -> None:
        """
        停止键盘鼠标的监听
        :return:
        """
        if self.button_listener is not None:
            self.destroyed.disconnect(self.button_listener.stop)
            self.button_listener.stop()
            self.button_listener = None

    def default_adapter_value(self) -> str:
        return ""
