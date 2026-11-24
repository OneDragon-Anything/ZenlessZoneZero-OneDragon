"""项目接入集成启动器时提供的配置。

本模块属于冻结启动内核，只能依赖标准库；项目子类也必须保持这一点，
同步代码等需要业务依赖的实现只能在方法内部延迟导入。
"""

from abc import ABC, abstractmethod

CORE_FROZEN_MODULE_TREES: tuple[str, ...] = (
    'one_dragon.launcher.runtime_launcher_bootstrap',
    'one_dragon.launcher.launch_options',
    'one_dragon.version',
)
"""公共启动内核固定冻结的模块树。

只包含启动监督器及其依赖；application_launcher、exe_launcher、launcher_base 依赖
业务代码，必须从所选源码树加载，不能冻结。
"""


class SourceSyncError(RuntimeError):
    """sync_source() 失败时抛出，供启动内核决定继续启动还是进入恢复模式。"""

    def __init__(
        self,
        message: str,
        stage: str = '',
        target: str = '',
        source_intact: bool = False,
    ) -> None:
        """创建同步失败异常。

        Args:
            message: 给用户看的失败原因。
            stage: 失败的阶段，例如首次同步或检查更新。
            target: 尝试同步到的 tag 或分支。
            source_intact: 现有外部源码是否确定没有被改动。为 True 且入口文件
                完整时，启动内核继续用现有源码启动并提示用户；否则进入恢复模式。
        """
        super().__init__(message)
        self.stage: str = stage
        self.target: str = target
        self.source_intact: bool = source_intact


class RuntimeLauncherProfile(ABC):
    """具体项目需要提供的集成启动器配置。"""

    @property
    @abstractmethod
    def application_name(self) -> str:
        """返回启动器显示名称。"""
        raise NotImplementedError

    @property
    @abstractmethod
    def runtime_entry_module(self) -> str:
        """返回提供 run_gui(on_ready) 与 run_onedragon(launch_args, on_ready) 的模块。

        入口返回 int 或 None，完整业务初始化成功后才调用 on_ready()。
        初始化异常应传给监督器；GUI 在 ready 前返回 0 视为用户正常退出。
        """
        raise NotImplementedError

    @property
    @abstractmethod
    def recovery_entry_module(self) -> str:
        """返回提供 main(launcher_version=...) 的恢复模块。

        恢复入口返回 int 或 None，不报告 ready，失败时不再次自动回退。
        外部源码的启动失败原因只写入启动错误日志，不传给恢复界面。
        """
        raise NotImplementedError

    @property
    @abstractmethod
    def required_external_files(self) -> tuple[str, ...]:
        """返回外部源码必须存在的文件。"""
        raise NotImplementedError

    @property
    @abstractmethod
    def required_builtin_files(self) -> tuple[str, ...]:
        """返回内置源码必须存在的文件。"""
        raise NotImplementedError

    @property
    def frozen_module_trees(self) -> tuple[str, ...]:
        """返回允许冻结进启动器的第一方模块树。

        每一项包含它自己和全部子模块，父包只冻结 __init__。
        spec 用它生成 excludes，并在构建后校验 PYZ 中没有白名单外的第一方模块。
        项目应在默认值后追加自己的冻结入口模块和 profile 模块，
        这些模块只能依赖标准库和白名单内的模块。
        """
        return CORE_FROZEN_MODULE_TREES

    def sync_source(self, launcher_version: str) -> bool:
        """同步外部源码；不需要同步的项目保持默认实现。

        调用时外部源码已经激活，实现应在方法内延迟导入同步代码，
        让同步、Git 和环境配置都来自外部源码而不是冻结进启动器。
        失败时抛出 SourceSyncError；其他异常一律视为源码可能已被改动。

        Args:
            launcher_version: 当前启动内核版本。

        Returns:
            外部源码是否发生变化。
        """
        del launcher_version
        return False
