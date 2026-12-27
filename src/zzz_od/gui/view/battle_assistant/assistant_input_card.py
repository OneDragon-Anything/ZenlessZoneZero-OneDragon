from __future__ import annotations

from typing import TYPE_CHECKING

from qfluentwidgets import FluentIcon

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.utils.gamepad_hint import check_background_mode_available
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from zzz_od.cloud.client import get_cloud_session

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

    from zzz_od.context.zzz_context import ZContext


class AssistantInputCard(SwitchSettingCard):
    """战斗助手与指令调试共用同一临时后台配置。"""

    def __init__(self, owner: QWidget) -> None:
        super().__init__(icon=FluentIcon.ROBOT, title='后台模式（专享版）')
        self._owner = owner
        self.value_changed.connect(self._check_driver)

    def bind(self, ctx: ZContext) -> None:
        cloud = get_cloud_session(ctx) is not None
        self.btn.setVisible(not cloud)
        if cloud:
            # 解绑本地配置，同时使前一次异步加载的值失效。
            self.init_with_adapter(None)
            self.setTitle(gt('前台键鼠'))
            self.setContent(gt('云游戏使用前台键鼠，请保持客户端在前台。'))
            return
        self.setTitle(gt('后台模式（专享版）'))
        self.setContent(gt('仅控制当前功能是否临时启用后台模式，相关配置请前往「设置 → 游戏设置」调整。'))
        self.init_with_adapter(ctx.battle_assistant_config.get_prop_adapter('background_mode'))
        self._check_driver(ctx.battle_assistant_config.background_mode)

    def _check_driver(self, enabled: bool) -> None:
        if enabled and self.adapter is not None and not check_background_mode_available(self._owner):
            self.setValue(False, emit_signal=False)
            self.adapter.set_value(False)
