import shutil
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from one_dragon.envs.env_config import EnvConfig
from one_dragon.envs.project_config import ProjectConfig
from one_dragon.utils import file_utils, http_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log


class DownloadService:
    """下载服务，统一处理各种文件下载"""

    def __init__(self, project_config: ProjectConfig, env_config: EnvConfig):
        self.project_config: ProjectConfig = project_config
        self.env_config: EnvConfig = env_config

    def download_env_file(self, file_name: str, save_file_path: str,
                          progress_callback: Callable[[float, str], None] | None = None) -> bool:
        """
        下载环境文件
        :param file_name: 要下载的文件名
        :param save_file_path: 保存路径，包含文件名
        :param progress_callback: 下载进度的回调，进度发生改变时，通过该方法通知调用方。
        :return: 是否下载成功
        """
        return self._download_from_sources(file_name, save_file_path, progress_callback)

    def _download_from_sources(
        self, file_name: str, save_file_path: str,
        progress_callback: Callable[[float, str], None] | None,
        accept: Callable[[], bool] | None = None,
        retry_count: int | None = None,
    ) -> bool:
        """一次任务只遍历一次镜像，安装时解压成功才算当前源可用。"""
        candidates = self.env_config.get_env_source_candidates()
        if retry_count is not None:
            candidates = candidates[:max(0, retry_count)]

        def report_download(value: float, message: str) -> None:
            # 安装任务在解压完成后才上报 100%，下载完成的包仍可能损坏。
            if progress_callback is not None and (accept is None or value < 1):
                progress_callback(value, message)

        failure = gt('下载失败 请尝试更改网络代理')
        for index, (base, source_id) in enumerate(candidates, 1):
            msg = f"{gt('正在下载')} {file_name} ({index}/{len(candidates)})"
            log.info(msg)
            if progress_callback is not None:
                progress_callback(-1, msg)
            url = f'{base}/{self.project_config.project_name}/{file_name}'
            if not self.download_file_from_url(url, save_file_path, report_download):
                continue
            if accept is not None and not accept():
                failure = gt('解压失败')
                continue

            if source_id and source_id != self.env_config.last_env_source:
                try:
                    self.env_config.last_env_source = source_id
                except OSError:
                    log.warning('记录上次成功的环境下载源失败', exc_info=True)
            return True

        log.error(failure)
        if progress_callback is not None:
            progress_callback(0, failure)
        return False

    def download_file_from_url(self, download_url: str, save_file_path: str,
                               progress_callback: Callable[[float, str], None] | None = None) -> bool:
        """
        从指定URL下载文件
        :param download_url: 下载URL
        :param save_file_path: 保存路径，包含文件名
        :param progress_callback: 下载进度的回调，进度发生改变时，通过该方法通知调用方。
        :return: 是否下载成功
        """
        proxy = None
        if 'github.com' in download_url:
            if self.env_config.is_gh_proxy:
                download_url = f'{self.env_config.gh_proxy_url}/{download_url}'
            elif self.env_config.is_personal_proxy:
                proxy = self.env_config.personal_proxy

        return http_utils.download_file(download_url, save_file_path, proxy=proxy, progress_callback=progress_callback)

    def download_and_extract_env_file(self, file_name: str, temp_dir: str, extract_dir: str,
                                      progress_callback: Callable[[float, str], None] | None = None,
                                      clean_temp: bool = True, retry_count: int | None = None) -> bool:
        """
        下载并解压环境文件的通用方法
        :param file_name: 要下载的文件名
        :param temp_dir: 临时下载目录
        :param extract_dir: 解压目标目录
        :param progress_callback: 进度回调
        :param clean_temp: 是否清理临时文件，默认True
        :param retry_count: 下载尝试次数上限，默认每个候选源一次，检查本地缓存不占次数
        :return: 是否成功
        """
        if retry_count is not None and retry_count <= 0:
            return False
        zip_file_path = Path(temp_dir) / file_name
        extract_path = Path(extract_dir)

        def extract() -> bool:
            msg = f"{gt('正在解压')} {file_name}..."
            log.info(msg)
            if progress_callback is not None:
                progress_callback(-1, msg)

            extract_path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=extract_path.parent, prefix='.env-install-') as stage:
                unpacked = Path(stage) / 'files'
                if not file_utils.unzip_file(str(zip_file_path), str(unpacked)) or not any(
                    item.is_file() for item in unpacked.rglob('*')
                ):
                    log.warning('%s %s', gt('解压失败'), file_name)
                    zip_file_path.unlink(missing_ok=True)
                    return False
                self._install_extracted(unpacked, extract_path)

            if clean_temp:
                try:
                    zip_file_path.unlink(missing_ok=True)
                except OSError:
                    log.warning('已安装的环境包暂时无法清理 %s', file_name, exc_info=True)
            msg = gt('解压成功')
            log.info(msg)
            if progress_callback is not None:
                progress_callback(1, msg)
            return True

        try:
            zip_file_path.parent.mkdir(parents=True, exist_ok=True)
            if zip_file_path.is_file() and extract():
                return True
            return self._download_from_sources(
                file_name, str(zip_file_path), progress_callback, accept=extract, retry_count=retry_count,
            )
        except OSError:
            log.error('安装环境文件失败 %s', file_name, exc_info=True)
            if progress_callback is not None:
                progress_callback(0, gt('安装失败'))
            return False

    @staticmethod
    def _install_extracted(unpacked: Path, target: Path) -> None:
        """同一文件系统内替换已验证的目录，替换失败时保留原安装。"""
        if not target.exists():
            unpacked.rename(target)
            return
        if not target.is_dir() or target.is_symlink():
            raise NotADirectoryError(target)

        # 备份放在临时目录外，回滚遇到占用时也不会被自动清理。
        backup = unpacked.parent.with_suffix('.previous')
        target.rename(backup)
        try:
            unpacked.rename(target)
        except OSError:
            if not target.exists():
                backup.rename(target)
            else:
                log.warning('安装目录已被占用，原环境保留在 %s', backup)
            raise
        try:
            shutil.rmtree(backup)
        except OSError:
            log.warning('旧环境暂时无法清理 %s', backup, exc_info=True)
