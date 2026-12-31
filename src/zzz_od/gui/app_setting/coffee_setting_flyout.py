from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout

from one_dragon.utils.i18_utils import gt
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.app_setting.app_setting_flyout import AppSettingFlyout
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from zzz_od.application.coffee import coffee_app_const
from zzz_od.application.coffee.coffee_config import CoffeeChoice, CoffeeTransportPoint


class CoffeeSettingFlyout(AppSettingFlyout):
    """咖啡店配置弹出框"""

    def _setup_ui(self, layout: QVBoxLayout) -> None:
        self.transport_point_opt = ComboBoxSettingCard(
            icon='',
            title='传送地点',
            content='选择前往的咖啡店',
            options_enum=CoffeeTransportPoint,
            margins=self.card_margins,
        )
        # 弹窗按初始选项计算宽度，预留最长店名，切到片刻闲时也能看全。
        box = self.transport_point_opt.combo_box
        width = box.fontMetrics().horizontalAdvance
        longest = max(width(box.itemText(i)) for i in range(box.count()))
        box.setMinimumWidth(box.sizeHint().width() + longest - width(box.currentText()))
        layout.addWidget(self.transport_point_opt)

        self.coffee_choice_opt = ComboBoxSettingCard(
            icon='',
            title='咖啡选择',
            options_enum=CoffeeChoice,
            margins=self.card_margins,
        )
        layout.addWidget(self.coffee_choice_opt)
        self.transport_point_opt.value_changed.connect(self._update_drink_name)

        self.run_charge_plan_afterwards_opt = SwitchSettingCard(
            icon='',
            title='结束后运行体力计划',
            content='咖啡店在体力计划后运行可开启',
            margins=self.card_margins,
        )
        layout.addWidget(self.run_charge_plan_afterwards_opt)

    def _update_drink_name(self, _index: int, transport_point: str) -> None:
        self.coffee_choice_opt.combo_box.setItemText(1, gt(CoffeeChoice.alternative_name(transport_point)))

    def init_config(self) -> None:
        config = self.ctx.run_context.get_config(
            app_id=coffee_app_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=self.group_id,
        )
        self.transport_point_opt.init_with_adapter(get_prop_adapter(config, 'transport_point'))
        self.coffee_choice_opt.init_with_adapter(get_prop_adapter(config, 'coffee_choice'))
        self._update_drink_name(self.transport_point_opt.combo_box.currentIndex(), config.transport_point)
        self.run_charge_plan_afterwards_opt.init_with_adapter(
            get_prop_adapter(config, 'run_charge_plan_afterwards')
        )
