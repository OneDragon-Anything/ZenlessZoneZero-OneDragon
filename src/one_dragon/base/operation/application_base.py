from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from typing import TYPE_CHECKING

from one_dragon.base.config.notify_config import NotifyDetailMode
from one_dragon.base.debug.fault_records import (
    begin_application_run,
    end_run,
    record_fault,
    record_fault_if_none,
)
from one_dragon.base.operation.application_run_record import AppRunRecord
from one_dragon.base.operation.operation import Operation
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_edge import OperationEdge
from one_dragon.base.operation.operation_node import OperationNode
from one_dragon.base.operation.operation_notify import send_application_notify

if TYPE_CHECKING:
    from one_dragon.base.operation.one_dragon_context import OneDragonContext

_app_preheat_executor = ThreadPoolExecutor(thread_name_prefix='od_app_preheat', max_workers=1)


class ApplicationEventId(Enum):

    APPLICATION_START = '应用开始运行'
    APPLICATION_STOP = '应用停止运行'


class Application(Operation):

    def __init__(self, ctx: OneDragonContext, app_id: str,
                 node_max_retry_times: int = 1,
                 op_name: str | None = None,
                 timeout_seconds: float = -1,
                 op_callback: Callable[[OperationResult], None] | None = None,
                 need_check_game_win: bool = True,
                 op_to_enter_game: Operation | None = None,
                 run_record: AppRunRecord | None = None,
                 op_before: Operation | None = None,
                 op_after: Operation | None = None,
                 use_factory_run_record: bool = True,
                 ) -> None:
        Operation.__init__(
            self,
            ctx,
            node_max_retry_times=node_max_retry_times,
            op_name=op_name,
            timeout_seconds=timeout_seconds,
            op_callback=op_callback,
            need_check_game_win=need_check_game_win,
            op_to_enter_game=op_to_enter_game,
        )

        self._before_node: OperationNode | None = (
            OperationNode('前置操作', op=op_before, screenshot_before_round=False)
            if op_before is not None else None
        )
        self._after_node: OperationNode | None = (
            OperationNode('后置操作', op=op_after, screenshot_before_round=False)
            if op_after is not None else None
        )

        # 应用唯一标识
        self.app_id: str = app_id

        # 优先使用显式记录；组执行器等无工厂的应用可关闭自动获取。
        self.run_record: AppRunRecord | None = run_record
        if self.run_record is None and use_factory_run_record:
            self.run_record = ctx.run_context.get_run_record(
                app_id=self.app_id,
                instance_idx=ctx.current_instance_idx,
            )

    def _analyse_node_annotations(self) -> tuple[OperationNode, list[OperationNode], list[OperationEdge]]:
        """将前置、后置操作加入应用节点图。"""
        start_node, node_list, edge_list = Operation._analyse_node_annotations(self)

        if self._before_node is not None:
            if start_node is None:
                node_to_names = {edge.node_to.cn for edge in edge_list}
                start_nodes = [node for node in node_list if node.cn not in node_to_names]
                if len(start_nodes) == 1:
                    start_node = start_nodes[0]
            if start_node is not None:
                node_list.append(self._before_node)
                edge_list.append(OperationEdge(self._before_node, start_node))
                start_node = self._before_node

        if self._after_node is not None:
            nodes_with_success_fallback = {
                edge.node_from.cn
                for edge in edge_list
                if edge.success and edge.ignore_status
            }
            for node in node_list:
                if node.cn not in nodes_with_success_fallback:
                    edge_list.append(OperationEdge(node, self._after_node))
            node_list.append(self._after_node)

        return start_node, node_list, edge_list

    def handle_init(self) -> None:
        """
        运行前初始化
        """
        Operation.handle_init(self)

        if self.run_record is not None:
            self.run_record.check_and_update_status()  # 先判断是否重置记录
            self.run_record.update_status(AppRunRecord.STATUS_RUNNING)

        if self.ctx.run_context.is_app_need_notify(self.app_id):
            send_application_notify(self, None)
            # 清空通知池，根据节点细节通知模式设置图片保留数量
            pool = self.ctx.run_context.notify_pool
            pool.clear()
            detail_mode = self.ctx.notify_config.get_app_detail_mode(self.app_id)
            pool.max_images = 10 if detail_mode == NotifyDetailMode.MERGE.value.value else 1

        self.ctx.dispatch_event(ApplicationEventId.APPLICATION_START.value, self.app_id)

    def execute(self) -> OperationResult:
        """
        执行应用，并确保异常路径也退出 screen scope。

        每次应用执行（含组合任务里的子应用）独立开启一次运行追踪，
        运行标识通过 ContextVar 绑定到执行线程，嵌套 Operation 继承归属。
        """
        self.ctx.screen_loader.enter_scope(self.app_id)
        run_id = ''
        try:
            try:
                run_id = begin_application_run(self.ctx, self.app_id, self.op_name or '')
            except Exception:
                # 诊断链路自身的初始化失败不能阻断业务执行
                run_id = ''
            try:
                op_result = Operation.execute(self)
            except Exception as exc:
                record_fault(
                    reason=f'应用执行异常: {type(exc).__name__}: {exc}',
                    node=self._current_node_name(),
                    run_id=run_id,
                )
                end_run(run_id, 'fail')
                raise
            run_result = self._resolve_run_result(op_result)
            if run_result == 'fail':
                record_fault_if_none(
                    reason=f'应用执行失败: {getattr(op_result, "status", "")}',
                    node=self._current_node_name(),
                    run_id=run_id,
                )
            last_result = getattr(self.ctx.run_context, 'last_run_result', None)
            end_run(run_id, run_result, stopped_by_user=getattr(last_result, 'stopped_by_user', False))
            return op_result
        finally:
            self.ctx.screen_loader.exit_scope()

    def _current_node_name(self) -> str:
        """当前节点名，供异常故障记录定位。"""
        node = getattr(self, '_current_node', None)
        return node.cn if node is not None else ''

    def _resolve_run_result(self, result: OperationResult) -> str:
        """把应用结果映射为故障记录约定的运行终态。"""
        if result.success:
            return 'success'
        if getattr(self.ctx.run_context, 'is_context_stop', False):
            return 'stopped'
        if (getattr(result, 'status', '') or '') == '人工结束':
            return 'stopped'
        return 'fail'

    def after_operation_done(self, result: OperationResult) -> None:
        """
        停止后的处理
        :return:
        """
        Operation.after_operation_done(self, result)

        self._update_record_after_stop(result)

        if self.ctx.run_context.is_app_need_notify(self.app_id):
            send_application_notify(self, result.success)
            # 清空通知池
            self.ctx.run_context.notify_pool.clear()

        self.ctx.dispatch_event(ApplicationEventId.APPLICATION_STOP.value, self.app_id)

    def _update_record_after_stop(self, result: OperationResult) -> None:
        """
        应用停止后的对运行记录的更新
        :param result: 运行结果
        :return:
        """
        if self.run_record is None:
            return

        if result.success:
            self.run_record.update_status(AppRunRecord.STATUS_SUCCESS)
        else:
            self.run_record.update_status(AppRunRecord.STATUS_FAIL)

    @property
    def current_execution_desc(self) -> str:
        """
        当前运行的描述 用于UI展示
        :return:
        """
        return ''

    @property
    def next_execution_desc(self) -> str:
        """
        下一步运行的描述 用于UI展示
        :return:
        """
        return ''

    @staticmethod
    def get_preheat_executor() -> ThreadPoolExecutor:
        return _app_preheat_executor

    @staticmethod
    def after_app_shutdown() -> None:
        """
        整个脚本运行结束后的清理
        """
        _app_preheat_executor.shutdown(wait=False, cancel_futures=True)
