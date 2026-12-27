"""只查询当前进程的 macOS 授权，不弹出系统授权请求。"""

import ApplicationServices as ax
import Quartz as cg


def read_permissions() -> dict[str, bool]:
    return {
        '辅助功能': bool(ax.AXIsProcessTrusted()),
        '屏幕录制': bool(cg.CGPreflightScreenCaptureAccess()),
        '模拟输入': bool(cg.CGPreflightPostEventAccess()),
        '输入监控': bool(cg.CGPreflightListenEventAccess()),
    }


def describe_permissions(permissions: dict[str, bool]) -> str:
    return '　'.join(
        f'{name}{"已授权" if allowed else "未授权"}'
        for name, allowed in permissions.items()
    )
