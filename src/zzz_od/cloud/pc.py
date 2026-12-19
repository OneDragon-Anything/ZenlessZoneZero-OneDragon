"""使用当前 PC 驱动的云客户端。具体窗口和输入由现有控制器提供。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypeVar

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.controller.zzz_pc_controller import ZPcController


class _Window(Protocol):
    @property
    def isActive(self) -> bool: ...


_WindowT = TypeVar('_WindowT', bound=_Window)


class PcCloudWindow:
    def __init__(self, ctx: ZContext, controller: ZPcController):
        self.ctx = ctx
        self.controller = controller
        self._ambiguous = False

    def select_window(self, candidates: list[_WindowT]) -> _WindowT | None:
        """同名窗口只采用用户置前的那个。无明确目标时等待用户。"""
        self._ambiguous = False
        if len(candidates) <= 1:
            return next(iter(candidates), None)
        active = [win for win in candidates if win.isActive]
        if len(active) == 1:
            return active[0]
        self._ambiguous = True
        return None

    def open(self) -> None:
        # 大厅切换窗口后旧句柄可能已失效。只在启动时重新选窗，避免重复拉起。
        self.controller.game_win.refresh_win()
        if self.controller.game_win.is_win_valid:
            self.controller.active_window()
            return
        if self._ambiguous:
            raise RuntimeError('有多个同名云游戏窗口，请将要运行的窗口置前')
        executable = Path(self.ctx.game_account_config.game_path).resolve()
        if not executable.is_file():
            raise FileNotFoundError('未找到云·绝区零，请先安装并在「账户管理 → 多账户管理」选择云客户端程序')
        subprocess.Popen([str(executable)], cwd=executable.parent)

    def recover_entry_focus(self) -> bool:
        window = self.controller.game_win
        if not window.is_win_valid:
            # 大厅进入串流后可能更换窗口。这里只重查，不再次启动客户端。
            window.refresh_win()
            if not window.is_win_valid:
                return False
        self.controller.active_window()
        return window.is_win_active


def create_cloud_window(ctx: ZContext, controller: ZPcController) -> PcCloudWindow:
    """已选择云客户端的实例复用原有窗口与截图驱动。"""
    cfg = ctx.game_account_config
    window = PcCloudWindow(ctx, controller)
    title = cfg.custom_win_title if cfg.use_custom_win_title else '云·绝区零'
    controller.game_win.update_win_title(title, selector=window.select_window)
    return window
