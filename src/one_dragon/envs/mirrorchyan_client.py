from __future__ import annotations

import hashlib
import json
import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import wraps
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import get_ident
from typing import TYPE_CHECKING, ParamSpec, TypeVar
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

import requests

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


_LATEST_URL = 'https://mirrorchyan.com/api/resources/ZZZ-OneDragon-Source/latest'
_CHANNEL = 'stable'
_MAX_PACKAGE_BYTES = 1024**3
_MAX_JSON_BYTES = 1024**2
_CHUNK_SIZE = 256 * 1024
_ERRORS = {
    7001: 'CDK 已过期',
    7002: 'CDK 无效',
    7003: 'CDK 今日下载次数已达上限，请次日再试',
    7004: 'CDK 与资源不匹配',
    7005: 'CDK 已被封禁',
    8001: '未找到资源或更新通道',
    8009: '测试 CDK 不支持实际下载',
}


class MirrorChyanError(Exception):
    """可直接展示，禁止拼入响应文本或网络库原始异常。"""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code: int | None = code


@dataclass(frozen=True)
class MirrorVersion:
    version_name: str
    url: str = field(default='', repr=False)
    sha256: str = field(default='', repr=False)
    filesize: int = 0
    update_type: str = field(default='', repr=False)


@contextmanager
def _private_request() -> Iterator[None]:
    # urllib3 的连接池调试日志包含完整请求路径，不能把查询串写入应用日志。
    logger = logging.getLogger('urllib3.connectionpool')
    thread = get_ident()

    def other_thread(record: logging.LogRecord) -> bool:
        return record.thread != thread

    logger.addFilter(other_thread)
    try:
        yield
    finally:
        logger.removeFilter(other_thread)


def _check_version(name: str) -> None:
    if isinstance(name, str) and re.fullmatch(r'[0-9]{14}', name):
        try:
            datetime.strptime(name, '%Y%m%d%H%M%S')
        except ValueError:
            pass
        else:
            return
    raise MirrorChyanError('Mirror 酱版本号应为 14 位 UTC 时间')


def _read_json(
    response: requests.Response,
    prefix: bytes = b'',
    chunks: Iterator[bytes] | None = None,
) -> dict:
    body = bytearray(prefix)
    if chunks is None:
        chunks = response.iter_content(_CHUNK_SIZE)
    for chunk in chunks:
        if len(body) + len(chunk) > _MAX_JSON_BYTES:
            raise MirrorChyanError('Mirror 酱接口响应过大')
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if isinstance(payload, dict) and type(payload.get('code')) is int:
        code = payload['code']
        if 0 < code <= 9999:
            reason = _ERRORS.get(code, '服务请求失败')
            raise MirrorChyanError(f'Mirror 酱：{reason}（{code}）', code=code)
        if code == 0 and response.status_code == 200:
            return payload
    if response.status_code != 200:
        raise MirrorChyanError(f'Mirror 酱请求失败（HTTP {response.status_code}）')
    raise MirrorChyanError('Mirror 酱接口响应无效')


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    if (
        parts.scheme != 'https'
        or not parts.hostname
        or parts.username is not None
        or any(key.lower() == 'cdk' for key, _ in parse_qsl(parts.query))
    ):
        raise MirrorChyanError('Mirror 酱下载地址无效')


_P = ParamSpec('_P')
_T = TypeVar('_T')


def _safe_request(action: Callable[_P, _T]) -> Callable[_P, _T]:
    @wraps(action)
    def execute(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        with _private_request():
            try:
                return action(*args, **kwargs)
            except MirrorChyanError:
                raise
            except requests.RequestException:
                message = 'Mirror 酱网络请求失败，请检查网络连接'
            except OSError:
                message = 'Mirror 酱更新包读写失败，请检查磁盘空间和权限'
            except Exception:
                message = 'Mirror 酱请求处理失败'
        # 离开 except 再抛出，避免原异常中的 CDK 或签名链接留在 __context__。
        raise MirrorChyanError(message)

    return execute


class _ManualRedirectSession(requests.Session):
    def get_redirect_target(self, resp: requests.Response) -> None:
        # requests 即使禁止自动跳转，也会为 Response.next 读完整个响应体。
        # 下载端自行检查 Location，查询端拒绝重定向，均不需要预构造下一跳。
        return None


class MirrorChyanClient:
    def __init__(self, session: requests.Session | None = None) -> None:
        self._session: requests.Session | None = session

    @contextmanager
    def _request(self) -> Iterator[requests.Session]:
        if self._session is None:
            with _ManualRedirectSession() as session:
                yield session
        else:
            yield self._session

    @_safe_request
    def latest(self, current_version: str, cdk: str) -> MirrorVersion:
        if current_version != '':
            _check_version(current_version)
        data = self._latest_data(current_version, cdk)
        url = data.get('url') or ''
        size = data.get('filesize') or 0
        sha256 = data.get('sha256') or ''
        update_type = data.get('update_type') or ''
        if (
            type(size) is not int
            or size < 0
            or not all(isinstance(value, str) for value in (url, sha256, update_type))
        ):
            raise MirrorChyanError('Mirror 酱更新包信息无效')
        if cdk and cdk in unquote(url):
            raise MirrorChyanError('Mirror 酱下载地址包含 CDK')
        return MirrorVersion(data['version_name'], url, sha256, size, update_type)

    @_safe_request
    def validate_cdk(self, cdk: str) -> int | None:
        """仅查询版本验证 CDK；未提供有效到期时间不代表永久有效。"""
        cdk = cdk.strip()
        if not cdk:
            raise MirrorChyanError('请输入 Mirror 酱 CDK')
        data = self._latest_data('', cdk)
        expires = data.get('cdk_expired_time')
        if type(expires) is int and 0 < expires < 2**63:
            return expires
        # 匿名查询也能拿到版本号；未返回到期时间时，至少要有服务签发的下载地址。
        url = data.get('url')
        if not isinstance(url, str) or not url or cdk in unquote(url):
            raise MirrorChyanError('Mirror 酱未提供 CDK 验证信息，无法确认有效性')
        _check_url(url)
        return None

    def _latest_data(self, current_version: str, cdk: str) -> dict:
        params = {'current_version': current_version, 'channel': _CHANNEL, 'cdk': cdk}
        with (
            self._request() as session,
            session.get(
                _LATEST_URL,
                params=params,
                timeout=(10, 30),
                stream=True,
                allow_redirects=False,
            ) as response,
        ):
            if response.is_redirect:
                raise MirrorChyanError(f'Mirror 酱请求失败（HTTP {response.status_code}）')
            data = _read_json(response).get('data')
            if not isinstance(data, dict):
                raise MirrorChyanError('Mirror 酱缺少版本信息')
            _check_version(data.get('version_name'))
            return data

    @_safe_request
    def download(
        self,
        version: MirrorVersion,
        destination: Path,
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> None:
        if not version.url:
            raise MirrorChyanError('Mirror 酱未返回下载地址')
        if version.update_type != 'pack':
            raise MirrorChyanError('Mirror 酱仅支持完整更新包')
        if not re.fullmatch(r'[a-fA-F0-9]{64}', version.sha256):
            raise MirrorChyanError('Mirror 酱缺少有效的 SHA256 校验值')
        if not 0 <= version.filesize <= _MAX_PACKAGE_BYTES:
            raise MirrorChyanError('Mirror 酱更新包大小超限')
        url = version.url
        with self._request() as session:
            for _ in range(6):
                _check_url(url)
                with session.get(
                    url,
                    stream=True,
                    timeout=(10, 60),
                    allow_redirects=False,
                    headers={'Accept-Encoding': 'identity'},
                ) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers['Location'])
                        continue
                    self._save(response, version, destination, progress_callback)
                    return
            raise MirrorChyanError('Mirror 酱下载重定向次数过多')

    @staticmethod
    def _save(
        response: requests.Response,
        version: MirrorVersion,
        destination: Path,
        progress_callback: Callable[[float, str], None] | None,
    ) -> None:
        if (
            response.status_code != 200
            or 'json' in response.headers.get('Content-Type', '').lower()
        ):
            _read_json(response)
            raise MirrorChyanError('Mirror 酱未返回更新包')
        length = int(response.headers.get('Content-Length', 0))
        if not 0 <= length <= _MAX_PACKAGE_BYTES:
            raise MirrorChyanError('Mirror 酱更新包大小超限')
        chunks = response.iter_content(_CHUNK_SIZE)
        first = next(chunks, b'')
        if first.lstrip().startswith(b'{'):
            _read_json(response, first, chunks)
            raise MirrorChyanError('Mirror 酱未返回更新包')
        if length and version.filesize and length != version.filesize:
            raise MirrorChyanError('Mirror 酱更新包大小不符')
        total = version.filesize or length
        digest = hashlib.sha256()
        written = 0
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent) as folder:
            temp = Path(folder) / 'package.part'
            with temp.open('wb') as output:
                for chunk in chain((first,), chunks):
                    written += len(chunk)
                    if written > (total or _MAX_PACKAGE_BYTES):
                        raise MirrorChyanError('Mirror 酱更新包大小超限')
                    digest.update(chunk)
                    output.write(chunk)
                    if progress_callback and written != total:
                        progress_callback(
                            written / total if total else 0.0,
                            f'已下载 {written // 1024} KiB',
                        )
            if not written or (total and total != written):
                raise MirrorChyanError('Mirror 酱更新包下载不完整')
            if digest.hexdigest() != version.sha256.lower():
                raise MirrorChyanError('Mirror 酱更新包 SHA256 校验失败')
            temp.replace(destination)
        if progress_callback:
            progress_callback(1.0, 'Mirror 酱更新包校验成功')
