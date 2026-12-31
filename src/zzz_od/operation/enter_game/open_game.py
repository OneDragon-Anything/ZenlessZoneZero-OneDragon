import os
import subprocess
import sys

from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.enter_game.auto_hdr import DisableAutoHDR, EnableAutoHDR


class OpenGame(Operation):

    def __init__(self, ctx: ZContext):
        self.ctx: ZContext = ctx
        Operation.__init__(self, ctx, op_name=gt('打开游戏'),
                           need_check_game_win=False)
        self._hdr_pending = False

    @operation_node(name='打开游戏', is_start_node=True, screenshot_before_round=False)
    def open_game(self) -> OperationRoundResult:
        """禁用自动 HDR + 启动游戏 exe。"""
        if not self._hdr_pending:
            self._hdr_pending = DisableAutoHDR(self.ctx).execute().success

        if self.ctx.game_account_config.game_path == '':
            return self.round_fail('未配置游戏路径，请前往 [ 账户管理 ] -> [ 游戏路径 ] 手动设置')
        full_path = self.ctx.game_account_config.game_path
        dir_path = os.path.dirname(full_path)
        exe_name = os.path.basename(full_path)
        log.info('尝试自动启动游戏 路径为 %s', full_path)
        command = f'cmd /c "start "" /d "{dir_path}" "{exe_name}"'
        if self.ctx.game_config.launch_argument:
            screen_size = self.ctx.game_config.screen_size
            screen_width = screen_size.split('x')[0]
            screen_height = screen_size.split('x')[1]
            full_screen = self.ctx.game_config.full_screen
            popup_window = "-popupwindow" if self.ctx.game_config.popup_window else ""
            monitor = self.ctx.game_config.monitor
            arguement = (f'{self.ctx.game_config.launch_argument_advance}'
                         f' -screen-width {screen_width} -screen-height {screen_height}'
                         f' -screen-fullscreen {full_screen} {popup_window} -monitor {monitor}')
            command = f'{command} {arguement}'
        command = f'{command} & exit"'
        log.info('命令行指令 %s', command)

        if not getattr(sys, 'frozen', False):
            # CREATE_BREAKAWAY_FROM_JOB:启动器用进程组管理时,使子进程逃离 jobobject,
            # 避免 OneDragon-Launcher.exe 退出后游戏被杀死。
            subprocess.Popen(
                command,
                creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB
            )
        else:
            subprocess.Popen(command)

        return self.round_success(wait=5)

    @node_from(from_name='打开游戏')
    @operation_node(name='等待游戏打开', node_max_retry_times=60, screenshot_before_round=False)
    def wait_game(self) -> OperationRoundResult:
        """等待窗口创建后恢复 HDR，后续激活重试不重复修改设置。"""
        self.ctx.controller.init_game_win()
        if self.ctx.controller.is_game_window_ready:
            self._restore_hdr_if_needed()
            return self.round_success()
        else:
            return self.round_retry('游戏窗口未就绪', wait=1)

    @node_from(from_name='等待游戏打开')
    @operation_node(name='确认游戏窗口激活', node_max_retry_times=5, screenshot_before_round=False)
    def confirm_window_active(self) -> OperationRoundResult:
        """前台登录前核实焦点。重试期间不重新拉起游戏或重复恢复 HDR。"""
        controller = self.ctx.controller
        if not controller.is_game_window_ready:
            controller.init_game_win()
            if not controller.is_game_window_ready:
                return self.round_retry('游戏窗口未就绪', wait=1)

        if controller.background_mode or controller.game_win.is_win_active:
            return self.round_success()

        # 窗口存在、激活调用正常返回，都不保证系统已经把焦点交给游戏。
        controller.active_window()
        if controller.is_game_window_ready and controller.game_win.is_win_active:
            return self.round_success()
        return self.round_retry('游戏窗口未激活', wait=1)

    def _restore_hdr_if_needed(self) -> None:
        if not self._hdr_pending:
            return
        restore = EnableAutoHDR(self.ctx)
        restored = False
        if not self.ctx.run_context.is_context_stop:
            restored = restore.execute().success
        # 停止信号也可能在检查后、首个节点执行前到达，此时框架会跳过恢复。
        if not restored and self.ctx.run_context.is_context_stop:
            restored = restore.enable_auto_hdr().is_success
        if restored:
            self._hdr_pending = False
        else:
            log.warning('恢复自动 HDR 失败，请检查「游戏设置 → 游戏基础 → 切换 HDR 状态」')

    def after_operation_done(self, result: OperationResult) -> None:
        try:
            # 启动失败或一直没有窗口时，仍需还原本次成功修改的设置。
            self._restore_hdr_if_needed()
        finally:
            super().after_operation_done(result)
