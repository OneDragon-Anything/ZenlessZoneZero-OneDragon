"""在已初始化的游戏上下文中切换本地与云端画面识别。"""

from typing import TYPE_CHECKING

from one_dragon.base.cv_process.cv_service import CvService
from one_dragon.base.screen.screen_loader import ScreenContext
from zzz_od.cloud.screens import CloudCvService, CloudScreenContext

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


def configure_cloud_screens(ctx: 'ZContext', *, enabled: bool) -> None:
    if isinstance(ctx.screen_loader, CloudScreenContext) == enabled:
        return
    loader_type = CloudScreenContext if enabled else ScreenContext
    cv_type = CloudCvService if enabled else CvService
    loader = loader_type(ctx.iter_plugin_screen_dirs)
    loader.reload()
    cv = cv_type(ctx)
    ctx.screen_loader = loader
    ctx.cv_service = cv
