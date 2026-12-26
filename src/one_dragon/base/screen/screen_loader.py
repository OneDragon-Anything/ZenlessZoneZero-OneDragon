import inspect
import os
from collections.abc import Callable
from contextlib import ExitStack
from copy import copy as shallow_copy
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile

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


class _ExtraSourceError(Exception):
    """插件画面来源回调抛错：由调用方决定保留旧插件层。"""


class ScreenContext:

    def __init__(self):
        # 只有完整的磁盘加载能确认基础表，刷新插件或重算内存都不能解锁写入。
        self._base_ready: bool = False
        self.screen_info_list: list[ScreenInfo] = []
        self.screen_info_map: dict[str, ScreenInfo] = {}
        self._screen_area_map: dict[str, ScreenArea] = {}
        self._id_2_screen: dict[str, ScreenInfo] = {}
        self._extra_screen_source: Callable[[], list[tuple[Path, str]]] | None = None
        """插件画面来源回调：返回 [(画面目录, 默认 app_id)]；每次重建现取，None 表示不注入。"""
        self._manual_extra_screen_dirs: dict[Path, str] = {}
        """手工登记的插件画面目录（load_extra_screen_dir 写入，bagel ensure_screens 用）。"""
        self._extra_screen_ids: set[str] = set()
        """派生：当前内存里确实来自插件目录的画面 ID（save 过滤用）。每次 _load_extras 重建。"""
        self._extra_screen_paths: dict[str, Path] = {}
        """派生：插件画面 ID → 所在 yml 路径（devtools 编辑插件画面用）。每次 _load_extras 重建。"""
        self.screen_route_map: dict[str, dict[str, ScreenRoute]] = {}

        self.last_screen_name: str | None = None  # 上一个画面名字
        self.current_screen_name: str | None = None  # 当前的画面名字

        # 屏幕作用域管理
        self._global_screen_names: set[str] = set()
        self._local_screen_names: set[str] = set()
        self._scoped: bool = False
        self._scope_app_id: str = ''
        """当前 scope 对应的应用 ID；画面集合变化后按它重算局部集合。"""

    @property
    def yml_file_dir(self) -> Path:
        return Path(os_utils.get_path_under_work_dir('assets', 'game_data', 'screen_info'))

    @property
    def merge_yml_file_path(self) -> Path:
        return self.yml_file_dir / '_od_merged.yml'

    def get_yml_file_path(self, screen_id: str) -> Path:
        return self.yml_file_dir / f'{screen_id}.yml'

    def set_extra_screen_source(self, source: Callable[[], list[tuple[Path, str]]] | None) -> None:
        """设置插件画面来源回调，之后每次非 from_memory 重建都会现取。

        Args:
            source: 返回 [(画面目录, 默认 app_id)] 的函数；None 表示不注入插件画面。
        """
        self._extra_screen_source = source

    def _collect_extra_sources(self) -> dict[Path, str]:
        """汇总回调与手工登记的插件画面目录，按 resolve 后路径去重。

        同一目录同时来自回调与手工登记时只保留一份；app_id 不一致时 warning，
        并以回调为准（回调代表插件当前声明）。
        """
        sources: dict[Path, str] = {}
        if self._extra_screen_source is not None:
            try:
                callback_sources: dict[Path, str] = {}
                for dir_path, default_app_id in self._extra_screen_source():
                    key = Path(dir_path).resolve()
                    if key in callback_sources and callback_sources[key] != default_app_id:
                        log.warning(
                            f"插件画面来源 app_id 不一致，使用回调值: {key} "
                            f"{callback_sources[key]} -> {default_app_id}"
                        )
                    callback_sources[key] = default_app_id
            except Exception:
                # 回调失败（含返回了坏条目）不能拖垮主配置：交给调用方保留上一轮插件层
                log.error('插件画面来源回调失败，保留现有插件画面', exc_info=True)
                raise _ExtraSourceError() from None
            sources.update(callback_sources)
        for dir_path, default_app_id in self._manual_extra_screen_dirs.items():
            key = Path(dir_path).resolve()
            if key in sources:
                if sources[key] != default_app_id:
                    log.warning(
                        f"插件画面来源 app_id 不一致，保留回调值: {key} "
                        f"{sources[key]} vs {default_app_id}"
                    )
                continue
            sources[key] = default_app_id
        return sources

    def reload(self, from_memory: bool = False, from_separated_files: bool = False) -> bool:
        """重建主配置与插件画面，返回是否成功。

        插件安装/卸载不要调这里（用 OneDragonContext.refresh_application_registration）；
        需要显式重读磁盘时直接调用本方法（devtools 的「更新」、init 都是直调）。

        先构建完整新状态、成功后一次性替换；构建中任何异常都保留原状态并返回 False，
        避免插件画面已清空、主配置却加载失败这种半更新状态。

        ``from_memory=True`` 只用内存重建 base 与派生状态，不读取、不重建插件目录；
        插件画面保持内存里的对象，供 devtools 保存后回读。

        Args:
            from_memory: 是否从内存中加载 管理画面修改的是 self._id_2_screen 修改后从这里更新其它内存值
            from_separated_files: 是否从单独文件加载

        Returns:
            是否重载成功；失败时内存保持重载前的状态。
        """
        self._log_reload_caller(from_memory)
        if from_memory:
            try:
                base = self._build_base(True, False)
            except ValueError:
                log.error('内存中的画面配置无效，取消重建', exc_info=True)
                return False
            extras = {
                screen_id: info for screen_id, info in self._id_2_screen.items()
                if screen_id in self._extra_screen_ids
            }
            extra_paths = dict(self._extra_screen_paths)
            return self._apply_state(base, extras, extra_paths)

        self._base_ready = False
        try:
            base = self._build_base(from_memory, from_separated_files)
            try:
                extras, extra_paths = self._build_extras(base, self._collect_extra_sources())
            except _ExtraSourceError:
                extras, extra_paths = self._keep_current_extras(base)
        except Exception:
            log.error('画面重载失败，保留原状态', exc_info=True)
            return False
        self._base_ready = self._apply_state(base, extras, extra_paths)
        return self._base_ready

    def _keep_current_extras(
        self, base: dict[str, ScreenInfo],
    ) -> tuple[dict[str, ScreenInfo], dict[str, Path]]:
        """来源回调失败时沿用当前内存里的插件画面；与新 base 同名/同 id 的丢弃。"""
        base_names = {screen_info.screen_name for screen_info in base.values()}
        extras: dict[str, ScreenInfo] = {}
        extra_paths: dict[str, Path] = {}
        for screen_id, screen_info in self._id_2_screen.items():
            if screen_id not in self._extra_screen_ids or screen_id in base or screen_info.screen_name in base_names:
                continue
            extras[screen_id] = screen_info
            if screen_id in self._extra_screen_paths:
                extra_paths[screen_id] = self._extra_screen_paths[screen_id]
        return extras, extra_paths

    def _log_reload_caller(self, from_memory: bool) -> None:
        """记录触发重载的调用方模块/行号（只定位，不拦截）。"""
        frame = inspect.currentframe()
        try:
            caller = frame.f_back if frame is not None else None
            if caller is not None and caller.f_code.co_filename == __file__:
                # 跳过 reload 自身帧，取真实调用方
                caller = caller.f_back
            if caller is not None and caller.f_code.co_filename == __file__:
                # save/_save_extra_screen/delete_screen 内部的 from_memory 重载不刷 info
                log.debug(
                    '画面重载 caller=screen_loader.%s from_memory=%s',
                    caller.f_code.co_name, from_memory,
                )
                return
            if caller is None:
                log.debug('画面重载 caller=未知 from_memory=%s', from_memory)
                return
            log.info(
                '画面重载 caller=%s:%s from_memory=%s',
                caller.f_globals.get('__name__'), caller.f_lineno, from_memory,
            )
        finally:
            del frame

    @staticmethod
    def _valid_identity(screen: ScreenInfo) -> bool:
        """ID 用于生成单个文件名，必须避开合并缓存及 Windows 非法文件名。"""
        key = screen.screen_id
        return (
            isinstance(key, str) and bool(key) and key == key.strip()
            and key not in {'.', '..'} and key.casefold() != '_od_merged'
            and not any(ch in '<>:"/\\|?*' or ord(ch) < 32 for ch in key)
            and not Path(f'{key}.yml').is_reserved()
            and isinstance(screen.screen_name, str) and bool(screen.screen_name.strip())
        )

    def _build_base(
        self, from_memory: bool, from_separated_files: bool,
    ) -> dict[str, ScreenInfo]:
        """构建主配置（内存/分离文件/合并文件），不修改现有内存表。

        base 文件解析/构造异常向上抛，由 reload 统一兜底保留旧状态。
        """
        base: dict[str, ScreenInfo] = {}
        names: set[str] = set()

        def add(screen_info: ScreenInfo, source: Path | None = None) -> None:
            if not self._valid_identity(screen_info):
                raise ValueError(f'基础画面 ID 或名称无效: {source}')
            if screen_info.screen_name in names or screen_info.screen_id in base:
                raise ValueError(f'基础画面名称或 ID 冲突: {screen_info.screen_id}/{screen_info.screen_name}')
            if not from_memory:
                screen_info.old_screen_id = screen_info.screen_id
                screen_info.source_path = source or self.get_yml_file_path(screen_info.screen_id)
            base[screen_info.screen_id] = screen_info
            names.add(screen_info.screen_name)

        if from_memory:
            for screen_id, screen_info in self._id_2_screen.items():
                if screen_id in self._extra_screen_ids:
                    continue
                add(screen_info)
        elif from_separated_files:
            for file_path in sorted(
                self.yml_file_dir.iterdir(), key=lambda path: path.name.casefold(),
            ):
                if file_path.suffix != '.yml':
                    continue
                if file_path.name == '_od_merged.yml':
                    continue
                with file_path.open(encoding='utf-8') as file:
                    log.debug(f"加载yaml: {file_path}")
                    data = yaml_utils.safe_load(file)
                if not isinstance(data, dict):
                    raise ValueError(f"画面配置格式错误: {file_path}")
                add(ScreenInfo(data), file_path)
        else:
            file_path = self.merge_yml_file_path
            if file_path.exists():
                with file_path.open(encoding='utf-8') as file:
                    log.debug(f"加载yaml: {file_path}")
                    yaml_data = yaml_utils.safe_load(file)
            else:
                if any(self.yml_file_dir.glob('*.yml')):
                    raise ValueError('合并缓存缺失，请从分档重新加载')
                yaml_data = []
            if not isinstance(yaml_data, list):
                raise ValueError(f'合并画面配置必须是列表: {file_path}')
            for data in yaml_data:
                if not isinstance(data, dict):
                    raise ValueError(f'合并画面配置条目无效: {file_path}')
                add(ScreenInfo(data))
        return base

    def _build_extras(
        self, base: dict[str, ScreenInfo], extra_sources: dict[Path, str],
    ) -> tuple[dict[str, ScreenInfo], dict[str, Path]]:
        """按来源目录构建插件画面，不修改现有内存表。

        同名/同 id 冲突时先遍历到的优先：来源目录按 str(path).casefold() 排序、
        目录内文件按文件名 casefold 排序，遍历顺序显式且稳定。
        """
        base_names = {screen_info.screen_name for screen_info in base.values()}
        extras: dict[str, ScreenInfo] = {}
        extra_paths: dict[str, Path] = {}
        extra_names: set[str] = set()

        for screen_dir in sorted(extra_sources, key=lambda path: str(path).casefold()):
            default_app_id = extra_sources[screen_dir]
            if not screen_dir.is_dir():
                continue
            try:
                file_paths = sorted(screen_dir.iterdir(), key=lambda path: path.name.casefold())
            except OSError:
                log.warning(f"插件画面目录读取失败，已跳过: {screen_dir}")
                continue
            for file_path in file_paths:
                if file_path.suffix != '.yml':
                    continue
                try:
                    with file_path.open(encoding='utf-8') as file:
                        log.debug(f"加载插件画面: {file_path}")
                        data = yaml_utils.safe_load(file)
                    if not isinstance(data, dict):
                        raise ValueError('插件画面配置必须是字典')
                    if default_app_id and not data.get('app_id'):
                        data['app_id'] = default_app_id
                    screen_info = ScreenInfo(data)
                    if not self._valid_identity(screen_info):
                        raise ValueError('插件画面 ID 或名称无效')
                    screen_info.old_screen_id = screen_info.screen_id
                    screen_info.source_path = file_path
                except Exception:
                    # 显式 YAML 标签的构造器也可能抛出非 YAMLError 异常，隔离范围仅限单个文件。
                    log.warning(f"插件画面配置无效，已跳过: {file_path}", exc_info=True)
                    continue
                if screen_info.screen_name in base_names or screen_info.screen_name in extra_names:
                    log.warning(
                        f"插件画面名称冲突，已跳过: {screen_info.screen_name}（{file_path}）"
                    )
                    continue
                if screen_info.screen_id in base or screen_info.screen_id in extras:
                    log.warning(
                        f"插件画面 ID 冲突，已跳过: {screen_info.screen_id}（{file_path}）"
                    )
                    continue
                extras[screen_info.screen_id] = screen_info
                extra_paths[screen_info.screen_id] = file_path
                extra_names.add(screen_info.screen_name)
        return extras, extra_paths

    def _apply_state(
        self,
        base: dict[str, ScreenInfo],
        extras: dict[str, ScreenInfo],
        extra_paths: dict[str, Path],
    ) -> bool:
        """一次性替换四张内存表与两张派生表，并重建路由/global/scope。

        重建派生状态若抛错，恢复替换前的状态并返回 False。
        """
        snapshot = self._snapshot_state()
        try:
            self.screen_info_list = list(base.values()) + list(extras.values())
            self.screen_info_map = {
                screen_info.screen_name: screen_info for screen_info in self.screen_info_list
            }
            self._id_2_screen = {
                screen_info.screen_id: screen_info for screen_info in self.screen_info_list
            }
            self._screen_area_map = {}
            for screen_info in self.screen_info_list:
                for screen_area in screen_info.area_list:
                    self._screen_area_map[f'{screen_info.screen_name}.{screen_area.area_name}'] = screen_area
            self._extra_screen_ids = set(extras)
            self._extra_screen_paths = dict(extra_paths)
            self._refresh_derived_state()
        except Exception:
            log.error('画面状态应用失败，恢复旧状态', exc_info=True)
            self._restore_state(snapshot)
            return False
        return True

    def _snapshot_state(self) -> tuple:
        """保存当前画面状态引用，供 _apply_state 失败时回滚。"""
        return (
            self.screen_info_list,
            self.screen_info_map,
            self._id_2_screen,
            self._screen_area_map,
            self._extra_screen_ids,
            self._extra_screen_paths,
            dict(self._manual_extra_screen_dirs),
            {name: dict(routes) for name, routes in self.screen_route_map.items()},
            self._global_screen_names,
            self._local_screen_names,
            self._scoped,
            self._scope_app_id,
        )

    def _restore_state(self, snapshot: tuple) -> None:
        """恢复 _snapshot_state 保存的画面状态。"""
        (
            self.screen_info_list,
            self.screen_info_map,
            self._id_2_screen,
            self._screen_area_map,
            self._extra_screen_ids,
            self._extra_screen_paths,
            self._manual_extra_screen_dirs,
            self.screen_route_map,
            self._global_screen_names,
            self._local_screen_names,
            self._scoped,
            self._scope_app_id,
        ) = snapshot

    def _refresh_derived_state(self) -> None:
        """重建路由、全局画面集合与当前 scope。"""
        self.init_screen_route()
        self._global_screen_names = {
            s.screen_name for s in self.screen_info_list if not s.app_id
        }
        self._refresh_scope()

    def _load_extras(self) -> bool:
        """按当前来源重建插件画面，返回是否成功。

        来源每次现取：回调（插件当前 plugin_infos）+ 手工登记目录。单独调用也一次性
        替换，失败保留原状态。同名/同 id 冲突时先遍历到的优先：来源目录按
        str(path).casefold() 排序、目录内文件按文件名 casefold 排序，遍历顺序显式且稳定。
        """
        base = {
            screen_id: screen_info
            for screen_id, screen_info in self._id_2_screen.items()
            if screen_id not in self._extra_screen_ids
        }
        try:
            extras, extra_paths = self._build_extras(base, self._collect_extra_sources())
        except _ExtraSourceError:
            # 回调失败的堆栈已在 _collect_extra_sources 里记过，这里不重复打
            return False
        except Exception:
            log.error('插件画面重建失败，保留原状态', exc_info=True)
            return False
        return self._apply_state(base, extras, extra_paths)

    def reload_extra_screens(self) -> bool:
        """只重建插件画面层（refresh 的唯一入口；不重载主配置），返回是否成功。"""
        return self._load_extras()

    def unload_extra_screens(self) -> bool:
        """清空手工登记的插件画面来源并重建插件层，返回是否成功。

        来源回调仍会提供插件目录，因此卸载只对 load_extra_screen_dir 手工注入的画面
        生效；回调目录会在下一次重建时回来。
        """
        self._manual_extra_screen_dirs.clear()
        return self._load_extras()

    def load_extra_screen_dir(self, dir_path: str, default_app_id: str = '') -> bool:
        """手工登记插件画面来源目录并立刻重建插件层（登记即生效），返回是否成功。

        Args:
            dir_path: 包含 screen YAML 的目录路径
            default_app_id: 插件 screen 未声明 app_id 时使用的默认值
        """
        self._manual_extra_screen_dirs[Path(dir_path)] = default_app_id
        return self._load_extras()

    def get_screen(self, screen_name: str, copy: bool = False) -> ScreenInfo:
        """
        获取某个画面

        Args:
            screen_name: 画面名称
            copy: 是否复制 用于管理界面临时修改使用

        Returns:
            ScreenInfo 画面信息
        """
        key = screen_name
        screen = self.screen_info_map.get(key, None)
        if screen is None:
            raise Exception(f"未找到画面: {screen_name}")
        if copy:
            draft = ScreenInfo(deepcopy(screen.to_dict()))
            draft.old_screen_id = screen.screen_id
            draft.source_path = screen.source_path
            return draft
        else:
            return screen

    def get_area(self, screen_name: str, area_name: str) -> ScreenArea:
        """
        获取某个区域的信息
        :return:
        """
        key = f'{screen_name}.{area_name}'
        return self._screen_area_map.get(key, None)

    @staticmethod
    def _same_entry(old: Path, target: Path) -> bool:
        """大小写改名可指向同一目录项，两个硬链接即使同 inode 也不能互相覆盖。"""
        if str(old) == str(target):
            return True
        return (
            old.name.casefold() == target.name.casefold()
            and old.exists() and target.exists()
            and old.stat().st_nlink == 1 and old.samefile(target)
        )

    @staticmethod
    def _read_source_id(path: Path) -> str:
        try:
            with path.open(encoding='utf-8') as file:
                data = yaml_utils.safe_load(file)
        except Exception as exc:
            raise ValueError(f'无法读取画面分档: {path}') from exc
        if not isinstance(data, dict) or not isinstance(data.get('screen_id'), str):
            raise ValueError(f'画面分档缺少有效 ID: {path}')
        return data['screen_id']

    def _checked_source(self, screen: ScreenInfo) -> Path:
        """合并缓存不存文件名。仅在写入前查找非标准分档，避免每次启动都解析分档。"""
        path = screen.source_path
        if path is None or path.is_symlink():
            raise ValueError(f'画面分档路径无效: {path}')
        if path.exists():
            if self._read_source_id(path) != screen.old_screen_id:
                raise ValueError(f'画面分档归属已变化，请重新加载: {path}')
            return path
        if screen.old_screen_id in self._extra_screen_ids:
            raise ValueError(f'插件分档已经移除，请重新加载: {path}')

        # 基础画面允许只分发合并缓存；有同 ID 分档则必须唯一，不能猜测编辑目标。
        found: Path | None = None
        for candidate in self.yml_file_dir.iterdir():
            if candidate.suffix != '.yml' or candidate == self.merge_yml_file_path:
                continue
            if candidate.is_symlink():
                raise ValueError(f'无法确认分档归属: {candidate}')
            if self._read_source_id(candidate) == screen.old_screen_id:
                if found is not None:
                    raise ValueError(f'同一画面存在多个分档: {found}, {candidate}')
                found = candidate
        return found or path

    @staticmethod
    def _encode_yaml(data: object) -> bytes:
        return yaml.safe_dump(
            data, allow_unicode=True, default_flow_style=False, sort_keys=False,
        ).encode('utf-8')

    @staticmethod
    def _replace_bytes(path: Path, content: bytes) -> os.stat_result:
        """临时文件与目标同卷，写满并关闭后才替换旧内容。"""
        temp_path: Path | None = None
        try:
            with NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as temp:
                temp_path = Path(temp.name)
                temp.write(content)
                temp.flush()
                written = os.fstat(temp.fileno())
            os.replace(temp_path, path)
            return written
        except BaseException:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            raise

    def _undo_write(
        self, path: Path, written: os.stat_result, previous: bytes | None,
    ) -> None:
        """只回滚本次发布的文件。回滚本身失败时禁止继续用旧内存写盘。"""
        try:
            if not os.path.samestat(written, path.stat(follow_symlinks=False)):
                raise OSError('目标文件已被替换')
            if previous is None:
                path.unlink()
            else:
                self._replace_bytes(path, previous)
        except OSError:
            self._base_ready = False
            log.error(f'无法回滚画面文件，请检查文件并重新加载: {path}', exc_info=True)

    def _write_file(
        self, undo: ExitStack, path: Path, content: bytes, *, exclusive: bool = False,
    ) -> None:
        """独占创建新分档，已存在的分档和缓存可在后续步骤失败时恢复原字节。"""
        if path.is_symlink():
            raise ValueError(f'画面文件不能是符号链接: {path}')
        if exclusive or not path.exists():
            with path.open('xb') as file:
                try:
                    written = os.fstat(file.fileno())
                except OSError:
                    written = path.stat(follow_symlinks=False)
                undo.callback(self._undo_write, path, written, None)
                file.write(content)
        else:
            previous = path.read_bytes()
            written = self._replace_bytes(path, content)
            undo.callback(self._undo_write, path, written, previous)

    def _cache_bytes(self) -> bytes:
        return self._encode_yaml([
            info.to_dict() for key, info in self._id_2_screen.items()
            if key not in self._extra_screen_ids
        ])

    def _commit_screen(
        self, old: ScreenInfo | None, new: ScreenInfo | None, *, plugin: bool, save_cache: bool,
    ) -> bool:
        """先在副本上构造完整索引，再写文件。删除旧分档是最后一步，失败仍可用原 ID 重试。"""
        try:
            old_path = self._checked_source(old) if old else None
        except (OSError, ValueError, yaml.YAMLError):
            log.error('无法确认画面分档归属，已取消写入', exc_info=True)
            return False
        if old and new and old.screen_id == new.screen_id:
            new.source_path = old_path
        target = new.source_path if new else None
        paths = dict(self._extra_screen_paths)
        screens = dict(self._id_2_screen)
        if old and (not new or old.screen_id != new.screen_id):
            del screens[old.screen_id]
            paths.pop(old.screen_id, None)
        if new and target:
            screens[new.screen_id] = new
            if plugin:
                paths[new.screen_id] = target

        # _apply_state 重建时替换所有派生表，浅拷贝只共享未编辑的画面对象。
        candidate = shallow_copy(self)
        base = {key: info for key, info in screens.items() if key not in paths}
        extras = {key: info for key, info in screens.items() if key in paths}
        if not candidate._apply_state(base, extras, paths):
            return False
        try:
            same = bool(old_path and target and self._same_entry(old_path, target))
            with ExitStack() as undo:
                if new and target:
                    self._write_file(undo, target, self._encode_yaml(new.to_dict()), exclusive=not same)
                if save_cache and not plugin:
                    self._write_file(undo, self.merge_yml_file_path, candidate._cache_bytes())
                if old_path and not same and old_path.exists():
                    old_path.unlink()
                undo.pop_all()
        except (OSError, ValueError, yaml.YAMLError):
            log.error(f'画面变更失败: {old_path} → {target}', exc_info=True)
            return False
        self._restore_state(candidate._snapshot_state())
        return True

    def save_screen(self, screen_info: ScreenInfo) -> bool:
        """保存新建画面或 get_screen(copy=True) 产生的编辑副本，失败保留原始身份。"""
        if not self._base_ready or not self._valid_identity(screen_info):
            log.warning('基础配置尚未成功加载，或画面 ID / 名称无效，拒绝保存')
            return False
        old_id = screen_info.old_screen_id
        old = self._id_2_screen.get(old_id)
        if old_id and (not old or screen_info.source_path != old.source_path):
            log.warning(f'待编辑的画面来源已变化，请重新加载: {old_id}')
            return False
        plugin = old_id in self._extra_screen_ids
        for key, other in self._id_2_screen.items():
            if key == old_id:
                continue
            if key == screen_info.screen_id or other.screen_name == screen_info.screen_name:
                reason = '插件画面不能改成其它画面' if plugin else '基础画面不能改成其它基础画面或插件画面'
                log.warning(f'{reason}的 ID 或名称: {screen_info.screen_id}/{screen_info.screen_name}')
                return False

        # 开发工具保存后还会继续编辑同一个对象，内存表不能直接持有编辑框的引用。
        saved = ScreenInfo(deepcopy(screen_info.to_dict()))
        saved.old_screen_id = saved.screen_id
        if old and old.source_path:
            saved.source_path = (
                old.source_path if old_id == saved.screen_id
                else old.source_path.with_name(f'{saved.screen_id}.yml')
            )
        else:
            saved.source_path = self.get_yml_file_path(saved.screen_id)
        if not self._commit_screen(old, saved, plugin=plugin, save_cache=True):
            return False
        screen_info.old_screen_id = saved.screen_id
        screen_info.source_path = saved.source_path
        return True

    def delete_screen(
        self, screen_id: str, save: bool = True, *, expected_path: Path | None = None,
    ) -> bool:
        """仅删除登记过的分档。开发工具传入打开编辑器时记录的原始路径。"""
        old = self._id_2_screen.get(screen_id)
        if not self._base_ready or not old or (expected_path and expected_path != old.source_path):
            log.warning(f'配置未加载或画面来源不匹配，拒绝删除: {screen_id}')
            return False
        return self._commit_screen(old, None, plugin=screen_id in self._extra_screen_ids, save_cache=save)

    def save(
        self,
        screen_id: str | None = None,
        reload_after_save: bool = True,
        *,
        create_screen_file: bool = False,
    ) -> bool:
        """保存已加载的基础配置，重建内存、序列化或写盘失败时返回 False。"""
        if not self._base_ready:
            log.warning('基础配置尚未成功加载，拒绝保存合并缓存')
            return False
        candidate = shallow_copy(self)
        if reload_after_save and not candidate.reload(from_memory=True):
            return False
        try:
            with ExitStack() as undo:
                if screen_id is not None:
                    screen = candidate._id_2_screen.get(screen_id)
                    if not screen or screen_id in candidate._extra_screen_ids or not screen.source_path:
                        return False
                    source = self._checked_source(screen)
                    self._write_file(
                        undo, source, self._encode_yaml(screen.to_dict()), exclusive=create_screen_file,
                    )
                self._write_file(undo, self.merge_yml_file_path, candidate._cache_bytes())
                undo.pop_all()
        except (OSError, ValueError, yaml.YAMLError):
            log.error('画面配置保存失败', exc_info=True)
            return False
        self._restore_state(candidate._snapshot_state())
        return True

    def init_screen_route(self) -> None:
        """
        初始化画面间的跳转路径
        :return:
        """
        # 在局部变量里建好，最后一次性换引用：并发读者不会读到清空/半成品的路由表
        route_map: dict[str, dict[str, ScreenRoute]] = {}

        # 先对任意两个画面之间做初始化
        for screen_1 in self.screen_info_list:
            route_map[screen_1.screen_name] = {}
            for screen_2 in self.screen_info_list:
                route_map[screen_1.screen_name][screen_2.screen_name] = ScreenRoute(
                    from_screen=screen_1.screen_name,
                    to_screen=screen_2.screen_name
                )

        # 根据画面的goto_list来初始化边
        for screen_info in self.screen_info_list:
            for area in screen_info.area_list:
                goto_list = area.goto_list
                if not isinstance(goto_list, list | tuple) or len(goto_list) == 0:
                    continue
                from_screen_route = route_map[screen_info.screen_name]
                if from_screen_route is None:
                    log.error('画面路径没有初始化 %s', screen_info.screen_name)
                    continue
                for goto_screen_name in goto_list:
                    if not isinstance(goto_screen_name, str):
                        continue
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

                route_ik: ScreenRoute = route_map[screen_i.screen_name][screen_k.screen_name]
                if not route_ik.can_go:  # 无法从 i 到 k
                    continue

                for j in range(screen_len):
                    if k == j or i == j:
                        continue
                    screen_j = self.screen_info_list[j]

                    route_kj: ScreenRoute = route_map[screen_k.screen_name][screen_j.screen_name]
                    if not route_kj.can_go:  # 无法从 k 到 j
                        continue

                    route_ij: ScreenRoute = route_map[screen_i.screen_name][screen_j.screen_name]

                    if (not route_ij.can_go  # 当前无法从 i 到 j
                        or len(route_ik.node_list) + len(route_kj.node_list) < len(route_ij.node_list)  # 新的更短
                    ):
                        route_ij.node_list = []
                        for node_ik in route_ik.node_list:
                            route_ij.node_list.append(node_ik)
                        for node_kj in route_kj.node_list:
                            route_ij.node_list.append(node_kj)

        self.screen_route_map = route_map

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
        self.exit_scope()
        self._scope_app_id = app_id

        if not self._global_screen_names:
            return  # 所有 screen 都没有 app_id，不启用 scope

        local_names = {s.screen_name for s in self.screen_info_list if s.app_id == app_id}
        if not local_names:
            return  # 该应用没有专属 screen，不启用 scope

        self._local_screen_names = local_names
        self._scoped = True

    def exit_scope(self) -> None:
        """退出应用 scope，恢复全量 screen 匹配"""
        self._local_screen_names.clear()
        self._scoped = False
        self._scope_app_id = ''

    def _refresh_scope(self) -> None:
        """画面集合变化后按 scope 应用 ID 重算局部集合。

        集合为空时只清空局部集合、保留 scope 本身：插件画面是随后才注入的，
        这时退出 scope 会丢掉 _scope_app_id，等画面加回来也恢复不了。
        """
        if not self._scoped:
            return
        self._local_screen_names = {
            s.screen_name for s in self.screen_info_list if s.app_id == self._scope_app_id
        }

    @property
    def active_screen_names(self) -> set[str] | None:
        """当前活跃的 screen 名称集合。None 表示全部活跃（未启用 scope）。"""
        if not self._scoped:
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
