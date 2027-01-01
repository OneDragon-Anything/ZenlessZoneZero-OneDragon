import contextlib
import json
from collections.abc import Callable

import cv2
import numpy as np
from cv2.typing import MatLike
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIcon, PushButton, SettingCard

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.controller.pc_clipboard import PcClipboard
from one_dragon.base.push.curl_generator import CurlGenerator
from one_dragon.base.push.push_channel import PushChannel
from one_dragon.base.push.push_channel_config import (
    FieldTypeEnum,
    PushChannelConfigField,
)
from one_dragon.base.push.push_config import PushProxy
from one_dragon.base.push.push_email_services import PushEmailServices
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.column import PageColumn
from one_dragon_qt.widgets.info_bar import InfoBar, InfoBarPosition
from one_dragon_qt.widgets.setting_card.code_editor_setting_card import (
    CodeEditorSettingCard,
)
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.editable_combo_box_setting_card import (
    EditableComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.expand_setting_card_group import (
    ExpandSettingCardGroup,
)
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.setting_card.key_value_setting_card import (
    KeyValueSettingCard,
)
from one_dragon_qt.widgets.setting_card.multi_push_setting_card import (
    MultiPushSettingCard,
)
from one_dragon_qt.widgets.setting_card.qq_bot_bind_card import QQBotBindCard
from one_dragon_qt.widgets.setting_card.setting_card_column import SettingCardColumn
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from one_dragon_qt.widgets.setting_card.yaml_config_adapter import YamlConfigAdapter
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface


class PushTestRunner(QThread):
    """后台发送测试推送 避免网络请求卡住界面线程。"""

    # 不能用 finished 命名 会遮蔽 QThread 内置的线程结束信号
    push_done = Signal(bool, str)

    def __init__(self, push_func: Callable[[], tuple[bool, str]]) -> None:
        super().__init__()
        self._push_func: Callable[[], tuple[bool, str]] = push_func

    def run(self) -> None:
        try:
            ok, msg = self._push_func()
        except Exception as e:
            ok, msg = False, f'测试推送失败: {e}'

        self.push_done.emit(ok, msg)


class SettingPushInterface(VerticalScrollInterface):

    def __init__(self, ctx, parent=None):

        VerticalScrollInterface.__init__(
            self,
            object_name='setting_push_interface',
            content_widget=None, parent=parent,
            nav_text_cn='通知设置',
            nav_icon=FluentIcon.MESSAGE
        )
        self.ctx = ctx
        self._error_bar: InfoBar | None = None
        self._info_bar: InfoBar | None = None
        self._push_test_runner: PushTestRunner | None = None
        self.push_channel_cards: dict[str, list[QWidget]] = {}
        self._page_shown: bool = False

    def get_content_widget(self) -> QWidget:
        content_widget = PageColumn()

        self.help_opt = HelpCard(
            title='设置说明',
            content='配置运行通知的推送方式或渠道，所有已配置的渠道都会启用',
            parent=content_widget,
        )
        content_widget.add_widget(self.help_opt)

        card_column = SettingCardColumn(parent=content_widget)

        self.title_opt = TextSettingCard(
            icon=FluentIcon.MESSAGE,
            title='自定义通知标题',
            input_placeholder='一条龙运行通知',
            parent=card_column,
        )
        card_column.add_widget(self.title_opt)

        self.send_image_opt = SwitchSettingCard(
            icon=FluentIcon.PHOTO, title='通知中附带图片', parent=card_column,
        )
        card_column.add_widget(self.send_image_opt)

        self.proxy_opt = ComboBoxSettingCard(
            icon=FluentIcon.GLOBE,
            title='代理设置',
            options_enum=PushProxy,
            parent=card_column,
        )
        self.proxy_opt.value_changed.connect(self._set_proxy_input_visibility)
        card_column.add_widget(self.proxy_opt)

        self.proxy_input_opt = TextSettingCard(
            icon=FluentIcon.GLOBE,
            title='个人代理地址',
            parent=card_column,
        )
        card_column.add_widget(self.proxy_input_opt)

        self.test_current_btn = PushButton(text='测试当前方式', icon=FluentIcon.SEND, parent=self)
        self.test_current_btn.clicked.connect(self._send_test_message)
        self.test_all_btn = PushButton(text='测试全部', icon=FluentIcon.SEND_FILL, parent=self)
        self.test_all_btn.clicked.connect(self._send_test_all_message)

        self.test_notification_card = MultiPushSettingCard(
            icon=FluentIcon.MESSAGE,
            title='测试通知方式',
            content='发送测试消息验证通知配置',
            btn_list=[self.test_current_btn, self.test_all_btn],
            parent=card_column,
        )
        card_column.add_widget(self.test_notification_card)
        content_widget.add_widget(card_column)

        # 通知方式 — 手风琴组：下拉框作为头部，渠道配置项作为子卡片
        self.notification_method_opt = ComboBoxSettingCard(
            icon=FluentIcon.MESSAGE,
            title='通知方式',
            options_list=[
                ConfigItem(label=i.channel_name, value=i.channel_id)
                for i in self.ctx.push_service.channels
            ]
        )
        self.notification_method_opt.value_changed.connect(self._update_notification_ui)

        channel_group = ExpandSettingCardGroup(
            icon=FluentIcon.MESSAGE, title='通知方式', parent=content_widget,
        )
        self.channel_group = channel_group
        channel_group.addHeaderWidget(self.notification_method_opt.combo_box)
        content_widget.add_widget(channel_group)

        channel_group.setExpand(True)

        return content_widget

    def _get_channel(self, channel_id: str) -> PushChannel | None:
        for channel in self.ctx.push_service.channels:
            if channel.channel_id == channel_id:
                return channel
        return None

    def _ensure_channel_cards(self, channel_id: str) -> list[QWidget]:
        """只构建当前选中渠道的卡片，避免首次打开页面时一次性创建所有隐藏渠道。"""
        existing = self.push_channel_cards.get(channel_id)
        if existing is not None:
            return existing

        channel = self._get_channel(channel_id)
        if channel is None:
            return []

        channel_cards: list[QWidget] = []
        if channel.channel_id == 'SMTP':
            channel_cards.append(self._get_email_service_opt())
        elif channel.channel_id == 'WEBHOOK':
            channel_cards.append(self._get_curl_btn())

        for field in channel.config_schema:
            # QQ 官方机器人的绑定按钮放在接收方字段上方
            if channel.channel_id == 'QQ_BOT' and field.var_suffix == 'OPENID':
                channel_cards.append(self._get_qq_bot_bind_card())

            card = self._create_card(channel.channel_id, field)
            channel_cards.append(card)

        self.channel_group.addSettingCards(channel_cards)

        self.push_channel_cards[channel_id] = channel_cards
        if self._page_shown:
            self._init_channel_card_adapters(channel)
        return channel_cards

    def _get_curl_btn(self) -> MultiPushSettingCard:
        if not hasattr(self, 'curl_btn'):
            self.pwsh_curl_btn = PushButton(text='PowerShell 风格', parent=self.channel_group.view)
            self.pwsh_curl_btn.clicked.connect(lambda: self._generate_curl('pwsh'))
            self.unix_curl_btn = PushButton(text='Unix 风格', parent=self.channel_group.view)
            self.unix_curl_btn.clicked.connect(lambda: self._generate_curl('unix'))
            self.curl_btn = MultiPushSettingCard(
                icon=FluentIcon.CODE, title='生成 cURL 命令',
                btn_list=[self.pwsh_curl_btn, self.unix_curl_btn],
                parent=self.channel_group.view,
            )
        return self.curl_btn

    def _get_email_service_opt(self) -> EditableComboBoxSettingCard:
        if not hasattr(self, 'email_service_opt'):
            email_services = PushEmailServices.load_services()
            service_options = [ConfigItem(label=name, value=name, desc="") for name in email_services]
            self.email_service_opt = EditableComboBoxSettingCard(
                icon=FluentIcon.MESSAGE,
                title='邮箱服务选择',
                options_list=service_options,
                input_placeholder='选择后自动填充相关配置',
                parent=self.channel_group.view,
            )
            self.email_service_opt.value_changed.connect(lambda idx, val: self._on_email_service_selected(val))
            self.email_service_opt.combo_box.setFixedWidth(320)
            self.email_service_opt.combo_box.setCurrentIndex(-1)
        return self.email_service_opt

    def _get_qq_bot_bind_card(self) -> QQBotBindCard:
        if not hasattr(self, 'qq_bot_bind_card'):
            # QQ 官方机器人的接收方 openid 只能从机器人网关收到的事件里取，用绑定按钮自动回填
            self.qq_bot_bind_card = QQBotBindCard(
                get_app_credentials=self._get_qq_bot_credentials,
                parent=self.channel_group.view,
            )
            self.qq_bot_bind_card.openid_bound.connect(self._on_qq_bot_openid_bound)
            self.qq_bot_bind_card.bind_failed.connect(self._show_error_message)
        return self.qq_bot_bind_card

    def _init_channel_card_adapters(self, channel: PushChannel) -> None:
        config = self.ctx.push_service.push_config
        channel_id = channel.channel_id
        for field in channel.config_schema:
            var_name = self._get_channel_field_card_name(channel_id, field)
            config_key = self.ctx.push_service.push_config.get_channel_config_key(channel_id, field.var_suffix)
            card = getattr(self, var_name, None)
            if card is not None:
                card.init_with_adapter(get_prop_adapter(config, config_key))

    def _create_card(self, channel_id: str, field: PushChannelConfigField) -> QWidget:
        """
        根据推送渠道所需的配置字段 动态创建配置组件

        Args:
            channel_id: 推送渠道ID
            field: 配置字段

        Returns:
            QWidget: 配置组件
        """

        """"""
        var_name = self._get_channel_field_card_name(channel_id, field)
        title = field.title
        card_type = field.field_type
        is_required = field.required

        # 如果是必选项，在标题后添加红色星号
        if is_required:
            title += " <span style='color: #ff6b6b;'>*</span>"

        if card_type == FieldTypeEnum.COMBO:
            options = field.options
            card = ComboBoxSettingCard(
                icon=getattr(FluentIcon, field.icon),
                title=title,
                options_list=[ConfigItem(label=opt, value=opt) for opt in options],
                parent=self.channel_group.view,
            )
        elif card_type == FieldTypeEnum.KEY_VALUE:
            card = KeyValueSettingCard(
                icon=getattr(FluentIcon, field.icon),
                title=title,
                parent=self.channel_group.view,
            )
        elif card_type == FieldTypeEnum.CODE_EDITOR:
            card = CodeEditorSettingCard(
                icon=getattr(FluentIcon, field.icon),
                title=title,
                parent=self.channel_group.view,
            )
        else:  # 默认为 text
            card = TextSettingCard(
                icon=getattr(FluentIcon, field.icon),
                title=title,
                input_max_width=320,
                input_placeholder=field.placeholder,
                parent=self.channel_group.view,
            )

        card.setObjectName(var_name)
        card.setVisible(False)
        setattr(self, var_name, card)
        return card

    def _get_channel_field_card_name(self, channel_id: str, field: PushChannelConfigField) -> str:
        """
        获取推送渠道的配置字段的组件名称

        Args:
            channel_id: 推送渠道ID
            field: 推送渠道的配置字段

        Returns:
            str: 组件名称
        """
        return f"{channel_id}_{field.var_suffix}_push_card".lower()

    def _send_test_message(self):
        """发送测试消息到当前选择的通知方式"""
        selected_method = self.notification_method_opt.getValue()
        test_method = str(selected_method)
        if test_method == "WEBHOOK":
            # 如果是Webhook方式，先验证配置
            try:
                self._validate_webhook_config()
            except ValueError as e:
                self._show_error_message(str(e))
                return

        self._start_test_push(test_method, "已向当前通知方式发送测试消息")

    def _send_test_all_message(self):
        """发送测试消息到所有已配置的通知方式"""
        self._start_test_push(None, "已向所有已配置的通知方式发送测试消息")

    def _start_test_push(self, channel_id: str | None, success_msg: str) -> None:
        """
        后台发送测试推送 避免网络请求卡住界面线程

        推送期间禁用按钮 既提示正在发送 也避免连点堆积多次推送。

        Args:
            channel_id: 推送渠道ID 为空时使用所有通过配置校验的渠道
            success_msg: 推送成功时的提示文案
        """
        # 上一次未结束时直接返回 覆盖字段会让仍在运行的线程被回收导致崩溃
        if self._push_test_runner is not None and self._push_test_runner.isRunning():
            return

        # 先生成截图再禁用按钮 生成失败时按钮仍可点击 不会卡在禁用状态
        image = self._get_test_screenshot()

        self.test_current_btn.setDisabled(True)
        self.test_all_btn.setDisabled(True)
        self._clear_error_bar()
        self._info_bar = InfoBar.info(
            title='提示',
            content="正在发送测试消息...",
            orient=InfoBarPosition.TOP,
            isClosable=True,
            duration=-1,
            parent=self
        )

        def push_test() -> tuple[bool, str]:
            ok, msg = self.ctx.push_service.push(
                title=gt('测试推送通知'),
                content=gt('这是一条测试消息'),
                image=image,
                channel_id=channel_id,
            )
            # 单渠道成功时渠道也会回「推送成功」这类文案 只有全渠道的空 msg 才代表全部成功
            return ok, ('' if ok and channel_id is not None else msg)

        self._push_test_runner = PushTestRunner(push_func=push_test)
        self._push_test_runner.push_done.connect(
            lambda ok, msg: self._on_test_push_finished(ok, msg, success_msg)
        )
        self._push_test_runner.start()

    def _on_test_push_finished(self, ok: bool, msg: str, success_msg: str) -> None:
        """测试推送结束后的界面反馈"""
        self.test_current_btn.setDisabled(False)
        self.test_all_btn.setDisabled(False)

        if self._info_bar is not None:
            with contextlib.suppress(RuntimeError):
                self._info_bar.close()
            self._info_bar = None

        # 部分渠道失败时 ok 仍为 True 错误信息通过 msg 带回来
        if not ok or len(msg) > 0:
            self._show_error_message(msg if msg else "测试推送失败")
        else:
            self._show_success_message(success_msg)

    def _get_test_screenshot(self) -> MatLike | None:
        """生成通知测试用标准色相图。"""
        if not self.ctx.push_service.push_config.send_image:
            return None

        size = 600
        center = size // 2
        y, x = np.ogrid[:size, :size]
        dx = x - center
        dy = center - y
        radius = np.sqrt(dx * dx + dy * dy)
        angle = (np.arctan2(dy, dx) + 2 * np.pi) % (2 * np.pi)

        hsv = np.zeros((size, size, 3), dtype=np.uint8)
        hsv[:, :, 0] = (angle * 180 / np.pi / 2).astype(np.uint8)
        hsv[:, :, 1] = np.clip(radius / (size / 2) * 255, 0, 255).astype(np.uint8)
        hsv[:, :, 2] = 255

        image = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        image[radius > center] = (45, 45, 45)
        cv2.circle(image, (center, center), center - 2, (255, 255, 255), 2)
        return image

    def _on_email_service_selected(self, text):
        config = PushEmailServices.get_configs(str(text))
        if config:
            # 自动填充SMTP相关卡片
            smtp_server = config["host"]
            smtp_port = config.get("port", 465)
            smtp_ssl = str(config.get("secure", True)).lower() if "secure" in config else "true"
            # 找到对应的TextSettingCard并赋值
            server_card: SettingCard = getattr(self, "smtp_server_push_card", None)
            if server_card is not None:
                host = f"{smtp_server}:{smtp_port}"
                server_card.setValue(host)
                adapter: YamlConfigAdapter = getattr(server_card, "adapter", None)
                if adapter is not None:
                    adapter.set_value(host)
            ssl_card: SettingCard = getattr(self, "smtp_ssl_push_card", None)
            if ssl_card is not None:
                ssl_card.setValue(smtp_ssl)
                adapter: YamlConfigAdapter = getattr(ssl_card, "adapter", None)
                if adapter is not None:
                    adapter.set_value(smtp_ssl)

    def _update_notification_ui(self):
        """根据选择的通知方式更新界面"""
        selected_method = self.notification_method_opt.getValue()
        if selected_method is not None:
            self._ensure_channel_cards(str(selected_method))

        for method_name, method_cards in self.push_channel_cards.items():
            is_selected = (method_name == selected_method)
            for card in method_cards:
                card.setVisible(is_selected)

    def _set_proxy_input_visibility(self):
        """设置代理输入框的可见性"""
        self.proxy_input_opt.setVisible(self.proxy_opt.getValue() == PushProxy.PERSONAL.value.value)

    def _get_qq_bot_credentials(self) -> tuple[str, str]:
        """取 QQ 机器人配置里的 AppID 与 AppSecret"""
        channel_config = self.ctx.push_service.get_channel_config('QQ_BOT')
        return channel_config.get('APP_ID', ''), channel_config.get('CLIENT_SECRET', '')

    def _on_qq_bot_openid_bound(self, is_group: bool, openid: str) -> None:
        """绑定成功，写进配置并回填输入框"""
        field_name = 'GROUP_OPENID' if is_group else 'OPENID'
        self.ctx.push_service.push_config.update_channel_config_value('QQ_BOT', field_name, openid)

        card: TextSettingCard | None = getattr(self, f'qq_bot_{field_name.lower()}_push_card', None)
        if card is not None:
            card.setValue(openid)
            if card.adapter is not None:
                card.adapter.set_value(openid)

        self._show_success_message('绑定成功')

    def on_interface_shown(self) -> None:
        VerticalScrollInterface.on_interface_shown(self)

        config = self.ctx.push_service.push_config

        self.title_opt.init_with_adapter(get_prop_adapter(self.ctx.notify_config, 'title'))
        self.send_image_opt.init_with_adapter(get_prop_adapter(config, 'send_image'))
        self.proxy_opt.init_with_adapter(get_prop_adapter(config, 'proxy'))
        self.proxy_input_opt.init_with_adapter(get_prop_adapter(self.ctx.env_config, 'personal_proxy'))

        # 动态初始化当前已构建渠道的卡片
        self._page_shown = True
        for channel_id in list(self.push_channel_cards):
            channel = self._get_channel(channel_id)
            if channel is not None:
                self._init_channel_card_adapters(channel)

        # 初始更新界面状态
        self._update_notification_ui()
        self._set_proxy_input_visibility()

    def _generate_curl(self, style: str):
        """生成 cURL 示例命令"""
        # 获取配置
        original_config = self.ctx.push_service.get_channel_config('WEBHOOK')
        config = {}
        for key, value in original_config.items():
            config[key.lower()] = value

        # 检查必需的 URL 配置
        if not config['url']:
            self._show_error_message("请先配置 Webhook URL")
            return

        # 使用 CurlGenerator 处理配置
        curl_generator = CurlGenerator()
        curl_command = curl_generator.generate_curl_command(config, style)

        if not curl_command:
            self._show_error_message("Webhook URL 不能为空")
            return

        # 复制到剪贴板
        PcClipboard.copy_string(curl_command)
        self._show_success_message("cURL 命令已复制到剪贴板！")

    def _validate_webhook_config(self) -> None:
        """
        验证Webhook配置
        验证失败时抛出异常
        """
        config = self.ctx.push_service.get_channel_config('WEBHOOK')
        url = config.get('URL')
        if not url:
            raise ValueError("Webhook URL 未配置，无法推送")

        body = config.get('BODY')
        headers = config.get('HEADERS')
        content_type = config.get('CONTENT_TYPE')

        # 检查是否包含 $content
        if not any('$content' in str(field) for field in [url, body, headers]):
            raise ValueError("URL、请求头或者请求体中必须包含 $content 变量")

        # 如果是JSON格式，验证JSON的合法性
        if content_type == "application/json" and not self._validate_json_format(body):
            raise ValueError("请求体不是合法的JSON格式")

        if headers and headers != "{}" and not self._validate_json_format(headers):
            raise ValueError("请求头不是合法的JSON格式")

    def _validate_json_format(self, json_str: str) -> bool:
        """验证JSON格式的合法性"""
        try:
            json.loads(json_str)
            return True
        except (json.JSONDecodeError, TypeError):
            return False

    def _clear_error_bar(self) -> None:
        """关闭常驻的错误提示"""
        if self._error_bar is None:
            return

        # 用户手动点掉后底层对象可能已被删除
        with contextlib.suppress(RuntimeError):
            self._error_bar.close()
        self._error_bar = None

    def _show_success_message(self, message: str):
        """显示成功消息提示"""
        self._clear_error_bar()
        InfoBar.success(
            title='成功',
            content=message,
            orient=InfoBarPosition.TOP,
            isClosable=True,
            duration=3000,
            parent=self
        )

    def _show_error_message(self, message: str):
        """显示错误消息提示，不自动消失，新的错误替换旧的"""
        self._clear_error_bar()
        self._error_bar = InfoBar.error(
            title='错误',
            content=message,
            orient=InfoBarPosition.TOP,
            isClosable=True,
            duration=-1,
            parent=self
        )
