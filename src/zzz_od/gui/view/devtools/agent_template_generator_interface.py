from __future__ import annotations

import contextlib
import ctypes
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import cv2
import pygit2
from cv2.typing import MatLike
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    BreadcrumbBar,
    CaptionLabel,
    FlowLayout,
    FluentIcon,
    InfoBarIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    SegmentedWidget,
    SimpleCardWidget,
    SwitchButton,
    ToolTipFilter,
    TransparentToolButton,
    getFont,
    themeColor,
)

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.controller.window_error import WindowAmbiguousError
from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.template_info import (
    TemplateInfo,
    get_template_dir_path,
    get_template_raw_path,
)
from one_dragon.utils import cv2_utils, os_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from one_dragon_qt.widgets.dwm_dialog import MessageBox
from one_dragon_qt.widgets.label import SubtitleLabel
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface
from zzz_od.config.agent_template_generator_config import AgentTemplateGeneratorConfig
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.agent import AgentEnum
from zzz_od.gui.view.devtools.agent_template_float_window import (
    AgentTemplateFloatWindow,
)
from zzz_od.gui.view.devtools.agent_template_hotkey import (
    HotkeyListDialog,
    HotkeyListener,
    hotkey_keys,
    normalize_hotkey,
)
from zzz_od.gui.view.devtools.agent_template_list import (
    AgentTemplateItem,
    AgentTemplateList,
)
from zzz_od.gui.view.devtools.agent_template_widgets import (
    ImageSlot,
    KeyCapRow,
    StepThumb,
)


@dataclass(frozen=True)
class TemplateStep:
    """生成一个头像模板的步骤。"""

    key: str
    name: str
    hint: str  # 去游戏哪个画面截图 连携步骤含 {side}
    sub_dir: str
    template_id: str  # 含 {agent_id}
    template_ref: str  # assets/template/template 下的参考模板 提供裁剪区域
    side_selectable: bool = False  # 可选左侧或右侧头像

    def template_id_of(self, agent_id: str) -> str:
        return self.template_id.format(agent_id=agent_id)


@dataclass(frozen=True)
class HotkeyAction:
    """可设置快捷键的操作。"""

    key: str
    name: str
    default_value: str


TEMPLATE_STEPS: list[TemplateStep] = [
    TemplateStep('battle_1', '1 号位', '进入自由训练，建议编队：目标角色、2 号位安比、3 号位妮可。'
                 '截图时目标角色为当前操作的角色，即左上角的大头像',
                 'battle', 'avatar_1_{agent_id}', 'avatar_1_template'),
    TemplateStep('battle_2', '2 号位', '使用同样的编队，切换角色，让目标角色出现在大头像右侧的第一个小头像',
                 'battle', 'avatar_2_{agent_id}', 'avatar_2_template'),
    TemplateStep('chain', '连携', '使用同样的编队，在自由训练中触发目标角色的连携技（{side}）',
                 'battle', 'avatar_chain_{agent_id}', 'avatar_chain_template', side_selectable=True),
    TemplateStep('quick', '快速支援', '使用同样的编队，在自由训练中触发目标角色的快速支援',
                 'battle', 'avatar_quick_{agent_id}', 'avatar_quick_template'),
    TemplateStep('team', '预备编队', '菜单 > 更多 > 预备编队，目标角色在 1 号队伍 1 号位',
                 'predefined_team', 'avatar_{agent_id}', 'avatar_template_team'),
]

SWITCH_HOTKEY = 'switch'
EXPAND_HOTKEY = 'expand'

# 每个模板一个截图快捷键 另有切换窗口和展开悬浮窗
HOTKEY_ACTIONS: list[HotkeyAction] = [
    *[HotkeyAction(step.key, step.name, f'ctrl+{idx + 1}') for idx, step in enumerate(TEMPLATE_STEPS)],
    HotkeyAction(SWITCH_HOTKEY, '切换窗口', 'ctrl+0'),
    HotkeyAction(EXPAND_HOTKEY, '展开/收起悬浮窗', 'ctrl+9'),
]

SCREEN_SIZE: tuple[int, int] = (1920, 1080)
PREVIEW_SIZE: tuple[int, int] = (960, 540)
SCROLL_BOTTOM_MARGIN: int = 11  # VerticalScrollInterface 在滚动内容末尾留出的空白
AGENT_ID_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')


class AgentTemplateGeneratorInterface(VerticalScrollInterface):

    def __init__(self, ctx: ZContext, parent: QWidget | None = None) -> None:
        VerticalScrollInterface.__init__(
            self,
            content_widget=None,
            object_name='agent_template_generator_interface',
            nav_text_cn='代理人模板生成',
            nav_icon=FluentIcon.PEOPLE,
            parent=parent,
        )
        self.ctx: ZContext = ctx
        self.config: AgentTemplateGeneratorConfig = AgentTemplateGeneratorConfig()

        self.editing: bool = False  # False 为列表页
        self.is_new: bool = True  # 新建时可以修改名称
        self.agent_id: str | None = None
        self.current_step: int = 0
        self.chain_side: str = 'left'
        self.screens: list[MatLike | None] = [None] * len(TEMPLATE_STEPS)  # 本次截图
        self.crops: list[MatLike | None] = [None] * len(TEMPLATE_STEPS)  # 本次截图的裁剪结果
        self.saved_crops: list[MatLike | None] = [None] * len(TEMPLATE_STEPS)  # 已保存的模板
        self.dirty: bool = False
        self.last_screen_dir: Path | None = None
        self._page_visible: bool = False
        self._template_ref_cache: dict[str, TemplateInfo] = {}
        self._added_existing_ids: set[str] = set()  # 用户手动加入列表的已提交代理人
        self._list_data_signature: tuple | None = None
        self._local_ids_cache: tuple[tuple[tuple[str, int | None], ...], tuple[str, ...]] | None = None
        self._committed_ids_cache: tuple[str, set[str] | None] | None = None

        self.hotkeys: dict[str, str] = {
            action.key: normalize_hotkey(self.config.get_hotkey(action.key, action.default_value))
            for action in HOTKEY_ACTIONS
        }
        self.hotkey_listener = HotkeyListener(parent=self)
        self.hotkey_listener.pressed.connect(self._on_hotkey_pressed)
        self._update_listener_combos()

        self.float_window: AgentTemplateFloatWindow | None = None

    def get_fixed_top_widget(self) -> QWidget:
        self.editor_top = QWidget()
        layout = QVBoxLayout(self.editor_top)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.setSpacing(12)

        self.breadcrumb = BreadcrumbBar()
        self.breadcrumb.setFont(getFont(20))
        self.breadcrumb.setSpacing(16)
        self.breadcrumb.addItem('list', gt('代理人模板'))
        self.breadcrumb.currentItemChanged.connect(self._on_breadcrumb_changed)
        layout.addWidget(self.breadcrumb)

        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(12)
        name_row.addWidget(BodyLabel(gt('名称')))
        self.agent_id_edit = LineEdit()
        self.agent_id_edit.setPlaceholderText(gt('代理人英文名'))
        self.agent_id_edit.setFixedWidth(320)
        self.agent_id_edit.textChanged.connect(self._on_agent_id_changed)
        name_row.addWidget(self.agent_id_edit)
        self.agent_id_error = CaptionLabel()
        self.agent_id_error.setTextColor('#c42b1c', '#ff99a4')
        self.agent_id_error.hide()
        name_row.addWidget(self.agent_id_error)
        name_row.addStretch(1)
        self.btn_hotkeys = PushButton(FluentIcon.EDIT, gt('快捷键'))
        self.btn_hotkeys.clicked.connect(self._on_hotkeys_clicked)
        name_row.addWidget(self.btn_hotkeys)
        self.btn_save = PrimaryPushButton(FluentIcon.SAVE, gt('保存'))
        self.btn_save.clicked.connect(self._save_all)
        name_row.addWidget(self.btn_save)
        layout.addLayout(name_row)

        float_row = QHBoxLayout()
        float_row.setContentsMargins(0, 0, 0, 0)
        float_row.setSpacing(12)
        float_row.addWidget(BodyLabel(gt('悬浮窗')))
        self.float_switch = SwitchButton()
        self.float_switch.setOnText(gt('开'))
        self.float_switch.setOffText(gt('关'))
        self.float_switch.checkedChanged.connect(self._on_float_toggled)
        float_row.addWidget(self.float_switch)
        float_row.addSpacing(12)
        float_row.addWidget(BodyLabel(gt('切换窗口')))
        self.switch_caps = KeyCapRow()
        float_row.addWidget(self.switch_caps)
        float_row.addSpacing(12)
        float_row.addWidget(BodyLabel(gt('展开/收起悬浮窗')))
        self.expand_caps = KeyCapRow()
        float_row.addWidget(self.expand_caps)
        float_row.addStretch(1)
        layout.addLayout(float_row)

        rail = QWidget()
        rail_layout = FlowLayout(rail, needAni=False)
        rail_layout.setContentsMargins(0, 0, 0, 0)
        rail_layout.setHorizontalSpacing(8)
        rail_layout.setVerticalSpacing(8)
        self.step_thumbs: list[StepThumb] = []
        for idx, step in enumerate(TEMPLATE_STEPS):
            thumb = StepThumb(gt(step.name))
            thumb.clicked.connect(lambda i=idx: self._show_step(i))
            thumb.capture_clicked.connect(lambda i=idx: self._capture_step(i))
            rail_layout.addWidget(thumb)
            self.step_thumbs.append(thumb)
        layout.addWidget(rail)
        self._refresh_hotkey_labels()

        return self.editor_top

    def get_content_widget(self) -> QWidget:
        self.agent_list = AgentTemplateList()
        self.agent_list.new_requested.connect(lambda: self._open_editor(None))
        self.agent_list.open_requested.connect(self._open_editor)
        self.agent_list.delete_requested.connect(self._on_delete_agent)
        self.agent_list.remove_requested.connect(self._on_remove_existing_agent)
        self.agent_list.add_existing_requested.connect(self._on_add_existing_agent)

        self.editor_card = SimpleCardWidget()
        layout = QVBoxLayout(self.editor_card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(16)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header_text = QVBoxLayout()
        header_text.setContentsMargins(0, 0, 0, 0)
        header_text.setSpacing(8)
        self.step_title = SubtitleLabel()
        header_text.addWidget(self.step_title)
        self.step_hint = BodyLabel()
        self.step_hint.setWordWrap(True)
        header_text.addWidget(self.step_hint)
        header.addLayout(header_text, stretch=1)
        self.side_switch = SegmentedWidget()
        self.side_switch.addItem('left', gt('左侧'))
        self.side_switch.addItem('right', gt('右侧'))
        self.side_switch.setCurrentItem(self.chain_side)
        self.side_switch.currentItemChanged.connect(self._on_side_changed)
        header.addWidget(self.side_switch, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        images = QHBoxLayout()
        images.setContentsMargins(0, 0, 0, 0)
        images.setSpacing(12)
        self.screen_slot = ImageSlot(480, 270)
        self.crop_slot = ImageSlot(270, 270)
        images.addWidget(self.screen_slot)
        images.addWidget(self.crop_slot)
        images.addStretch(1)
        layout.addLayout(images)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.btn_capture = PrimaryPushButton(FluentIcon.CAMERA, gt('截图'))
        self.btn_capture.clicked.connect(lambda: self._capture_step(self.current_step))
        self.btn_retake = PushButton(FluentIcon.CAMERA, gt('重拍'))
        self.btn_retake.clicked.connect(lambda: self._capture_step(self.current_step))
        self.btn_open_file = TransparentToolButton(FluentIcon.FOLDER)
        self.btn_open_file.setToolTip(gt('从文件选择'))
        self.btn_open_file.setAccessibleName(gt('从文件选择'))
        self.btn_open_file.installEventFilter(ToolTipFilter(self.btn_open_file))
        self.btn_open_file.clicked.connect(self._on_choose_screenshot)
        actions.addWidget(self.btn_capture)
        actions.addWidget(self.btn_retake)
        actions.addWidget(self.btn_open_file)
        actions.addStretch(1)
        layout.addLayout(actions)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(self.agent_list)
        content_layout.addWidget(self.editor_card)
        content_layout.addStretch(1)
        return content

    def on_interface_shown(self) -> None:
        VerticalScrollInterface.on_interface_shown(self)
        self._page_visible = True
        if self.editing:
            self._refresh_step()
            self.hotkey_listener.start()
        else:
            self._show_list()

    def on_interface_hidden(self) -> None:
        self._page_visible = False
        if not self._is_float_visible():
            self.hotkey_listener.stop()
        VerticalScrollInterface.on_interface_hidden(self)

    def resizeEvent(self, e: QResizeEvent) -> None:
        VerticalScrollInterface.resizeEvent(self, e)
        QTimer.singleShot(0, self._fit_images)

    def _fit_images(self) -> None:
        """按可见高度缩放截图预览，编辑页不需要滚动。"""
        scroll_area = self.findChild(QScrollArea)
        if not self._init or scroll_area is None:
            return
        card_chrome = self.editor_card.sizeHint().height() - self.screen_slot.height()
        h = max(144, min(270, scroll_area.viewport().height() - card_chrome - SCROLL_BOTTOM_MARGIN))
        self.screen_slot.setFixedSize(h * 16 // 9, h)
        self.crop_slot.setFixedSize(h, h)

    # 列表

    @staticmethod
    def _agent_id_from_template_name(template_pattern: str, template_name: str) -> str | None:
        """从模板目录名中提取代理人 ID，目录名不符合模板格式时返回 None。"""
        prefix, suffix = template_pattern.split('{agent_id}', 1)
        if not template_name.startswith(prefix):
            return None
        if suffix and not template_name.endswith(suffix):
            return None
        end = len(template_name) - len(suffix) if suffix else len(template_name)
        agent_id = template_name[len(prefix):end]
        return agent_id or None

    def _local_agent_ids(self) -> list[str]:
        """从五类模板目录中发现角色，允许某个变体只有其中一类模板。"""
        dir_states: list[tuple[str, int | None]] = []
        template_dirs: list[tuple[Path, TemplateStep]] = []
        for step in TEMPLATE_STEPS:
            template_dir = Path(os_utils.get_path_under_work_dir('assets', 'template', step.sub_dir))
            try:
                mtime_ns: int | None = template_dir.stat().st_mtime_ns
            except OSError:
                mtime_ns = None
            dir_states.append((str(template_dir), mtime_ns))
            template_dirs.append((template_dir, step))
        state = tuple(dir_states)
        if self._local_ids_cache is not None and self._local_ids_cache[0] == state:
            return list(self._local_ids_cache[1])

        agent_ids: set[str] = set()
        for template_dir, step in template_dirs:
            if not template_dir.is_dir():
                continue
            with os.scandir(template_dir) as entries:
                for entry in entries:
                    if not entry.is_dir() or entry.name == step.template_ref:
                        continue
                    agent_id = self._agent_id_from_template_name(step.template_id, entry.name)
                    if agent_id is not None:
                        agent_ids.add(agent_id)
        result = tuple(sorted(agent_ids))
        self._local_ids_cache = (state, result)
        return list(result)

    def _committed_agent_ids(self) -> set[str] | None:
        """当前提交中已有的代理人，读取失败时返回 None。"""
        try:
            repo = pygit2.Repository(os_utils.get_work_dir())
            head_id = str(repo.head.peel(pygit2.Commit).id)
            if self._committed_ids_cache is not None and self._committed_ids_cache[0] == head_id:
                cached_ids = self._committed_ids_cache[1]
                return None if cached_ids is None else set(cached_ids)
            commit_tree = repo.head.peel(pygit2.Commit).tree
            agent_ids: set[str] = set()
            for step in TEMPLATE_STEPS:
                try:
                    tree = commit_tree / 'assets' / 'template' / step.sub_dir
                except KeyError:
                    continue
                for entry in tree:
                    if entry.name == step.template_ref:
                        continue
                    agent_id = self._agent_id_from_template_name(step.template_id, entry.name)
                    if agent_id is not None:
                        agent_ids.add(agent_id)
            self._committed_ids_cache = (head_id, agent_ids)
            return agent_ids
        except Exception:
            log.error('读取已提交的代理人模板失败', exc_info=True)
            return None

    def _show_git_error(self) -> None:
        self.show_info_bar(gt('无法读取 Git 提交记录'), '', icon=InfoBarIcon.ERROR, duration=5000)

    def _saved_raw_paths(self, agent_id: str) -> list[Path]:
        return [Path(get_template_raw_path(step.sub_dir, step.template_id_of(agent_id))) for step in TEMPLATE_STEPS]

    @staticmethod
    def _agent_display_name_map() -> dict[str, str]:
        """构建 template_id -> 代理人名称 映射，便于按中英文搜索已有模板。"""
        mapping: dict[str, str] = {}
        for agent_enum in AgentEnum:
            agent = agent_enum.value
            for template_id in agent.template_id_list:
                mapping[template_id] = agent.agent_name
        return mapping

    def _show_list(self) -> None:
        """列表页显示未提交的代理人及用户手动加入的已有代理人，最近修改的排在前面。"""
        committed = self._committed_agent_ids()
        if committed is None:
            # 无法区分哪些已提交 不列出任何代理人 避免误改内置模板
            self._show_git_error()
        local_ids = set(self._local_agent_ids())
        quick_idx = next(i for i, step in enumerate(TEMPLATE_STEPS) if step.key == 'quick')
        rows: list[tuple[int, str, tuple[tuple[str, int, int], ...], bool, int]] = []
        shown_ids: set[str] = set()
        for agent_id in sorted(local_ids):
            if committed is None:
                continue
            is_committed = agent_id in committed
            if is_committed and agent_id not in self._added_existing_ids:
                continue
            file_signatures: list[tuple[str, int, int]] = []
            latest_mtime_ns = 0
            for path in self._saved_raw_paths(agent_id):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                file_signatures.append((str(path), stat.st_mtime_ns, stat.st_size))
                latest_mtime_ns = max(latest_mtime_ns, stat.st_mtime_ns)
            rows.append((
                latest_mtime_ns,
                agent_id,
                tuple(file_signatures),
                is_committed,
                len(file_signatures),
            ))
            shown_ids.add(agent_id)
        rows.sort(key=lambda row: (-row[0], row[1]))

        name_map = self._agent_display_name_map()
        existing_options: list[ConfigItem] = []
        if committed is not None:
            for agent_id in sorted(committed & local_ids - shown_ids):
                agent_name = name_map.get(agent_id)
                label = f'{gt(agent_name)} ({agent_id})' if agent_name else agent_id
                existing_options.append(ConfigItem(label=label, value=agent_id))

        data_signature = (
            None if committed is None else tuple(sorted(committed)),
            tuple(sorted(self._added_existing_ids)),
            tuple((row[1], row[2], row[3], row[4]) for row in rows),
            tuple((item.label, item.value) for item in existing_options),
        )

        self.editing = False
        self._set_float_visible(False)
        self.hotkey_listener.stop()
        self.editor_top.hide()
        self.editor_card.hide()
        if data_signature != self._list_data_signature:
            self._list_data_signature = data_signature
            self.agent_list.set_existing_options(existing_options)
            self.agent_list.set_items([
                AgentTemplateItem(
                    agent_id=agent_id,
                    avatar=self._read_rgb(self._saved_raw_paths(agent_id)[quick_idx]),
                    done_cnt=done_cnt,
                    total_cnt=len(TEMPLATE_STEPS),
                    is_committed=is_committed,
                )
                for _, agent_id, _, is_committed, done_cnt in rows
            ])
        self.agent_list.show()

    def _on_add_existing_agent(self, agent_id: str) -> None:
        self._added_existing_ids.add(agent_id)
        self._show_list()

    def _on_remove_existing_agent(self, agent_id: str) -> None:
        self._added_existing_ids.discard(agent_id)
        self._show_list()

    def _on_delete_agent(self, agent_id: str) -> None:
        committed = self._committed_agent_ids()
        if committed is None:
            self._show_git_error()
            return
        if agent_id in committed:
            return
        box = MessageBox(gt('删除 {name}？').format(name=agent_id), '', self.window())
        box.yesButton.setText(gt('删除'))
        box.cancelButton.setText(gt('取消'))
        if not box.exec():
            return
        for step in TEMPLATE_STEPS:
            template_dir = Path(get_template_dir_path(step.sub_dir, step.template_id_of(agent_id)))
            if template_dir.is_dir():
                shutil.rmtree(template_dir)
        self.show_info_bar(gt('已删除'), agent_id, icon=InfoBarIcon.SUCCESS)
        self._show_list()

    # 编辑页

    def _open_editor(self, agent_id: str | None) -> None:
        """进入编辑页，agent_id 为空时新建。"""
        self.screens = [None] * len(TEMPLATE_STEPS)
        self.crops = [None] * len(TEMPLATE_STEPS)
        self.dirty = False
        self.chain_side = 'left'
        self.side_switch.setCurrentItem('left')
        self.current_step = 0
        self.is_new = agent_id is None

        self.editing = True
        self.agent_list.hide()
        self.editor_top.show()
        self.editor_card.show()
        QTimer.singleShot(0, self._fit_images)

        self._set_breadcrumb_agent(agent_id or gt('新建'))
        self.agent_id_edit.setEnabled(self.is_new)
        self.agent_id_edit.setText(agent_id or '')
        self._on_agent_id_changed(agent_id or '')
        if self._page_visible:
            self.hotkey_listener.start()
        self.float_switch.blockSignals(True)
        self.float_switch.setChecked(self.config.float_enabled)
        self.float_switch.blockSignals(False)
        self._set_float_visible(self.config.float_enabled)

    def _on_breadcrumb_changed(self, route_key: str) -> None:
        if route_key != 'list':
            return
        if self.dirty and not self._confirm_discard():
            # 点击面包屑时已移除了当前项 取消返回需要加回来
            self._set_breadcrumb_agent(self.agent_id_edit.text() or gt('新建'))
            return
        self._show_list()

    def _set_breadcrumb_agent(self, text: str) -> None:
        self.breadcrumb.blockSignals(True)
        if self.breadcrumb.count() < 2:
            self.breadcrumb.addItem('agent', text)
        else:
            self.breadcrumb.setItemText('agent', text)
        self.breadcrumb.blockSignals(False)

    def _confirm_discard(self) -> bool:
        box = MessageBox(gt('放弃未保存的截图？'), '', self.window())
        box.yesButton.setText(gt('放弃'))
        box.cancelButton.setText(gt('取消'))
        return bool(box.exec())

    def _on_agent_id_changed(self, text: str) -> None:
        agent_id = text.strip().lower()
        error = ''
        if agent_id and not AGENT_ID_PATTERN.fullmatch(agent_id):
            error = gt('只能用小写字母、数字和下划线，以字母开头')
        elif agent_id and self.is_new and agent_id in self._local_agent_ids():
            error = gt('这个名称已存在')
        self.agent_id = agent_id if agent_id and not error else None
        self.agent_id_edit.setError(bool(error))
        self.agent_id_error.setText(error)
        self.agent_id_error.setVisible(bool(error))
        self._load_saved_crops()
        self._refresh_step()

    def _load_saved_crops(self) -> None:
        if self.is_new or self.agent_id is None:
            self.saved_crops = [None] * len(TEMPLATE_STEPS)
        else:
            self.saved_crops = [self._read_rgb(p) for p in self._saved_raw_paths(self.agent_id)]

    @staticmethod
    def _read_rgb(path: Path) -> MatLike | None:
        image = cv2_utils.read_image(str(path))
        if image is not None and image.ndim == 3 and image.shape[2] == 4:
            image = cv2.cvtColor(image, cv2.COLOR_RGBA2RGB)
        return image

    # 步骤

    def _display_crop(self, idx: int) -> MatLike | None:
        return self.crops[idx] if self.crops[idx] is not None else self.saved_crops[idx]

    def _step_done(self, idx: int) -> bool:
        return self._display_crop(idx) is not None

    def _can_save(self) -> bool:
        return self.agent_id is not None and any(crop is not None for crop in self.crops)

    def _show_step(self, idx: int) -> None:
        self.current_step = max(0, min(idx, len(TEMPLATE_STEPS) - 1))
        self._refresh_step()

    def _refresh_step(self) -> None:
        idx = self.current_step
        step = TEMPLATE_STEPS[idx]
        side = gt('右侧') if self.chain_side == 'right' else gt('左侧')

        self.step_title.setText(gt(step.name))
        self.step_hint.setText(gt(step.hint).format(side=side))
        self.side_switch.setVisible(step.side_selectable)
        self.screen_slot.set_image(self._screen_preview(idx))
        self.crop_slot.set_image(self._display_crop(idx))

        done = self._step_done(idx)
        self.btn_capture.setVisible(not done)
        self.btn_retake.setVisible(done)
        self.btn_save.setEnabled(self._can_save())

        for i, thumb in enumerate(self.step_thumbs):
            thumb.set_selected(i == idx)
            thumb.set_image(self._display_crop(i))

        self._refresh_float_window()

    def _on_side_changed(self, side: str) -> None:
        self.chain_side = side
        for idx, step in enumerate(TEMPLATE_STEPS):
            if step.side_selectable and self.screens[idx] is not None:
                self.crops[idx] = self._crop(idx, self.screens[idx])
        self._refresh_step()

    # 截图与裁剪

    def _capture_step(self, idx: int) -> None:
        """截图到指定模板，并切换到该模板。"""
        self._show_step(idx)
        controller = self.ctx.controller
        try:
            if controller is not None and not controller.is_game_window_ready:
                controller.init_game_win()
            window_ready = controller is not None and controller.is_game_window_ready
        except WindowAmbiguousError as e:
            self.show_info_bar(gt('游戏窗口不唯一'), str(e), icon=InfoBarIcon.ERROR)
            return
        if not window_ready:
            self.show_info_bar(gt('没找到游戏窗口'), '', icon=InfoBarIcon.ERROR)
            return
        try:
            _, screen = controller.screenshot()
        except Exception:
            log.error('代理人模板截图失败', exc_info=True)
            screen = None
        if screen is None:
            self.show_info_bar(gt('截图失败'), '', icon=InfoBarIcon.ERROR)
            return
        self._apply_screen(screen, save_debug=True)

    def _on_choose_screenshot(self) -> None:
        default_dir = self.last_screen_dir or self._debug_dir()
        file_path, _ = QFileDialog.getOpenFileName(self, gt('选择截图'), str(default_dir), 'PNG (*.png)')
        if not file_path:
            return
        self.last_screen_dir = Path(file_path).parent
        screen = self._read_rgb(Path(file_path))
        if screen is None:
            self.show_info_bar(gt('无法读取这张图片'), '', icon=InfoBarIcon.ERROR)
            return
        self._apply_screen(screen, save_debug=False)

    def _apply_screen(self, screen: MatLike, save_debug: bool) -> None:
        """截图只属于当前步骤，同时把整屏原图保存到 .debug 方便回看。"""
        idx = self.current_step
        step = TEMPLATE_STEPS[idx]
        if (screen.shape[1], screen.shape[0]) != SCREEN_SIZE:
            screen = cv2.resize(screen, SCREEN_SIZE, interpolation=cv2.INTER_AREA)

        crop = self._crop(idx, screen)
        if crop is None:
            self.show_info_bar(gt('缺少参考模板'), step.template_ref, icon=InfoBarIcon.ERROR)
            return

        self.screens[idx] = screen
        self.crops[idx] = crop
        self.dirty = True
        if save_debug:
            cv2_utils.save_image(screen, str(self._debug_dir() / f'{step.key}.png'))
        self._refresh_step()

    def _debug_dir(self) -> Path:
        return Path(os_utils.get_path_under_work_dir('.debug', 'agent_template'))

    def _get_template_ref(self, template_ref: str) -> TemplateInfo | None:
        if template_ref not in self._template_ref_cache:
            template = TemplateInfo('template', template_ref)
            if not template.is_file_exists:
                return None
            self._template_ref_cache[template_ref] = template
        return self._template_ref_cache[template_ref]

    def _offset_x(self, idx: int) -> int:
        """连携选右侧时，裁剪区域平移到右侧头像的位置。"""
        if not TEMPLATE_STEPS[idx].side_selectable or self.chain_side != 'right':
            return 0
        left = self.ctx.screen_loader.get_area('战斗画面', '连携技-1')
        right = self.ctx.screen_loader.get_area('战斗画面', '连携技-2')
        return right.rect.x1 - left.rect.x1

    def _ref_rect(self, idx: int) -> Rect | None:
        ref = self._get_template_ref(TEMPLATE_STEPS[idx].template_ref)
        rect = ref.get_template_rect_by_point() if ref is not None else None
        if rect is None:
            return None
        dx = self._offset_x(idx)
        return Rect(rect.x1 + dx, rect.y1, rect.x2 + dx, rect.y2)

    def _crop(self, idx: int, screen: MatLike) -> MatLike | None:
        rect = self._ref_rect(idx)
        return None if rect is None else cv2_utils.crop_image_only(screen, rect, copy=True)

    def _screen_preview(self, idx: int) -> MatLike | None:
        """缩小后的整屏图，并框出裁剪区域。"""
        screen = self.screens[idx]
        if screen is None:
            return None
        preview = cv2.resize(screen, PREVIEW_SIZE, interpolation=cv2.INTER_AREA)
        rect = self._ref_rect(idx)
        if rect is not None:
            scale = PREVIEW_SIZE[0] / SCREEN_SIZE[0]
            color = themeColor()
            cv2.rectangle(
                preview,
                (int(rect.x1 * scale) - 2, int(rect.y1 * scale) - 2),
                (int(rect.x2 * scale) + 2, int(rect.y2 * scale) + 2),
                (color.red(), color.green(), color.blue()),
                2,
            )
        return preview

    # 保存

    def _save_template(self, agent_id: str, idx: int) -> bool:
        step = TEMPLATE_STEPS[idx]
        ref = self._get_template_ref(step.template_ref)
        if ref is None:
            return False
        dx = self._offset_x(idx)
        template = TemplateInfo(step.sub_dir, step.template_id_of(agent_id))
        template.screen_image = self.screens[idx]
        template.template_shape = ref.template_shape
        template.point_list = [Point(p.x + dx, p.y) for p in ref.point_list]
        template.auto_mask = ref.auto_mask
        try:
            template.save_raw()
            template.save_mask()
            return True
        except Exception:
            log.error(f'保存模板失败 {step.sub_dir}/{template.template_id}', exc_info=True)
            return False

    def _save_all(self) -> None:
        """只保存本次重新截图的步骤，其余保留已有模板。"""
        if not self._can_save():
            return
        changed = [i for i, screen in enumerate(self.screens) if screen is not None]
        failed = [gt(TEMPLATE_STEPS[i].name) for i in changed if not self._save_template(self.agent_id, i)]
        if failed:
            self.show_info_bar(gt('部分模板没有保存'), '、'.join(failed), icon=InfoBarIcon.WARNING)
            return

        self.dirty = False
        self.show_info_bar(gt('已保存'), self.agent_id, icon=InfoBarIcon.SUCCESS)
        self._show_list()

    # 快捷键

    def _update_listener_combos(self) -> None:
        self.hotkey_listener.combos = {combo for combo in self.hotkeys.values() if combo}

    def _refresh_hotkey_labels(self) -> None:
        for step, thumb in zip(TEMPLATE_STEPS, self.step_thumbs, strict=True):
            thumb.set_hotkey(hotkey_keys(self.hotkeys[step.key]))
        self.switch_caps.set_keys(hotkey_keys(self.hotkeys[SWITCH_HOTKEY]))
        self.expand_caps.set_keys(hotkey_keys(self.hotkeys[EXPAND_HOTKEY]))

    def _on_hotkeys_clicked(self) -> None:
        was_running = self.hotkey_listener.is_running
        dialog = HotkeyListDialog(
            self.hotkey_listener,
            [(action.key, gt(action.name), action.default_value) for action in HOTKEY_ACTIONS],
            self.hotkeys,
            batch_keys=[step.key for step in TEMPLATE_STEPS],
            parent=self.window(),
        )
        if dialog.exec():
            self.hotkeys = dialog.values
            for key, value in self.hotkeys.items():
                self.config.set_hotkey(key, value)
            self._update_listener_combos()
            self._refresh_hotkey_labels()
            self._refresh_float_window()
        if not was_running:
            self.hotkey_listener.stop()

    def _on_hotkey_pressed(self, combo: str) -> None:
        if not self.editing:
            return
        if combo == self.hotkeys[SWITCH_HOTKEY]:
            self._switch_window()
            return
        if combo == self.hotkeys[EXPAND_HOTKEY]:
            if self._is_float_visible():
                self.float_window.set_expanded(not self.float_window.expanded, emit=True)
            return
        for idx, step in enumerate(TEMPLATE_STEPS):
            if combo == self.hotkeys[step.key]:
                self._capture_step(idx)
                return

    def _switch_window(self) -> None:
        """游戏在前台时切到一条龙，否则切回游戏。"""
        controller = self.ctx.controller
        if controller is not None and controller.game_win.is_win_active:
            self._bring_main_window()
        elif controller is not None:
            controller.game_win.active()

    def _bring_main_window(self) -> None:
        win = self.window()
        if win.isMinimized():
            win.showNormal()
        win.raise_()
        win.activateWindow()
        # 游戏在前台时 Windows 不允许直接抢焦点 需要先挂接前台窗口的输入线程
        with contextlib.suppress(Exception):
            user32 = ctypes.windll.user32
            hwnd = int(win.winId())
            fg_tid = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
            cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
            attached = fg_tid != cur_tid and user32.AttachThreadInput(fg_tid, cur_tid, True)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)

    # 悬浮窗

    def _is_float_visible(self) -> bool:
        return self.float_window is not None and self.float_window.isVisible()

    def _on_float_toggled(self, checked: bool) -> None:
        self.config.float_enabled = checked
        self._set_float_visible(checked)

    def _set_float_visible(self, visible: bool) -> None:
        """只显示或隐藏悬浮窗，不改变用户的开关设置。"""
        if not visible:
            if self.float_window is not None:
                self.float_window.hide()
            if not self._page_visible:
                self.hotkey_listener.stop()
            return

        if self.float_window is None:
            self.float_window = AgentTemplateFloatWindow([step.name for step in TEMPLATE_STEPS])
            self.float_window.switch_clicked.connect(self._switch_window)
            self.float_window.expand_toggled.connect(self._on_float_expand_toggled)
            self.float_window.template_clicked.connect(self._show_step)
            self.float_window.set_expanded(self.config.float_expanded)
            self.float_window.close_clicked.connect(lambda: self.float_switch.setChecked(False))
            self.float_window.moved.connect(self._on_float_moved)
        self._refresh_float_window()
        self.float_window.show_at(self.config.float_x, self.config.float_y)
        self.hotkey_listener.start()

    def _on_float_expand_toggled(self, expanded: bool) -> None:
        self.config.float_expanded = expanded

    def _on_float_moved(self, x: int, y: int) -> None:
        self.config.float_x = x
        self.config.float_y = y

    def _refresh_float_window(self) -> None:
        if self.float_window is None:
            return
        self.float_window.set_state(
            current_idx=self.current_step,
            crops=[self._display_crop(i) for i in range(len(TEMPLATE_STEPS))],
            keys=[hotkey_keys(self.hotkeys[step.key]) for step in TEMPLATE_STEPS],
            switch_text=' + '.join(hotkey_keys(self.hotkeys[SWITCH_HOTKEY])),
            expand_text=' + '.join(hotkey_keys(self.hotkeys[EXPAND_HOTKEY])),
        )
