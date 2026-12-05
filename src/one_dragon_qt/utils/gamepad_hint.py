import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    InfoBar,
    InfoBarIcon,
    InfoBarManager,
    InfoBarPosition,
    PushButton,
)

from one_dragon.base.controller.pc_button import pc_button_utils
from one_dragon.base.web.common_downloader import (
    CommonDownloader,
    CommonDownloaderParam,
)
from one_dragon.utils import os_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon_qt.services.download_queue_service import (
    ResourceDownloadSpec,
    ResourceDownloadTaskState,
)


def _open_installer(save_path: str) -> bool:
    """打开本地安装包；用户取消 UAC 等情况记日志而不抛出异常。"""
    try:
        os.startfile(save_path)  # noqa: S606
        return True
    except OSError:
        log.warning('打开 ViGEmBus 安装程序失败或被取消: %s', save_path, exc_info=True)
        return False


def _after_installer_download(save_path: str, success: bool) -> None:
    """下载成功后打开安装程序。"""
    if success and os.path.exists(save_path):
        _open_installer(save_path)


def enqueue_vigembus_installer(parent: QWidget) -> str | None:
    """
    把 ViGEmBus 安装包加入资源下载队列，下载完成后自动打开安装程序。

    :return: 'queued' 已加入队列 / 'opened' 已打开本地安装包 / 'open_failed' 打开失败 / None 队列不可用
    """
    window = parent.window()
    queue = getattr(window, 'download_queue', None)
    ctx = getattr(window, 'ctx', None)
    installer = (
        ctx.env_config.repo_config.get_driver_installer('vigembus')
        if ctx is not None else None
    )
    if queue is None or installer is None:
        return None

    title, tag, file_name, download_urls = installer
    save_dir = os_utils.get_path_under_work_dir('.install', 'vigembus')
    save_path = os.path.join(save_dir, file_name)
    spec = ResourceDownloadSpec(
        resource_id='vigembus',
        resource_type='driver',
        title=title,
        current_version='',
        target_version=tag,
        note='下载完成后会自动打开安装程序',
        downloader_factory=lambda: CommonDownloader(
            CommonDownloaderParam(
                save_file_path=save_dir,
                save_file_name=file_name,
                download_urls=download_urls,
            )
        ),
        after_download=lambda success: _after_installer_download(save_path, success),
    )
    existing = queue.get_task(spec.task_key)
    if existing is None:
        queue.enqueue(spec)
        return 'queued'
    if existing.state in (
        ResourceDownloadTaskState.FAILED,
        ResourceDownloadTaskState.CANCELLED,
    ):
        queue.retry(spec.task_key)
        return 'queued'
    if existing.state == ResourceDownloadTaskState.SUCCEEDED:
        if os.path.exists(save_path):
            return 'opened' if _open_installer(save_path) else 'open_failed'
        # 安装包已被清理，成功任务没法再用，移除后重新下载
        queue.remove(spec.task_key)
        queue.enqueue(spec)
        return 'queued'
    return 'queued'


def _update_infobar_content(bar: InfoBar, content: str) -> None:
    """更新已有 InfoBar 的正文内容，并按当前定位重新对齐。"""
    bar.content = content
    bar._adjustText()
    bar.resize(bar.sizeHint())
    if bar.position != InfoBarPosition.NONE:
        manager = InfoBarManager.make(bar.position)
        parent = bar.parent()
        if parent is not None and parent in manager.infoBars and bar in manager.infoBars[parent]:
            bar.move(manager._pos(bar))


def check_background_mode_available(parent: QWidget) -> bool:
    """
    检查后台模式所需的 ViGEmBus 驱动，缺失时弹出提示。
    提示里带「下载并安装」按钮，走资源下载队列下载并打开安装程序。

    :return: 是否可用
    """
    if not pc_button_utils.is_vigembus_driver_installed():
        bar = InfoBar(
            icon=InfoBarIcon.WARNING,
            title=gt('后台模式不可用'),
            content=gt('未检测到 ViGEmBus 驱动'),
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            duration=10000,
            position=InfoBarPosition.TOP_RIGHT,
            parent=parent,
        )
        btn = PushButton(gt('下载并安装'))

        def _on_click() -> None:
            result = enqueue_vigembus_installer(parent)
            if result == 'queued':
                btn.setText(gt('已加入队列'))
                btn.setEnabled(False)
                _update_infobar_content(bar, gt('已加入下载队列，下载完成后会自动打开安装程序'))
            elif result == 'opened':
                _update_infobar_content(bar, gt('已打开安装程序'))
            elif result == 'open_failed':
                _update_infobar_content(bar, gt('未启动安装程序，可再次点击重试'))
            else:
                _update_infobar_content(bar, gt('当前无法加入下载队列'))

        btn.clicked.connect(_on_click)
        bar.addWidget(btn)
        bar.show()
        return False

    return True
