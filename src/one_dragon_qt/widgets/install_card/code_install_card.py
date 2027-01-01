from collections.abc import Callable

from PySide6.QtCore import SIGNAL, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from qfluentwidgets import Dialog, FluentIcon, FluentThemeColor

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
from one_dragon.envs.git_service import GitSyncStatus
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.combo_box import ComboBox
from one_dragon_qt.widgets.install_card.base_install_card import BaseInstallCard


class CodeInstallCard(BaseInstallCard):
    git_checking_changed = Signal()

    def __init__(self, ctx: OneDragonEnvContext, parent=None):

        self.git_branches: list[ConfigItem] = ctx.repo_config.branch_options
        self.git_branch_opt = ComboBox()
        self.git_branch_opt.set_items(self.git_branches)
        self.git_branch_opt.init_with_value(ctx.env_config.git_branch)
        self.git_branch_opt.currentIndexChanged.connect(self.on_git_branch_changed)
        self._last_sync_status = GitSyncStatus.FAILED

        BaseInstallCard.__init__(
            self,
            ctx=ctx,
            title_cn='代码版本',
            install_method=self.fetch_latest_code,
            install_btn_icon=FluentIcon.SYNC,
            install_btn_text_cn='代码同步',
            parent=parent,
            left_widgets=[self.git_branch_opt]
        )

        self.updated: bool = False  # 是否已经更新了
        self.use_update_source: bool = False  # 首次安装不展示资源页的代码更新方式
        self._allow_rollback_prompt: bool = False
        self._confirmed_rollback: tuple[str, str] | None = None
        self.git_checking: bool = False
        self._checked_branch: str = ''
        # DisplayChecker.finished(icon, message) 是结果，异常退出时也要通过原生线程信号解锁。
        QObject.connect(self.display_checker, SIGNAL('finished()'), self._git_check_finished)

    @property
    def _mirror_enabled(self) -> bool:
        return self.use_update_source and self.ctx.env_config.code_update_source == 'mirrorchyan'

    def check_and_update_display(self) -> None:
        if self.use_update_source and (self.git_checking or self.install_runner.isRunning()):
            return
        if not self._mirror_enabled:
            if self.use_update_source:
                self._checked_branch = self.ctx.env_config.git_branch
                self.git_checking = True
                self.git_checking_changed.emit()
            super().check_and_update_display()
            return
        self.iconLabel.setIcon(FluentIcon.CODE)
        self.setContent(gt('重启后生效') if self.updated else gt('检查无需 CDK，下载需要有效的 CDK'))

    def _git_check_finished(self) -> None:
        if not self.git_checking:
            return
        self.git_checking = False
        if not self._mirror_enabled and self._checked_branch != self.ctx.env_config.git_branch:
            self.check_and_update_display()
        else:
            self.git_checking_changed.emit()

    def update_display(self, icon: QIcon | None, message: str) -> None:
        # 切换来源或开始同步后，忽略仍在途的 Git 查询结果。
        if self.sender() is self.display_checker and (
            self._mirror_enabled or self.install_runner.isRunning()
            or (self.git_checking and self._checked_branch != self.ctx.env_config.git_branch)
        ):
            return
        super().update_display(icon, message)

    @property
    def last_sync_status(self) -> GitSyncStatus:
        """获取最近一次代码同步状态。"""
        return self._last_sync_status

    def start_manual_sync(self) -> None:
        self._allow_rollback_prompt = self._mirror_enabled
        self.start_progress()

    def on_progress_done(self, success: bool, msg: str) -> None:
        # 结果先于线程退出，等线程可复用后再开放同步入口或重试回退。
        if self.use_update_source and self.install_runner.isRunning():
            QTimer.singleShot(10, self, lambda: self.on_progress_done(success, msg))
            return
        allow_prompt = self._allow_rollback_prompt
        self._allow_rollback_prompt = False
        if allow_prompt and not success and self._mirror_enabled:
            versions = self.ctx.git_service.pending_mirrorchyan_rollback
            if versions:
                current, target = versions
                dialog = Dialog(
                    gt('确认回退代码版本？'),
                    f'{gt("当前版本")}：{current}\n{gt("目标版本")}：{target}\n\n'
                    f'{gt("Mirror 酱提供的版本较旧，回退后将失去较新版本的改动。")}',
                    self.window(),
                )
                dialog.setTitleBarVisible(False)
                dialog.contentLabel.setTextFormat(Qt.TextFormat.PlainText)
                dialog.yesButton.setText(gt('确认回退'))
                dialog.yesButton.setAutoDefault(False)
                dialog.cancelButton.setText(gt('取消'))
                dialog.cancelButton.setDefault(True)
                dialog.cancelButton.setFocus()
                confirmed = dialog.exec()
                dialog.deleteLater()
                if confirmed:
                    self._confirmed_rollback = versions
                    self.setContent(gt('正在回退代码版本…'))
                    self.start_progress()
                    return
                msg = gt('已取消回退，保留当前版本')
        super().on_progress_done(success, msg)

    def fetch_latest_code(
        self,
        progress_callback: Callable[[float, str], None],
    ) -> tuple[bool, str]:
        """同步代码，并保存用于界面提示的 Git 状态。"""
        confirmed = self._confirmed_rollback
        self._confirmed_rollback = None
        if confirmed is None:
            status, message = self.ctx.git_service.fetch_latest_code(progress_callback)
        else:
            status, message = self.ctx.git_service.fetch_latest_code(
                progress_callback=progress_callback, confirmed_rollback=confirmed,
            )
        self._last_sync_status = status
        return status in (GitSyncStatus.SUCCESS, GitSyncStatus.UP_TO_DATE), message

    def on_git_branch_changed(self, index: int) -> None:
        self.ctx.env_config.git_branch = self.git_branches[index].value
        self.check_and_update_display()

    def after_progress_done(self, success: bool, msg: str) -> None:
        """根据最近一次 Git 同步状态更新提示。"""
        status = self._last_sync_status
        if status is GitSyncStatus.SUCCESS:
            self.updated = True
            message = f'{msg}, {gt("重启后生效")}'
        elif status is GitSyncStatus.RUNTIME_INCOMPATIBLE:
            message = f'{msg}, {gt("请先更新启动器")}'
        elif self._mirror_enabled:
            message = msg
        elif status is GitSyncStatus.BUILTIN_TAG_UNAVAILABLE:
            message = f'{msg}, {gt("请稍后重试")}'
        elif status is GitSyncStatus.REMOTE_UNAVAILABLE:
            message = f'{msg}, {gt("请稍后重试或切换代码源")}'
        elif status is GitSyncStatus.LOCAL_CHANGES:
            message = f'{msg}, {gt("可开启“强制更新”后重试")}'
        elif status is GitSyncStatus.LOCAL_UPDATE_FAILED:
            message = f'{msg}, {gt("请重启后重试；仍然失败时请重新安装")}'
        elif status is GitSyncStatus.FAILED:
            message = f'{msg}, {gt("请稍后重试；仍然失败时请查看日志")}'
        else:
            message = msg

        if status in (GitSyncStatus.SUCCESS, GitSyncStatus.UP_TO_DATE):
            color = FluentThemeColor.DEFAULT_BLUE.value
        elif status in (
            GitSyncStatus.RUNTIME_INCOMPATIBLE,
            GitSyncStatus.BUILTIN_TAG_UNAVAILABLE,
            GitSyncStatus.REMOTE_UNAVAILABLE,
            GitSyncStatus.LOCAL_CHANGES,
        ):
            color = FluentThemeColor.GOLD.value
        else:
            color = FluentThemeColor.RED.value

        self.update_display(FluentIcon.INFO.icon(color=color), message)

    def get_display_content(self) -> tuple[QIcon, str]:
        """
        获取需要显示的状态，由子类自行实现
        :return: 显示的图标、文本
        """
        current_branch = self.ctx.git_service.get_current_branch()
        target_branch = self.ctx.git_service.get_target_branch()
        if current_branch is None:
            return FluentIcon.INFO.icon(color=FluentThemeColor.RED.value), gt('未同步代码')
        elif current_branch != target_branch:
            icon = FluentIcon.INFO.icon(color=FluentThemeColor.GOLD.value)
            msg = f"{gt('当前分支')}: {current_branch}; {gt('建议分支')}: {target_branch}; {gt('不自动同步')}"
            return icon, msg
        else:
            latest, msg = self.ctx.git_service.is_current_branch_latest()
            if latest:
                icon = FluentIcon.INFO.icon(color=FluentThemeColor.DEFAULT_BLUE.value)
                msg = f"{gt('代码已同步')}" + ' ' + self.ctx.env_config.git_branch
            else:
                icon = FluentIcon.INFO.icon(color=FluentThemeColor.GOLD.value)

            if self.updated:
                msg += ' ' + gt('更新后需重启脚本生效。如不能运行，请更新启动器')

            return icon, msg
