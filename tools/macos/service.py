"""在当前用户的图形会话里管理项目自己的后端进程。"""

import argparse
import fcntl
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import psutil
import requests

from zzz_od.backend.entry import DEFAULT_HOST as HOST
from zzz_od.backend.entry import DEFAULT_PORT as PORT
from zzz_od.macos.mcp_service import SERVER_LOG, STATE_DIR

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / STATE_DIR
PID_FILE = STATE / 'server.json'
LOG = ROOT / SERVER_LOG
BASE = f'http://{HOST}:{PORT}'
MODULE = 'zzz_od.backend.entry.server'
HTTP = requests.Session()
HTTP.trust_env = False


def api(path, *, post=False, timeout=5):
    response = HTTP.request('POST' if post else 'GET', BASE + path, timeout=timeout)
    response.raise_for_status()
    return response.json()


def managed_process():
    """PID 可能复用，核对创建时间、入口和项目路径后才允许发信号。"""
    if not PID_FILE.exists():
        return None
    try:
        info = json.loads(PID_FILE.read_text())
        process = psutil.Process(info['pid'])
        if (
            process.create_time() == info['created']
            and process.cwd() == str(ROOT)
            and process.cmdline()[1:3] == ['-m', MODULE]
        ):
            return process
    except (psutil.NoSuchProcess, KeyError, ValueError):
        return None
    return None


def ready():
    try:
        health = api('/health', timeout=1)
        return health.get('server') == 'zzz_od' and health.get('ready') is True
    except (requests.RequestException, ValueError):
        return False


def start():
    if managed_process():
        if ready():
            print(f'服务已就绪  {BASE}/mcp')
            return
        sys.exit(f'服务正在启动或初始化失败，请查看 {LOG}')
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, PORT))
        except OSError:
            sys.exit(f'本机端口 {PORT} 已被占用')
    with LOG.open('ab') as log:
        child = subprocess.Popen(
            [sys.executable, '-m', MODULE, '--host', HOST, '--port', str(PORT)],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={**os.environ, 'PYTHONUNBUFFERED': '1'},
        )
    started = False
    try:
        process = psutil.Process(child.pid)
        pid_temp = PID_FILE.with_suffix('.tmp')
        pid_temp.write_text(
            json.dumps({'pid': child.pid, 'created': process.create_time()})
        )
        pid_temp.replace(PID_FILE)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and child.poll() is None:
            if ready() and child.poll() is None:
                started = True
                print(f'服务已就绪  {BASE}/mcp  PID {child.pid}')
                return
            time.sleep(0.4)
        sys.exit(f'启动失败，请查看 {LOG}')
    finally:
        if not started:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            PID_FILE.unlink(missing_ok=True)


def stop():
    process = managed_process()
    if not process:
        print('本项目服务已停止')
        return
    if ready() and api('/game/status').get('state') == 'running':
        api('/game/stop', post=True)
        for _ in range(50):
            if api('/game/status').get('state') != 'running':
                break
            time.sleep(0.2)
        else:
            sys.exit('任务正在收尾，请稍后再停止服务')
    process.terminate()
    process.wait(timeout=15)
    PID_FILE.unlink(missing_ok=True)
    print('服务已停止')


def main():
    parser = argparse.ArgumentParser(description='云·绝区零本机服务')
    parser.add_argument(
        'action',
        nargs='?',
        default='status',
        choices=[
            'gui',
            'start',
            'stop',
            'status',
            'enter',
            'apps',
            'run',
            'one-dragon',
            'cancel',
            'doctor',
        ],
    )
    parser.add_argument('app_id', nargs='?')
    args = parser.parse_args()
    if args.action == 'gui':
        from one_dragon.utils.macos_desktop import start_desktop_app

        try:
            start_desktop_app(ROOT)
        except FileNotFoundError:
            sys.exit('请先运行 tools/macos/setup.sh 安装桌面界面')
        return
    if args.action == 'doctor':
        from zzz_od.macos.permissions import read_permissions
        from zzz_od.macos.window import CloudWindow, cloud_client_url

        window = CloudWindow(1920, 1080)
        app = cloud_client_url()
        permissions = read_permissions()
        print('Python', sys.executable)
        print('云客户端', app.path() if app else '未找到')
        print(' '.join(f'{name} {value}' for name, value in permissions.items()))
        print('云客户端内容区', window.win_rect, '前台', window.is_win_active)
        if not (app and all(permissions[name] for name in ('辅助功能', '屏幕录制', '模拟输入'))):
            sys.exit('请检查云客户端安装和启动本服务的应用权限')
        return
    if args.action in ('start', 'stop'):
        with (STATE / 'service.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            start() if args.action == 'start' else stop()
        return
    if not managed_process() or not ready():
        sys.exit('服务尚未就绪，请运行 tools/macos/onedragon start')
    if args.action == 'status':
        print(f'服务已就绪  {BASE}/mcp')
        print(api('/game/window'))
        print(api('/game/status'))
    elif args.action == 'apps':
        for app in api('/game/applications')['applications']:
            print(app['app_id'], app['app_name'], app.get('description') or '')
    elif args.action == 'cancel':
        print(api('/game/stop', post=True))
    else:
        if args.action == 'run' and not args.app_id:
            parser.error('run 需要应用 ID，运行 apps 查看列表')
        endpoint = {
            'enter': 'enter',
            'run': 'run/standalone',
            'one-dragon': 'run/one-dragon',
        }[args.action]
        query = {'block': 'false'}
        if args.action == 'run':
            query['app_id'] = args.app_id
        result = api(f'/game/{endpoint}?{urlencode(query)}', post=True)
        print(result)
        if not result.get('started'):
            sys.exit(1)


if __name__ == '__main__':
    try:
        main()
    except (psutil.Error, requests.RequestException, OSError) as exc:
        sys.exit(f'服务操作失败，详情请查看 {LOG}。{exc}')
