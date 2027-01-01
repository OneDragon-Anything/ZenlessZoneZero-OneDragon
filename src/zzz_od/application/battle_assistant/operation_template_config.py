import os

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils import os_utils

_OP_TEMPLATE_CACHE: tuple[tuple[tuple[str, int], ...], tuple[str, ...]] | None = None
"""按目录树修改时间缓存的指令模板名；新增或删除任意层目录/文件都会触发重扫。"""


def get_operation_template_config_list() -> list[ConfigItem]:
    """
    获取用于配置页面显示的指令列表，支持子目录。
    :return: 配置页面的选项列表
    """
    global _OP_TEMPLATE_CACHE
    auto_battle_dir_path = os_utils.get_path_under_work_dir('config', 'auto_battle_operation')
    if not os.path.isdir(auto_battle_dir_path):
        return []

    sorted_template_names: tuple[str, ...] | None = None
    if _OP_TEMPLATE_CACHE is not None:
        dir_states = _OP_TEMPLATE_CACHE[0]
        if dir_states:
            unchanged = True
            for dir_path, mtime_ns in dir_states:
                try:
                    if os.stat(dir_path).st_mtime_ns != mtime_ns:
                        unchanged = False
                        break
                except OSError:
                    unchanged = False
                    break
            if unchanged:
                sorted_template_names = _OP_TEMPLATE_CACHE[1]

    if sorted_template_names is None:
        template_name_set = set()
        new_dir_states: list[tuple[str, int]] = []
        for root, _dirs, files in os.walk(auto_battle_dir_path):
            new_dir_states.append((root, os.stat(root).st_mtime_ns))
            for file_name in files:
                if file_name.endswith('.sample.yml'):
                    template_name = os.path.join(root, file_name[:-11])
                elif file_name.endswith('.yml'):
                    template_name = os.path.join(root, file_name[:-4])
                else:
                    continue
                relative_template_name = os.path.relpath(template_name, auto_battle_dir_path).replace('\\', '/')
                template_name_set.add(relative_template_name)
        sorted_template_names = tuple(sorted(template_name_set, key=lambda x: x.lower()))
        _OP_TEMPLATE_CACHE = (tuple(new_dir_states), sorted_template_names)

    return [ConfigItem(label=op, value=op) for op in sorted_template_names]
