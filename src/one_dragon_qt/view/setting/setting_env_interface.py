from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    FluentIcon,
    HyperlinkButton,
    PushButton,
)

from one_dragon.base.operation.one_dragon_context import OneDragonContext
from one_dragon.envs.env_config import ProxyTypeEnum, ScreenshotMethodEnum
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.column import PageColumn
from one_dragon_qt.widgets.info_bar import InfoBar, InfoBarPosition
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.help_card import HelpCard
from one_dragon_qt.widgets.setting_card.key_setting_card import KeySettingCard
from one_dragon_qt.widgets.setting_card.setting_card_group import SettingCardGroup
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface


class SettingEnvInterface(VerticalScrollInterface):

    def __init__(self, ctx: OneDragonContext, parent=None):
        self.ctx: OneDragonContext = ctx

        VerticalScrollInterface.__init__(
            self,
            object_name='setting_env_interface',
            content_widget=None, parent=parent,
            nav_text_cn='脚本环境'
        )

    def get_content_widget(self) -> QWidget:
        content_widget = PageColumn()

        self.help_opt = HelpCard(
            title='设置说明',
            content='不清楚用途时建议保持默认，下载失败或无法截图时再按说明调整',
            parent=content_widget,
        )
        content_widget.add_widget(self.help_opt)
        content_widget.add_widget(self._init_basic_group(content_widget))
        content_widget.add_widget(self._init_python_group(content_widget))
        content_widget.add_widget(self._init_web_group(content_widget))
        content_widget.add_widget(self._init_key_group(content_widget))

        return content_widget

    def _init_basic_group(self, parent: QWidget) -> SettingCardGroup:
        basic_group = SettingCardGroup(gt('基础'), parent=parent)

        self.screenshot_method_opt = ComboBoxSettingCard(
            icon=FluentIcon.CAMERA, title='截图方法', content='前台要求窗口无遮挡，后台要求窗口不被最小化',
            options_enum=ScreenshotMethodEnum,
            parent=basic_group,
        )
        self.screenshot_method_opt.value_changed.connect(lambda: self.ctx.init_controller())
        basic_group.addSettingCard(self.screenshot_method_opt)

        self.debug_opt = SwitchSettingCard(
            icon=FluentIcon.SEARCH, title='调试模式', content='正常无需开启',
            parent=basic_group,
        )
        self.debug_opt.value_changed.connect(lambda: self.ctx.init_async())
        basic_group.addSettingCard(self.debug_opt)

        self.developer_mode_opt = SwitchSettingCard(
            icon=FluentIcon.DEVELOPER_TOOLS,
            title='开发者模式',
            content='关闭后隐藏开发工具和实验功能，已有配置不会改变',
            parent=basic_group,
        )
        self.developer_mode_opt.value_changed.connect(self._on_developer_mode_changed)
        basic_group.addSettingCard(self.developer_mode_opt)

        self.copy_screenshot_opt = SwitchSettingCard(
            icon=FluentIcon.CAMERA, title='复制截图到剪贴板',
            content='按下截图按键时，自动将截图复制到剪贴板',
            parent=basic_group,
        )
        basic_group.addSettingCard(self.copy_screenshot_opt)

        return basic_group

    def _init_python_group(self, parent: QWidget) -> SettingCardGroup:
        python_group = SettingCardGroup(gt('Python相关'), parent=parent)

        self.pip_source_opt = ComboBoxSettingCard(
            icon=FluentIcon.GLOBE,
            title='Pip源',
            options_list=self.ctx.repo_config.get_source_options('pip_source'),
            parent=python_group,
        )
        self.pip_choose_best_btn = PushButton(gt('自动测速选择'), self)
        self.pip_choose_best_btn.clicked.connect(self.on_pip_choose_best_clicked)
        self.pip_source_opt.hBoxLayout.addWidget(self.pip_choose_best_btn, 0, Qt.AlignmentFlag.AlignRight)
        self.pip_source_opt.hBoxLayout.addSpacing(16)
        python_group.addSettingCard(self.pip_source_opt)

        return python_group

    def _init_web_group(self, parent: QWidget) -> SettingCardGroup:
        web_group = SettingCardGroup(gt('网络相关'), parent=parent)

        self.proxy_type_opt = ComboBoxSettingCard(
            icon=FluentIcon.GLOBE, title='网络代理', content='免费代理仅能加速工具和模型下载，无法加速代码同步',
            options_enum=ProxyTypeEnum,
            parent=web_group,
        )
        self.proxy_type_opt.value_changed.connect(self._on_proxy_type_changed)
        web_group.addSettingCard(self.proxy_type_opt)

        self.personal_proxy_input = TextSettingCard(
            icon=FluentIcon.WIFI, title='个人代理',
            input_placeholder='http://127.0.0.1:7890',
            parent=web_group,
        )
        self.personal_proxy_input.value_changed.connect(lambda: self._on_proxy_changed())
        web_group.addSettingCard(self.personal_proxy_input)

        self.gh_proxy_url_opt = TextSettingCard(
            icon=FluentIcon.GLOBE, title='免费代理',
            parent=web_group,
        )
        web_group.addSettingCard(self.gh_proxy_url_opt)

        self.auto_fetch_gh_proxy_url_opt = SwitchSettingCard(
            icon=FluentIcon.SYNC, title='自动获取免费代理地址', content='获取失败时 可前往 https://ghproxy.link/ 查看自行更新',
            parent=web_group,
        )
        self.fetch_gh_proxy_url_btn = PushButton(gt('获取'), self)
        self.fetch_gh_proxy_url_btn.clicked.connect(self.on_fetch_gh_proxy_url_clicked)
        self.auto_fetch_gh_proxy_url_opt.hBoxLayout.addWidget(self.fetch_gh_proxy_url_btn, 0, Qt.AlignmentFlag.AlignRight)
        self.auto_fetch_gh_proxy_url_opt.hBoxLayout.addSpacing(16)

        self.goto_gh_proxy_link_btn = HyperlinkButton('https://ghproxy.link', gt('前往'), self)
        self.auto_fetch_gh_proxy_url_opt.hBoxLayout.addWidget(self.goto_gh_proxy_link_btn, 0, Qt.AlignmentFlag.AlignRight)
        self.auto_fetch_gh_proxy_url_opt.hBoxLayout.addSpacing(16)

        web_group.addSettingCard(self.auto_fetch_gh_proxy_url_opt)

        return web_group

    def _init_key_group(self, parent: QWidget) -> SettingCardGroup:
        key_group = SettingCardGroup(gt('脚本按键'), parent=parent)

        self.key_start_running_input = KeySettingCard(
            icon=FluentIcon.PLAY, title='开始运行', content='开始、暂停、恢复某个应用',
            parent=key_group,
        )
        key_group.addSettingCard(self.key_start_running_input)

        self.key_stop_running_input = KeySettingCard(
            icon=FluentIcon.CLOSE, title='停止运行', content='停止正在运行的应用，不能恢复',
            parent=key_group,
        )
        key_group.addSettingCard(self.key_stop_running_input)

        self.key_screenshot_input = KeySettingCard(
            icon=FluentIcon.CAMERA, title='游戏截图', content='用于开发、提交bug。会自动对UID打码，保存在 .debug/images/ 文件夹中',
            parent=key_group,
        )
        key_group.addSettingCard(self.key_screenshot_input)

        self.key_debug_input = KeySettingCard(
            icon=FluentIcon.MOVE, title='调试按钮', content='用于开发，部分应用开始调试',
            parent=key_group,
        )
        key_group.addSettingCard(self.key_debug_input)

        return key_group

    def on_interface_shown(self) -> None:
        """
        子界面显示时 进行初始化
        :return:
        """
        VerticalScrollInterface.on_interface_shown(self)

        self.screenshot_method_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('screenshot_method'))
        self.debug_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('is_debug'))
        self.developer_mode_opt.init_with_adapter(
            self.ctx.env_config.get_prop_adapter('developer_mode')
        )
        self.debug_opt.setVisible(self.ctx.env_config.developer_mode)
        self.copy_screenshot_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('copy_screenshot'))

        self.key_start_running_input.init_with_adapter(self.ctx.env_config.get_prop_adapter('key_start_running'))
        self.key_stop_running_input.init_with_adapter(self.ctx.env_config.get_prop_adapter('key_stop_running'))
        self.key_screenshot_input.init_with_adapter(self.ctx.env_config.get_prop_adapter('key_screenshot'))
        self.key_debug_input.init_with_adapter(self.ctx.env_config.get_prop_adapter('key_debug'))

        self.pip_source_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('pip_source'))

        self.proxy_type_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('proxy_type'))
        self.personal_proxy_input.init_with_adapter(self.ctx.env_config.get_prop_adapter('personal_proxy'))
        self.gh_proxy_url_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('gh_proxy_url'))
        self.auto_fetch_gh_proxy_url_opt.init_with_adapter(
            self.ctx.env_config.get_prop_adapter('auto_fetch_gh_proxy_url')
        )
        self.update_proxy_ui()

    def _on_developer_mode_changed(self, value: bool) -> None:
        """通知主窗口更新开发者功能可见性。"""
        window = self.window()
        if hasattr(window, 'set_developer_mode'):
            window.set_developer_mode(value)
        self.debug_opt.setVisible(value)

    def _on_proxy_type_changed(self, index: int, value: str) -> None:
        self.update_proxy_ui()
        self._on_proxy_changed()

    def _on_proxy_changed(self) -> None:
        """
        代理发生改变
        :return:
        """
        self.ctx.env_config.init_system_proxy()

    def on_fetch_gh_proxy_url_clicked(self) -> None:
        self.ctx.gh_proxy_service.update_proxy_url()
        self.gh_proxy_url_opt.init_with_adapter(self.ctx.env_config.get_prop_adapter('gh_proxy_url'))

    def _show_info_bar(self, title: str, content: str, duration: int = 20000):
        """显示信息条"""
        InfoBar.success(
            title=title,
            content=content,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=duration,
            parent=self,
        ).setCustomBackgroundColor("white", "#202020")

    def on_pip_choose_best_clicked(self) -> None:
        # 异步测速pip源，toast显示日志和结果
        self._pip_speed_thread = PipSourceSpeedTestThread(self.ctx)
        self._pip_speed_thread.log_signal.connect(lambda label, ms: self._show_info_bar(
            title=f"测速：{label}",
            content=f"耗时 {ms}ms",
            duration=2000
        ))
        def pip_result(label, ms, value):
            self.ctx.env_config.pip_source = value
            self.pip_source_opt.setValue(value)
            self._show_info_bar(
                title="测速结果",
                content=f"已选择最快的Pip源：{label}（{ms}ms）",
                duration=3000
            )
        self._pip_speed_thread.result_signal.connect(pip_result)
        self._pip_speed_thread.start()

    def update_proxy_ui(self) -> None:
        """
        更新代理设置的UI
        :return:
        """
        if self.ctx.env_config.proxy_type == ProxyTypeEnum.GHPROXY.value.value:
            self.personal_proxy_input.hide()
            self.gh_proxy_url_opt.show()
            self.auto_fetch_gh_proxy_url_opt.show()
        elif self.ctx.env_config.proxy_type == ProxyTypeEnum.PERSONAL.value.value:
            self.personal_proxy_input.show()
            self.gh_proxy_url_opt.hide()
            self.auto_fetch_gh_proxy_url_opt.hide()
        elif self.ctx.env_config.proxy_type == ProxyTypeEnum.NONE.value.value:
            self.personal_proxy_input.hide()
            self.gh_proxy_url_opt.hide()
            self.auto_fetch_gh_proxy_url_opt.hide()


class SpeedTestRunnerBase(QThread):
    log_signal = Signal(str, int)
    result_signal = Signal(str, int, str)

    def __init__(self, ctx: OneDragonContext, parent=None):
        self.ctx: OneDragonContext = ctx
        super().__init__(parent)


class PipSourceSpeedTestThread(SpeedTestRunnerBase):
    def __init__(self, ctx, parent=None):
        SpeedTestRunnerBase.__init__(self, ctx, parent)

    def run(self):
        result = self.ctx.python_service.choose_best_pip_source()

        if result:
            best_label, best_ms = result
            best_source_value = self.ctx.env_config.pip_source
            self.result_signal.emit(best_label, best_ms, best_source_value)
        else:
            self.result_signal.emit("Error", 9999, "")
