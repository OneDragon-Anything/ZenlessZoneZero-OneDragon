from __future__ import annotations

from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec, PathFinder
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


class SourcePackageFinder(MetaPathFinder):
    """保留原查找器选出的模块实现，只给包追加所选源码中的同名目录。

    冻结包的 loader 和已有搜索路径保持在前，所选源码目录追加在末尾，
    因此冻结进 PYZ 的模块始终优先，未冻结的子模块从磁盘源码补齐。
    另一棵候选源码树的路径会被移除，保证一个进程只使用一棵源码树。
    """

    def __init__(self, selected: Path, source_roots: tuple[Path, ...]) -> None:
        """创建查找器。

        Args:
            selected: 本进程启用的源码根目录。
            source_roots: 所有候选源码根目录，包括 selected。
        """
        self.selected: Path = selected
        self.source_roots: tuple[Path, ...] = source_roots

    def package_paths(self, name: str, paths: Sequence[str]) -> list[str]:
        """移除候选源码中的旧路径，再把所选目录追加到已有路径之后。"""
        relative = Path(*name.split('.'))
        rejected = {(root / relative).resolve() for root in self.source_roots}
        retained = [path for path in paths if Path(path).resolve() not in rejected]
        selected_package = self.selected / relative
        if selected_package.is_dir():
            retained.append(str(selected_package))
        return retained

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        """用标准路径查找器选出实现，在执行包代码前扩展子模块路径。"""
        if not (self.selected / Path(*fullname.split('.'))).is_dir():
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is not None and spec.submodule_search_locations is not None:
            spec.submodule_search_locations = self.package_paths(
                fullname, spec.submodule_search_locations,
            )
        return spec
