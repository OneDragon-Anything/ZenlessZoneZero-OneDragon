"""使用 Windows 当前用户的 DPAPI 保护 MirrorChyan 凭据。"""

import ctypes
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from one_dragon.utils import os_utils

_CRYPTPROTECT_UI_FORBIDDEN = 0x01
# 旧格式是纯 UTF-8，使用非法 UTF-8 起始字节避免把旧凭据误判为结构化数据。
_RECORD_PREFIX = b'\xffMC1'


class _DataBlob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_uint32), ('data', ctypes.c_void_p)]


def _credential_path() -> Path:
    return Path(os_utils.get_work_dir()) / '.install' / 'mirrorchyan.dpapi'


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    # 按需加载系统库，启动器无需依赖额外的 Python 扩展。未指定 LOCAL_MACHINE，密文绑定当前用户。
    crypt32 = ctypes.WinDLL('crypt32.dll')
    transform = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    local_free = ctypes.WinDLL('kernel32.dll').LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(len(data), ctypes.addressof(buffer))
    result = _DataBlob()
    if not transform(
        ctypes.byref(source), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result),
    ):
        raise OSError('DPAPI 操作失败')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        local_free(result.data)


def read_cdk() -> str:
    return read_credentials()[0]


def read_credentials() -> tuple[str, int | None]:
    try:
        payload = _dpapi(_credential_path().read_bytes(), protect=False)
        if not payload.startswith(_RECORD_PREFIX):
            return payload.decode('utf-8'), None
        record = json.loads(payload[len(_RECORD_PREFIX):])
        cdk = record.get('cdk')
        expires_at = record.get('expires_at')
        if not isinstance(cdk, str) or not cdk:
            return '', None
        return cdk, expires_at if type(expires_at) is int else None
    except (OSError, AttributeError, ValueError, OverflowError, RecursionError):
        # 文件损坏或更换 Windows 用户后不阻塞启动，也不覆盖原密文。
        return '', None


def write_cdk(value: str, expires_at: int | None = None) -> None:
    try:
        path = _credential_path()
        if not value:
            path.unlink(missing_ok=True)
            return
        if expires_at is not None and type(expires_at) is not int:
            raise ValueError('无效的到期时间')
        record = json.dumps({'cdk': value, 'expires_at': expires_at}).encode('utf-8')
        ciphertext = _dpapi(_RECORD_PREFIX + record, protect=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        # 同目录原子替换，写入失败时保留原凭据。
        temporary: Path | None = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(ciphertext)
            temporary.replace(path)
            temporary = None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    except (OSError, AttributeError, ValueError, OverflowError):
        raise RuntimeError('无法更新 MirrorChyan 凭据，请检查 Windows 用户和安装目录权限') from None
