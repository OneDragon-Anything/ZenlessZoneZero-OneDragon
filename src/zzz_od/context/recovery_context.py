from functools import cached_property

from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
from one_dragon.envs.git_service import GitService


class RecoveryContext(OneDragonEnvContext):
    """恢复界面使用的轻量上下文，不创建任何自动化运行资源。

    项目和仓库配置优先读取启动器自带的版本，避免损坏的外部配置让恢复界面也无法启动。
    """

    def __init__(self) -> None:
        OneDragonEnvContext.__init__(self, prefer_bundled_config=True)

    @cached_property
    def git_service(self) -> GitService:
        """恢复后会换成同一版本的启动器，检出代码时不需要模块清单兼容检查。"""
        return GitService(
            self.env_config,
            self.repo_config,
            check_runtime_manifest=False,
        )
