"""桌面开发工具对接本项目的 Conda 服务管理命令。"""

import subprocess
from pathlib import Path

from one_dragon.utils import os_utils
from zzz_od.backend.entry import DEFAULT_PORT

STATE_DIR = Path('.install/macos')
SERVER_LOG = STATE_DIR / 'server.log'


def control_server(action: str, port: int) -> str:
    """命令行与 Finder 使用同一端口、PID 文件和日志。"""
    if port != DEFAULT_PORT:
        return f'macOS 服务使用固定端口 {DEFAULT_PORT}'
    command = Path(os_utils.get_work_dir()) / 'tools' / 'macos' / 'onedragon'
    actions = ('stop', 'start') if action == 'restart' else (action,)
    messages = []
    for step in actions:
        try:
            result = subprocess.run(
                [str(command), step], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, timeout=105,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            messages.append(f'{step} 失败：{exc}')
            break
        messages.append(result.stdout.strip() or f'{step} 返回码 {result.returncode}')
        if result.returncode:
            break
    return '\n'.join(messages)
