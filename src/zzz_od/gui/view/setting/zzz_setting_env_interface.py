from typing import TYPE_CHECKING

from qfluentwidgets import FluentIcon, InfoBar, SettingCardGroup

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.view.setting.setting_env_interface import SettingEnvInterface
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

    from zzz_od.context.zzz_context import ZContext


class ZSettingEnvInterface(SettingEnvInterface):
    """安装级使用统计选项，不随游戏账号切换。"""

    ctx: "ZContext"

    def _init_basic_group(self, *args: "QWidget") -> SettingCardGroup:
        group = super()._init_basic_group(*args)
        self.telemetry_opt = SwitchSettingCard(
            icon=FluentIcon.INFO, title='使用统计（可选）',
            parent=group,
            content='分享随机标识、版本、平台和使用时长。关闭后立即停止。',
        )
        self.telemetry_opt.value_changed.connect(self._on_telemetry_changed)
        group.addSettingCard(self.telemetry_opt)
        return group

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.telemetry_opt.setValue(self.ctx.telemetry.is_opted_in(), emit_signal=False)

    def _on_telemetry_changed(self, enabled: bool) -> None:
        if not self.ctx.telemetry.set_enabled(enabled):
            self.telemetry_opt.setValue(self.ctx.telemetry.is_opted_in(), emit_signal=False)
            InfoBar.error(
                title=gt('无法保存使用统计设置'),
                content=gt('请检查配置文件的写入权限。'),
                parent=self,
            )
