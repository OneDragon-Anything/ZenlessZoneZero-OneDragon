from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    ColorDialog,
    FluentIcon,
    PushButton,
    ToolTipFilter,
    ToolTipPosition,
)

from one_dragon.base.config.basic_game_config import (
    FullScreenEnum,
    MonitorEnum,
    ScreenSizeEnum,
    TypeInputWay,
)
from one_dragon.base.controller.pc_button.ds4_button_controller import Ds4ButtonEnum
from one_dragon.base.controller.pc_button.xbox_button_controller import XboxButtonEnum
from one_dragon.utils import cmd_utils
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.overlay.overlay_config import (
    HudFontSizeEnum,
    OverlayConfig,
)
from one_dragon_qt.utils.gamepad_hint import check_background_mode_available
from one_dragon_qt.widgets.column import PageColumn
from one_dragon_qt.widgets.combo_box import ComboBox
from one_dragon_qt.widgets.level_slider import LevelSlider
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.expand_setting_card_group import (
    ExpandSettingCardGroup,
)
from one_dragon_qt.widgets.setting_card.gamepad_action_key_card import (
    GamepadActionKeyCard,
)
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.setting_card.key_setting_card import KeySettingCard
from one_dragon_qt.widgets.setting_card.multi_push_setting_card import (
    MultiLineSettingCard,
    MultiPushSettingCard,
)
from one_dragon_qt.widgets.setting_card.push_setting_card import PushSettingCard
from one_dragon_qt.widgets.setting_card.setting_card_group import SettingCardGroup
from one_dragon_qt.widgets.setting_card.spin_box_setting_card import (
    DoubleSpinBoxSettingCard,
    SpinBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface
from zzz_od.config.game_config import (
    GameKeyAction,
    GamepadActionEnum,
    GamepadTypeEnum,
)
from zzz_od.context.zzz_context import ZContext


class SettingGameInterface(VerticalScrollInterface):

    def __init__(self, ctx: ZContext, parent=None):
        self.ctx: ZContext = ctx

        VerticalScrollInterface.__init__(
            self,
            object_name='setting_game_interface',
            content_widget=None, parent=parent,
            nav_text_cn='游戏设置'
        )
        self.ctx: ZContext = ctx
        self._overlay_cards_built: bool = False
        self._background_action_cards_built: bool = False
        self._xbox_action_cards_built: bool = False
        self._ds4_action_cards_built: bool = False
        self._launch_argument_cards_built: bool = False
        self._keyboard_cards_built: bool = False
        self._gamepad_cards_built: bool = False
        self._xbox_gamepad_cards_built: bool = False
        self._ds4_gamepad_cards_built: bool = False

    def get_content_widget(self) -> QWidget:
        content_widget = PageColumn()

        self.help_opt = HelpCard(
            url='https://one-dragon.com/zzz/zh/setting/setting_game.html',
            title='设置说明',
            content='游戏路径、输入方式等基础设置，建议首次使用前检查一遍',
            parent=content_widget,
        )
        content_widget.add_widget(self.help_opt)

        content_widget.add_widget(self._get_basic_group(content_widget))
        content_widget.add_widget(self._get_key_settings_group(content_widget))

        return content_widget

    def _get_basic_group(self, parent: QWidget) -> QWidget:
        basic_group = SettingCardGroup(gt('游戏基础'), parent=parent)

        self.input_way_opt = ComboBoxSettingCard(icon=FluentIcon.CLIPPING_TOOL, title='输入方式',
                                                 options_enum=TypeInputWay, parent=basic_group)
        basic_group.addSettingCard(self.input_way_opt)
        self.battle_loading_timeout_opt = SpinBoxSettingCard(
            icon=FluentIcon.STOP_WATCH, title='战斗加载等待上限（秒）',
            content='进入战斗时等待画面加载的最长时间，游戏加载较慢（如机械硬盘）时可调大，加载完成后会立即继续',
            minimum=30, maximum=600, step=10,
        )
        basic_group.addSettingCard(self.battle_loading_timeout_opt)

        basic_group.addSettingCard(self._get_background_mode_group(basic_group))

        self.hdr_btn_enable = PushButton(text=gt('启用 HDR'), icon=FluentIcon.SETTING, parent=basic_group)
        self.hdr_btn_enable.clicked.connect(self._on_hdr_enable_clicked)
        self.hdr_btn_disable = PushButton(text=gt('禁用 HDR'), icon=FluentIcon.SETTING, parent=basic_group)
        self.hdr_btn_disable.clicked.connect(self._on_hdr_disable_clicked)
        self.hdr_btn = MultiPushSettingCard(icon=FluentIcon.SETTING, title='切换 HDR 状态',
                                            content='仅影响手动启动游戏，一条龙启动游戏会自动禁用 HDR',
                                            btn_list=[self.hdr_btn_disable, self.hdr_btn_enable],
                                            parent=basic_group)
        basic_group.addSettingCard(self.hdr_btn)

        basic_group.addSettingCard(self._get_launch_argument_group(basic_group))
        basic_group.addSettingCard(self._get_overlay_group(basic_group))

        return basic_group

    def _get_overlay_group(self, parent: QWidget) -> ExpandSettingCardGroup:
        """Overlay 总开关作为头部，展开后是外观参数（不透明度 / 字号 / 粗体）。"""
        overlay_group = ExpandSettingCardGroup(
            icon=FluentIcon.DEVELOPER_TOOLS,
            title='Overlay 调试面板',
            content='按调试按钮（默认 F12）循环三档：关闭 / normal 显示常规面板 / debug 显示全部面板',
            content_wrap=True,
            parent=parent,
        )
        self.overlay_group = overlay_group

        self.overlay_switch = SwitchSettingCard(
            icon=FluentIcon.DEVELOPER_TOOLS, title='Overlay 调试面板',
        )
        self.overlay_switch.value_changed.connect(self._on_overlay_switch_changed)
        overlay_group.addHeaderWidget(self.overlay_switch.btn)
        overlay_group.set_lazy_loader(self._build_overlay_cards)
        return overlay_group

    def _build_overlay_cards(self) -> None:
        overlay_group = self.overlay_group

        self.overlay_opacity_opt = SpinBoxSettingCard(
            icon=FluentIcon.BRIGHTNESS, title='面板不透明度',
            content='100 为纯黑不透明，调低后游戏画面会从面板后透出来',
            step=5, minimum=10, maximum=100,
            parent=overlay_group.view,
        )
        self.overlay_opacity_opt.value_changed.connect(self._on_overlay_appearance_changed)
        overlay_group.addSettingCard(self.overlay_opacity_opt)

        self.overlay_log_width_opt = LevelSlider(levels=5, title='宽', parent=overlay_group.view)
        self.overlay_log_width_opt.value_changed.connect(self._on_overlay_appearance_changed)
        self.overlay_log_height_opt = LevelSlider(levels=5, title='高', parent=overlay_group.view)
        self.overlay_log_height_opt.value_changed.connect(self._on_overlay_appearance_changed)
        self.overlay_log_size_card = MultiLineSettingCard(
            icon=FluentIcon.ZOOM, title='日志面板大小',
            line_list=[
                [self.overlay_log_width_opt],
                [self.overlay_log_height_opt],
            ],
            parent=overlay_group.view,
        )
        overlay_group.addSettingCard(self.overlay_log_size_card)

        self.overlay_font_size_opt = ComboBoxSettingCard(
            icon=FluentIcon.FONT, title='字体大小', options_enum=HudFontSizeEnum,
            parent=overlay_group.view,
        )
        self.overlay_font_size_opt.value_changed.connect(self._on_overlay_appearance_changed)
        overlay_group.addSettingCard(self.overlay_font_size_opt)

        self.overlay_font_bold_switch = SwitchSettingCard(
            icon=FluentIcon.FONT, title='粗体', parent=overlay_group.view,
        )
        self.overlay_font_bold_switch.value_changed.connect(self._on_overlay_appearance_changed)
        overlay_group.addSettingCard(self.overlay_font_bold_switch)

        self.overlay_anti_capture_switch = SwitchSettingCard(
            icon=FluentIcon.VIEW, title='防截图',
            content='防止 BitBlt 等前台截图方式受到影响',
            parent=overlay_group.view,
        )
        self.overlay_anti_capture_switch.setToolTip(
            gt(
                '启用 WDA_EXCLUDEFROMCAPTURE 防止前台截图或录屏捕获调试面板；'
                '默认 Print Window 截图不受影响无需开启，开启后可能导致 NVIDIA 即时回放（开启桌面捕获时）自动关闭'
            )
        )
        self.overlay_anti_capture_switch.installEventFilter(
            ToolTipFilter(self.overlay_anti_capture_switch, showDelay=300, position=ToolTipPosition.TOP)
        )
        self.overlay_anti_capture_switch.value_changed.connect(self._on_overlay_appearance_changed)
        overlay_group.addSettingCard(self.overlay_anti_capture_switch)

        self.overlay_mask_uid_switch = SwitchSettingCard(
            icon=FluentIcon.HIDE, title='遮挡 UID',
            content='在 normal/debug 模式下遮挡右下角 UID',
            parent=overlay_group.view,
        )
        self.overlay_mask_uid_switch.value_changed.connect(self._on_overlay_appearance_changed)
        overlay_group.addSettingCard(self.overlay_mask_uid_switch)

        self.overlay_theme_color_card = PushSettingCard(
            icon=FluentIcon.PALETTE, title='主题色', text='选择颜色',
            content='标题条与状态行流光使用的颜色',
            parent=overlay_group.view,
        )
        self.overlay_theme_color_card.clicked.connect(self._on_overlay_theme_color_clicked)
        overlay_group.addSettingCard(self.overlay_theme_color_card)

        self._overlay_cards_built = True
        self._init_overlay_cards()

    def _init_overlay_cards(self) -> None:
        if not self._overlay_cards_built:
            return
        overlay_config = OverlayConfig()
        self.overlay_opacity_opt.init_with_adapter(overlay_config.get_prop_adapter('hud_opacity'))
        self.overlay_log_width_opt.init_with_adapter(overlay_config.get_prop_adapter('hud_log_width_level'))
        self.overlay_log_height_opt.init_with_adapter(overlay_config.get_prop_adapter('hud_log_height_level'))
        self.overlay_font_size_opt.init_with_adapter(overlay_config.get_prop_adapter('hud_font_size'))
        self.overlay_font_bold_switch.init_with_adapter(overlay_config.get_prop_adapter('hud_font_bold'))
        self.overlay_anti_capture_switch.init_with_adapter(overlay_config.get_prop_adapter('hud_anti_capture'))
        self.overlay_mask_uid_switch.init_with_adapter(overlay_config.get_prop_adapter('hud_mask_uid'))
        self.overlay_theme_color_card.button.setText(overlay_config.hud_theme_color)

    def _get_background_mode_group(self, parent: QWidget) -> ExpandSettingCardGroup:
        """后台模式开关 + 手柄动作键配置组（Xbox 和 DS4 各一套）。"""
        background_group = ExpandSettingCardGroup(
            icon=FluentIcon.ROBOT,
            title='后台模式（测试版）',
            content='需要虚拟手柄驱动和 PrintWindow 截图方式。运行时会短暂抢占鼠标进行点击操作，无需游戏窗口置顶。请勿在前台玩支持手柄的游戏。',
            parent=parent,
        )
        self.background_group = background_group

        self.background_mode_switch = SwitchSettingCard(
            icon=FluentIcon.ROBOT, title='后台模式（测试版）',
        )
        self.background_mode_switch.value_changed.connect(self._on_background_mode_changed)
        background_group.addHeaderWidget(self.background_mode_switch.btn)

        self.background_gamepad_type_opt = ComboBoxSettingCard(
            icon=FluentIcon.GAME, title='后台手柄类型',
            options_enum=GamepadTypeEnum,
        )
        self.background_gamepad_type_opt.value_changed.connect(
            self._on_background_gamepad_type_changed
        )
        background_group.addHeaderWidget(self.background_gamepad_type_opt.combo_box)

        self._xbox_action_cards: dict[str, GamepadActionKeyCard] = {}
        self._ds4_action_cards: dict[str, GamepadActionKeyCard] = {}
        background_group.set_lazy_loader(self._build_background_action_cards)
        return background_group

    def _build_background_action_cards(self) -> None:
        background_group = self.background_group

        self.mouse_flash_duration_opt = DoubleSpinBoxSettingCard(
            icon=FluentIcon.SPEED_HIGH, title='闪切时长（秒）',
            content='后台模式切换键鼠输入时的前台停留时长，过小可能切换失败',
            minimum=0.01, maximum=0.2, step=0.01,
            parent=background_group.view,
        )
        background_group.addSettingCard(self.mouse_flash_duration_opt)

        self._background_action_cards_built = True
        self._ensure_background_action_cards()
        self._init_background_action_cards()

    def _ensure_background_action_cards(self) -> None:
        if self._background_action_cards_built:
            is_xbox = (
                self.ctx.game_config.background_gamepad_type
                == GamepadTypeEnum.XBOX.value.value
            )
            self._build_background_action_cards_for_type(is_xbox)

    def _build_background_action_cards_for_type(self, is_xbox: bool) -> None:
        """只创建当前所选手柄类型对应的动作键卡片。"""
        if is_xbox:
            if self._xbox_action_cards_built:
                return
            button_enum = XboxButtonEnum
            card_map = self._xbox_action_cards
        else:
            if self._ds4_action_cards_built:
                return
            button_enum = Ds4ButtonEnum
            card_map = self._ds4_action_cards

        for action in GamepadActionEnum:
            action_name: str = action.value.value
            if not action_name:
                continue
            card = GamepadActionKeyCard(
                icon=FluentIcon.GAME,
                title=action.value.ui_text,
                modifier_enum=button_enum,
                button_enum=button_enum,
                parent=self.background_group.view,
            )
            card_map[action_name] = card
            self.background_group.addSettingCard(card)

        if is_xbox:
            self._xbox_action_cards_built = True
            self._init_xbox_action_cards()
        else:
            self._ds4_action_cards_built = True
            self._init_ds4_action_cards()

    def _init_background_action_cards(self) -> None:
        if not self._background_action_cards_built:
            return
        # 切实例后手柄类型可能已变，先补建当前类型卡片再刷新可见性
        self._ensure_background_action_cards()
        self.mouse_flash_duration_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('mouse_flash_duration'))
        if self._xbox_action_cards_built:
            self._init_xbox_action_cards()
        if self._ds4_action_cards_built:
            self._init_ds4_action_cards()
        self._toggle_action_cards()

    def _init_xbox_action_cards(self) -> None:
        for action_name, card in self._xbox_action_cards.items():
            card.init_with_adapter(self.ctx.game_config.get_prop_adapter(f'xbox_action_{action_name}'))

    def _init_ds4_action_cards(self) -> None:
        for action_name, card in self._ds4_action_cards.items():
            card.init_with_adapter(self.ctx.game_config.get_prop_adapter(f'ds4_action_{action_name}'))

    def _get_launch_argument_group(self, parent: QWidget) -> QWidget:
        launch_argument_group = ExpandSettingCardGroup(
            icon=FluentIcon.SETTING, title='启动参数', parent=parent,
        )
        self.launch_argument_group = launch_argument_group

        self.launch_argument_switch = SwitchSettingCard(icon=FluentIcon.SETTING, title='启动参数')
        launch_argument_group.addHeaderWidget(self.launch_argument_switch.btn)
        launch_argument_group.set_lazy_loader(self._build_launch_argument_cards)
        return launch_argument_group

    def _build_launch_argument_cards(self) -> None:
        launch_argument_group = self.launch_argument_group

        self.screen_size_opt = ComboBoxSettingCard(
            icon=FluentIcon.FIT_PAGE, title='窗口尺寸', options_enum=ScreenSizeEnum,
            parent=launch_argument_group.view,
        )
        launch_argument_group.addSettingCard(self.screen_size_opt)

        self.full_screen_opt = ComboBoxSettingCard(
            icon=FluentIcon.FULL_SCREEN, title='全屏', options_enum=FullScreenEnum,
            parent=launch_argument_group.view,
        )
        launch_argument_group.addSettingCard(self.full_screen_opt)

        self.popup_window_switch = SwitchSettingCard(
            icon=FluentIcon.LAYOUT, title='无边框窗口', parent=launch_argument_group.view,
        )
        launch_argument_group.addSettingCard(self.popup_window_switch)

        self.monitor_opt = ComboBoxSettingCard(
            icon=FluentIcon.COPY, title='显示器序号', options_enum=MonitorEnum,
            parent=launch_argument_group.view,
        )
        launch_argument_group.addSettingCard(self.monitor_opt)

        self.launch_argument_advance = TextSettingCard(
            icon=FluentIcon.COMMAND_PROMPT,
            title='高级参数',
            input_placeholder='如果你不知道这是做什么的 请不要填写',
            parent=launch_argument_group.view,
        )
        launch_argument_group.addSettingCard(self.launch_argument_advance)

        self._launch_argument_cards_built = True
        self._init_launch_argument_cards()

    def _init_launch_argument_cards(self) -> None:
        if not self._launch_argument_cards_built:
            return
        self.screen_size_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('screen_size'))
        self.full_screen_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('full_screen'))
        self.popup_window_switch.init_with_adapter(self.ctx.game_config.get_prop_adapter('popup_window'))
        self.monitor_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('monitor'))
        self.launch_argument_advance.init_with_adapter(self.ctx.game_config.get_prop_adapter('launch_argument_advance'))

    def _get_key_settings_group(self, parent: QWidget) -> QWidget:
        key_settings_group = SettingCardGroup(gt('按键设置'), parent=parent)

        self._keyboard_group = self._get_keyboard_group(key_settings_group)
        self._gamepad_group = self._get_gamepad_group(key_settings_group)
        key_settings_group.addSettingCard(self._keyboard_group)
        key_settings_group.addSettingCard(self._gamepad_group)

        return key_settings_group

    def _get_keyboard_group(self, parent: QWidget) -> ExpandSettingCardGroup:
        key_group = ExpandSettingCardGroup(icon=FluentIcon.GAME, title='键盘按键', parent=parent)
        self.keyboard_group = key_group

        self._key_cards: dict[GameKeyAction, KeySettingCard] = {}
        key_group.set_lazy_loader(self._build_keyboard_cards)
        return key_group

    def _build_keyboard_cards(self) -> None:
        for action in GameKeyAction:
            card = KeySettingCard(
                icon=FluentIcon.GAME, title=action.value.label, parent=self.keyboard_group.view,
            )
            self.keyboard_group.addSettingCard(card)
            self._key_cards[action] = card

        self._keyboard_cards_built = True
        self._init_keyboard_cards()

    def _init_keyboard_cards(self) -> None:
        if not self._keyboard_cards_built:
            return
        for action, card in self._key_cards.items():
            card.init_with_adapter(self.ctx.game_config.get_prop_adapter(f'key_{action.value.value}'))

    def _get_gamepad_group(self, parent: QWidget) -> ExpandSettingCardGroup:
        gamepad_group = ExpandSettingCardGroup(
            icon=FluentIcon.GAME, title='手柄按键', parent=parent,
        )
        self.gamepad_group = gamepad_group

        gamepad_display_combo = ComboBox()
        self.gamepad_display_combo = gamepad_display_combo
        gamepad_display_combo.set_items([GamepadTypeEnum.XBOX.value, GamepadTypeEnum.DS4.value])
        gamepad_display_combo.currentIndexChanged.connect(self._toggle_gamepad_cards)
        gamepad_group.addHeaderWidget(gamepad_display_combo)

        self._xbox_cards: dict[GameKeyAction, ComboBoxSettingCard] = {}
        self._ds4_cards: dict[GameKeyAction, ComboBoxSettingCard] = {}
        gamepad_display_combo.setCurrentIndex(0)
        gamepad_group.set_lazy_loader(self._build_gamepad_cards)
        return gamepad_group

    def _build_gamepad_cards(self) -> None:
        self._gamepad_cards_built = True
        self._ensure_gamepad_cards(self.gamepad_display_combo.currentIndex())
        self._init_gamepad_cards()
        self._toggle_gamepad_cards(self.gamepad_display_combo.currentIndex())

    def _ensure_gamepad_cards(self, index: int) -> None:
        """只创建当前所选手柄类型的卡片。"""
        gamepad_group = self.gamepad_group
        if index == 0:
            if self._xbox_gamepad_cards_built:
                return
            self.xbox_key_press_time_opt = DoubleSpinBoxSettingCard(
                icon=FluentIcon.GAME, title='单次按键持续时间(秒)',
                content='自行调整，过小可能按键被吞，过大可能影响操作',
                parent=gamepad_group.view,
            )
            gamepad_group.addSettingCard(self.xbox_key_press_time_opt)
            for action in GameKeyAction:
                card = ComboBoxSettingCard(
                    icon=FluentIcon.GAME, title=action.value.label, options_enum=XboxButtonEnum,
                    parent=gamepad_group.view,
                )
                gamepad_group.addSettingCard(card)
                self._xbox_cards[action] = card
            self._xbox_gamepad_cards_built = True
            self._init_xbox_gamepad_cards()
        else:
            if self._ds4_gamepad_cards_built:
                return
            self.ds4_key_press_time_opt = DoubleSpinBoxSettingCard(
                icon=FluentIcon.GAME, title='单次按键持续时间(秒)',
                content='自行调整，过小可能按键被吞，过大可能影响操作',
                parent=gamepad_group.view,
            )
            gamepad_group.addSettingCard(self.ds4_key_press_time_opt)
            for action in GameKeyAction:
                card = ComboBoxSettingCard(
                    icon=FluentIcon.GAME, title=action.value.label, options_enum=Ds4ButtonEnum,
                    parent=gamepad_group.view,
                )
                gamepad_group.addSettingCard(card)
                self._ds4_cards[action] = card
            self._ds4_gamepad_cards_built = True
            self._init_ds4_gamepad_cards()

    def _init_gamepad_cards(self) -> None:
        if not self._gamepad_cards_built:
            return
        if self._xbox_gamepad_cards_built:
            self._init_xbox_gamepad_cards()
        if self._ds4_gamepad_cards_built:
            self._init_ds4_gamepad_cards()

    def _init_xbox_gamepad_cards(self) -> None:
        self.xbox_key_press_time_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('xbox_key_press_time'))
        for action, card in self._xbox_cards.items():
            card.init_with_adapter(self.ctx.game_config.get_prop_adapter(f'xbox_key_{action.value.value}'))

    def _init_ds4_gamepad_cards(self) -> None:
        self.ds4_key_press_time_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('ds4_key_press_time'))
        for action, card in self._ds4_cards.items():
            card.init_with_adapter(self.ctx.game_config.get_prop_adapter(f'ds4_key_{action.value.value}'))

    def on_interface_shown(self) -> None:
        VerticalScrollInterface.on_interface_shown(self)

        self.input_way_opt.init_with_adapter(self.ctx.game_config.type_input_way_adapter)

        self.battle_loading_timeout_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('battle_loading_timeout'))

        self.background_mode_switch.init_with_adapter(self.ctx.game_config.get_prop_adapter('background_mode'))
        self.background_gamepad_type_opt.init_with_adapter(self.ctx.game_config.get_prop_adapter('background_gamepad_type'))
        self._init_background_action_cards()

        self.launch_argument_switch.init_with_adapter(self.ctx.game_config.get_prop_adapter('launch_argument'))
        self._init_launch_argument_cards()

        overlay_config = OverlayConfig()
        self.overlay_switch.setValue(overlay_config.display_mode != 'off', emit_signal=False)
        self._init_overlay_cards()

        self._init_keyboard_cards()
        self._init_gamepad_cards()

    def _toggle_gamepad_cards(self, index: int) -> None:
        """根据头部下拉框切换 Xbox/DS4 卡片可见性"""
        if not self._gamepad_cards_built:
            return
        self._ensure_gamepad_cards(index)
        is_xbox = index == 0

        if self._xbox_gamepad_cards_built:
            self.xbox_key_press_time_opt.setVisible(is_xbox)
            for card in self._xbox_cards.values():
                card.setVisible(is_xbox)

        if self._ds4_gamepad_cards_built:
            self.ds4_key_press_time_opt.setVisible(not is_xbox)
            for card in self._ds4_cards.values():
                card.setVisible(not is_xbox)

    def _on_background_gamepad_type_changed(self, *_) -> None:
        if self._background_action_cards_built:
            self._ensure_background_action_cards()
        self._toggle_action_cards()

    def _toggle_action_cards(self) -> None:
        """根据配置切换 Xbox/DS4 动作键卡片可见性。"""
        if not self._background_action_cards_built:
            return
        is_xbox = self.ctx.game_config.background_gamepad_type == GamepadTypeEnum.XBOX.value.value
        for card in self._xbox_action_cards.values():
            card.setVisible(is_xbox)
        for card in self._ds4_action_cards.values():
            card.setVisible(not is_xbox)

    def _on_overlay_theme_color_clicked(self) -> None:
        """弹调色盘选主题色，确认后写回配置并刷新 Overlay。"""
        config = OverlayConfig()
        dialog = ColorDialog(QColor(config.hud_theme_color), '请选择 Overlay 主题色', self)
        dialog.yesButton.setText('确定')
        dialog.cancelButton.setText('取消')
        if dialog.exec():
            config.hud_theme_color = dialog.color.name()
            self.overlay_theme_color_card.button.setText(config.hud_theme_color)
            self._refresh_overlay()

    def _on_overlay_appearance_changed(self, *_) -> None:
        """外观参数已由适配器写盘，这里让运行中的 Overlay 立刻应用。"""
        self._refresh_overlay()

    def _on_overlay_switch_changed(self, value: bool) -> None:
        """开关只切换档位：打开回到 normal，关闭落回 off，debug 档保留给调试按钮。"""
        config = OverlayConfig()
        if value:
            if config.display_mode == 'off':
                config.display_mode = 'normal'
        else:
            config.display_mode = 'off'
        self._refresh_overlay()

    def _refresh_overlay(self) -> None:
        """配置写盘后让运行中的 Overlay 立刻按新档位刷新。"""
        from one_dragon_qt.overlay.overlay_manager import OverlayManager

        manager = OverlayManager.instance()
        if manager is not None:
            manager.reload_config()

    def _on_background_mode_changed(self, value: bool) -> None:
        """后台模式开关变更时检查 vgamepad 是否可用。"""
        if value and not check_background_mode_available(self):
            self.background_mode_switch.setValue(False, emit_signal=False)
            self.ctx.game_config.background_mode = False

    def _on_hdr_enable_clicked(self) -> None:
        self.hdr_btn_enable.setEnabled(False)
        self.hdr_btn_disable.setEnabled(True)
        cmd_utils.run_command(['reg', 'add', 'HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences',
                               '/v', self.ctx.game_account_config.game_path, '/d', 'AutoHDREnable=2097;', '/f'])

    def _on_hdr_disable_clicked(self) -> None:
        self.hdr_btn_disable.setEnabled(False)
        self.hdr_btn_enable.setEnabled(True)
        cmd_utils.run_command(['reg', 'add', 'HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences',
                               '/v', self.ctx.game_account_config.game_path, '/d', 'AutoHDREnable=2096;', '/f'])
