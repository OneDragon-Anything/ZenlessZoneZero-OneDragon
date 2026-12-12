from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.one_dragon_app import OneDragonApp
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.utils.log_utils import log
from zzz_od.application.zzz_application import ZApplication
from zzz_od.cloud.client import get_cloud_session
from zzz_od.cloud.session import cloud_rotation_error
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame
from zzz_od.operation.enter_game.switch_account import SwitchAccount


class ZOneDragonApp(OneDragonApp, ZApplication):

    """一条龙:按已启用顺序串跑各 app 的完整循环。会触发所有已启用玩法的副作用(含消耗体力/周限等)。"""

    def __init__(self, ctx: ZContext):
        op_to_enter_game = OpenAndEnterGame(ctx)
        op_to_switch_account = SwitchAccount(ctx)

        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=application_const.ONE_DRAGON_APP_ID,
        )
        OneDragonApp.__init__(
            self,
            ctx=ctx,
            op_to_enter_game=op_to_enter_game,
            op_to_switch_account=op_to_switch_account,
        )

    def execute(self) -> OperationResult:
        # 切换实例可能先关闭原客户端或在 handle_init 中切走当前账号，必须在此之前检查整组。
        error = cloud_rotation_error(self.ctx, current_is_cloud=get_cloud_session(self.ctx) is not None)
        if error:
            log.error(error)
            return self.op_fail(error)
        return super().execute()


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    app = ZOneDragonApp(ctx)
    app.execute()

if __name__ == '__main__':
    __debug()
