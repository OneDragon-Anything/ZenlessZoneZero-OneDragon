"""绝区零集成启动器的唯一构建适配入口。"""

from pathlib import Path

from one_dragon.launcher.runtime_launcher_bootstrap.build import RuntimeLauncherBuild
from zzz_od.win_exe.runtime_launcher_profile import ZRuntimeLauncherProfile

BUILD = RuntimeLauncherBuild(
    profile=ZRuntimeLauncherProfile(),
    entry_script=(
        Path(__file__).resolve().parents[1]
        / 'src' / 'zzz_od' / 'win_exe' / 'runtime_launcher_bootstrap.py'
    ),
)
