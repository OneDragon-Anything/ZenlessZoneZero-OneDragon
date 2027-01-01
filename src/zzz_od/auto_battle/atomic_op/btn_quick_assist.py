from __future__ import annotations

import threading
from typing import TYPE_CHECKING, ClassVar

from one_dragon.base.conditional_operation.atomic_op import AtomicOp
from one_dragon.base.conditional_operation.operation_def import OperationDef

if TYPE_CHECKING:
    from zzz_od.auto_battle.auto_battle_context import AutoBattleContext


class AtomicBtnQuickAssist(AtomicOp):

    OP_NAME: ClassVar[str] = '按键-快速支援'

    def __init__(self, ctx: AutoBattleContext, op_def: OperationDef) -> None:
        super().__init__(op_name=self.OP_NAME)
        self.ctx: AutoBattleContext = ctx
        self.pre_delay: float = op_def.pre_delay
        self.post_delay: float = op_def.post_delay
        self._cancel: threading.Event | None = None

    def execute(self) -> None:
        # 动作实例跨轮复用，打断信号只属于本次执行。
        cancel = threading.Event()
        self._cancel = cancel
        if self.pre_delay > 0 and cancel.wait(self.pre_delay):
            return
        if not cancel.is_set():
            self.ctx.quick_assist()
        if self.post_delay > 0:
            cancel.wait(self.post_delay)

    def stop(self) -> None:
        cancel = self._cancel
        if cancel is not None:
            cancel.set()
