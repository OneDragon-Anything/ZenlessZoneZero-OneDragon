import inspect
import logging
import threading
from enum import Enum
from functools import cached_property
from pathlib import Path

from pynput import keyboard

from one_dragon.base.config.basic_model_config import BasicModelConfig
from one_dragon.base.config.custom_config import UILanguageEnum
from one_dragon.base.controller.controller_base import ControllerBase
from one_dragon.base.controller.pc_button.pc_button_listener import PcButtonListener
from one_dragon.base.debug.debug_trace_bus import DebugTraceBus
from one_dragon.base.matcher.ocr.ocr_matcher import OcrMatcher
from one_dragon.base.matcher.ocr.ocr_service import OcrService
from one_dragon.base.matcher.ocr.onnx_ocr_matcher import OnnxOcrMatcher, OnnxOcrParam
from one_dragon.base.matcher.template_matcher import TemplateMatcher
from one_dragon.base.operation.application.application_factory_manager import (
    ApplicationFactoryManager,
)
from one_dragon.base.operation.application.application_group_manager import (
    ApplicationGroupManager,
)
from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContext,
    ApplicationRunContextStateEventEnum,
)
from one_dragon.base.operation.application.plugin_info import PluginSource
from one_dragon.base.operation.context_app_setting_refresh_event import (
    ContextAppSettingRefreshEvent,
    ContextPluginRefreshEvent,
)
from one_dragon.base.operation.context_download_request_event import (
    ContextDownloadRequestEvent,
)
from one_dragon.base.operation.context_event_bus import (
    ContextEventBus,
    ContextEventItem,
)
from one_dragon.base.operation.context_lazy_signal import ContextLazySignal
from one_dragon.base.operation.context_notify_event import ContextNotifyEvent
from one_dragon.base.operation.one_dragon_env_context import (
    ONE_DRAGON_CONTEXT_EXECUTOR,
    OneDragonEnvContext,
)
from one_dragon.base.push.push_service import PushService
from one_dragon.base.screen.screen_loader import ScreenContext
from one_dragon.base.screen.template_loader import TemplateLoader
from one_dragon.utils import (
    debug_utils,
    file_utils,
    i18_utils,
    log_utils,
    os_utils,
    thread_utils,
)
from one_dragon.utils.log_utils import log
from one_dragon.utils.plugin_module_loader import (
    DEV_PLUGIN_DIR_NAME,
    list_repo_plugin_dirs,
)


class ContextKeyboardEventEnum(Enum):

    PRESS = 'context_keyboard_press'


class ContextInstanceEventEnum(Enum):

    instance_active = 'instance_active'


class OneDragonContext(ContextEventBus, OneDragonEnvContext):

    def __init__(self):
        ContextEventBus.__init__(self)
        OneDragonEnvContext.__init__(self)

        self.signal: ContextLazySignal = ContextLazySignal()

        if self.one_dragon_config.current_active_instance is None:
            self.one_dragon_config.create_new_instance(True)
        self.current_instance_idx = self.one_dragon_config.current_active_instance.idx
        self.debug_trace_bus: DebugTraceBus = DebugTraceBus()
        """通用调试 trace 总线"""

        self.screen_loader: ScreenContext = ScreenContext()
        self.template_loader: TemplateLoader = TemplateLoader()
        self.tm: TemplateMatcher = TemplateMatcher(
            self.template_loader, debug_trace_bus=self.debug_trace_bus
        )

        self.ocr: OcrMatcher = OnnxOcrMatcher(
            OnnxOcrParam(
                use_gpu=self.model_config.ocr_use_gpu,
                det_limit_side_len=max(self.project_config.screen_standard_width, self.project_config.screen_standard_height),
            ),
            debug_trace_bus=self.debug_trace_bus,
        )
        self.ocr_service: OcrService = OcrService(ocr_matcher=self.ocr)
        self.controller: ControllerBase | None = None

        self.keyboard_controller = keyboard.Controller()
        self.btn_listener = PcButtonListener(on_button_tap=self._on_key_press, listen_keyboard=True, listen_mouse=True)
        self._btn_listener_started: bool = False
        self._btn_listener_closed: bool = False

        # 注册应用
        self.run_context: ApplicationRunContext = ApplicationRunContext(self)
        self.app_group_manager: ApplicationGroupManager = ApplicationGroupManager(self)

        self.push_service: PushService = PushService(self)

        # 初始化相关
        self._init_lock = threading.Lock()
        self._shutdown_event = threading.Event()
        self._pending_download_request: ContextDownloadRequestEvent | None = None
        self._registration_refresh_lock: threading.Lock = threading.Lock()
        self._registration_refresh_pending: bool = False
        """有任务运行时请求了刷新应用注册，等任务结束后再执行"""
        self._registration_refresh_listening: bool = False
        self._application_registered: bool = False  # 应用是否注册完毕
        self.ready_for_application: bool = False  # 初始化完成 可以运行应用了

    #------------------- 需要懒加载的都使用 @cached_property -------------------#

    #------------------- 以下是 应用工厂相关 -------------------#

    @cached_property
    def plugins_dir(self) -> Path | None:
        """项目根目录下的 plugins 目录，所有外部插件的代码都放在它下面。

        Returns:
            插件代码根目录；项目下没有 plugins 目录时返回 None
        """
        cls_file = inspect.getfile(self.__class__)
        src_dir = file_utils.find_src_dir(cls_file)
        if src_dir is None:
            return None
        plugins_dir = src_dir.parent / 'plugins'
        return plugins_dir if plugins_dir.is_dir() else None

    @cached_property
    def application_plugin_dirs(self) -> list[tuple[Path, PluginSource]]:
        """
        应用插件目录列表

        默认返回：
        1. 子类所在目录的同级 'application' 目录（内置应用）
        2. 项目根目录下的 'plugins' 目录（外部插件，支持相对导入）

        例如：如果子类在 zzz_od/context/zzz_context.py，则返回：
        - (zzz_od/application, BUILTIN)
        - ({project_root}/plugins, THIRD_PARTY)

        Returns:
            list[tuple[Path, PluginSource]]: 应用插件目录列表
        """
        dirs: list[tuple[Path, PluginSource]] = []

        # 获取实际子类的定义文件
        cls_file = inspect.getfile(self.__class__)
        parent_dir = Path(cls_file).parent.parent

        # 计算 application 目录：子类文件所在目录的上级目录下的 application 目录
        # 例如：zzz_od/context/zzz_context.py -> zzz_od/application
        application_dir = parent_dir / 'application'
        if application_dir.is_dir():
            dirs.append((application_dir, PluginSource.BUILTIN))

        # 插件仓库布局：plugins/<仓库>/<id>/，只认两层，不再往下深入。
        # 插件商店要求插件代码放在仓库下的子目录里，仓库根因此不是插件根；
        # 把仓库根也作为扫描根，它下面的插件目录才会被当成插件根加载。
        plugins_dir = self.plugins_dir
        if plugins_dir is not None:
            dirs.append((plugins_dir, PluginSource.THIRD_PARTY))
            # 开发版目录：plugins/.dev/<id>/，与商店版同一个 APP_ID，并存时只加载一份
            dev_dir = plugins_dir / DEV_PLUGIN_DIR_NAME
            if dev_dir.is_dir():
                dirs.append((dev_dir, PluginSource.DEV))
                # .dev 下同样支持仓库布局：.dev/<仓库>/<id>/，整个 git 仓库可以直接放进来
                try:
                    dev_children = sorted(dev_dir.iterdir())
                except OSError:
                    dev_children = []
                for dev_child in dev_children:
                    if not dev_child.is_dir() or dev_child.name.startswith('.'):
                        continue
                    if list_repo_plugin_dirs(dev_child):
                        dirs.append((dev_child, PluginSource.DEV))
            try:
                repo_dirs = sorted(plugins_dir.iterdir())
            except OSError:
                repo_dirs = []
            for repo_dir in repo_dirs:
                if not repo_dir.is_dir() or repo_dir.name.startswith('.'):
                    continue
                if list_repo_plugin_dirs(repo_dir):
                    dirs.append((repo_dir, PluginSource.THIRD_PARTY))

        return dirs

    @cached_property
    def factory_manager(self) -> ApplicationFactoryManager:
        """应用工厂管理器"""
        return ApplicationFactoryManager(self, self.application_plugin_dirs)

    def get_plugin_data_dir(self, app_id: str) -> Path:
        """获取插件数据目录（不存在时自动创建）。

        数据放在 plugin_data/<app_id>/，与插件代码装在哪里无关：APP_ID 在本机
        是唯一的（重复的插件不会被加载），所以不同插件不会共用目录，
        从扁平布局挪到仓库布局也不会丢数据。插件更新覆盖代码目录时不会碰到
        这里的数据；plugin_data 已在 .gitignore 中忽略，不入库。

        Args:
            app_id: 应用标识，即插件常量模块里的 APP_ID

        Returns:
            插件数据目录路径

        Raises:
            ValueError: app_id 为空，或含路径分隔符、``..`` 等会逃出 plugin_data 的内容
        """
        if (
            not isinstance(app_id, str)
            or not app_id
            or app_id in ('.', '..')
            or any(c in app_id for c in '/\\:')
        ):
            raise ValueError(f'APP_ID 不能用作数据目录名: {app_id!r}')
        return Path(os_utils.get_path_under_work_dir('plugin_data', app_id))

    #------------------- 以下是 游戏/脚本级别的 -------------------#

    @cached_property
    def plugin_market_service(self):
        """插件市场服务。两个插件页共用，避免并发拉同一份 plugins.json、同时写同一个缓存文件。"""
        from one_dragon.base.operation.application.plugin_market import (
            PluginMarketService,
        )
        return PluginMarketService(self.env_config)

    @cached_property
    def plugin_subscription_config(self):
        """插件订阅记录。保存时会把整份内存快照写回文件，必须只有一份实例，否则会互相覆盖。"""
        from one_dragon.base.config.plugin_subscription_config import (
            PluginSubscriptionConfig,
        )
        return PluginSubscriptionConfig()

    @cached_property
    def one_dragon_config(self):
        from one_dragon.base.config.one_dragon_config import OneDragonConfig
        return OneDragonConfig()

    @cached_property
    def custom_config(self):
        from one_dragon.base.config.custom_config import CustomConfig
        return CustomConfig()

    @cached_property
    def pip_config(self):
        from one_dragon.base.config.pip_config import PipConfig
        return PipConfig()

    @cached_property
    def cv_service(self):
        from one_dragon.base.cv_process.cv_service import CvService
        return CvService(self)

    @cached_property
    def model_config(self) -> BasicModelConfig:
        return BasicModelConfig(self.repo_config)

    #------------------- 以下是 账号实例级别的 需要在 reload_instance_config 中刷新 -------------------#

    @cached_property
    def game_account_config(self):
        from one_dragon.base.config.game_account_config import GameAccountConfig
        return GameAccountConfig(self.current_instance_idx)

    @cached_property
    def notify_config(self):
        from one_dragon.base.config.notify_config import NotifyConfig
        return NotifyConfig(self.current_instance_idx, self.run_context.notify_app_map)

    @cached_property
    def standalone_app_config(self):
        """应用运行界面的配置（保存用户添加的应用列表）"""
        from one_dragon.base.config.standalone_app_config import StandaloneAppConfig
        return StandaloneAppConfig(self.current_instance_idx)

    #------------------- 以下是 应用注册相关 -------------------#

    def register_application_factory(self) -> None:
        """注册应用

        使用工厂管理器自动扫描和注册应用工厂。
        """
        # 发现并注册应用，入口列表由 ApplicationRunContext 按工厂元数据派生
        factories = self.factory_manager.discover_factories()
        if factories:
            self.run_context.registry_application(factories)

    def _load_plugin_screens(self) -> None:
        """加载插件的 screen_info

        遍历所有已注册插件，从其 screen_info/ 子目录加载 screen YAML。
        未设 app_id 的 screen 自动使用插件的 app_id。
        应在 screen_loader.reload() 之后调用。
        """
        for plugin_info in self.factory_manager.plugin_infos:
            if plugin_info.plugin_dir is None:
                continue
            screen_dir = plugin_info.plugin_dir / 'screen_info'
            self.screen_loader.load_extra_screen_dir(
                str(screen_dir), default_app_id=plugin_info.app_id
            )

    def request_application_registration_refresh(self) -> bool:
        """安装或更新插件后请求刷新应用注册，不打断正在运行的任务。

        有任务在运行时，不动当前的工厂、模块和运行依赖，只记下待刷新，
        等应用线程真正收尾结束（FINISHED 事件）后再刷新，新版本此时才生效；
        没有任务运行时立即刷新。

        Returns:
            是否已经立即刷新。
        """
        with self._registration_refresh_lock:
            if self.run_context.is_context_stop:
                refresh_now = True
            else:
                refresh_now = False
                self._registration_refresh_pending = True
                if not self._registration_refresh_listening:
                    self._registration_refresh_listening = True
                    # 监听 FINISHED 而不是 STOP：STOP 在 stop_running 里先于线程收尾发出，
                    # 此时刷新会把运行中线程正在用的模块换掉
                    self.run_context.event_bus.listen_event(
                        ApplicationRunContextStateEventEnum.FINISHED,
                        self._on_run_finished_refresh_registration,
                    )
        if refresh_now:
            self.refresh_application_registration()
            return True

        log.info("有任务正在运行，应用注册刷新推迟到任务结束后")
        # 加锁判断到设置待刷新之间任务可能刚好结束，这里补做一次，避免漏掉
        self._run_pending_registration_refresh()
        return False

    def _on_run_finished_refresh_registration(self, event: ContextEventItem | None = None) -> None:
        """应用执行结束事件：执行推迟的应用注册刷新。"""
        self._run_pending_registration_refresh()

    def _run_pending_registration_refresh(self) -> None:
        """没有任务在运行且有待刷新时，执行一次刷新。"""
        with self._registration_refresh_lock:
            if not self._registration_refresh_pending or not self.run_context.is_context_stop:
                return
            self._registration_refresh_pending = False
        self.refresh_application_registration()

    def refresh_application_registration(self) -> None:
        """刷新应用注册

        重新扫描插件目录，刷新所有应用的注册。
        可在运行时调用以加载新的应用或更新已有应用。
        """
        log.info("开始刷新应用注册...")

        # 清空现有注册
        self.run_context.clear_applications()

        # 重新发现扫描根：启动后才 clone/创建的插件仓库目录，要在这里才会被扫到
        for cached_name in ('plugins_dir', 'application_plugin_dirs'):
            self.__dict__.pop(cached_name, None)
        self.factory_manager.set_plugin_dirs(self.application_plugin_dirs)

        # 重新发现并注册
        factories = self.factory_manager.discover_factories(reload_modules=True)
        if factories:
            self.run_context.registry_application(factories)

        # 重新加载插件 screen
        self.screen_loader.reload()
        self._load_plugin_screens()

        # 更新默认应用组
        self.app_group_manager.set_default_apps(self.run_context.default_group_apps)

        # 清除应用组配置缓存，使其重新加载
        self.app_group_manager.clear_config_cache()

        # 刷新通知配置中的应用映射
        if 'notify_config' in self.__dict__:
            del self.__dict__['notify_config']

        self._sync_current_application_after_refresh()

        # 通知前端重扫应用设置入口 使新装/卸载插件的设置及时生效
        self.dispatch_event(ContextAppSettingRefreshEvent.EVENT_ID, ContextAppSettingRefreshEvent())

        # 通知插件页面重建卡片：推迟刷新结束时页面拿不到刷新完成的时机
        self.dispatch_event(ContextPluginRefreshEvent.EVENT_ID, ContextPluginRefreshEvent())

        log.info("应用注册刷新完成")

    def _sync_current_application_after_refresh(self) -> None:
        """刷新后校验当前运行应用，避免继续引用已移除的注册。"""
        run_context = self.run_context
        current_app_id = run_context.current_app_id
        if current_app_id is None:
            return

        if run_context.is_app_registered(current_app_id):
            return

        if not run_context.is_context_stop:
            run_context.stop_running()
        run_context.current_app_id = None
        run_context.current_group_id = None
        run_context.current_instance_idx = None
        run_context.current_application = None

    #------------------- 以下是 初始化相关 -------------------#

    def init(self) -> None:
        if not self._init_lock.acquire(blocking=False):
            return

        try:
            if self.is_shutdown:
                return
            self.ready_for_application = False

            if self.custom_config.ui_language == UILanguageEnum.AUTO.value.value:
                i18_utils.detect_and_set_default_language()
            else:
                i18_utils.update_default_lang(self.custom_config.ui_language)

            log_utils.set_log_level(logging.DEBUG if self.env_config.is_debug else logging.INFO)

            if not self._application_registered:  # 只需要注册一次
                self.register_application_factory()
                self.app_group_manager.set_default_apps(self.run_context.default_group_apps)
                self._application_registered = True

            if self.is_shutdown:
                return
            self.init_ocr()

            if self.is_shutdown:
                return
            self.screen_loader.reload()
            self._load_plugin_screens()

            # 账号实例层级的配置 不是应用特有的配置
            self.reload_instance_config()

            # 初始化控制器
            self.init_controller()

            self.init_for_application()

            self.run_context.check_and_update_all_run_record(self.current_instance_idx)

            if self.is_shutdown:
                return
            self.ready_for_application = True

            self.push_service.init_push_channels()

            # 只有在配置了 ghproxy 代理时才更新代理地址
            if self.env_config.is_gh_proxy:
                self.gh_proxy_service.update_proxy_url()

            if self.is_shutdown:
                return
            self.init_others()

            self._start_btn_listener()
        except Exception:
            log.error('初始化出错', exc_info=True)
        finally:
            self._init_lock.release()

    def init_controller(self) -> None:
        """
        初始化控制器
        由子类自行实现
        """
        pass

    def init_for_application(self) -> None:
        """
        执行应用前 还需要做的初始化
        应该加载游戏级别
        由子类自行实现
        """
        pass

    def init_others(self) -> None:
        """
        其他非必要的初始化
        由子类自行实现
        """
        pass

    def init_async(self) -> None:
        """
        异步初始化
        """
        f = ONE_DRAGON_CONTEXT_EXECUTOR.submit(self.init)
        f.add_done_callback(thread_utils.handle_future_result)

    def _on_key_press(self, key: str):
        """
        按键时触发 抛出事件，事件体为按键
        :param key: 按键
        :return:
        """
        # log.info('按键 %s' % key)
        if key == self.key_start_running:
            self.run_context.switch_context_pause_and_run()
        elif key == self.key_stop_running:
            self.run_context.stop_running()
        elif key == self.key_screenshot:
            self.screenshot_and_save_debug(self.env_config.copy_screenshot)

        self.dispatch_event(ContextKeyboardEventEnum.PRESS.value, key)

    @property
    def is_game_window_ready(self) -> bool:
        """
        游戏窗口是否已经出现
        :return:
        """
        return self.controller is not None and self.controller.is_game_window_ready

    @property
    def key_start_running(self) -> str:
        return self.env_config.key_start_running

    @property
    def key_stop_running(self) -> str:
        return self.env_config.key_stop_running

    @property
    def key_screenshot(self) -> str:
        return self.env_config.key_screenshot

    @property
    def key_debug(self) -> str:
        return self.env_config.key_debug

    def screenshot_and_save_debug(self, copy_screenshot: bool) -> None:
        """
        截图 保存到debug
        """
        if self.controller is None or not self.controller.is_game_window_ready:
            return
        if self.controller.game_win is not None:
            self.controller.game_win.active()
        _, img = self.controller.screenshot(independent=True)
        debug_utils.save_debug_image(img, copy_screenshot=copy_screenshot)

    def switch_instance(self, instance_idx: int) -> None:
        """
        切换实例
        :param instance_idx:
        :return:
        """
        self.one_dragon_config.active_instance(instance_idx)
        self.current_instance_idx = self.one_dragon_config.current_active_instance.idx
        self.reload_instance_config()
        self.on_switch_instance()
        self.dispatch_event(ContextInstanceEventEnum.instance_active.value, instance_idx)

    def on_switch_instance(self) -> None:
        """
        切换实例后的回调，用于更新 controller 配置
        由子类实现具体逻辑
        """
        pass

    def reload_instance_config(self):
        """
        重新加载账号实例相关的配置，不是单个应用特有的配置
        注意如果有缓存需要清理缓存
        子类需要继承加载更多的配置
        """
        log.info('开始加载实例配置 %d', self.current_instance_idx)

        to_clear_props = [
            'game_account_config',
            'notify_config',
            'standalone_app_config',
        ]
        for prop in to_clear_props:
            if prop in self.__dict__:
                del self.__dict__[prop]

    def init_ocr(self) -> None:
        """
        初始化OCR
        :return:
        """
        ocr_model_name = self.model_config.ocr

        # 清理旧实例资源
        if hasattr(self, 'ocr') and self.ocr is not None:
            if hasattr(self.ocr, 'cleanup'):
                self.ocr.cleanup()

        self.ocr = OnnxOcrMatcher(
            OnnxOcrParam(
                ocr_model_name=ocr_model_name,
                use_gpu=self.model_config.ocr_use_gpu,
                det_limit_side_len=max(self.project_config.screen_standard_width, self.project_config.screen_standard_height),
            ),
            debug_trace_bus=self.debug_trace_bus,
        )
        self.ocr_service.ocr_matcher = self.ocr
        if 'cv_service' in self.__dict__:
            self.cv_service.ocr = self.ocr

        need_download: bool = not self.ocr.is_file_existed()
        if need_download:
            if not self._confirm_resource_download(title='OCR识别模型', note=self.model_config.ocr):
                log.info('已取消下载OCR模型 使用OCR时将重新下载')
                return
            self.dispatch_event(
                ContextNotifyEvent.EVENT_ID,
                ContextNotifyEvent.info('资源下载', '开始下载OCR识别模型'),
            )

        success: bool = self.ocr.init_model(
            source_order=self.env_config.get_resource_source_order(),
            ghproxy_url=self.env_config.gh_proxy_url if self.env_config.is_gh_proxy else None,
            proxy_url=self.env_config.personal_proxy if self.env_config.is_personal_proxy else None,
            on_source_success=self._on_resource_source_success,
            on_source_failure=self._on_resource_source_failure,
            fallback_on_slow=self.env_config.is_resource_source_auto,
        )

        if need_download:
            if success:
                self.dispatch_event(
                    ContextNotifyEvent.EVENT_ID,
                    ContextNotifyEvent.success('资源下载', 'OCR识别模型下载完成'),
                )
            else:
                self.dispatch_event(
                    ContextNotifyEvent.EVENT_ID,
                    ContextNotifyEvent.error('资源下载', 'OCR识别模型下载失败 可到[设置-资源下载]更换下载源重试'),
                )

    def _confirm_resource_download(self, title: str, note: str) -> bool:
        """自动下载资源前请求前端确认。

        已设置不再询问或无前端监听时自动下载；前端等待超时视为取消。
        :param title: 资源显示名
        :param note: 资源说明
        :return: 是否继续下载
        """
        if self.is_shutdown:
            return False
        if self.env_config.resource_download_no_confirm:
            return True
        if not self.has_event_listener(ContextDownloadRequestEvent.EVENT_ID):
            # 无界面场景 按候选源顺序自动下载
            return True

        request = ContextDownloadRequestEvent(title=title, note=note)
        self._pending_download_request = request
        try:
            if self.is_shutdown:
                return False
            self.dispatch_event(ContextDownloadRequestEvent.EVENT_ID, request)
            if not request.wait(timeout=300):
                log.warning('资源下载确认超时，已取消本次下载')
                return False
            if self.is_shutdown:
                return False
            if request.confirmed and request.remember:
                self.env_config.resource_download_no_confirm = True
            return request.confirmed
        finally:
            self._pending_download_request = None

    def _on_resource_source_success(self, source_id: str) -> None:
        """资源下载成功后记录使用的源。"""
        self.env_config.mark_resource_source_success(source_id)

    def _on_resource_source_failure(self, source_id: str) -> None:
        """自动模式下清除已经失效的上次成功源。"""
        self.env_config.mark_resource_source_failure(source_id)

    @property
    def is_shutdown(self) -> bool:
        """应用关闭流程是否已开始。"""
        return self._shutdown_event.is_set()

    def request_shutdown(self) -> None:
        """标记关闭流程开始，阻止未完成的初始化继续推进并唤醒等待中的下载确认。"""
        self._shutdown_event.set()
        pending_request = self._pending_download_request
        if pending_request is not None:
            pending_request.respond(confirmed=False)

    def _start_btn_listener(self) -> None:
        """
        启动按键监听器 可以重复调用
        已经启动或关闭流程开始后 不会再启动
        """
        if self._btn_listener_started or self._btn_listener_closed or self.is_shutdown:
            return

        self.btn_listener.start()
        self._btn_listener_started = True

    def _stop_btn_listener(self) -> None:
        """
        停止按键监听器 可以重复调用
        """
        if self._btn_listener_closed:
            return

        self._btn_listener_closed = True
        self.btn_listener.stop()

    def after_app_shutdown(self) -> None:
        """
        App关闭后进行的操作 关闭一切可能资源操作
        @return:
        """
        self.request_shutdown()
        self._stop_btn_listener()
        if self.controller is not None:
            self.controller.cleanup_after_app_shutdown()
        self.one_dragon_config.clear_temp_instance_indices()
        ContextEventBus.after_app_shutdown(self)
        OneDragonEnvContext.after_app_shutdown(self)
        from one_dragon.base.conditional_operation.operator import ConditionalOperator
        ConditionalOperator.after_app_shutdown()
        from one_dragon.base.conditional_operation.operation_executor import (
            OperationExecutor,
        )
        OperationExecutor.after_app_shutdown()
        from one_dragon.base.conditional_operation.state_record_service import (
            StateRecordService,
        )
        StateRecordService.after_app_shutdown()
        from one_dragon.utils import gpu_executor
        gpu_executor.shutdown(wait=False)
        from one_dragon.base.operation.application_base import Application
        Application.after_app_shutdown()
        self.run_context.after_app_shutdown()
        self.push_service.after_app_shutdown()
        self.debug_trace_bus.clear()
