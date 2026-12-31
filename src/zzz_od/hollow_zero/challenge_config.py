import re
from collections.abc import Iterator
from copy import deepcopy
from itertools import count
from pathlib import Path, PureWindowsPath
from typing import ClassVar, Self

import yaml

from one_dragon.base.config.yaml_config import YamlConfig
from one_dragon.base.config.yaml_operator import invalidate_cache
from one_dragon.utils import os_utils


class ChallengeConfig(YamlConfig):
    """迷失之地和枯萎之都共用的挑战配置文件操作。"""

    config_dir: ClassVar[str]

    def __init__(self, module_name: str, is_mock: bool = False) -> None:
        super().__init__(
            module_name,
            sub_dir=[self.config_dir],
            is_mock=is_mock,
            sample=True,
            copy_from_sample=False,
        )

    @classmethod
    def _directory(cls) -> Path:
        return Path(os_utils.get_path_under_work_dir('config', cls.config_dir))

    def save(self) -> None:
        # 运行时可以临时调整样例的选项，持久化修改须先显式复制。
        if not self.is_sample:
            super().save()

    def delete(self) -> None:
        if self.is_sample:
            raise ValueError('不能删除默认配置')
        super().delete()

    @classmethod
    def create_new(cls) -> Self:
        """保留自定义配置的连续编号，跳过已存在的配置和样例。"""
        indices = (
            int(match[1])
            for path in cls._directory().glob('自定义-*.yml')
            if (match := re.fullmatch(r'自定义-(\d+)(?:\.sample)?', path.stem))
        )
        numbers = count(max(indices, default=0) + 1)
        return cls._create_unique((f'自定义-{index:02d}' for index in numbers), {})

    def copy_new(self) -> Self:
        """复制后立即保存，原对象仍指向原文件。"""
        base = f'{self.module_name}_copy'
        if self.is_mock:
            copied = type(self)(base, is_mock=True)
            copied.data = deepcopy(self.data)
            return copied

        names = (base if index == 1 else f'{base}_{index}' for index in count(1))
        return self._create_unique(names, self.data)

    @classmethod
    def _create_unique(cls, names: Iterator[str], data: dict | list) -> Self:
        # 先完成序列化，再独占创建，避免覆盖其他窗口刚保存的同名配置。
        directory = cls._directory()
        content = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        while True:
            name = next(names)
            path = directory / f'{name}.yml'
            if path.with_suffix('.sample.yml').exists():
                continue
            try:
                file = path.open('x', encoding='utf-8')
                break
            except FileExistsError:
                continue

        try:
            with file as stream:
                stream.write(content)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        invalidate_cache(str(path))
        return cls(name)

    def update_module_name(self, value: str) -> None:
        if value == self.module_name:
            return
        if (
            not value.strip()
            or value.endswith((' ', '.'))
            or value.lower().endswith('.sample')
            or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in value)
            or PureWindowsPath(value).is_reserved()
        ):
            raise ValueError('配置名称无效，请使用有效的文件名')
        if self.is_mock:
            self.module_name = value
            return
        if self.is_sample:
            raise ValueError('默认配置请复制后再修改')

        source = Path(self.file_path)
        target = source.with_name(f'{value}.yml')
        if (target != source and target.exists()) or target.with_suffix(
            '.sample.yml'
        ).exists():
            raise FileExistsError('配置名称已存在')

        # 改名成功后再切换自动保存路径，失败时仍可编辑原文件。
        source.rename(target)
        invalidate_cache(str(source))
        invalidate_cache(str(target))
        self.module_name = value
        self.file_path = self._write_file_path = str(target)
