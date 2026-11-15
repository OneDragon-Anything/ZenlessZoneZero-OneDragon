"""构建工具共同使用的项目适配声明，仅依赖标准库。"""

import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path

from one_dragon.launcher.runtime_launcher_bootstrap.profile import (
    RuntimeLauncherProfile,
)


@dataclass(frozen=True, slots=True)
class RuntimeLauncherBuild:
    """项目 profile 与 PyInstaller 需要分析的项目冻结入口。"""

    profile: RuntimeLauncherProfile
    entry_script: Path


def load_runtime_launcher_build(config_path: Path) -> RuntimeLauncherBuild:
    """读取项目构建适配文件，供 spec、快照和发行校验复用。"""
    config_path = config_path.resolve()
    spec = importlib.util.spec_from_file_location('_runtime_launcher_project_build', config_path)
    if spec is None or spec.loader is None:
        raise ValueError(f'无法加载启动器构建适配: {config_path}')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    build = getattr(module, 'BUILD', None)
    if not isinstance(build, RuntimeLauncherBuild):
        raise TypeError(f'构建适配必须声明 RuntimeLauncherBuild 类型的 BUILD: {config_path}')
    if not isinstance(build.profile, RuntimeLauncherProfile):
        raise TypeError(f'构建适配的 profile 必须实现 RuntimeLauncherProfile: {config_path}')
    if not build.entry_script.is_file():
        raise FileNotFoundError(f'项目冻结入口不存在: {build.entry_script}')
    return build
