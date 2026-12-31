import os
import urllib.parse
from dataclasses import dataclass
from enum import Enum

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.base.config.yaml_config import YamlConfig
from one_dragon.envs import mirrorchyan_credentials
from one_dragon.envs.repo_config import RepoConfig
from one_dragon.utils import i18_utils, os_utils

DEFAULT_ENV_PATH = os_utils.get_path_under_work_dir('.install')
DEFAULT_UV_DIR_PATH = os.path.join(DEFAULT_ENV_PATH, 'uv')  # 默认的uv文件夹路径
DEFAULT_UV_PATH = os.path.join(DEFAULT_UV_DIR_PATH, 'uv.exe')  # 默认的uv.exe文件路径
DEFAULT_PYTHON_DIR_PATH = os.path.join(DEFAULT_ENV_PATH, 'python')  # 默认的python文件夹路径
DEFAULT_WHEELS_DIR_PATH = os.path.join(DEFAULT_ENV_PATH, 'wheels')  # 默认的wheels文件夹路径
DEFAULT_VENV_DIR_PATH = os_utils.get_path_under_work_dir('.venv')  # 默认的虚拟环境文件夹路径
DEFAULT_VENV_PYTHON_PATH = os.path.join(DEFAULT_VENV_DIR_PATH, 'Scripts', 'python.exe')  # 默认的虚拟环境中python.exe的路径

GH_PROXY_URL = 'https://ghfast.top'  # 免费代理的路径


@dataclass(frozen=True, slots=True)
class ResourceDownloadSettings:
    """「资源」页下载设置翻译出的下载参数，下载队列与不经队列的下载共用。"""

    source_order: list[str]
    """候选源ID顺序。"""
    proxy_url: str | None
    """个人代理地址，未启用时为 None。"""
    ghproxy_url: str | None
    """GitHub 代理站点前缀，未启用时为 None；只对 github 源生效，索引与封面这类域名代理不了的场景不要传。"""
    fallback_on_slow: bool
    """是否在候选源持续低速时尝试下一个源。"""


class ProxyTypeEnum(Enum):

    NONE = ConfigItem('无', 'None')
    PERSONAL = ConfigItem('个人代理', 'personal')
    GHPROXY = ConfigItem('GitHub 代理', 'ghproxy')


class GitRemoteEnum(Enum):

    ORIGIN = ConfigItem('origin')
    UPSTREAM = ConfigItem('upstream')


class ScreenshotMethodEnum(Enum):

    AUTO = ConfigItem('自动', 'auto')
    PRINT_WINDOW = ConfigItem('Print Window', 'print_window', tag='后台')
    BITBLT = ConfigItem('BitBlt', 'bitblt', tag='前台')
    PIL = ConfigItem('PIL', 'pil', tag='前台')


class EnvConfig(YamlConfig):

    def __init__(self, repo_config: RepoConfig) -> None:
        YamlConfig.__init__(self, module_name='env')
        self.repo_config: RepoConfig = repo_config

    @property
    def uv_path(self) -> str:
        """
        uv的路径
        """
        return self.get('uv_path', '')

    @uv_path.setter
    def uv_path(self, new_value: str) -> None:
        """
        更新uv的路径
        """
        self.update('uv_path', new_value)

    @property
    def python_path(self) -> str:
        """
        :return: python的路径
        """
        return self.get('python_path', '')

    @python_path.setter
    def python_path(self, new_value: str) -> None:
        """
        更新 python的路径 正常不需要调用
        :param new_value:
        :return:
        """
        self.update('python_path', new_value)
        self.write_env_bat()

    @property
    def pythonw_path(self) -> str:
        """
        :return: pythonw.exe的路径
        """
        return os.path.join(os.path.dirname(self.python_path), 'pythonw.exe')

    @property
    def proxy_type(self) -> str:
        """
        代理类型
        :return:
        """
        return self.get('proxy_type', ProxyTypeEnum.NONE.value.value)

    @proxy_type.setter
    def proxy_type(self, new_value: str) -> None:
        """
        更新代理类型
        :return:
        """
        self.update('proxy_type', new_value)

    @property
    def is_personal_proxy(self) -> bool:
        return self.proxy_type == ProxyTypeEnum.PERSONAL.value.value

    @property
    def is_gh_proxy(self) -> bool:
        return self.proxy_type == ProxyTypeEnum.GHPROXY.value.value

    @property
    def personal_proxy(self) -> str:
        """
        代理类型
        :return:
        """
        return self.get('personal_proxy', '')

    @personal_proxy.setter
    def personal_proxy(self, new_value: str) -> None:
        """
        更新代理类型
        :return:
        """
        self.update('personal_proxy', new_value)

    @property
    def download_source(self) -> str:
        """统一下载源入口；Mirror 酱只接管源码更新，不改变模型等普通资源的下载策略。"""
        return 'mirrorchyan' if self.code_update_source == 'mirrorchyan' else self.resource_source

    @download_source.setter
    def download_source(self, new_value: str) -> None:
        self.update('download_source', new_value)

    def update(self, key: str, value: object, save: bool = True) -> None:
        # YamlConfigAdapter 直接调用 update，虚拟字段不能作为独立配置项写入 YAML。
        if key in ('mirrorchyan_cdk', 'mirrorchyan_cdk_expires_at'):
            raise ValueError('Mirror 酱凭据及有效期只能通过专用凭据接口保存')
        if key != 'download_source':
            super().update(key, value, save)
            return
        if value == 'mirrorchyan':
            super().update('code_update_source', 'mirrorchyan', save)
            return
        super().update('resource_source', value, save=False)
        super().update('code_update_source', 'git', save=False)
        if save:
            self.save()

    @property
    def code_update_source(self) -> str:
        """旧配置和未知值沿用 Git；切换更新方式不覆盖 Git 仓库选择。"""
        return 'mirrorchyan' if self.get('code_update_source', 'git') == 'mirrorchyan' else 'git'

    @code_update_source.setter
    def code_update_source(self, new_value: str) -> None:
        if new_value not in ('git', 'mirrorchyan'):
            raise ValueError('不支持的代码更新方式')
        self.update('code_update_source', new_value)

    @property
    def mirrorchyan_cdk(self) -> str:
        """凭据不进入通用配置，避免随 YAML 导出。"""
        return mirrorchyan_credentials.read_cdk()

    @mirrorchyan_cdk.setter
    def mirrorchyan_cdk(self, new_value: str) -> None:
        self.save_mirrorchyan_cdk(new_value, None)

    def save_mirrorchyan_cdk(self, cdk: str, expires_at: int | None) -> None:
        """验证结果与凭据一起保存，避免替换凭据后沿用旧的有效期。"""
        mirrorchyan_credentials.write_cdk(cdk.strip(), expires_at)

    def get_mirrorchyan_cdk_status(self) -> tuple[bool, int | None]:
        """一次解密取得同一份凭据的状态，界面无需持有明文。"""
        cdk, expires_at = mirrorchyan_credentials.read_credentials()
        return bool(cdk), expires_at

    @property
    def mirrorchyan_cdk_expires_at(self) -> int | None:
        """到期时间为 Unix 秒，未验证或未提供时为 None。"""
        return mirrorchyan_credentials.read_credentials()[1]

    @property
    def repository_url(self) -> str:
        """代码源选择，自动模式由 GitService 记录并优先使用上次成功源。"""
        value = self.get('repository_url', RepoConfig.AUTO_REPOSITORY_VALUE)
        return value if isinstance(value, str) and value else RepoConfig.AUTO_REPOSITORY_VALUE

    @repository_url.setter
    def repository_url(self, new_value: str) -> None:
        """更新代码源选择。"""
        self.update('repository_url', new_value)

    @property
    def last_repository_url(self) -> str:
        """最近一次成功 fetch 使用的原始仓库 URL。"""
        return self.get('last_repository_url', '')

    @last_repository_url.setter
    def last_repository_url(self, new_value: str) -> None:
        """记录最近一次成功 fetch 使用的原始仓库 URL。"""
        self.update('last_repository_url', new_value)

    @property
    def resource_source(self) -> str:
        """资源release下载源选择 自动模式按 上次成功源>语言推荐>其余源 的顺序尝试。"""
        value = self.get('resource_source', RepoConfig.AUTO_RESOURCE_SOURCE_VALUE)
        return value if isinstance(value, str) and value else RepoConfig.AUTO_RESOURCE_SOURCE_VALUE

    @resource_source.setter
    def resource_source(self, new_value: str) -> None:
        """更新资源release下载源选择。"""
        self.update('resource_source', new_value)

    @property
    def last_resource_source(self) -> str:
        """最近一次资源下载成功使用的源 ID。"""
        return self.get('last_resource_source', '')

    @last_resource_source.setter
    def last_resource_source(self, new_value: str) -> None:
        """记录最近一次资源下载成功使用的源 ID。"""
        self.update('last_resource_source', new_value)

    def get_resource_source_order(self) -> list[str]:
        """获取资源下载的候选源顺序 用户指定>上次成功>语言推荐>其余。"""
        return self.repo_config.get_resource_source_candidates(
            user_choice=self.resource_source,
            last_success=self.last_resource_source,
            language=i18_utils.get_default_lang(),
        )

    def get_resource_download_settings(self) -> ResourceDownloadSettings:
        """把「资源」页的下载源与代理设置翻译成下载参数。

        不含成功/失败回调：它们会改写「上次成功源」，只有下载队列需要，由队列自己补。
        """
        return ResourceDownloadSettings(
            source_order=self.get_resource_source_order(),
            proxy_url=self.personal_proxy if self.is_personal_proxy else None,
            ghproxy_url=self.gh_proxy_url if self.is_gh_proxy else None,
            fallback_on_slow=self.is_resource_source_auto,
        )

    def mark_resource_source_success(self, source_id: str) -> None:
        """记录本次资源下载成功使用的源；不在已配置源里的地址不记，免得污染自动选源。"""
        if self.repo_config.get_resource_source(source_id) is None:
            return
        self.last_resource_source = source_id

    @property
    def is_resource_source_auto(self) -> bool:
        """是否由下载器自动选择资源源。"""
        return self.resource_source == RepoConfig.AUTO_RESOURCE_SOURCE_VALUE

    def mark_resource_source_failure(self, source_id: str) -> None:
        """自动模式下使已经失效的上次成功源不再保持首选。"""
        if (
            self.is_resource_source_auto
            and self.last_resource_source == source_id
        ):
            self.last_resource_source = ''

    def get_recommended_resource_source(self) -> str | None:
        """获取按当前语言推荐的资源下载源 ID。"""
        return self.repo_config.get_recommended_resource_source(i18_utils.get_default_lang())

    @property
    def resource_download_no_confirm(self) -> bool:
        """自动下载资源前是否不再弹窗确认。"""
        return self.get('resource_download_no_confirm', False)

    @resource_download_no_confirm.setter
    def resource_download_no_confirm(self, new_value: bool) -> None:
        self.update('resource_download_no_confirm', new_value)

    @property
    def plugin_update_notify(self) -> bool:
        """启动时是否在统一弹窗里提示插件更新。"""
        return self.get('plugin_update_notify', True)

    @plugin_update_notify.setter
    def plugin_update_notify(self, new_value: bool) -> None:
        """设置启动时是否提示插件更新。

        Args:
            new_value: True 表示在统一弹窗里提示插件更新，False 表示不提示。
        """
        self.update('plugin_update_notify', new_value)

    @property
    def plugin_use_dev_ids(self) -> list[str]:
        """同 ID 下选择加载开发版（plugins/.dev）的插件 ID 列表。

        不在列表里的插件，开发版与商店版并存时加载商店版。
        """
        value = self.get('plugin_use_dev_ids', [])
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, str)]

    def is_plugin_use_dev(self, app_id: str) -> bool:
        """插件在开发版与商店版并存时是否选择开发版。

        Args:
            app_id: 插件 ID。

        Returns:
            True 表示加载开发版，False 表示加载商店版。
        """
        return app_id.casefold() in {item.casefold() for item in self.plugin_use_dev_ids}

    def set_plugin_use_dev(self, app_id: str, use_dev: bool) -> None:
        """设置插件在开发版与商店版并存时加载哪一份。

        Args:
            app_id: 插件 ID。
            use_dev: True 加载开发版，False 加载商店版。
        """
        key = app_id.casefold()
        others = [item for item in self.plugin_use_dev_ids if item.casefold() != key]
        self.update('plugin_use_dev_ids', [*others, app_id] if use_dev else others)

    @property
    def force_update(self) -> bool:
        """
        代码是否强制更新 会直接丢弃现有的改动
        :return:
        """
        return self.get('force_update', True)

    @force_update.setter
    def force_update(self, new_value: bool) -> None:
        """
        代码是否强制更新 会直接丢弃现有的改动
        :return:
        """
        self.update('force_update', new_value)

    @property
    def auto_update_code(self) -> bool:
        """
        自动更新
        :return:
        """
        return self.get('auto_update_code', True)

    @auto_update_code.setter
    def auto_update_code(self, new_value: bool) -> None:
        self.update('auto_update_code', new_value)

    @property
    def pip_source(self) -> str:
        """
        pip源
        :return:
        """
        return self.get('pip_source', self.repo_config.get_source_default('pip_source'))

    @pip_source.setter
    def pip_source(self, new_value: str) -> None:
        """
        pip源
        :return:
        """
        self.update('pip_source', new_value)

    @property
    def env_source(self) -> str:
        """
        环境下载源
        :return:
        """
        return self.get('env_source', self.repo_config.get_source_default('env_source'))

    @env_source.setter
    def env_source(self, new_value: str) -> None:
        """
        环境下载源
        :return:
        """
        self.update('env_source', new_value)

    @property
    def pip_trusted_host(self) -> str:
        """
        pip源的可信主机
        :return:
        """
        return urllib.parse.urlparse(self.pip_source).netloc

    @property
    def git_remote(self) -> str:
        """
        远程
        :return:
        """
        return self.get('git_remote', GitRemoteEnum.ORIGIN.value.value)

    @git_remote.setter
    def git_remote(self, new_value: str) -> None:
        """
        远程
        :return:
        """
        self.update('git_remote', new_value)

    @property
    def git_branch(self) -> str:
        """
        分支
        :return:
        """
        return self.get('git_branch', self.repo_config.primary_branch)

    @git_branch.setter
    def git_branch(self, new_value: str) -> None:
        """
        分支
        :return:
        """
        self.update('git_branch', new_value)

    @property
    def custom_git_branch(self) -> bool:
        """
        分支
        :return:
        """
        return self.get('custom_git_branch', False)

    @custom_git_branch.setter
    def custom_git_branch(self, new_value: bool) -> None:
        """
        分支
        :return:
        """
        self.update('custom_git_branch', new_value)

    @property
    def gh_proxy_url(self) -> str:
        """
        免费代理的url
        :return:
        """
        return self.get('gh_proxy_url', GH_PROXY_URL)

    @gh_proxy_url.setter
    def gh_proxy_url(self, new_value: str) -> None:
        """
        免费代理的url
        :return:
        """
        self.update('gh_proxy_url', new_value)

    @property
    def auto_fetch_gh_proxy_url(self) -> bool:
        """
        自动获取免费代理的url
        :return:
        """
        return self.get('auto_fetch_gh_proxy_url', True)

    @auto_fetch_gh_proxy_url.setter
    def auto_fetch_gh_proxy_url(self, new_value: bool) -> None:
        self.update('auto_fetch_gh_proxy_url', new_value)

    def write_env_bat(self) -> None:
        """
        写入环境变量的bat
        :return:
        """
        env_path = os.path.join(os_utils.get_work_dir(), 'env.bat')

        with open(env_path, 'w', encoding='utf-8') as file:
            file.write(f'set "PYTHON={self.pythonw_path}"')

    @property
    def is_debug(self) -> bool:
        """
        调试模式
        :return:
        """
        return self.get('is_debug', False)

    @is_debug.setter
    def is_debug(self, new_value: bool):
        """
        更新调试模式
        :return:
        """
        self.update('is_debug', new_value)

    @property
    def developer_mode(self) -> bool:
        """是否显示开发者和实验功能入口。"""
        return self.get('developer_mode', False)

    @developer_mode.setter
    def developer_mode(self, new_value: bool) -> None:
        """更新开发者模式可见性配置。"""
        self.update('developer_mode', new_value)

    @property
    def copy_screenshot(self) -> bool:
        """
        截图后是否复制到剪贴板
        :return:
        """
        return self.get('copy_screenshot', True)

    @copy_screenshot.setter
    def copy_screenshot(self, new_value: bool) -> None:
        """
        截图后是否复制到剪贴板
        :return:
        """
        self.update('copy_screenshot', new_value)

    @property
    def screenshot_method(self) -> str:
        """
        截图方法
        """
        return self.get('screenshot_method', ScreenshotMethodEnum.AUTO.value.value)

    @screenshot_method.setter
    def screenshot_method(self, new_value: str) -> None:
        self.update('screenshot_method', new_value)

    @property
    def key_start_running(self) -> str:
        """
        开始、暂停、恢复运行的按键
        """
        return self.get('key_start_running', 'f9')

    @key_start_running.setter
    def key_start_running(self, new_value: str) -> None:
        """
        开始、暂停、恢复运行的按键
        :return:
        """
        self.update('key_start_running', new_value)

    @property
    def key_stop_running(self) -> str:
        """
        停止运行的按键
        """
        return self.get('key_stop_running', 'f10')

    @key_stop_running.setter
    def key_stop_running(self, new_value: str) -> None:
        """
        停止运行的按键
        :return:
        """
        self.update('key_stop_running', new_value)

    @property
    def key_screenshot(self) -> str:
        """
        截图的按钮
        """
        return self.get('key_screenshot', 'f11')

    @key_screenshot.setter
    def key_screenshot(self, new_value: str) -> None:
        """
        截图的按钮
        :return:
        """
        self.update('key_screenshot', new_value)

    @property
    def key_debug(self) -> str:
        """
        调试的按钮
        """
        return self.get('key_debug', 'f12')

    @key_debug.setter
    def key_debug(self, new_value: str) -> None:
        """
        调试的按钮
        :return:
        """
        self.update('key_debug', new_value)

    @property
    def is_first_run(self) -> bool:
        """
        是否第一次运行
        """
        return self.get('is_first_run', True)

    @is_first_run.setter
    def is_first_run(self, new_value: bool) -> None:
        """
        是否第一次运行
        """
        self.update('is_first_run', new_value)

    def init_system_proxy(self):
        """
        初始化系统代理设置
        """
        if self.is_personal_proxy:
            os.environ['HTTP_PROXY'] = self.personal_proxy
            os.environ['HTTPS_PROXY'] = self.personal_proxy
        else:
            os.environ['HTTP_PROXY'] = ""
            os.environ['HTTPS_PROXY'] = ""
