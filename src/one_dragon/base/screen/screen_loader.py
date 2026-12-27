from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

import yaml

from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.utils import os_utils, yaml_utils
from one_dragon.utils.log_utils import log


class ScreenRouteNode:

    def __init__(self, from_screen: str, from_area: str, to_screen: str):
        """
        记录一个画面跳转的节点
        :param from_screen: 从某个画面出发
        :param from_area: 点击某个区域
        :param to_screen: 可以前往某个目标画面
        """
        self.from_screen: str = from_screen
        self.from_area: str = from_area
        self.to_screen: str = to_screen


class ScreenRoute:

    def __init__(self, from_screen: str, to_screen: str):
        """
        记录两个画面质检跳转的路径
        :param from_screen:
        :param to_screen:
        """
        self.from_screen: str = from_screen
        self.to_screen: str = to_screen
        self.node_list: list[ScreenRouteNode] = []

    @property
    def can_go(self) -> bool:
        """
        :return: 可到达
        """
        return self.node_list is not None and len(self.node_list) > 0


class ScreenContext:

    def __init__(self):
        self.screen_info_list: list[ScreenInfo] = []
        self.screen_info_map: dict[str, ScreenInfo] = {}
        self._screen_area_map: dict[str, ScreenArea] = {}
        self._id_2_screen: dict[str, ScreenInfo] = {}
        self._base_loaded: bool = False
        self._extra_screen_source: Callable[[], list[tuple[Path, str]]] | None = None
        self._manual_dirs: dict[Path, str] = {}
        self._extra_paths: dict[str, Path] = {}  # 只有插件画面需要记录实际分档路径
        self.screen_route_map: dict[str, dict[str, ScreenRoute]] = {}

        self.last_screen_name: str | None = None  # 上一个画面名字
        self.current_screen_name: str | None = None  # 当前的画面名字

        # 屏幕作用域管理
        self._global_screen_names: set[str] = set()
        self._local_screen_names: set[str] = set()
        self._scope_app_id: str = ''

    @property
    def yml_file_dir(self) -> Path:
        return Path(os_utils.get_path_under_work_dir('assets', 'game_data', 'screen_info'))

    @property
    def merge_yml_file_path(self) -> Path:
        return self.yml_file_dir / '_od_merged.yml'

    def get_yml_file_path(self, screen_id: str) -> Path:
        return self.yml_file_dir / f'{screen_id}.yml'

    def set_extra_screen_source(self, source: Callable[[], list[tuple[Path, str]]]) -> None:
        """插件注册表会随安装和卸载改变，重建时再取当前目录。"""
        self._extra_screen_source = source

    @staticmethod
    def _check_screen(screen: ScreenInfo, screens: dict[str, ScreenInfo]) -> None:
        """画面 ID 也是分档文件名，不能指向其它目录或合并缓存。"""
        key = screen.screen_id
        if (not isinstance(key, str) or not key.strip() or key.lower() == '_od_merged'
                or any(c in key for c in '/\\:')):
            raise ValueError(f'画面 ID 无效: {key}')
        if not isinstance(screen.screen_name, str) or not screen.screen_name.strip():
            raise ValueError(f'画面名称无效: {key}')
        for other_id, other in screens.items():
            if other_id == screen.old_screen_id:
                continue
            if other_id.lower() == key.lower() or other.screen_name == screen.screen_name:
                raise ValueError(f'画面 ID 或名称冲突: {key}/{screen.screen_name}')
        for area in screen.area_list:
            if not isinstance(area.goto_list, list) or not all(isinstance(t, str) for t in area.goto_list):
                raise ValueError(f'跳转目标应为画面名列表: {key}/{area.area_name}')

    def reload(self, from_memory: bool = False, from_separated_files: bool = False) -> bool:
        """从缓存或分档加载基础画面。内存重建只更新索引，不重新扫描插件。"""
        if from_memory:
            self._rebuild_indexes()
            return True

        log.info('加载画面配置，分档模式: %s', from_separated_files, stacklevel=2)
        try:
            if from_separated_files or not self.merge_yml_file_path.exists():
                data = [
                    yaml_utils.safe_load(path.read_bytes())
                    for path in sorted(self.yml_file_dir.glob('*.yml'))
                    if path != self.merge_yml_file_path
                ]
            else:
                data = yaml_utils.safe_load(self.merge_yml_file_path.read_bytes())
            if not isinstance(data, list):
                raise ValueError('合并画面配置必须是列表')

            screens: dict[str, ScreenInfo] = {}
            for item in data:
                screen = ScreenInfo(item)
                self._check_screen(screen, screens)
                screens[screen.screen_id] = screen
            self._load_plugins(screens)
        except Exception:
            log.exception('画面配置加载失败')
            return False
        self._base_loaded = True
        return True

    def load_extra_screen_dir(self, dir_path: str, default_app_id: str = '') -> bool:
        """兼容未通过应用注册表提供画面的插件。"""
        self._manual_dirs[Path(dir_path).resolve()] = default_app_id
        return self.reload_extra_screens()

    def reload_extra_screens(self) -> bool:
        """只替换插件画面，基础画面直接沿用内存中的对象。"""
        base = {key: s for key, s in self._id_2_screen.items() if key not in self._extra_paths}
        try:
            self._load_plugins(base)
        except Exception:
            log.exception('插件画面刷新失败')
            return False
        return True

    def _load_plugins(self, screens: dict[str, ScreenInfo]) -> None:
        """基础画面优先，插件之间按目录和文件名顺序保留第一个匹配。"""
        sources = self._manual_dirs.copy()
        if self._extra_screen_source:
            sources.update((directory.resolve(), app_id) for directory, app_id in self._extra_screen_source())
        paths: dict[str, Path] = {}
        for directory, app_id in sorted(sources.items()):
            for path in sorted(directory.glob('*.yml')):
                try:
                    screen = ScreenInfo(yaml_utils.safe_load(path.read_bytes()))
                    self._check_screen(screen, screens)
                except Exception as exc:
                    log.warning('跳过插件画面 %s: %s', path, exc)
                    continue
                screen.app_id = screen.app_id or app_id
                screens[screen.screen_id] = screen
                paths[screen.screen_id] = path

        self._id_2_screen = screens
        self._extra_paths = paths
        self._rebuild_indexes()

    def _rebuild_indexes(self) -> None:
        for key, screen in self._id_2_screen.items():
            screen.old_screen_id = key
        self.screen_info_list = list(self._id_2_screen.values())
        self.screen_info_map = {s.screen_name: s for s in self.screen_info_list}
        self._screen_area_map = {
            f'{s.screen_name}.{area.area_name}': area
            for s in self.screen_info_list for area in s.area_list
        }
        self.init_screen_route()
        self._global_screen_names = {s.screen_name for s in self.screen_info_list if not s.app_id}
        if self._scope_app_id:
            self.enter_scope(self._scope_app_id)

    def get_screen(self, screen_name: str, copy: bool = False) -> ScreenInfo:
        """编辑时使用副本，避免未保存的区域修改影响识别。"""
        screen = self.screen_info_map.get(screen_name)
        if screen is None:
            raise Exception(f"未找到画面: {screen_name}")
        return deepcopy(screen) if copy else screen

    def get_area(self, screen_name: str, area_name: str) -> ScreenArea | None:
        return self._screen_area_map.get(f'{screen_name}.{area_name}')

    @staticmethod
    def _write_yaml(path: Path, data: dict | list) -> None:
        content = yaml.safe_dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False)
        path.write_text(content, encoding='utf-8')

    def _write_cache(self, screens: dict[str, ScreenInfo]) -> None:
        data = [s.to_dict() for key, s in screens.items() if key not in self._extra_paths]
        self._write_yaml(self.merge_yml_file_path, data)

    def save_screen(self, screen_info: ScreenInfo) -> bool:
        """先检查改名冲突，分档与缓存写入成功后再更新识别使用的画面。"""
        old_id = screen_info.old_screen_id
        key = screen_info.screen_id
        if not self._base_loaded or (old_id and old_id not in self._id_2_screen):
            return False
        try:
            self._check_screen(screen_info, self._id_2_screen)
            plugin_path = self._extra_paths.get(old_id)
            old_path = (plugin_path or self.get_yml_file_path(old_id)) if old_id else None
            path = self.get_yml_file_path(key)
            if plugin_path:
                path = plugin_path if old_id == key else plugin_path.with_name(path.name)
            if path != old_path and path.exists():
                raise FileExistsError(path)

            # 只保留画面配置，不把开发工具中的截图和可变编辑对象留在加载器里。
            data = screen_info.to_dict()
            screens = self._id_2_screen.copy()
            if old_id and old_id != key:
                del screens[old_id]
            screens[key] = ScreenInfo(deepcopy(data))
            self._write_yaml(path, data)
            if old_path and path != old_path:
                try:
                    old_path.unlink(missing_ok=True)
                except OSError:
                    # 旧分档被占用时，不能让新分档挡住下次改名。
                    path.unlink(missing_ok=True)
                    raise
            if not plugin_path:
                self._write_cache(screens)
        except (OSError, ValueError, yaml.YAMLError):
            log.exception('保存画面失败: %s', key)
            return False

        if plugin_path:
            del self._extra_paths[old_id]
            self._extra_paths[key] = path
        screen_info.old_screen_id = key
        self._id_2_screen = screens
        self._rebuild_indexes()
        return True

    def delete_screen(self, screen_id: str, save: bool = True) -> bool:
        """只删除已加载的画面，文件被占用时保留内存记录以便重试。"""
        if not self._base_loaded or screen_id not in self._id_2_screen:
            return False
        screens = self._id_2_screen.copy()
        del screens[screen_id]
        plugin_path = self._extra_paths.get(screen_id)
        try:
            path = plugin_path or self.get_yml_file_path(screen_id)
            path.unlink(missing_ok=True)
            if save and not plugin_path:
                self._write_cache(screens)
        except (OSError, yaml.YAMLError):
            log.exception('删除画面失败: %s', screen_id)
            return False
        self._extra_paths.pop(screen_id, None)
        self._id_2_screen = screens
        self._rebuild_indexes()
        return True

    def save(self, screen_id: str | None = None, reload_after_save: bool = True) -> bool:
        """仅合并基础画面，插件分档独立保存。"""
        if not self._base_loaded:
            return False
        try:
            if screen_id is not None and screen_id not in self._extra_paths:
                screen = self._id_2_screen.get(screen_id)
                if screen:
                    self._write_yaml(self.get_yml_file_path(screen_id), screen.to_dict())
            self._write_cache(self._id_2_screen)
        except (OSError, yaml.YAMLError):
            log.exception('保存画面配置失败')
            return False
        if reload_after_save:
            self._rebuild_indexes()
        return True

    def init_screen_route(self) -> None:
        """
        初始化画面间的跳转路径
        :return:
        """
        self.screen_route_map.clear()

        # 先对任意两个画面之间做初始化
        for screen_1 in self.screen_info_list:
            self.screen_route_map[screen_1.screen_name] = {}
            for screen_2 in self.screen_info_list:
                self.screen_route_map[screen_1.screen_name][screen_2.screen_name] = ScreenRoute(
                    from_screen=screen_1.screen_name,
                    to_screen=screen_2.screen_name
                )

        # 根据画面的goto_list来初始化边
        for screen_info in self.screen_info_list:
            for area in screen_info.area_list:
                if area.goto_list is None or len(area.goto_list) == 0:
                    continue
                from_screen_route = self.screen_route_map[screen_info.screen_name]
                if from_screen_route is None:
                    log.error('画面路径没有初始化 %s', screen_info.screen_name)
                    continue
                for goto_screen_name in area.goto_list:
                    if goto_screen_name not in from_screen_route:
                        log.error('画面路径 %s -> %s 无法找到目标画面', screen_info.screen_name, goto_screen_name)
                        continue
                    from_screen_route[goto_screen_name].node_list.append(
                        ScreenRouteNode(
                            from_screen=screen_info.screen_name,
                            from_area=area.area_name,
                            to_screen=goto_screen_name
                        )
                    )

        # Floyd算出任意两个画面之间的路径
        screen_len = len(self.screen_info_list)
        for k in range(screen_len):
            screen_k = self.screen_info_list[k]
            for i in range(screen_len):
                if i == k:
                    continue
                screen_i = self.screen_info_list[i]

                route_ik: ScreenRoute = self.screen_route_map[screen_i.screen_name][screen_k.screen_name]
                if not route_ik.can_go:  # 无法从 i 到 k
                    continue

                for j in range(screen_len):
                    if k == j or i == j:
                        continue
                    screen_j = self.screen_info_list[j]

                    route_kj: ScreenRoute = self.screen_route_map[screen_k.screen_name][screen_j.screen_name]
                    if not route_kj.can_go:  # 无法从 k 到 j
                        continue

                    route_ij: ScreenRoute = self.screen_route_map[screen_i.screen_name][screen_j.screen_name]

                    if (not route_ij.can_go  # 当前无法从 i 到 j
                        or len(route_ik.node_list) + len(route_kj.node_list) < len(route_ij.node_list)  # 新的更短
                    ):
                        route_ij.node_list = []
                        for node_ik in route_ik.node_list:
                            route_ij.node_list.append(node_ik)
                        for node_kj in route_kj.node_list:
                            route_ij.node_list.append(node_kj)

    def get_screen_route(self, from_screen: str, to_screen: str) -> ScreenRoute | None:
        """
        获取两个画面之间的路径
        :param from_screen:
        :param to_screen:
        :return:
        """
        from_route = self.screen_route_map.get(from_screen, None)
        if from_route is None:
            return None
        return from_route.get(to_screen, None)

    def update_current_screen_name(self, screen_name: str) -> None:
        """
        更新当前的画面名字
        """
        self.last_screen_name = self.current_screen_name
        self.current_screen_name = screen_name

    # ---- Screen Scope 管理 ----
    # 通过 ScreenInfo.app_id 自动区分全局/局部 screen：
    #   - app_id 为空 → 全局 screen，始终参与匹配
    #   - app_id 非空 → 局部 screen，仅在对应应用 scope 内参与匹配
    # reload() 后自动计算全局集合，Application 启动/停止时自动 enter/exit scope

    def enter_scope(self, app_id: str) -> None:
        """进入应用 scope，活跃范围 = 全局 screen + 该 app_id 的局部 screen

        仅当 YAML 中存在 app_id 匹配的 screen 时才真正启用 scope，否则保持全量匹配。

        Args:
            app_id: 当前应用的唯一标识符（与 ScreenInfo.app_id 对应）
        """
        self._scope_app_id = app_id
        self._local_screen_names = {s.screen_name for s in self.screen_info_list if s.app_id == app_id}

    def exit_scope(self) -> None:
        """退出应用 scope，恢复全量 screen 匹配"""
        self._scope_app_id = ''
        self._local_screen_names.clear()

    @property
    def active_screen_names(self) -> set[str] | None:
        """当前活跃的 screen 名称集合。None 表示全部活跃（未启用 scope）。"""
        if not self._global_screen_names or not self._local_screen_names:
            return None
        return self._global_screen_names | self._local_screen_names

    @property
    def active_screen_info_list(self) -> list[ScreenInfo]:
        """当前活跃的 ScreenInfo 列表"""
        names = self.active_screen_names
        if names is None:
            return self.screen_info_list
        return [s for s in self.screen_info_list if s.screen_name in names]

    def is_screen_active(self, screen_name: str) -> bool:
        """判断某个 screen 是否在当前活跃范围内"""
        names = self.active_screen_names
        if names is None:
            return True
        return screen_name in names
