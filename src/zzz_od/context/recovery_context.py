from functools import cached_property

from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
from one_dragon.envs.git_service import GitService
from zzz_od.config.model_config import ModelConfig


class RecoveryContext(OneDragonEnvContext):
    """恢复界面使用的轻量上下文，不创建任何自动化运行资源。"""

    @cached_property
    def git_service(self) -> GitService:
        """恢复后会换成同一版本的启动器，检出代码时不需要模块清单兼容检查。"""
        return GitService(
            self.env_config,
            self.repo_config,
            check_runtime_manifest=False,
        )

    @cached_property
    def model_config(self) -> ModelConfig:
        return ModelConfig(self.repo_config)

    def init_ocr(self) -> None:
        """恢复模式只保存 OCR 配置，不创建 OCR session。"""
