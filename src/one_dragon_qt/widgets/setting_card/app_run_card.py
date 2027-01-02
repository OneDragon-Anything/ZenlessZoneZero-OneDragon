from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    Action,
    FluentIcon,
    FluentThemeColor,
    RoundMenu,
    SwitchButton,
    TransparentToolButton,
)

from one_dragon.base.operation.application.application_group_config import (
    ApplicationGroupConfigItem,
)
from one_dragon.base.operation.application_run_record import AppRunRecord
from one_dragon.utils.i18_utils import gt
from one_dragon_qt.widgets.draggable_list import DraggableListItem
from one_dragon_qt.widgets.setting_card.multi_push_setting_card import (
    MultiPushSettingCard,
)


class AppRunCard(DraggableListItem):

    move_top = Signal(str)  # 置顶功能，用于拖拽不能处理滚动的场景
    run = Signal(str)
    switched = Signal(str, bool)
    setting_clicked = Signal(str)
    notify_clicked = Signal(str)

    def __init__(
        self,
        app: ApplicationGroupConfigItem,
        index: int = 0,
        run_record: AppRunRecord | None = None,
        switch_on: bool = False,
        parent: QWidget | None = None,
        enable_opacity_effect: bool = True,
    ):
        self.app: ApplicationGroupConfigItem = app
        self.run_record: AppRunRecord | None = run_record

        # 低频菜单按需创建，避免为每张卡预先构建 RoundMenu 及其动作列表
        self.more_menu: RoundMenu | None = None
        self.notify_action: Action | None = None
        self.move_top_action: Action | None = None
        self._actions_enabled: bool = True
        self._notify_visible: bool = True

        content_widget = MultiPushSettingCard(
            btn_list=[],
            icon=FluentIcon.GAME,
            title=self.app.app_name,
            parent=parent,
        )

        self.setting_btn = TransparentToolButton(FluentIcon.SETTING, content_widget)
        self.setting_btn.setToolTip(gt('应用设置'))
        self.setting_btn.clicked.connect(self._on_setting_clicked)
        content_widget.add_button(self.setting_btn)

        self.more_btn = TransparentToolButton(FluentIcon.MORE, content_widget)
        self.more_btn.setToolTip(gt('更多'))
        self.more_btn.clicked.connect(self._show_more_menu)
        content_widget.add_button(self.more_btn)

        self.run_btn = TransparentToolButton(FluentIcon.PLAY, content_widget)
        self.run_btn.setToolTip(gt('运行'))
        self.run_btn.clicked.connect(self._on_run_clicked)
        content_widget.add_button(self.run_btn)

        self.switch_btn = SwitchButton(content_widget)
        self.switch_btn.setOnText('')
        self.switch_btn.setOffText('')
        self.switch_btn.setChecked(switch_on)
        self.switch_btn.checkedChanged.connect(self._on_switch_changed)
        content_widget.add_button(self.switch_btn)

        # 调用 DraggableListItem 的 __init__
        DraggableListItem.__init__(
            self,
            data=app,
            index=index,
            content_widget=content_widget,
            parent=parent,
            enable_opacity_effect=enable_opacity_effect
        )

    def update_display(self) -> None:
        """
        更新显示的状态
        :return:
        """
        title = gt(self.app.app_name)
        self.content_widget.setTitle(title)
        if self.run_record is None:
            self.content_widget.setContent('')
        else:
            self.content_widget.setContent(f"{gt('上次运行')} {self.run_record.run_time}")

            status = self.run_record.run_status_under_now
            if status == AppRunRecord.STATUS_SUCCESS:
                icon = FluentIcon.COMPLETED.icon(color=FluentThemeColor.DEFAULT_BLUE.value)
            elif status == AppRunRecord.STATUS_RUNNING:
                icon = FluentIcon.COMPLETED.STOP_WATCH
            elif status == AppRunRecord.STATUS_FAIL:
                icon = FluentIcon.INFO.icon(color=FluentThemeColor.RED.value)
            else:
                icon = FluentIcon.INFO
            self.content_widget.iconLabel.setIcon(icon)

    def _on_move_top_clicked(self) -> None:
        """
        置顶运行顺序（用于拖拽不能处理滚动的场景）
        :return:
        """
        self.move_top.emit(self.app.app_id)

    def _ensure_more_menu(self) -> RoundMenu:
        """首次使用更多菜单时创建并缓存。"""
        if self.more_menu is not None:
            return self.more_menu

        menu = RoundMenu()
        notify_action = Action(FluentIcon.MESSAGE, gt('通知设置'), menu)
        notify_action.triggered.connect(lambda _checked=False: self._on_notify_clicked())
        notify_action.setVisible(self._notify_visible)
        move_top_action = Action(FluentIcon.PIN, gt('移到顶部'), menu)
        move_top_action.triggered.connect(lambda _checked=False: self._on_move_top_clicked())
        menu.addAction(notify_action)
        menu.addAction(move_top_action)
        notify_action.setEnabled(self._actions_enabled)
        move_top_action.setEnabled(self._actions_enabled)

        self.more_menu = menu
        self.notify_action = notify_action
        self.move_top_action = move_top_action
        return menu

    def _show_more_menu(self) -> None:
        """
        显示低频操作菜单。
        """
        menu = self._ensure_more_menu()
        pos = self.more_btn.mapToGlobal(self.more_btn.rect().bottomLeft())
        menu.popup(pos)

    def _on_run_clicked(self) -> None:
        """
        运行应用
        :return:
        """
        self.run.emit(self.app.app_id)

    def _on_switch_changed(self, value: bool) -> None:
        """
        切换开关状态
        :return:
        """
        self.switched.emit(self.app.app_id, value)

    def set_app(
        self,
        app: ApplicationGroupConfigItem,
        run_record: AppRunRecord | None = None,
    ) -> None:
        """
        更新对应的app
        :param app:
        :return:
        """
        self.app = app
        self.run_record = run_record
        self.update_display()

    def setDisabled(self, arg__1: bool) -> None:
        self._actions_enabled = not arg__1
        self.content_widget.setDisabled(arg__1)
        self.setting_btn.setDisabled(arg__1)
        self.more_btn.setDisabled(arg__1)
        if self.notify_action is not None:
            self.notify_action.setEnabled(self._actions_enabled)
        if self.move_top_action is not None:
            self.move_top_action.setEnabled(self._actions_enabled)
        self.run_btn.setDisabled(arg__1)
        self.switch_btn.setDisabled(arg__1)

    def set_switch_on(self, on: bool) -> None:
        self.switch_btn.setChecked(on)

    def set_notify_visible(self, visible: bool) -> None:
        """
        设置通知菜单项是否可见。
        """
        self._notify_visible = visible
        if self.notify_action is not None:
            self.notify_action.setVisible(visible)

    def _on_setting_clicked(self) -> None:
        """
        点击设置按钮
        """
        self.setting_clicked.emit(self.app.app_id)

    def _on_notify_clicked(self) -> None:
        """
        点击通知设置按钮
        """
        self.notify_clicked.emit(self.app.app_id)
