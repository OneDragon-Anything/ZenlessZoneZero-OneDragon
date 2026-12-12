from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QWidget
from qfluentwidgets import FluentIcon

from one_dragon.base.config.game_account_config import ClientTypeEnum, GameRegionEnum
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.view.setting.setting_instance_interface import (
    SettingInstanceInterface,
)
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.setting_card_base import SettingCardBase
from zzz_od.context.zzz_context import ZContext


class ZSettingInstanceInterface(SettingInstanceInterface):

    def __init__(self, ctx: ZContext, parent=None):
        super().__init__(ctx=ctx, parent=parent)

    @property
    def _cloud(self) -> bool:
        return self.ctx.fixed_cloud_client or self.ctx.game_account_config.client_type == ClientTypeEnum.CLOUD.value.value

    def _get_instanceSettings_group(self) -> QWidget:
        group = super()._get_instanceSettings_group()
        if self.ctx.fixed_cloud_client:
            self.game_path_opt.hide()
        else:
            self.client_type_opt = ComboBoxSettingCard(
                icon=FluentIcon.GAME, title='客户端类型', options_enum=ClientTypeEnum,
            )
            self.client_type_opt.value_changed.connect(self._change_client_type)
            group.addSettingCard(self.client_type_opt)
        self.cloud_hint = SettingCardBase(
            icon=FluentIcon.INFO, title='云游戏使用当前已登录的国服账号',
            content='请在云客户端登录，选择国服，并关闭强制重新登录和多账号轮换。',
        )
        group.addSettingCard(self.cloud_hint)
        self.force_login_opt.value_changed.connect(self._show_force_login)
        return group

    def init_game_account_config(self) -> None:
        super().init_game_account_config()
        if not self.ctx.fixed_cloud_client:
            self.client_type_opt.setValue(self.ctx.game_account_config.client_type, emit_signal=False)

    def _update_developer_visibility(self) -> None:
        super()._update_developer_visibility()
        if self.ctx.fixed_cloud_client:
            self.custom_win_title_opt.hide()

    def _show_force_login(self, enabled: bool) -> None:
        # 旧配置需保留手动关闭入口，不能在切换或浏览页面时重写配置。
        self.force_login_opt.setVisible(not self._cloud or enabled)

    def set_ui_of_game_region(self, value: str) -> None:
        self.cloud_hint.setVisible(self._cloud)
        self.game_region_opt.setVisible(not self._cloud or value != GameRegionEnum.CN.value.value)
        self._show_force_login(self.ctx.one_dragon_config.current_instance_force_login)
        for card in self.instance_card_list:
            card.login_btn.setVisible(not self._cloud)
        if self._cloud:
            self.game_account_opt.hide()
            self.game_password_opt.hide()
            self.help_bilibili_opt.hide()
            self.bilibili_account_name.hide()
        else:
            super().set_ui_of_game_region(value)

    def _on_game_path_clicked(self) -> None:
        if not self._cloud:
            super()._on_game_path_clicked()
            return
        path, _ = QFileDialog.getOpenFileName(self, gt('选择云·绝区零客户端'), filter='Exe (*.exe)')
        if path and Path(path).suffix.lower() == '.exe':
            self._on_game_path_chosen(str(Path(path)))

    def _change_client_type(self, _index: int, value: str) -> None:
        cfg = self.ctx.game_account_config
        if value == cfg.client_type:
            return
        if not self.ctx.run_context.is_context_stop:
            self.client_type_opt.setValue(cfg.client_type, emit_signal=False)
            return
        cfg.client_type = value
        self.game_path_opt.setContent(cfg.game_path)
        self.set_ui_of_game_region(cfg.game_region)
        self.ctx.init_controller()
