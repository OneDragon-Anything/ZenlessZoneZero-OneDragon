"""Mirror 酱只提供 main 快照，不能据此切换分支或强制覆盖本地改动。"""

import json
import tempfile
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pygit2 import GitError, Oid, Repository, init_repository
from pygit2.enums import CheckoutStrategy, RepositoryState

from one_dragon.envs.git_service import (
    GitService,
    GitSyncStatus,
    _configure_alternate_objects,
    _get_repository_objects_path,
    _get_repository_shallow_path,
    _merge_shallow_snapshots,
    _parse_shallow_snapshot,
    _read_shallow_snapshot,
    _write_shallow_snapshot,
)
from one_dragon.envs.mirrorchyan_client import (
    MirrorChyanClient,
    MirrorChyanError,
    MirrorVersion,
)
from one_dragon.envs.mirrorchyan_pack import (
    PackBaseMismatch,
    PackError,
    prepare_pack,
    verify_tree,
)
from one_dragon.utils.log_utils import log

_LOCAL = 'refs/heads/main'
_SWITCH = '请稍后重试或切回 Git 更新方式'
_CDK_GUIDE = '请展开「资源管理 → 资源 → 下载源」，填写有效的 Mirror 酱 CDK 并保存，或选择其他下载源'
_Progress = Callable[[float, str], None]


class _LocalChanges(Exception):
    """不能安全替换本地快照。"""


def _current(service: GitService) -> tuple[Repository, Oid, str]:
    repo = service._open_repo(refresh=True)
    root = Path(service.repo_dir).resolve()
    if (
        service.get_target_branch() != 'main' or repo.is_bare or repo.head_is_unborn
        or repo.head_is_detached or repo.head.name != _LOCAL
        or Path(repo.path).resolve() != root / '.git' or Path(repo.workdir).resolve() != root
    ):
        raise _LocalChanges('Mirror 酱仅支持已有的 main 工作区')
    head = repo.head.target
    version = datetime.fromtimestamp(repo[head].commit_time, UTC).strftime('%Y%m%d%H%M%S')
    return repo, head, version


def _require_clean(repo: Repository, head: Oid, remote: str, remote_oid: Oid) -> None:
    if remote not in repo.references or repo.references[remote].target != remote_oid:
        raise _LocalChanges('远端跟踪引用缺失或已变化')
    # 手动回退后允许纯落后；浅边界导致祖先关系不明时不能冒险覆盖本地提交。
    try:
        if remote_oid != head and not repo.descendant_of(remote_oid, head):
            raise _LocalChanges('无法确认本地 main 仅落后于远端，可能有未推送提交')
    except (GitError, KeyError, ValueError) as error:
        raise _LocalChanges('无法验证本地 main 与远端的提交关系') from error
    # 未跟踪的日志等由 SAFE 预检与检出保护，不要求整个目录没有额外文件。
    if repo.state() != RepositoryState.NONE or repo.status(untracked_files='no'):
        raise _LocalChanges('工作区有改动或正在执行 Git 操作')


def _download_issue(version: MirrorVersion, cdk: str) -> str:
    if not cdk:
        return f'下载新版需要有效的 CDK。{_CDK_GUIDE}'
    if not version.url:
        return 'Mirror 酱未返回下载地址'
    return ''


def _update_hint(error: MirrorChyanError) -> str:
    if error.code in (7001, 7002):
        return f'{error}。{_CDK_GUIDE}'
    return str(error)


def check_update(service: GitService) -> tuple[bool, str]:
    try:
        _, _, current = _current(service)
        cdk = service.env_config.mirrorchyan_cdk
        version = MirrorChyanClient().latest(current, cdk)
        message = f'当前 {current}，Mirror 酱 {version.version_name}'
        if version.version_name == current:
            return True, f'{message}，已是最新版本'
        issue = _download_issue(version, cdk)
        if version.version_name < current:
            return True, f'{message}，目标时间更早，不自动回退'
        return True, f'{message}，{issue}' if issue else f'{message}，可更新'
    except MirrorChyanError as error:
        return False, _update_hint(error)
    except _LocalChanges as error:
        return False, f'{error}，{_SWITCH}'
    except Exception:
        return False, f'无法检查 Mirror 酱版本，{_SWITCH}'


def _prepare(
    client: MirrorChyanClient, version: MirrorVersion, cdk: str, root: Path, repo: Repository,
    head: Oid, shallow: bytes | None, progress: _Progress | None,
) -> tuple[Path, Oid]:
    def report(fraction: float, message: str) -> None:
        if progress:
            progress(0.1 + 0.5 * fraction, message)

    for attempt in range(2):
        if attempt:
            log.warning('Mirror 酱增量基线不匹配，重新请求全量包 (1/1)')
            full = client.latest('', cdk)
            if full.version_name != version.version_name:
                raise MirrorChyanError('请求全量包时目标版本发生变化')
            version = full
        if issue := _download_issue(version, cdk):
            raise MirrorChyanError(issue)
        archive = root / f'{attempt}.zip'
        client.download(version, archive, report)
        bare = root / f'{attempt}.git'
        temp = init_repository(str(bare), bare=True)
        try:
            if not _configure_alternate_objects(temp, str(_get_repository_objects_path(repo))):
                raise _LocalChanges('无法读取本地 Git 对象库')
            _write_shallow_snapshot(bare / 'shallow', shallow)
        finally:
            temp.free()
        try:
            target = prepare_pack(archive, bare, '' if attempt else str(head), version.version_name, 'main')
            return bare, Oid(hex=target)
        except PackBaseMismatch:
            archive.unlink()
    raise MirrorChyanError('Mirror 酱全量包基线不匹配')


def _apply(
    service: GitService, bare: Path, target: Oid, remote: str, remote_oid: Oid, head: Oid,
    shallow: bytes | None, progress: _Progress | None,
) -> tuple[GitSyncStatus, str]:
    repo, actual, _ = _current(service)
    path = _get_repository_shallow_path(repo)
    fetched = _read_shallow_snapshot(bare / 'shallow')
    expected = _merge_shallow_snapshots(shallow, fetched) if shallow else fetched
    if actual != head or _read_shallow_snapshot(path) != shallow:
        raise _LocalChanges('下载期间本地提交或浅克隆边界发生变化')
    _require_clean(repo, head, remote, remote_oid)
    staging = f'refs/mirrorchyan/staging/{uuid.uuid4().hex}'
    backup = f'refs/mirrorchyan/backup/{head}'
    pending = Path(repo.path) / 'mirrorchyan.pending'
    # 独占创建同时充当中断标记；无法确认检出结果时保留现场，禁止下次叠加更新。
    with pending.open('x', encoding='utf-8') as marker:
        json.dump({'backup': backup, 'remote': remote, 'remote_oid': str(remote_oid),
                   'target': str(target), 'staging': staging,
                   'shallow': shallow.decode('ascii') if shallow else None}, marker)
    checkout_started = False
    applied = False
    try:
        service._import_fetch_result(
            str(bare), progress, 0.65, 0.85, original_shallow_snapshot=shallow,
            shallow_authoritative=False, staging_ref=staging,
        )
        repo, actual, _ = _current(service)
        if repo.references[staging].target != target:
            raise MirrorChyanError('导入的版本与目标不一致')
        verify_tree(repo, str(target))
        compatible, _ = service._check_manifest_compatible(target)
        if not compatible:
            return GitSyncStatus.RUNTIME_INCOMPATIBLE, GitSyncStatus.RUNTIME_INCOMPATIBLE.value
        if progress:
            progress(0.9, '检查并同步本地代码')
        strategy = CheckoutStrategy.SAFE | CheckoutStrategy.DONT_OVERWRITE_IGNORED
        with repo.transaction() as txn:
            for ref in ('HEAD', _LOCAL, remote, backup):
                txn.lock_ref(ref)
            if (
                actual != head or repo.head.name != _LOCAL or repo.head.target != head
                or _read_shallow_snapshot(path) != expected
                or (backup in repo.references and repo.references[backup].target != head)
                or service.get_target_branch() != 'main' or service.env_config.code_update_source != 'mirrorchyan'
                or remote != f'refs/remotes/{service.env_config.git_remote}/main'
            ):
                raise _LocalChanges('更新期间分支或配置发生变化')
            _require_clean(repo, head, remote, remote_oid)
            try:
                repo.checkout_tree(repo[target], strategy=strategy | CheckoutStrategy.DRY_RUN)
            except GitError as error:
                raise _LocalChanges('目标文件与本地文件冲突，无法安全检出') from error
            txn.set_target(backup, head)
            txn.set_target(remote, target)
            txn.set_target(_LOCAL, target)
            checkout_started = True
            repo.checkout_tree(repo[target], strategy=strategy)
        if (
            repo.head.name != _LOCAL or repo.head.target != target or repo.references[remote].target != target
            or repo.status(untracked_files='no')
        ):
            raise RuntimeError('检出结果不一致')
        applied = True
        log.info(f'Mirror 酱已更新至 {target}，旧版本保留在 {backup}')
        return GitSyncStatus.SUCCESS, GitSyncStatus.SUCCESS.value
    finally:
        if applied or not checkout_started:
            repo = service._open_repo(refresh=True)
            if staging in repo.references:
                repo.references.delete(staging)
            if not applied and _read_shallow_snapshot(path) == expected:
                _write_shallow_snapshot(path, shallow)
                service._open_repo(refresh=True)
            pending.unlink()


def sync(
    service: GitService, progress: _Progress | None, confirmed_rollback: tuple[str, str] | None = None,
) -> tuple[GitSyncStatus, str]:
    try:
        repo, head, current = _current(service)
        remote = f'refs/remotes/{service.env_config.git_remote}/main'
        remote_oid = repo.references[remote].target if remote in repo.references else None
        cdk = service.env_config.mirrorchyan_cdk
        if progress:
            progress(0.05, '检查 Mirror 酱版本')
        client = MirrorChyanClient()
        version = client.latest(current, cdk)
        log.info(f'Mirror 酱当前版本 {current}，目标版本 {version.version_name}')
        pair = (current, version.version_name)
        if confirmed_rollback is not None and (confirmed_rollback != pair or version.version_name >= current):
            raise MirrorChyanError('当前版本或目标版本已变化，已取消回退')
        if current == version.version_name:
            return GitSyncStatus.UP_TO_DATE, GitSyncStatus.UP_TO_DATE.value
        # 不同即有更新；更早的快照须由用户确认，不能静默覆盖较新的 Git 版本。
        if version.version_name < current and confirmed_rollback is None:
            service.pending_mirrorchyan_rollback = pair
            message = f'目标 {version.version_name} 早于当前 {current}，请手动确认回退'
            log.warning(message)
            return GitSyncStatus.REMOTE_UNAVAILABLE, message
        if not isinstance(remote_oid, Oid):
            raise _LocalChanges('远端跟踪引用缺失或无效')
        _require_clean(repo, head, remote, remote_oid)
        shallow = _read_shallow_snapshot(_get_repository_shallow_path(repo))
        _parse_shallow_snapshot(shallow)
        with tempfile.TemporaryDirectory(prefix='mirrorchyan-', ignore_cleanup_errors=True) as root:
            bare, target = _prepare(client, version, cdk, Path(root), repo, head, shallow, progress)
            return _apply(service, bare, target, remote, remote_oid, head, shallow, progress)
    except _LocalChanges as error:
        status = GitSyncStatus.LOCAL_CHANGES
        message = f'{error}，未更新'
    except MirrorChyanError as error:
        status = GitSyncStatus.REMOTE_UNAVAILABLE
        message = _update_hint(error)
    except PackError:
        status = GitSyncStatus.REMOTE_UNAVAILABLE
        message = f'Mirror 酱更新包校验失败，{_SWITCH}'
    except Exception as error:
        # 网络异常可能带有签名链接，不输出原始异常与异常链。
        log.warning(f'Mirror 酱更新异常类型：{type(error).__name__}')
        if (Path(service.repo_dir) / '.git' / 'mirrorchyan.pending').exists():
            return GitSyncStatus.LOCAL_UPDATE_FAILED, 'Mirror 酱更新未结束，请检查 .git/mirrorchyan.pending 后修复'
        status = GitSyncStatus.REMOTE_UNAVAILABLE
        message = f'Mirror 酱更新未完成，{_SWITCH}'
    log.warning(message)
    return status, message
