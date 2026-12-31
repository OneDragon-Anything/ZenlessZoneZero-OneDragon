"""在临时裸库验证 Mirror 酱 Git 快照，不依赖系统 Git。"""

import hashlib
import json
import re
import shutil
import stat
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pygit2
from pygit2.enums import ObjectType

_OID = re.compile(r'[0-9a-fA-F]{40}')
_MAX_PACK = 2 * 1024**3
_MAX_INDEX = 32 * 1024**2
_MAX_OBJECTS = 500_000
_MAX_OBJECT = 256 * 1024**2
_MAX_EXPANDED = 4 * 1024**3


class PackError(Exception):
    """仅携带可以直接展示的失败原因。"""


class PackBaseMismatch(PackError):
    """增量基线不符，可重取一次全量包。"""


def _unpack(archive: Path, repo_dir: Path, head: str) -> tuple[str, Path]:
    if archive.stat().st_size > _MAX_PACK + _MAX_INDEX + 1024**2:
        raise PackError('更新包体积超限')
    with ZipFile(archive) as z:
        names = z.namelist()
        pack = next((n for n in names if re.fullmatch(r'pack-[0-9a-fA-F]{40}\.pack', n)), None)
        if not pack or len(names) != 3:
            raise PackError('更新包目录结构异常')
        idx = f'{pack[:-5]}.idx'
        limits = {'meta.json': 65536, pack: _MAX_PACK, idx: _MAX_INDEX}
        if set(names) != limits.keys():
            raise PackError('更新包缺少元数据或配套索引')
        for entry in z.infolist():
            if (
                entry.orig_filename != entry.filename
                or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                or entry.external_attr & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT)
                or entry.flag_bits & 1
                or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                or not 0 < entry.file_size <= limits[entry.filename]
            ):
                raise PackError('更新包包含异常或超限条目')
        meta = json.loads(z.read('meta.json').decode('utf-8'))
        if not isinstance(meta, dict):
            raise PackError('更新包元数据无效')
        commit, base = meta.get('commit'), meta.get('base')
        if not isinstance(commit, str) or not _OID.fullmatch(commit):
            raise PackError('更新包目标提交无效')
        if not isinstance(base, str) or (base and not _OID.fullmatch(base)):
            raise PackError('更新包基线格式无效')
        if base and base.lower() != head.lower():
            raise PackBaseMismatch('增量包基线与当前提交不符')
        directory = repo_dir / 'objects' / 'pack'
        for name in (pack, idx):
            with z.open(name) as src, (directory / name).open('xb') as dst:
                shutil.copyfileobj(src, dst, length=1024**2)
                if dst.tell() != z.getinfo(name).file_size:
                    raise PackError('更新包文件不完整')
        return commit.lower(), directory / pack


def _verify_pack(pack: Path, commit: str) -> None:
    # Git SHA-1 pack 和 v2 索引尾部分别保存包摘要、包摘要加索引摘要。
    index = pack.with_suffix('.idx').read_bytes()
    if index[:8] != b'\xfftOc\x00\x00\x00\x02' or hashlib.sha1(index[:-20]).digest() != index[-20:]:
        raise PackError('更新包索引校验失败')
    with pack.open('rb') as stream:
        header = stream.read(12)
        count = int.from_bytes(header[8:12], 'big')
        if (
            header[:4] != b'PACK'
            or int.from_bytes(header[4:8], 'big') not in (2, 3)
            or not 0 < count <= _MAX_OBJECTS
            or index[1028:1032] != header[8:12]
            or len(index) != 1032 + count * 28 + 40
        ):
            raise PackError('更新包对象数量或格式异常')
        digest = hashlib.sha1(header)
        remaining = pack.stat().st_size - 32
        while remaining > 0:
            block = stream.read(min(remaining, 1024**2))
            if not block:
                raise PackError('更新包意外截断')
            digest.update(block)
            remaining -= len(block)
        if (
            stream.read(20) != digest.digest()
            or digest.digest() != index[-40:-20]
            or digest.hexdigest() != pack.stem[5:].lower()
        ):
            raise PackError('更新包内容与索引不符')

    # 单独读取包，防止 alternates 中的同名对象掩盖损坏或缺失。
    odb = pygit2.Odb()
    odb.add_backend(pygit2.OdbBackendPack(str(pack.parent.parent)), 1)
    total = 0
    previous = b''
    found = False
    for offset in range(1032, 1032 + count * 20, 20):
        raw = index[offset:offset + 20]
        oid = pygit2.Oid(raw=raw)
        kind, size = odb.read_header(oid)
        total += size
        if raw <= previous or size > _MAX_OBJECT or total > _MAX_EXPANDED:
            raise PackError('更新包对象异常或超限')
        previous = raw
        if str(oid) == commit and kind == ObjectType.COMMIT:
            found = True
        digest = hashlib.sha1(f'{kind.name.lower()} {size}\0'.encode('ascii'))
        digest.update(odb.read(oid)[1])
        if digest.digest() != raw:
            raise PackError('更新包对象校验失败')
    if not found:
        raise PackError('更新包中没有目标提交')


def verify_tree(repo: pygit2.Repository, head: str) -> None:
    """核实目标快照完整可读，不要求父历史完整。"""
    try:
        commit = repo[head]
        if not isinstance(commit, pygit2.Commit):
            raise PackError('目标对象不是提交')
        pending = [commit.tree]
        count = total = 0
        while pending:
            for entry in pending.pop():
                count += 1
                if count > _MAX_OBJECTS:
                    raise PackError('更新包目录条目超限')
                obj = repo[entry.id]
                if isinstance(obj, pygit2.Tree) and entry.type == ObjectType.TREE:
                    pending.append(obj)
                elif isinstance(obj, pygit2.Blob) and entry.type == ObjectType.BLOB:
                    total += obj.size
                    if total > _MAX_EXPANDED:
                        raise PackError('更新包文件总大小超限')
                else:
                    raise PackError('更新包文件类型无效')
    except PackError:
        raise
    except Exception as exc:
        raise PackError('目标提交、目录或文件无法读取') from exc


def prepare_pack(archive: Path, repo_dir: Path, head: str, version_name: str, branch: str) -> str:
    """仅向已配置 alternates 的临时裸库写入快照，返回完整提交 ID。"""
    try:
        repo = pygit2.Repository(str(repo_dir))
        try:
            if not repo.is_bare or Path(repo.path).resolve() != repo_dir.resolve():
                raise PackError('临时对象库无效')
        finally:
            repo.free()
        target, pack = _unpack(archive, repo_dir, head)
        _verify_pack(pack, target)
        repo = pygit2.Repository(str(repo_dir))
        try:
            verify_tree(repo, target)
            commit = repo[target]
            version = datetime.fromtimestamp(commit.commit_time, UTC).strftime('%Y%m%d%H%M%S')
            if version != version_name:
                raise PackError('目标提交时间与更新版本不符')
            if any(parent not in repo.odb for parent in commit.parent_ids):
                shallow = repo_dir / 'shallow'
                boundaries = shallow.read_bytes().splitlines() if shallow.exists() else []
                if target.encode('ascii') not in boundaries:
                    boundaries.append(target.encode('ascii'))
                    temp = repo_dir / 'shallow.lock'
                    with temp.open('xb') as stream:
                        stream.write(b'\n'.join(boundaries) + b'\n')
                    temp.replace(shallow)
            repo.create_reference(f'refs/heads/{branch}', commit.id)
            return target
        finally:
            repo.free()
    except PackError:
        raise
    except Exception as exc:
        raise PackError('更新包读取或 Git 对象校验失败') from exc
