from __future__ import annotations

import json
import os
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from typing import TYPE_CHECKING, Literal, TypedDict

from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from one_dragon.base.config.one_dragon_config import OneDragonInstance
    from one_dragon.base.operation.application.application_run_context import (
        RunFinishReason,
    )


_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_DELAY = 0.05


class _InstanceReport(TypedDict):
    # 账号配置中的持久实例编号，读取该实例的应用组时取值。
    index: int
    name: str
    apps: list[dict[str, str | None]]


class OneDragonRunReport:
    """记录一条龙运行进度，供命令行调用方读取。"""

    def __init__(self, path: Path) -> None:
        self._path: Path = path
        self._status: str = 'running'
        self._message: str | None = None
        self._started_at: str = self._now()
        self._ended_at: str | None = None
        self._instances: list[_InstanceReport] = []
        self._exit_code: int | None = None
        self._write()

    def add_instance(self, instance: OneDragonInstance, apps: list[tuple[str, str]]) -> None:
        """在进入应用组时按执行顺序登记所有启用的应用。"""
        self._instances.append({
            'index': instance.idx,
            'name': instance.name,
            'apps': [
                {'id': app_id, 'name': name, 'status': 'pending', 'message': None,
                 'started_at': None, 'ended_at': None}
                for app_id, name in apps
            ],
        })
        self._write()

    def set_app_status(
        self,
        app_id: str,
        status: Literal['running', 'success', 'failed', 'stopped', 'already_done'],
        message: str | None = None,
    ) -> None:
        previous = 'pending' if status in ('running', 'already_done') else 'running'
        app = next(app for app in self._instances[-1]['apps']
                   if app['id'] == app_id and app['status'] == previous)
        app['status'] = status
        app['message'] = message
        app['started_at' if status == 'running' else 'ended_at'] = self._now()
        self._write()

    def finish(self, reason: RunFinishReason, message: str | None = None) -> int:
        """首次收口时写入终态，后续调用沿用首次退出码。"""
        if self._exit_code is not None:
            return self._exit_code
        self._status = reason.value.lower()
        self._message = message
        self._ended_at = self._now()
        all_success = self._status == 'completed'
        for instance in self._instances:
            for app in instance['apps']:
                if app['status'] == 'running':
                    app['status'] = 'stopped' if self._status == 'stopped' else 'failed'
                    app['ended_at'] = self._ended_at
                if app['status'] not in ('success', 'already_done'):
                    all_success = False
        self._exit_code = 0 if all_success else 1
        self._write()
        return self._exit_code

    @staticmethod
    def _now() -> str:
        return datetime.now().astimezone().isoformat(timespec='seconds')

    def _write(self) -> None:
        temporary_path: Path | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # 临时文件需与目标同目录，供 os.replace 原子替换。Windows 上替换前须关闭文件。
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=self._path.parent, delete=False) as file:
                temporary_path = Path(file.name)
                json.dump({
                    'schema': 1,
                    'status': self._status,
                    'message': self._message,
                    'started_at': self._started_at,
                    'ended_at': self._ended_at,
                    'instances': self._instances,
                }, file, ensure_ascii=False, indent=2)
            # Windows 读者可能短暂阻止替换，末次报告尤其需要在本次写入内重试。
            for attempt in range(1, _REPLACE_ATTEMPTS + 1):
                try:
                    os.replace(temporary_path, self._path)
                except PermissionError:
                    if attempt == _REPLACE_ATTEMPTS:
                        raise
                    sleep(_REPLACE_RETRY_DELAY)
                else:
                    temporary_path = None
                    break
        except (OSError, UnicodeError) as exc:
            log.warning('写入一条龙运行报告失败 %s：%s', self._path, exc)
        finally:
            if temporary_path is not None:
                with suppress(OSError):
                    temporary_path.unlink()
