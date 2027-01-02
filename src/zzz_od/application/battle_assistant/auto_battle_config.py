import os
from pathlib import Path

from one_dragon.base.conditional_operation.operator import ConditionalOperator
from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils import os_utils

_OP_CONFIG_CACHE: dict[str, tuple[int, tuple[str, ...]]] = {}
"""按目录缓存的自动战斗指令名；目录修改时间变化时重新扫描。"""


def get_auto_battle_op_config_list(sub_dir: str) -> list[ConfigItem]:
    """
    获取用于配置页面显示的指令列表
    :return:
    """
    auto_battle_dir_path = Path(os_utils.get_path_under_work_dir('config', sub_dir))
    mtime_ns = auto_battle_dir_path.stat().st_mtime_ns
    cached = _OP_CONFIG_CACHE.get(str(auto_battle_dir_path))
    if cached is not None and cached[0] == mtime_ns:
        sorted_template_names = cached[1]
    else:
        template_name_set = set()
        with os.scandir(auto_battle_dir_path) as entries:
            for entry in entries:
                file_name = entry.name
                if file_name.endswith(('.sample.yml', '.merged.yml')):
                    template_name = file_name[:-11]
                elif file_name.endswith('.yml'):
                    template_name = file_name[:-4]
                else:
                    continue

                template_name_set.add(template_name)

        sorted_template_names = tuple(sorted(template_name_set, key=lambda x: x.lower()))
        _OP_CONFIG_CACHE[str(auto_battle_dir_path)] = (mtime_ns, sorted_template_names)

    return [ConfigItem(label=template_name, value=template_name)
            for template_name in sorted_template_names]


def get_all_auto_battle_op(sub_dir: str) -> list[ConditionalOperator]:
    """
    加载所有的自动战斗指令
    :return:
    """
    config_list = get_auto_battle_op_config_list(sub_dir)
    result_op_list = []
    for config in config_list:
        result_op_list.append(ConditionalOperator(sub_dir, config.value))

    return result_op_list


def get_auto_battle_op_by_name(sub_dir: str, template_name: str) -> ConditionalOperator | None:
    config_list = get_auto_battle_op_config_list(sub_dir)
    for config in config_list:
        if config.value == template_name:
            return ConditionalOperator(sub_dir, template_name)
    return None


def get_auto_battle_config_file_path(sub_dir: str, template_name: str) -> str:
    """
    自动战斗配置文件路径
    :param sub_dir: 目录名称
    :param template_name: 模板名称
    :return:
    """
    return os.path.join(
        os_utils.get_path_under_work_dir('config', sub_dir),
        f'{template_name}.yml'
    )
