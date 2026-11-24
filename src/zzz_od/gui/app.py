from __future__ import annotations

try:
    import contextlib
    import sys
    import traceback
    from collections.abc import Callable

    from PySide6.QtCore import Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import (
        NavigationItemPosition,
        Theme,
        setTheme,
    )

    from one_dragon.base.operation.one_dragon_context import ContextInstanceEventEnum
    from one_dragon.utils import app_utils, os_utils
    from one_dragon.utils.i18_utils import gt
    from one_dragon_qt.overlay.overlay_manager import OverlayManager
    from one_dragon_qt.services.styles_manager import OdQtStyleSheet
    from one_dragon_qt.view.context_event_signal import ContextEventSignal
    from one_dragon_qt.windows.main_app_window_base import MainAppWindowBase
    from one_dragon_qt.windows.window import PhosTitleBar
    from zzz_od.context.zzz_context import ZContext

    _init_error = None


    class CtxInitRunner(QThread):
        succeeded = Signal()
        failed = Signal(str)

        def __init__(self, ctx: ZContext, raise_on_error: bool, parent=None) -> None:
            """后台初始化上下文。

            Args:
                ctx: 需要初始化的上下文。
                raise_on_error: 为 True 时初始化失败发出 failed；
                    为 False 时与源码运行的旧行为一致，失败只记录日志，仍发出 succeeded。
                parent: Qt 父对象。
            """
            super().__init__(parent)
            self.ctx: ZContext = ctx
            self.raise_on_error: bool = raise_on_error
            self.error_info: str | None = None

        def run(self) -> None:
            try:
                self.ctx.init(raise_on_error=self.raise_on_error)
            except Exception:
                self.error_info = traceback.format_exc()
                self.failed.emit(self.error_info)
                return
            self.succeeded.emit()


    class CheckVersionRunner(QThread):

        get = Signal(tuple)

        def __init__(self, ctx: ZContext, parent=None):
            super().__init__(parent)
            self.ctx = ctx

        def run(self):
            launcher_version = app_utils.get_launcher_version()
            code_version = self.ctx.git_service.get_current_version()

            # 区分启动器类型：集成启动器（exe 打包运行）与源码启动器
            launch_tag = '集成' if os_utils.run_in_exe() else '源码'

            versions = (launcher_version, code_version, launch_tag)
            self.get.emit(versions)

    # 定义应用程序的主窗口类
    class AppWindow(MainAppWindowBase):
        titleBar: PhosTitleBar

        def __init__(self, ctx: ZContext, parent=None):
            """初始化主窗口类，设置窗口标题和图标"""
            self.ctx: ZContext = ctx
            self.close_requested: bool = False

            # 记录应用启动时间
            import time
            self._app_start_time = time.time()

            MainAppWindowBase.__init__(
                self,
                ctx=ctx,
                win_title=(
                    f'{gt(ctx.project_config.project_name)} '
                    f'{ctx.one_dragon_config.current_active_instance.name}'
                ),
                project_config=ctx.project_config,
                app_icon="logo.ico",
                parent=parent,
            )
            self.ctx.listen_event(ContextInstanceEventEnum.instance_active.value, self._on_instance_active_event)
            self._context_event_signal: ContextEventSignal = ContextEventSignal()
            self._context_event_signal.instance_changed.connect(self._on_instance_active_signal)

            self._check_version_runner = CheckVersionRunner(self.ctx)
            self._check_version_runner.get.connect(self._update_version)

            # 延迟发送应用启动事件，等待窗口完全显示
            self._launch_timer = QTimer()
            self._launch_timer.setSingleShot(True)
            self._launch_timer.timeout.connect(self._after_app_launch)
            self._launch_timer.start(2000)  # 2秒后发送，确保UI完全渲染

            self.overlay_manager = OverlayManager.create(self.ctx, parent=self)
            if self.overlay_manager is not None:
                self.overlay_manager.start()

        # 继承初始化函数
        def init_window(self):
            self.resize(1140, 760)  # 3:2比例

            # 初始化位置
            screen = QApplication.primaryScreen()
            geometry = screen.availableGeometry()
            w, h = geometry.width(), geometry.height()
            self.move(w // 2 - self.width() // 2, h // 2 - self.height() // 2)

            # 设置配置ID
            self.setObjectName("PhosWindow")
            self.navigationInterface.setObjectName("NavigationInterface")
            self.stackedWidget.setObjectName("StackedWidget")
            self.titleBar.setObjectName("TitleBar")

            # 布局样式调整
            self.hBoxLayout.setContentsMargins(0, 0, 0, 0)
            self.navigationInterface.setContentsMargins(0, 0, 0, 0)

            # 配置样式
            OdQtStyleSheet.NAVIGATION_INTERFACE.apply(self.navigationInterface)
            OdQtStyleSheet.STACKED_WIDGET.apply(self.stackedWidget)
            OdQtStyleSheet.AREA_WIDGET.apply(self.areaWidget)
            OdQtStyleSheet.TITLE_BAR.apply(self.titleBar)

        def create_sub_interface(self):
            """创建和添加各个子界面"""
            super().create_sub_interface()

            # 主页
            from zzz_od.gui.view.home.home_interface import HomeInterface
            self.home_interface = HomeInterface(self.ctx, parent=self)
            self.add_sub_interface(self.home_interface)

            # 游戏助手
            from zzz_od.gui.view.game_assistant.game_assistant_interface import (
                GameAssistantInterface,
            )
            self.add_sub_interface(GameAssistantInterface(self.ctx, parent=self))

            # 一条龙
            from zzz_od.gui.view.one_dragon.zzz_one_dragon_interface import (
                ZOneDragonInterface,
            )
            self.add_sub_interface(ZOneDragonInterface(self.ctx, parent=self))

            # 应用运行
            from zzz_od.gui.view.standalone.zzz_standalone_app_interface import (
                ZStandaloneAppInterface,
            )
            self.add_sub_interface(ZStandaloneAppInterface(self.ctx, parent=self))

            # 画中画
            from one_dragon_qt.widgets.pip_button import PipButton
            self.pip_btn = PipButton(self.ctx, parent=self)
            self.add_nav_widget(self.pip_btn)

            # 点赞
            from one_dragon_qt.view.like_interface import LikeInterface
            self.add_sub_interface(
                LikeInterface(self.ctx, parent=self),
                position=NavigationItemPosition.BOTTOM,
            )

            # 开发工具
            from zzz_od.gui.view.devtools.app_devtools_interface import (
                AppDevtoolsInterface,
            )
            self.devtools_interface = AppDevtoolsInterface(self.ctx, parent=self)
            self.add_sub_interface(
                self.devtools_interface,
                position=NavigationItemPosition.BOTTOM,
            )

            # 插件总入口，紧挨在资源管理上面
            from one_dragon_qt.view.plugin.plugin_interface import (
                PluginInterface,
            )
            self.plugin_interface = PluginInterface(self.ctx, self.plugin_cover_service, parent=self)
            self.add_sub_interface(
                self.plugin_interface,
                position=NavigationItemPosition.BOTTOM,
            )

            # 资源管理
            from one_dragon_qt.view.resource_manager_interface import (
                ResourceManagerInterface,
            )
            self.add_sub_interface(
                ResourceManagerInterface(
                    self.ctx,
                    self.download_queue,
                    parent=self,
                ),
                position=NavigationItemPosition.BOTTOM,
            )

            # 多账号管理
            from zzz_od.gui.view.accounts.app_accounts_interface import (
                AccountsInterface,
            )
            self.add_sub_interface(
                AccountsInterface(self.ctx, parent=self),
                position=NavigationItemPosition.BOTTOM,
            )

            # 设置
            from zzz_od.gui.view.setting.app_setting_interface import (
                AppSettingInterface,
            )
            self.add_sub_interface(
                AppSettingInterface(self.ctx, parent=self),
                position=NavigationItemPosition.BOTTOM,
            )

            # 连接导航变化信号
            self.stackedWidget.currentChanged.connect(self._on_navigation_changed)

        def _on_navigation_changed(self, index):
            """导航变化时的处理"""
            self._last_stack_idx = index

        def _apply_developer_mode_visibility(self) -> None:
            """刷新绝区零开发工具导航和通用高级控件。"""
            super()._apply_developer_mode_visibility()
            if hasattr(self, 'devtools_interface'):
                nav_widget = self.navigationInterface.widget(
                    self.devtools_interface.objectName()
                )
                if nav_widget is not None:
                    nav_widget.setVisible(self.ctx.env_config.developer_mode)

        def _on_instance_active_event(self, event) -> None:
            """
            切换实例后 更新title 这是context的事件 不能更新UI
            :return:
            """
            self._context_event_signal.instance_changed.emit()

        def _on_instance_active_signal(self) -> None:
            """
            切换实例后 更新title 这是Signal 可以更新UI
            :return:
            """
            project_name = gt(self.ctx.project_config.project_name)
            instance_name = self.ctx.one_dragon_config.current_active_instance.name
            self.setWindowTitle(f'{project_name} {instance_name}')

        def _update_version(self, versions: tuple[str, str, str]) -> None:
            """
            更新版本显示
            @param versions: (启动器版本, 代码版本, 启动器类型tag)
            @return:
            """
            self.titleBar.setLauncherVersion(versions[0])
            self.titleBar.setCodeVersion(versions[1])
            self.titleBar.setLaunchTag(versions[2])

        def _check_first_run(self):
            """首次运行时显示防倒卖弹窗"""
            if self.ctx.env_config.is_first_run:
                from one_dragon_qt.widgets.welcome_dialog import WelcomeDialog
                dialog = WelcomeDialog(self, gt('欢迎使用绝区零一条龙'))
                if dialog.exec():
                    self.ctx.env_config.is_first_run = False

        def _after_app_launch(self):
            """异步处理应用启动后需要处理的事情"""
            self._check_version_runner.start()
            self._check_first_run()
            self.check_resource_updates(force=True)
            self.on_welcome_dialog_closed()

        def closeEvent(self, event: QCloseEvent) -> None:
            """窗口关闭事件"""
            super().closeEvent(event)
            if not event.isAccepted():
                return
            self.close_requested = True
            if hasattr(self, 'plugin_interface') and self.plugin_interface is not None:
                self.plugin_interface.shutdown()
            if hasattr(self, 'pip_btn') and self.pip_btn:
                self.pip_btn.dispose()

            if hasattr(self, "overlay_manager") and self.overlay_manager is not None:
                self.overlay_manager.shutdown()

except Exception:
    import ctypes
    import traceback
    import webbrowser

    stack_trace = traceback.format_exc()
    _init_error = f"启动一条龙失败，报错信息如下:\n{stack_trace}"


# 初始化应用程序，并启动主窗口
def main(on_ready: Callable[[], None] | None = None) -> int:
    """启动 GUI，并在完整上下文初始化成功后报告 ready。"""
    if _init_error is not None:
        if on_ready is not None:
            raise RuntimeError(_init_error)

        error_message = (
            f'启动一条龙失败,报错信息如下:\n{stack_trace}'
            '\n\n是否打开排障文档查看解决方案?'
        )
        result = ctypes.windll.user32.MessageBoxW(
            0,
            error_message,
            '错误',
            0x11,
        )
        if result == 1:
            webbrowser.open(
                'https://docs.qq.com/doc/p/'
                '7add96a4600d363b75d2df83bb2635a7c6a969b5'
            )
        return 1

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)

    ctx = ZContext()
    setTheme(Theme[ctx.custom_config.theme.upper()])

    window = AppWindow(ctx)
    window.show()
    window.activateWindow()

    if on_ready is None:
        # 源码运行：初始化失败只记录日志，窗口照常可用
        init_runner = CtxInitRunner(ctx, raise_on_error=False)
        init_runner.succeeded.connect(window.on_ctx_ready)
        init_runner.start()
        quit_code = app.exec()
        if init_runner.isRunning():
            init_runner.wait()
        ctx.after_app_shutdown()
        return quit_code

    return _run_with_ready_callback(app, ctx, window, on_ready)


def _run_with_ready_callback(
    app: QApplication,
    ctx: ZContext,
    window: AppWindow,
    on_ready: Callable[[], None],
) -> int:
    """集成启动器运行：完整初始化成功后报告 ready，ready 前失败交给启动器处理。"""
    startup_errors: list[str] = []
    startup_ready = False

    def handle_ready() -> None:
        nonlocal startup_ready
        try:
            window.on_ctx_ready()
            on_ready()
            startup_ready = True
        except Exception:
            startup_errors.append(traceback.format_exc())
            app.exit(1)

    def handle_failure(error_info: str) -> None:
        startup_errors.append(error_info)
        app.exit(1)

    init_runner = CtxInitRunner(ctx, raise_on_error=True)
    init_runner.succeeded.connect(handle_ready)
    init_runner.failed.connect(handle_failure)
    init_runner.start()

    quit_code = app.exec()
    if init_runner.isRunning():
        init_runner.wait()

    if window.close_requested and quit_code == 0:
        with contextlib.suppress(Exception):
            ctx.after_app_shutdown()
        return 0

    if init_runner.error_info is not None and not startup_errors:
        startup_errors.append(init_runner.error_info)
    if not startup_ready and not startup_errors:
        startup_errors.append('GUI 在 ready 前非正常退出')

    try:
        ctx.after_app_shutdown()
    except Exception:
        if not startup_ready:
            startup_errors.append(traceback.format_exc())
        else:
            raise

    if startup_errors:
        raise RuntimeError(
            'GUI 在 ready 前初始化失败:\n' + '\n'.join(startup_errors)
        )
    return quit_code


if __name__ == '__main__':
    raise SystemExit(main())
