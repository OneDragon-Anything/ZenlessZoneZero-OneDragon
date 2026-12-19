"""Cocoa 桌面进程的权限展示和快捷键监听。"""

from concurrent.futures import Future
from threading import Lock, current_thread, main_thread

from PySide6.QtCore import QCoreApplication, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIcon, PushButton, SettingCardGroup

from one_dragon.utils.log_utils import log
from one_dragon_qt.view.setting.setting_env_interface import SettingEnvInterface
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.setting_card.push_setting_card import PushSettingCard
from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface
from zzz_od.macos.context import MacCloudContext
from zzz_od.macos.permissions import describe_permissions, read_permissions

_PRIVACY_PANES = {
    '辅助功能': 'Privacy_Accessibility',
    '屏幕录制': 'Privacy_ScreenCapture',
    '模拟输入': 'Privacy_Accessibility',
    '输入监控': 'Privacy_ListenEvent',
}


class MacDesktopContext(MacCloudContext):
    def __init__(self):
        super().__init__()
        self._listener_lock = Lock()

    def create_pc_controller(self):
        # 仅 pynput 构造时读取 Carbon 键盘布局需要主线程。OCR 下载确认必须在后台等待。
        create = super().create_pc_controller
        if current_thread() is main_thread():
            return create()
        app = QCoreApplication.instance()
        if app is None or app.closingDown():
            raise RuntimeError('桌面应用未运行，无法初始化键盘控制器')

        result = Future()

        def build():
            if not result.set_running_or_notify_cancel():
                return
            try:
                result.set_result(create())
            except Exception as exc:
                result.set_exception(exc)

        QTimer.singleShot(0, app, build)
        try:
            return result.result(timeout=30)
        except TimeoutError:
            # 界面已退出时不再执行排队中的构造请求。
            result.cancel()
            raise

    def _start_btn_listener(self):
        # Cocoa 启动时尝试建立一个未授权的系统事件监听会弹出系统对话框。
        permissions = read_permissions()
        log.info('桌面界面权限　%s', describe_permissions(permissions))
        self.enable_authorized_listener(permissions)

    def enable_authorized_listener(self, permissions: dict[str, bool]) -> bool:
        allowed = permissions['辅助功能'] and permissions['输入监控']
        if allowed and self.ready_for_application:
            # 后台初始化和设置页刷新都可能首次启动同一个监听器。
            with self._listener_lock:
                super()._start_btn_listener()
        return allowed

    def _stop_btn_listener(self) -> None:
        with self._listener_lock:
            super()._stop_btn_listener()


class MacSettingEnvInterface(SettingEnvInterface):
    def get_content_widget(self) -> QWidget:
        content = super().get_content_widget()
        self.screenshot_method_opt.hide()  # 云客户端固定使用原生截图。
        self._python_group.hide()  # Conda 依赖由项目安装脚本管理。
        return content

    def _init_python_group(self) -> SettingCardGroup:
        self._python_group = super()._init_python_group()
        return self._python_group

    def _init_key_group(self) -> SettingCardGroup:
        self.key_group = super()._init_key_group()
        return self.key_group

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.key_group.setEnabled(self.ctx.enable_authorized_listener(read_permissions()))
        self.help_opt.setContent('脚本按键需要辅助功能和输入监控，可在「游戏设置」查看授权。')


class MacSettingGameInterface(SettingGameInterface):
    def get_content_widget(self) -> QWidget:
        content = Column()
        self.permissions = DesktopPermissionCard(self.ctx)
        content.add_widget(self.permissions)
        self._keyboard_group = self._get_keyboard_group()
        self.permissions.key_recording_available.connect(self._keyboard_group.setEnabled)
        content.add_widget(self._keyboard_group)
        content.add_stretch(1)
        return content

    def _bind_game_settings(self) -> None:
        self._bind_keyboard_settings()
        self.permissions.refresh()


class DesktopPermissionCard(PushSettingCard):
    key_recording_available = Signal(bool)

    def __init__(self, ctx: MacDesktopContext):
        super().__init__(icon=FluentIcon.SETTING, title='当前桌面应用的系统权限', text='刷新')
        self.ctx = ctx
        self.pane = None
        self.privacy_button = PushButton('打开系统设置', self)
        self.hBoxLayout.insertWidget(self.hBoxLayout.indexOf(self.button), self.privacy_button)
        self.privacy_button.clicked.connect(self._open_privacy)
        self.clicked.connect(self.refresh)

    def refresh(self):
        permissions = read_permissions()
        self.setContent(describe_permissions(permissions))
        self.pane = next((_PRIVACY_PANES[k] for k, v in permissions.items() if not v), None)
        self.privacy_button.setVisible(self.pane is not None)
        self.key_recording_available.emit(self.ctx.enable_authorized_listener(permissions))

    def _open_privacy(self):
        if self.pane:
            QDesktopServices.openUrl(QUrl(f'x-apple.systempreferences:com.apple.preference.security?{self.pane}'))
