"""把显式选用的云客户端接到当前控制器、识别服务和游戏操作。"""

from __future__ import annotations

from inspect import getattr_static
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from zzz_od.cloud.session import CloudGameSession
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.controller.zzz_pc_controller import ZPcController


def get_cloud_session(ctx: ZContext) -> CloudGameSession | None:
    """旧控制器以及动态代理没有声明会话能力时，继续使用原游戏操作。"""
    controller = getattr(ctx, 'controller', None)
    if getattr_static(controller, 'cloud_session', None) is None:
        return None
    return controller.cloud_session


def configure_cloud_client(ctx: ZContext, controller: ZPcController) -> bool:
    """绑定到当前实例；返回画面加载器是否更换，供调用方刷新缓存的区域。"""
    from zzz_od.cloud.context import configure_cloud_screens

    window = None
    if getattr_static(controller, 'cloud_window', None) is not None:
        window = controller.cloud_window
    if window is None and ctx.game_account_config.client_type == 'cloud':
        from zzz_od.cloud.pc import create_cloud_window
        window = create_cloud_window(ctx, controller)

    session = None
    if window is not None:
        from zzz_od.cloud.session import CloudGameSession
        session = CloudGameSession(ctx, window)

    previous = ctx.screen_loader
    configure_cloud_screens(ctx, enabled=session is not None)
    controller.cloud_session = session
    return ctx.screen_loader is not previous
