from html import escape
from time import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, QThreadPool, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLineEdit
from qfluentwidgets import CaptionLabel, FluentIcon, LineEdit, PushButton

from one_dragon.envs.mirrorchyan_client import MirrorChyanClient, MirrorChyanError
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.resource_download_dialog import build_resource_source_options
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.multi_push_setting_card import (
    MultiPushSettingCard,
)

if TYPE_CHECKING:
    from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext


class _CheckResult(QObject):
    finished = Signal(bool, str)


class MirrorChyanSettings(Column):
    """凭据只接受显式保存，不通过设置适配器回填到文本框。"""

    state_changed = Signal()
    version_message = Signal(str)

    def __init__(self, ctx: 'OneDragonEnvContext') -> None:
        super().__init__(spacing=2)
        self.v_layout.setContentsMargins(0, 0, 0, 4)
        self.ctx: OneDragonEnvContext = ctx
        self.checking: bool = False
        self.cdk_input: LineEdit = LineEdit()
        self.cdk_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.cdk_input.setAccessibleName(gt('Mirror 酱 CDK'))
        self.cdk_input.setFixedWidth(200)
        self.save_button: PushButton = PushButton(gt('保存'))
        self.clear_button: PushButton = PushButton(gt('清除'))
        self.cdk_card: MultiPushSettingCard = MultiPushSettingCard(
            FluentIcon.VPN, 'Mirror 酱 CDK',
            btn_list=[self.cdk_input, self.save_button, self.clear_button],
        )
        title = self.cdk_card.titleLabel
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        title.setText(
            '<a href="https://mirrorchyan.com/zh/projects?rid=ZZZ-OneDragon">'
            f'{escape(gt("Mirror 酱"))}</a> {escape(gt("CDK"))}'
        )
        title.linkActivated.connect(lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.remaining_label: CaptionLabel = CaptionLabel(self.cdk_card)
        self.remaining_label.setTextColor('#606060', '#c8c8c8')
        self._saved: bool = False
        self._expires_at: int | None = None
        self._remaining_timer: QTimer = QTimer(self)
        self._remaining_timer.timeout.connect(self._refresh_remaining)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.cdk_card.vBoxLayout.removeWidget(title)
        title_row.addWidget(title)
        title_row.addWidget(self.remaining_label)
        title_row.addStretch(1)
        self.cdk_card.vBoxLayout.insertLayout(0, title_row)
        self.add_widget(self.cdk_card)
        self.cdk_status: CaptionLabel = CaptionLabel()
        self.cdk_status.setWordWrap(True)
        self.cdk_status.setTextFormat(Qt.TextFormat.PlainText)
        self.cdk_status.setContentsMargins(16, 4, 16, 4)
        self.cdk_status.setTextColor('#c42b1c', '#ff99a4')
        self.cdk_status.hide()
        self.add_widget(self.cdk_status)
        self.check_button: PushButton = PushButton(FluentIcon.SEARCH, gt('检查更新'))
        self.check_button.setToolTip(gt('检查无需 CDK，下载需要有效的 CDK'))
        self.other_source_opt: ComboBoxSettingCard = ComboBoxSettingCard(
            icon=FluentIcon.GLOBE,
            title='其他资源下载源',
            content=gt('用于启动器、模型等资源，不影响代码更新'),
            options_list=build_resource_source_options(ctx.env_config),
        )
        self.other_source_opt.combo_box.setFixedWidth(160)
        self.add_widget(self.other_source_opt)
        self.cdk_input.textChanged.connect(self._update_buttons)
        self.cdk_input.textEdited.connect(self._on_input_edited)
        self.cdk_input.returnPressed.connect(self.save_button.click)
        self.save_button.clicked.connect(self._save)
        self.clear_button.clicked.connect(self._clear)
        self.check_button.clicked.connect(self._check)

    def _refresh_remaining(self) -> None:
        self._remaining_timer.stop()
        if self._expires_at is None:
            self.remaining_label.setText(gt('（有效期未知）') if self._saved else '')
            return
        remaining = self._expires_at - time()
        if remaining <= 0:
            self.remaining_label.setText(gt('（已过期）'))
            return
        days, hours = divmod(int(remaining // 3600), 24)
        duration = gt('{days}天{hours}小时').format(days=days, hours=hours) if days or hours else gt('不足1小时')
        self.remaining_label.setText(gt('（剩余时长：{duration}）').format(duration=duration))
        self._remaining_timer.start(min(60_000, int(remaining * 1000) + 1))

    def refresh(self) -> None:
        self.other_source_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('resource_source'))
        self.cdk_input.setText('')
        self.cdk_status.hide()
        self._saved, self._expires_at = self.ctx.env_config.get_mirrorchyan_cdk_status()
        self.cdk_card.setContent(gt('本机已有加密保存的 CDK') if self._saved else gt('尚未保存'))
        self.cdk_input.setPlaceholderText(gt('输入新 CDK 以替换') if self._saved else gt('输入 CDK'))
        self.clear_button.setEnabled(self._saved)
        self._refresh_remaining()
        self._update_buttons()

    @property
    def has_draft(self) -> bool:
        return bool(self.cdk_input.text().strip())

    def _update_buttons(self) -> None:
        has_input = self.has_draft
        self.save_button.setText(gt('验证') if self._saved and not has_input else gt('保存'))
        self.save_button.setEnabled(not self.checking and (has_input or self._saved))
        self.state_changed.emit()

    def _on_input_edited(self, text: str) -> None:
        self.cdk_status.hide()
        if text.strip():
            self.cdk_card.setContent(gt('请先保存或清空输入，再检查更新或同步代码'))
        else:
            self.cdk_card.setContent(gt('本机已有加密保存的 CDK') if self._saved else gt('尚未保存'))

    def _set_checking(self, checking: bool) -> None:
        self.checking = checking
        self.cdk_card.setEnabled(not checking)
        self.other_source_opt.setEnabled(not checking)
        self._update_buttons()

    def _save(self) -> None:
        if self.checking:
            return
        value = self.cdk_input.text().strip()
        if not value and not self._saved:
            return
        self._set_checking(True)
        # setText 同时清空编辑历史，避免校验结束后撤销恢复刚才的输入。
        self.cdk_input.setText('')
        self.cdk_status.hide()
        self.cdk_card.setContent(gt('正在验证 CDK…'))
        result = _CheckResult()
        result.finished.connect(self._validated, Qt.ConnectionType.QueuedConnection)
        env = self.ctx.env_config

        def run() -> None:
            # 已保存的凭据仅在工作线程中读取，结果信号只传递安全提示。
            try:
                cdk = value or env.mirrorchyan_cdk
                expires_at = MirrorChyanClient().validate_cdk(cdk)
            except MirrorChyanError as exc:
                result.finished.emit(False, str(exc))
                return
            except Exception:
                result.finished.emit(False, gt('CDK 验证失败，请稍后重试'))
                return
            if expires_at is not None and expires_at <= time():
                result.finished.emit(False, gt('CDK 已过期'))
                return
            try:
                env.save_mirrorchyan_cdk(cdk, expires_at)
            except Exception:
                result.finished.emit(False, gt('保存失败，请检查本机配置权限后重试'))
                return
            result.finished.emit(True, gt('CDK 已验证并保存'))

        QThreadPool.globalInstance().start(run)

    @Slot(bool, str)
    def _validated(self, success: bool, message: str) -> None:
        self._set_checking(False)
        self.refresh()
        if success:
            self.cdk_card.setContent(message)
            self.version_message.emit(gt('可检查更新或同步代码'))
            return
        outcome = gt('本次未保存，已保留原 CDK') if self._saved else gt('本次未保存')
        self.cdk_card.setContent(outcome)
        self.cdk_status.setText(message)
        self.cdk_status.show()

    def _clear(self) -> None:
        if self.checking:
            return
        try:
            self.ctx.env_config.mirrorchyan_cdk = ''
        except Exception:
            self.cdk_status.setText(gt('清除失败，请重试'))
            self.cdk_status.show()
            return
        self.cdk_status.hide()
        self.refresh()
        self.version_message.emit(gt('检查无需 CDK，下载需要有效的 CDK'))

    def _check(self) -> None:
        if self.checking or self.has_draft:
            return
        self._set_checking(True)
        self.version_message.emit(gt('正在检查 Mirror 酱版本…'))
        # 页面可随时关闭，线程池任务仅持有服务和独立信号，不接触控件。
        result = _CheckResult()
        result.finished.connect(self._checked, Qt.ConnectionType.QueuedConnection)
        check = self.ctx.git_service.check_mirrorchyan_update

        def run() -> None:
            try:
                success, message = check()
            except Exception:
                success, message = False, gt('检查更新失败，请稍后重试')
            result.finished.emit(success, message)

        QThreadPool.globalInstance().start(run)

    @Slot(bool, str)
    def _checked(self, _success: bool, message: str) -> None:
        self._set_checking(False)
        self.version_message.emit(message)
