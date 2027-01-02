import webbrowser

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import (
    FluentIcon,
    PrimaryPushButton,
    PushButton,
)

from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
from one_dragon.envs.env_config import ProxyTypeEnum
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.utils.layout_utils import Margins
from one_dragon_qt.widgets.column import PageColumn
from one_dragon_qt.widgets.horizontal_setting_card_group import (
    HorizontalSettingCardGroup,
)
from one_dragon_qt.widgets.label import SubtitleLabel
from one_dragon_qt.widgets.resource_download_dialog import (
    build_resource_source_options,
)
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.setting_card_group import SettingCardGroup
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface


class SourceConfigInterface(VerticalScrollInterface):
    """源配置界面"""

    finished = Signal(bool)

    def __init__(self, ctx: OneDragonEnvContext, parent=None):
        VerticalScrollInterface.__init__(
            self,
            content_widget=None,
            object_name='source_config_interface',
            parent=parent,
            nav_text_cn='源配置',
            nav_icon=FluentIcon.GLOBE
        )
        self.ctx = ctx

    def get_content_widget(self) -> QWidget:
        """获取内容组件"""
        content_widget = PageColumn(self, margins=Margins(40, 40, 40, 40))

        # 标题
        title_label = SubtitleLabel(content_widget)
        title_label.setText(gt('配置源'))
        content_widget.add_widget(title_label, alignment=Qt.AlignmentFlag.AlignCenter)

        # 地区选择和确认按钮的水平布局
        region_confirm_widget = QWidget(content_widget)
        region_confirm_layout = QHBoxLayout(region_confirm_widget)
        region_confirm_layout.setContentsMargins(0, 0, 0, 0)
        region_confirm_layout.setSpacing(10)

        self.region_opt = ComboBoxSettingCard(
            icon=FluentIcon.GLOBE,
            title='地区选择',
            options_list=self.ctx.repo_config.region_options,
            parent=region_confirm_widget,
        )
        self.region_opt.value_changed.connect(self._on_region_changed)

        self.confirm_btn = PrimaryPushButton(text=gt('确认配置'), parent=region_confirm_widget)
        self.confirm_btn.setFixedSize(120, 40)
        self.confirm_btn.clicked.connect(lambda: self.finished.emit(True))
        self.confirm_btn.clicked.connect(self._init_proxy)

        region_confirm_layout.addWidget(self.region_opt, 1)
        region_confirm_layout.addWidget(self.confirm_btn, 0)

        content_widget.add_widget(region_confirm_widget, alignment=Qt.AlignmentFlag.AlignCenter)

        # 高级配置组
        self.advanced_group = self.get_advanced_group(content_widget)
        content_widget.add_widget(self.advanced_group)

        # 链接按钮行
        self.links_widget = self.get_links_widget(content_widget)
        content_widget.add_widget(self.links_widget, alignment=Qt.AlignmentFlag.AlignCenter)

        return content_widget

    def get_advanced_group(self, parent: QWidget | None = None) -> QWidget:
        advanced_group = SettingCardGroup(gt('配置源'), parent=parent, top_spacing=0)
        advanced_group.titleLabel.setVisible(False)

        # 源
        source_group = SettingCardGroup(gt('源'), parent=advanced_group)

        self.repository_url_opt = ComboBoxSettingCard(
            icon=FluentIcon.CODE,
            title='代码仓库',
            content='自动模式优先使用上次成功源',
            options_list=self.ctx.repo_config.repository_options,
            parent=source_group,
        )
        self.repository_url_opt.value_changed.connect(lambda: self.ctx.git_service.update_remote())

        self.env_source_opt = ComboBoxSettingCard(
            icon=FluentIcon.CLOUD_DOWNLOAD,
            title='环境下载源',
            options_list=self.ctx.repo_config.get_source_options('env_source'),
            parent=source_group,
        )

        self.pip_source_opt = ComboBoxSettingCard(
            icon=FluentIcon.APPLICATION,
            title='Pip源',
            options_list=self.ctx.repo_config.get_source_options('pip_source'),
            parent=source_group,
        )

        self.resource_source_opt = ComboBoxSettingCard(
            icon=FluentIcon.CLOUD,
            title='资源下载源',
            content='模型等资源的下载源 自动模式按系统语言推荐',
            options_list=build_resource_source_options(self.ctx.env_config),
            parent=source_group,
        )

        # 创建横向布局组件
        first_row = HorizontalSettingCardGroup(
            [self.repository_url_opt],
            parent=source_group,
        )
        second_row = HorizontalSettingCardGroup(
            [self.env_source_opt, self.pip_source_opt],
            parent=source_group,
        )

        # 将横向布局组件添加到源组
        source_group.addSettingCard(first_row)
        source_group.addSettingCard(second_row)
        source_group.addSettingCard(self.resource_source_opt)
        advanced_group.addSettingCard(source_group)

        # 网络代理设置
        proxy_group = SettingCardGroup(gt('网络代理设置'), parent=advanced_group)

        self.proxy_type_opt = ComboBoxSettingCard(
            icon=FluentIcon.GLOBE,
            title='代理类型',
            options_enum=ProxyTypeEnum,
            parent=proxy_group,
        )
        self.proxy_type_opt.value_changed.connect(self._update_proxy_ui)

        self.proxy_url_input = TextSettingCard(
            icon=FluentIcon.WIFI,
            title='代理地址',
            parent=proxy_group,
        )

        proxy_group.addSettingCards([self.proxy_type_opt, self.proxy_url_input])
        advanced_group.addSettingCard(proxy_group)

        return advanced_group

    def get_links_widget(self, parent: QWidget | None = None) -> QWidget:
        """创建并返回底部的横向链接按钮行（不带标题）"""
        links_widget = QWidget(parent)
        links_layout = QHBoxLayout(links_widget)
        links_layout.setContentsMargins(0, 0, 0, 0)
        links_layout.setSpacing(60)

        # 官网按钮
        self.website_btn = PushButton(icon=FluentIcon.HOME, text=gt('官网'), parent=links_widget)
        self.website_btn.setFixedSize(140, 35)
        self.website_btn.clicked.connect(self._on_website_clicked)
        links_layout.addWidget(self.website_btn)

        # GitHub仓库按钮
        self.github_btn = PushButton(icon=FluentIcon.GITHUB, text=gt('开源地址'), parent=links_widget)
        self.github_btn.setFixedSize(140, 35)
        self.github_btn.clicked.connect(self._on_github_clicked)
        links_layout.addWidget(self.github_btn)

        # 帮助文档按钮
        self.help_btn = PushButton(icon=FluentIcon.DICTIONARY, text=gt('帮助文档'), parent=links_widget)
        self.help_btn.setFixedSize(140, 35)
        self.help_btn.clicked.connect(self._on_help_clicked)
        links_layout.addWidget(self.help_btn)

        # 官方社区按钮
        self.qq_channel_btn = PushButton(icon=FluentIcon.CHAT, text=gt('官方社区'), parent=links_widget)
        self.qq_channel_btn.setFixedSize(140, 35)
        self.qq_channel_btn.clicked.connect(self._on_qq_channel_clicked)
        links_layout.addWidget(self.qq_channel_btn)

        return links_widget

    def _on_region_changed(self, _index: int, value: str):
        region = self.ctx.repo_config.get_region_preset(value)
        if region is None:
            return

        repository = self.ctx.repo_config.find_repository(region.repository_id)
        if repository is not None:
            self.ctx.env_config.repository_url = repository.url
        for property_name, property_value in region.values.items():
            self.ctx.env_config.update(property_name, property_value)
        self._init_config_values()

    def _init_config_values(self):
        """初始化配置值显示"""
        self.repository_url_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('repository_url'))
        self.resource_source_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('resource_source'))
        self.env_source_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('env_source'))
        self.pip_source_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('pip_source'))
        self.proxy_type_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('proxy_type'))

        self._update_proxy_ui()

    def _update_proxy_ui(self):
        """更新代理界面显示"""
        current_proxy_type = self.ctx.env_config.proxy_type
        if current_proxy_type == ProxyTypeEnum.PERSONAL.value.value:
            self.proxy_url_input.init_with_adapter(self.ctx.env_config.get_prop_adapter('personal_proxy'))
            self.proxy_url_input.titleLabel.setText(gt('个人代理地址'))
            self.proxy_url_input.line_edit.setPlaceholderText('http://127.0.0.1:7890')
            self.proxy_url_input.setVisible(True)
        elif current_proxy_type == ProxyTypeEnum.GHPROXY.value.value:
            self.proxy_url_input.init_with_adapter(self.ctx.env_config.get_prop_adapter('gh_proxy_url'))
            self.proxy_url_input.titleLabel.setText(gt('免费代理地址'))
            self.proxy_url_input.line_edit.setPlaceholderText('https://ghproxy.link/')
            self.proxy_url_input.setVisible(True)
        else:
            self.proxy_url_input.setVisible(False)

    def _init_proxy(self):
        """初始化代理设置"""
        self.ctx.env_config.init_system_proxy()

    def on_interface_shown(self):
        VerticalScrollInterface.on_interface_shown(self)
        self._init_config_values()
    def _on_website_clicked(self):
        """点击官网按钮时打开官网"""
        webbrowser.open(self.ctx.project_config.home_page_link)

    def _on_github_clicked(self):
        """点击GitHub按钮时打开GitHub仓库"""
        webbrowser.open(self.ctx.project_config.github_homepage)

    def _on_help_clicked(self):
        """点击帮助按钮时打开排障文档"""
        webbrowser.open(self.ctx.project_config.doc_link)

    def _on_qq_channel_clicked(self):
        """点击官方社区按钮时打开官方社区"""
        webbrowser.open(self.ctx.project_config.qq_link)
