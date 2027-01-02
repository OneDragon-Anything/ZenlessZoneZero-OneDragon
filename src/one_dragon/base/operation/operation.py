from __future__ import annotations

import difflib
import inspect
import time
from collections.abc import Callable
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np
from cv2.typing import MatLike

from one_dragon.base.controller.window_error import WindowAmbiguousError
from one_dragon.base.debug.debug_trace_bus import (
    DebugTraceBus,
    DecisionTraceItem,
    PerfTraceItem,
    TimelineTraceItem,
)
from one_dragon.base.debug.fault_records import (
    current_fault_id,
    mark_child_retry_exhausted,
)
from one_dragon.base.debug.stall_monitor import (
    OperationStallSession,
    enter_operation_stall,
    exit_operation_stall,
)
from one_dragon.base.geometry.point import Point
from one_dragon.base.matcher.match_result import MatchResultList
from one_dragon.base.matcher.ocr import ocr_utils
from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContextStateEventEnum,
)
from one_dragon.base.operation.operation_base import OperationBase, OperationResult
from one_dragon.base.operation.operation_edge import OperationEdge, OperationEdgeDesc
from one_dragon.base.operation.operation_node import OperationNode
from one_dragon.base.operation.operation_notify import send_node_notify
from one_dragon.base.operation.operation_round_result import (
    OperationRoundResult,
    OperationRoundResultEnum,
)
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_utils import FindAreaResultEnum, OcrClickResultEnum
from one_dragon.utils import debug_utils, str_utils
from one_dragon.utils.i18_utils import coalesce_gt, gt
from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from one_dragon.base.operation.one_dragon_context import OneDragonContext


class NodeStateProxy:
    """
    一个代理类，用于安全、便捷地访问节点的静态信息和动态执行结果。
    """

    def __init__(self, node: OperationNode | None, result: OperationRoundResult | None = None):
        self.node = node
        self.result = result

    @property
    def name(self) -> str | None:
        """
        节点的名称
        """
        return self.node.cn if self.node is not None else None

    @property
    def status(self) -> str | None:
        """
        节点的返回状态
        """
        return self.result.status if self.result is not None else None

    @property
    def data(self) -> Any | None:
        """
        节点的返回数据
        """
        return self.result.data if self.result is not None else None

    @property
    def is_success(self) -> bool:
        """
        节点是否成功
        """
        return self.result.is_success if self.result is not None else False

    @property
    def is_fail(self) -> bool:
        """
        节点是否失败
        """
        return self.result.is_fail if self.result is not None else False


class Operation(OperationBase):

    STATUS_TIMEOUT: ClassVar[str] = '执行超时'
    STATUS_SCREEN_UNKNOWN: ClassVar[str] = '未能识别当前画面'

    WAIT_SUMMARY_INTERVAL_SECONDS: ClassVar[float] = 60.0
    """连续 WAIT 期间输出进展摘要的间隔（秒）；逐轮记录仍完整写入 DEBUG 日志"""

    def __init__(
            self,
            ctx: OneDragonContext,
            node_max_retry_times: int = 3,
            op_name: str = '',
            timeout_seconds: float = -1,
            op_callback: Callable[[OperationResult], None] | None = None,
            need_check_game_win: bool = True,
            op_to_enter_game: OperationBase | None = None
    ):
        """初始化操作实例。

        Args:
            ctx: 用于管理操作状态的OneDragonContext实例。
            node_max_retry_times: 每个节点的最大重试次数。默认为3。
            op_name: 操作名称。默认为''。
            timeout_seconds: 操作超时时间（秒）。默认为-1（无超时）。
            op_callback: 操作完成后执行的回调函数。默认为None。
            need_check_game_win: 是否检查游戏窗口。默认为True。
            op_to_enter_game: 用于进入游戏的操作实例。默认为None。
        """
        OperationBase.__init__(self)

        # 指令自身属性
        self.ctx: OneDragonContext = ctx
        """上下文"""

        self.op_name: str = op_name
        """指令名称"""

        self.node_max_retry_times: int = node_max_retry_times
        """每个节点可以重试的次数"""

        self.timeout_seconds: float = timeout_seconds
        """指令超时时间"""

        self.op_callback: Callable[[OperationResult], None] | None = op_callback
        """指令结束后的回调"""

        self.need_check_game_win: bool = need_check_game_win
        """是否检测游戏窗口"""

        self.op_to_enter_game: OperationBase | None = op_to_enter_game
        """用于打开游戏的指令"""

        # 指令节点网络相关属性
        self._node_map: dict[str, OperationNode] = {}
        """节点集合 key=节点名称 value=节点"""

        self._node_edges_map: dict[str, list[OperationEdge]] = {}
        """节点的边集合 key=节点名称 value=从该节点出发的边列表"""

        self._start_node: OperationNode | None = None
        """起始节点 初始化后才会有"""

        # 指令运行时相关属性
        self.operation_start_time: float = 0
        """指令开始执行的时间"""

        self.pause_start_time: float = 0
        """本次暂停开始的时间 on_pause时填入"""

        self.current_pause_time: float = 0
        """本次暂停的总时间 on_resume时填入"""

        self.pause_total_time: float = 0
        """暂停的总时间"""

        self.round_start_time: float = 0
        """本轮指令的开始时间"""

        self._current_node_start_time: float | None = None
        """当前节点的开始运行时间"""

        self._current_node: OperationNode | None = None
        """当前执行的节点"""

        self._previous_node: OperationNode | None = None
        """上一个执行的节点"""

        self._previous_round_result: OperationRoundResult | None = None
        """上一个执行节点的结果"""

        self.node_clicked: bool = False
        """本节点是否已经完成了点击"""

        self._goto_screen_debounce_source: str | None = None
        """画面跳转防抖期间记录的来源画面"""

        self._goto_screen_debounce_start_time: float = 0
        """画面跳转防抖开始时间"""

        self._goto_screen_loading: bool = False
        """来源画面消失后是否正在等待下一个画面"""

        self._goto_screen_loading_start_time: float = 0
        """画面跳转加载宽限期开始时间"""

        self.node_retry_times: int = 0
        """当前节点的重试次数"""

        self.last_screenshot: np.ndarray | None = None
        """上一次的截图 用于出错时保存"""

        self.last_screenshot_time: float = 0
        """上一次截图的时间"""

        self.node_status: dict[str, NodeStateProxy] = {}
        """已保存节点状态的字典"""

        self._stall_session: OperationStallSession | None = None
        self._fault_before_round: str | None = None
        """本次执行的卡死监测会话 非执行期间为 None"""


        self._wait_streak_rounds: int = 0
        """当前节点连续 WAIT 的轮数"""

        self._wait_streak_start_time: float = 0
        """当前节点连续 WAIT 的起始时间"""

        self._wait_streak_status: str = ''
        """当前节点最近一轮 WAIT 的状态文本"""

        self._wait_streak_last_summary_time: float = 0
        """最近一次输出等待进展摘要的时间"""

    def _init_before_execute(self):
        """在操作开始前初始化执行状态。

        此方法重置执行相关的属性并设置事件监听器。
        应在每次操作执行前调用。
        """
        now = time.time()

        # 初始化节点网络
        self._init_network()

        # 初始化相关属性
        self.operation_start_time: float = now
        self.pause_start_time: float = now
        self.current_pause_time: float = 0
        self.pause_total_time: float = 0
        self.round_start_time: float = 0

        # 重置节点状态
        self.node_retry_times = 0
        self.node_clicked = False
        self._goto_screen_debounce_source = None
        self._goto_screen_debounce_start_time = 0
        self._goto_screen_loading = False
        self._goto_screen_loading_start_time = 0
        self._current_node_start_time = now
        self._previous_round_result = None
        self.node_status.clear()
        self._reset_wait_streak()

        # 监听事件
        self.ctx.run_context.event_bus.unlisten_all_event(self)
        self.ctx.run_context.event_bus.listen_event(ApplicationRunContextStateEventEnum.PAUSE, self._on_pause)
        self.ctx.run_context.event_bus.listen_event(ApplicationRunContextStateEventEnum.RESUME, self._on_resume)

        self.handle_init()

    def _analyse_node_annotations(self) -> tuple[OperationNode, list[OperationNode], list[OperationEdge]]:
        """
        扫描类方法的操作节点和边注解
        Returns:
            tuple[OperationNode, list[OperationNode], list[OperationEdge]]: 起始节点 节点列表 边列表
        """
        start_node: OperationNode | None = None
        node_list: list[OperationNode] = []
        edge_list: list[OperationEdge] = []

        node_name_map: dict[str, OperationNode] = {}
        edge_desc_list: list[OperationEdgeDesc] = []

        for _name, method in inspect.getmembers(self, predicate=inspect.ismethod):
            # 从方法对象上直接获取 @operation_node 附加的节点信息
            node: OperationNode = getattr(method, 'operation_node_annotation', None)
            if node is None:
                # 如果方法没有被 @operation_node 装饰，则不是节点，直接跳过
                continue

            node_name_map[node.cn] = node
            node_list.append(node)
            if node.is_start_node:
                if start_node is not None and start_node.cn != node.cn:
                    raise ValueError(f'存在多个起始节点 {start_node.cn} {node.cn}')
                start_node = node

            # 从方法对象上直接获取 @node_from 附加的节点信息
            edges: list[OperationEdgeDesc] = getattr(method, 'operation_edge_annotation', None)
            if edges is None:
                continue
            for edge in edges:
                edge.node_to_name = node.cn
                edge_desc_list.append(edge)

        for edge_desc in edge_desc_list:
            node_from = node_name_map.get(edge_desc.node_from_name)
            if node_from is None:
                raise ValueError(f'找不到节点 {edge_desc.node_from_name}')
            node_to = node_name_map.get(edge_desc.node_to_name)
            if node_to is None:
                raise ValueError(f'找不到节点 {edge_desc.node_to_name}')

            new_node = OperationEdge(
                node_from,
                node_to,
                success=edge_desc.success,
                status=edge_desc.status,
                ignore_status=edge_desc.ignore_status
            )
            edge_list.append(new_node)

        return start_node, node_list, edge_list

    def _init_network(self) -> None:
        """初始化操作节点网络。

        此方法通过以下步骤构建操作图：
        1. 从注解添加节点和边
        2. 从子类实现添加节点和边
        3. 构建用于图遍历的内部数据结构
        4. 确定起始节点
        """
        # 初始化节点和边集合
        self._node_edges_map.clear()
        self._node_map.clear()

        start_node, node_list, edge_list = self._analyse_node_annotations()

        # 添加节点
        for node in node_list:
            self._add_node(node)

        # 添加边
        op_in_map: dict[str, int] = {}  # 入度
        for edge in edge_list:
            from_id = edge.node_from.cn
            if from_id not in self._node_edges_map:
                self._node_edges_map[from_id] = []
            self._node_edges_map[from_id].append(edge)

            to_id = edge.node_to.cn
            if to_id not in op_in_map:
                op_in_map[to_id] = 0
            op_in_map[to_id] = op_in_map[to_id] + 1

        if start_node is None:  # 没有指定开始节点时 自动判断
            # 找出入度为0的开始点
            for node in node_list:
                if op_in_map.get(node.cn, 0) == 0:
                    if start_node is not None and start_node.cn != node.cn:
                        raise ValueError(f'存在多个起始节点 {start_node.cn} {node.cn}')
                    start_node = node

        if start_node is None:
            raise ValueError('找不到起始节点')

        start_node = self._add_check_game_node(start_node)
        # 初始化开始节点
        self._start_node = start_node
        self._current_node = start_node
        self._previous_node = None
        self._previous_round_result = None

    def _add_check_game_node(self, start_node: OperationNode) -> OperationNode:
        """
        在起始节点前 增加游戏窗口检查节点
        Args:
            start_node: 当前的起始节点

        Returns:
            OperationNode: 新的起始节点

        """
        if self.need_check_game_win and start_node is not None:
            check_game_window = OperationNode('检测游戏窗口', lambda _: self.check_game_window(), screenshot_before_round=False)
            self._add_node(check_game_window)

            open_and_enter_game = OperationNode('打开并进入游戏', lambda _: self.open_and_enter_game(), screenshot_before_round=False)
            self._add_node(open_and_enter_game)

            no_game_edge = OperationEdge(check_game_window, open_and_enter_game, success=False)
            with_game_edge = OperationEdge(check_game_window, start_node)
            enter_game_edge = OperationEdge(open_and_enter_game, start_node)

            self._node_edges_map[check_game_window.cn] = [no_game_edge, with_game_edge]
            self._node_edges_map[open_and_enter_game.cn] = [enter_game_edge]

            start_node = check_game_window

        return start_node

    def _add_node(self, node: OperationNode):
        """
        增加一个节点
        Args:
            node: 节点
        """
        if node.cn in self._node_map:
            raise ValueError(f'存在重复的节点 {node.cn}')
        self._node_map[node.cn] = node

    def check_game_window(self) -> OperationRoundResult:
        """检查游戏窗口是否准备就绪。

        Returns:
            OperationRoundResult: 如果游戏窗口准备就绪则成功，否则失败。
        """
        if self.ctx.is_game_window_ready:
            return self.round_success()
        else:
            return self.round_fail(f'未打开游戏窗口 {self.ctx.controller.game_win.win_title}')

    def open_and_enter_game(self) -> OperationRoundResult:
        """打开并进入游戏。

        Returns:
            OperationRoundResult: 基于游戏进入操作的结果。
        """
        if self.op_to_enter_game is None:
            return self.round_fail('未提供打开游戏方式')
        else:
            return self.round_by_op_result(self.op_to_enter_game.execute())

    def handle_init(self):
        """处理执行前的初始化。

        此方法应由子类实现以进行自定义初始化。
        注意：初始化应该全面，以便操作可以重复使用。
        """
        pass

    def execute(self) -> OperationResult:
        """循环执行操作直到完成。

        Returns:
            OperationResult: 操作执行的最终结果。
        """
        try:
            stall_session = enter_operation_stall(self.display_name)
        except Exception:
            # 诊断链路自身的失败不能阻断业务执行
            log.warning('%s 启动卡死监测失败', self.display_name, exc_info=True)
            stall_session = None
        self._stall_session = stall_session
        try:
            return self._execute_until_done()
        finally:
            self._stall_session = None
            if stall_session is not None:
                try:
                    exit_operation_stall(stall_session)
                except Exception:
                    log.warning('%s 停止卡死监测失败', self.display_name, exc_info=True)

    def _execute_until_done(self) -> OperationResult:
        try:
            self._init_before_execute()
        except Exception:
            log.error('初始化失败', exc_info=True)
            return self.op_fail('初始化失败')

        op_result: OperationResult | None = None
        while True:
            self.round_start_time = time.time()
            if self.timeout_seconds != -1 and self.operation_usage_time >= self.timeout_seconds:
                op_result = self.op_fail(Operation.STATUS_TIMEOUT)
                break
            if self.ctx.run_context.is_context_stop:
                op_result = self.op_fail('人工结束')
                break
            elif self.ctx.run_context.is_context_pause:
                self._stall_record_pause()
                time.sleep(1)
                continue

            self._fault_before_round = current_fault_id()
            self._stall_begin_round()
            round_had_exception = False
            try:
                round_result: OperationRoundResult = self._execute_one_round()
                if self.ctx.run_context.is_context_pause:  # 有可能触发暂停的时候仍在执行指令 执行完成后 再次触发暂停回调 保证操作的暂停回调真正生效
                    self._on_pause()
            except WindowAmbiguousError as error:
                log.error('%s', error)
                op_result = self.op_fail(str(error))
                break
            except Exception as e:
                round_had_exception = True
                round_result: OperationRoundResult = self.round_retry('异常')
                exception_node = self._current_node
                exception_node_name = 'none' if exception_node is None else exception_node.cn
                log.error(
                    '%s 节点 %s 执行出错', self.display_name, exception_node_name,
                    exc_info=True, extra={'fault_node': exception_node_name},
                )
                self._emit_debug_timeline(
                    category="node",
                    title=self.display_name,
                    detail=f"异常: {type(e).__name__}",
                    level="ERROR",
                )
            self._emit_debug_round_perf((time.time() - self.round_start_time) * 1000.0)

            raw_result: OperationRoundResultEnum = round_result.result
            node_name = 'none' if self._current_node is None else self._current_node.cn
            from_node_name = 'none' if self._previous_node is None else self._previous_node.cn
            arrow = f"{from_node_name} -> {node_name}" if self._previous_node is not None else node_name
            round_result_status = 'none' if round_result is None else coalesce_gt(round_result.status, round_result.status_display, model='ui')
            node_mute = self._current_node is not None and self._current_node.mute

            # 逐轮观察与决策完整进 DEBUG，静默节点只省略 INFO 展示，诊断记录与故障不屏蔽
            log.debug(
                '%s 节点 %s 返回状态 %s',
                self.display_name, arrow, round_result_status,
            )
            if not node_mute:
                self._emit_debug_round_trace(
                    from_node_name=from_node_name,
                    node_name=node_name,
                    status_text=round_result_status,
                )

            # 重试预算：RETRY 用尽预算后转为 FAIL，下一节点按 FAIL 匹配
            retry_in_budget = False
            retry_exhausted = False
            if round_result.result == OperationRoundResultEnum.RETRY:
                self.node_retry_times += 1
                if self.node_retry_times <= self.node_max_retry_times:
                    retry_in_budget = True
                else:
                    round_result.result = OperationRoundResultEnum.FAIL
                    retry_exhausted = True
            else:
                self.node_retry_times = 0

            self._stall_record_round_result(round_result.result.name, round_result_status)

            if round_result.result == OperationRoundResultEnum.WAIT:
                self._log_wait_round(node_name, round_result_status, node_mute)
                continue

            self._finish_wait_streak(node_name, node_mute)

            if retry_in_budget:
                self._log_node_retry(node_name, raw_result, round_result_status)
                continue

            # 成功或者失败的 找下一个节点
            next_node = self._get_next_node(round_result)
            self._log_node_result(
                node_name=node_name,
                raw_result=raw_result,
                final_result=round_result.result,
                status_text=round_result_status,
                next_node=next_node,
                retry_exhausted=retry_exhausted,
                exception_logged=round_had_exception,
                mute=node_mute,
            )

            # 结束后发送节点通知
            send_node_notify(self, round_result, self._current_node, next_node)

            if next_node is None:  # 没有下一个节点了 当前返回什么就是什么
                if round_result.result == OperationRoundResultEnum.SUCCESS:
                    op_result = self.op_success(round_result.status, round_result.data)
                    break
                elif round_result.result == OperationRoundResultEnum.FAIL:
                    op_result = self.op_fail(round_result.status, round_result.data)
                    break
                else:
                    log.error('%s 执行返回结果错误 %s', self.display_name, op_result)
                    op_result = self.op_fail(round_result.status)
                    break
            else:  # 继续下一个节点
                self._previous_round_result = round_result
                self._previous_node = self._current_node
                self._current_node = next_node
                self._reset_status_for_new_node()  # 重置状态
                continue

        self._finish_wait_streak_on_end()
        self.after_operation_done(op_result)
        return op_result

    def _execute_one_round(self) -> OperationRoundResult:
        """执行当前操作节点的一轮。

        Returns:
            OperationRoundResult: 执行当前节点的结果。
        """
        if self._current_node is None:
            return self.round_fail('当前节点为空')

        node_timeout = self._current_node.get_timeout_seconds(self.ctx)
        if (
                node_timeout is not None
                and self._current_node_start_time is not None
                and time.time() - self._current_node_start_time > node_timeout
        ):
            return self.round_fail(Operation.STATUS_TIMEOUT)

        self.node_max_retry_times = self._current_node.node_max_retry_times

        if self._current_node.op_method is not None:
            if self._current_node.screenshot_before_round:
                self.screenshot()
            current_round_result: OperationRoundResult = self._current_node.op_method(self)
        elif self._current_node.op is not None:
            op_result = self._current_node.op.execute()
            current_round_result = self.round_by_op_result(op_result,
                                                           retry_on_fail=self._current_node.retry_on_op_fail,
                                                           wait=self._current_node.wait_after_op)
        else:
            return self.round_fail('节点处理函数和指令都没有设置')

        # 自动保存启用了 save_status 的节点状态
        if self._current_node.save_status and current_round_result.result in (
            OperationRoundResultEnum.SUCCESS, OperationRoundResultEnum.FAIL
        ):
            self.node_status[self._current_node.cn] = NodeStateProxy(self._current_node, current_round_result)

        return current_round_result

    def _get_next_node(self, current_round_result: OperationRoundResult):
        """根据当前轮结果找到下一个节点。

        Args:
            current_round_result: 当前轮执行的结果。

        Returns:
            OperationNode or None: 要执行的下一个节点，如果没有下一个节点则为None。
        """
        if self._current_node is None:
            return None
        edges = self._node_edges_map.get(self._current_node.cn)
        if edges is None or len(edges) == 0:  # 没有下一个节点了
            return None

        next_node_id: str | None = None
        final_next_node_id: str | None = None  # 兜底指令
        for edge in edges:
            if edge.success != (current_round_result.result == OperationRoundResultEnum.SUCCESS):
                continue

            if edge.ignore_status:
                final_next_node_id = edge.node_to.cn

            if edge.status is None and current_round_result.status is None:
                next_node_id = edge.node_to.cn
                break
            elif edge.status is None or current_round_result.status is None:
                continue
            elif edge.status == current_round_result.status:
                next_node_id = edge.node_to.cn
                break

        if next_node_id is not None:
            return self._node_map[next_node_id]
        elif final_next_node_id is not None:
            return self._node_map[final_next_node_id]
        else:
            return None

    def _reset_status_for_new_node(self) -> None:
        """进入新节点时重置状态。

        此方法为下一个节点执行初始化节点特定状态。
        """
        self.node_retry_times = 0  # 每个节点都可以重试
        self._current_node_start_time = time.time()  # 每个节点单独计算耗时
        self.node_clicked = False  # 重置节点点击
        self._goto_screen_debounce_source = None
        self._goto_screen_debounce_start_time = 0
        self._goto_screen_loading = False
        self._goto_screen_loading_start_time = 0

    def _reset_wait_streak(self) -> None:
        """清空连续等待统计。"""
        self._wait_streak_rounds = 0
        self._wait_streak_start_time = 0
        self._wait_streak_status = ''
        self._wait_streak_last_summary_time = 0

    def _node_elapsed_seconds(self) -> float:
        """当前节点已耗时（秒），_current_node_start_time 已按暂停时长修正。"""
        if self._current_node_start_time is None:
            return 0.0
        return max(0.0, time.time() - self._current_node_start_time)

    def _log_wait_round(self, node_name: str, status_text: str, mute: bool) -> None:
        """等待合并：逐轮记录已进 DEBUG，这里只保留初次与进展摘要。"""
        now = time.time()
        if self._wait_streak_rounds == 0:
            self._wait_streak_rounds = 1
            self._wait_streak_start_time = now
            self._wait_streak_last_summary_time = now
            self._wait_streak_status = status_text
            if not mute:
                log.info('%s 节点 %s 开始等待 原因=%s', self.display_name, node_name, status_text)
            return
        self._wait_streak_rounds += 1
        self._wait_streak_status = status_text
        if mute or now - self._wait_streak_last_summary_time < Operation.WAIT_SUMMARY_INTERVAL_SECONDS:
            return
        self._wait_streak_last_summary_time = now
        log.info(
            '%s 节点 %s 仍在等待 原因=%s 已等待 %d 轮 耗时=%.1fs',
            self.display_name, node_name, status_text,
            self._wait_streak_rounds, now - self._wait_streak_start_time,
        )

    def _finish_wait_streak(self, node_name: str, mute: bool) -> None:
        """输出等待结束摘要并清空连续等待统计。"""
        if self._wait_streak_rounds == 0:
            return
        rounds = self._wait_streak_rounds
        elapsed = time.time() - self._wait_streak_start_time
        status_text = self._wait_streak_status
        self._reset_wait_streak()
        if mute:
            return
        log.info(
            '%s 节点 %s 等待结束 共 %d 轮 耗时=%.1fs 最后原因=%s',
            self.display_name, node_name, rounds, elapsed, status_text,
        )

    def _finish_wait_streak_on_end(self) -> None:
        """操作结束时补一条等待结束摘要，避免等待中的操作被停止后看不到收尾。"""
        node = self._current_node
        node_name = 'none' if node is None else node.cn
        mute = node is not None and node.mute
        self._finish_wait_streak(node_name, mute)

    def _log_node_retry(self, node_name: str, raw_result: OperationRoundResultEnum, status_text: str) -> None:
        """重试预算内留在当前节点：记录原始结果、重试决定、原因、去向与耗时。"""
        log.debug(
            '%s 节点 %s 重试决定 原始结果=%s 最终结果=重试 原因=%s 去向=留在节点 %s 耗时=%.1fs 重试次数=%d/%d',
            self.display_name, node_name, raw_result.name,
            status_text, node_name, self._node_elapsed_seconds(),
            self.node_retry_times, self.node_max_retry_times,
        )

    def _log_node_result(
        self,
        node_name: str,
        raw_result: OperationRoundResultEnum,
        final_result: OperationRoundResultEnum,
        status_text: str,
        next_node: OperationNode | None,
        retry_exhausted: bool,
        mute: bool,
        exception_logged: bool = False,
    ) -> None:
        """节点最终结果记录：重试预算与下一节点都确定后，一次写清原始结果、最终结果、原因、去向与耗时。"""
        dest = '结束' if next_node is None else next_node.cn
        exhausted_text = '（重试耗尽）' if retry_exhausted else ''
        message = '%s 节点 %s 完成 原始结果=%s 最终结果=%s%s 原因=%s 去向=%s 耗时=%.1fs'
        args = (
            self.display_name,
            node_name,
            raw_result.name,
            final_result.name,
            exhausted_text,
            status_text,
            dest,
            self._node_elapsed_seconds(),
        )
        if final_result == OperationRoundResultEnum.SUCCESS:
            # 静默节点只省略 INFO 展示；失败与重试耗尽仍按 ERROR 上报，不被静默屏蔽
            if mute:
                log.debug(message, *args)
            else:
                log.info(message, *args)
        elif retry_exhausted:
            # Application 继承 Operation，延迟导入避免循环依赖。
            from one_dragon.base.operation.application_base import Application

            if not isinstance(self, Application):
                mark_child_retry_exhausted()
            if exception_logged:
                # 同一轮异常已按 ERROR 留证，这里只记重试耗尽，避免同一事件生成第二条故障记录
                log.warning(message, *args)
            else:
                log.error(message, *args, extra={'fault_node': node_name})
        else:
            log.info(message, *args)

    def _stall_begin_round(self) -> None:
        session = self._stall_session
        if session is None:
            return
        node = self._current_node
        node_name = 'none' if node is None else node.cn
        timeout_seconds = None if node is None else node.timeout_seconds
        session.begin_round(node_name, timeout_seconds)

    def _stall_record_round_result(self, result_name: str, status_text: str) -> None:
        session = self._stall_session
        if session is None:
            return
        session.record_round_result(result_name, status_text)

    def _stall_record_expected_wait(self, seconds: float) -> None:
        session = self._stall_session
        if session is None:
            return
        session.record_expected_wait(seconds)

    def _stall_record_pause(self) -> None:
        session = self._stall_session
        if session is None:
            return
        session.record_pause()

    def _stall_record_resume(self) -> None:
        session = self._stall_session
        if session is None:
            return
        session.record_resume()

    def notify_progress(self) -> None:
        """业务进度信号。

        节点在合法长循环（如逐项领取）中完成一项实际推进后调用，避免循环判据把重复节点误判为卡死。
        """
        session = self._stall_session
        if session is None:
            return
        session.mark_progress()

    def _on_pause(self, e=None):
        """操作暂停时触发的回调。

        注意：由于暂停触发时操作可能仍在执行，
        _execute_one_round会检查暂停状态并再次触发on_pause
        以确保暂停回调正确生效。
        子类应确保多次触发不会造成问题。

        Args:
            e: 事件参数（可选）。
        """
        if self.ctx.run_context.is_context_running:
            return
        self.current_pause_time = 0
        self.pause_start_time = time.time()
        self._stall_record_pause()
        self.handle_pause()

    def handle_pause(self) -> None:
        """处理暂停处理。

        此方法应由子类实现以进行自定义暂停处理。
        """
        pass

    def _on_resume(self, e=None):
        """操作恢复时触发的回调。

        Args:
            e: 事件参数（可选）。
        """
        if not self.ctx.run_context.is_context_running:
            return
        self.current_pause_time = time.time() - self.pause_start_time
        self.pause_total_time += self.current_pause_time
        self._current_node_start_time += self.current_pause_time
        self._stall_record_resume()
        self.handle_resume()

    def handle_resume(self) -> None:
        """处理恢复处理。

        此方法应由子类实现以进行自定义恢复处理。
        """
        pass

    @property
    def operation_usage_time(self) -> float:
        """获取操作执行时间（不包括暂停时间）。

        Returns:
            float: 实际执行时间（秒）。
        """
        return time.time() - self.operation_start_time - self.pause_total_time

    def screenshot(self):
        """保留业务识别所需的当前画面，故障截图由日志入口独立获取。"""
        self.last_screenshot_time, self.last_screenshot = self.ctx.controller.screenshot()
        return self.last_screenshot

    def save_screenshot(self, prefix: str | None = None) -> str:
        """保存最后一张截图并对UID进行遮罩。

        Args:
            prefix: 文件名的可选前缀。默认为类名。

        Returns:
            str: 保存截图的文件路径。
        """
        if self.last_screenshot is None:
            return ''
        if prefix is None:
            prefix = self.__class__.__name__
        return debug_utils.save_debug_image(self.last_screenshot, prefix=prefix)

    @cached_property
    def display_name(self) -> str:
        """获取此操作的显示名称。

        Returns:
            str: 格式化的显示名称。
        """
        return f'指令[ {self.op_name} ]'

    def _is_active_stop(self, result: OperationResult) -> bool:
        """主动停止不算错误：上下文已停止或结果为人工结束。"""
        if getattr(self.ctx.run_context, 'is_context_stop', False):
            return True
        return getattr(result, 'status', None) == '人工结束'

    def after_operation_done(self, result: OperationResult):
        """处理操作完成后的处理。

        Args:
            result: 最终操作结果。
        """
        self.ctx.unlisten_all_event(self)
        if result.success:
            log.info('%s 执行成功 返回状态 %s', self.display_name, coalesce_gt(result.status, '成功', model='ui'))
            level = "INFO"
        elif self._is_active_stop(result):
            # 主动停止不是错误，不按 ERROR 留证
            log.info('%s 已停止 返回状态 %s', self.display_name, coalesce_gt(result.status, '停止', model='ui'))
            level = "INFO"
        else:
            # 子操作或节点已留证时，失败向上传播只记日志，避免重复截取同一现场。
            fault_id = current_fault_id()
            log.error(
                '%s 执行失败 返回状态 %s', self.display_name, coalesce_gt(result.status, '失败', model='ui'),
                extra={
                    'fault_summary': bool(fault_id and fault_id != self._fault_before_round),
                    'fault_node': self._current_node.cn if self._current_node else '',
                },
            )
            level = "ERROR"
        self._emit_debug_timeline(
            category="operation",
            title=self.display_name,
            detail=f"完成: {coalesce_gt(result.status, '成功' if result.success else '失败', model='ui')}",
            level=level,
        )

        if self.op_callback is not None:
            self.op_callback(result)

    def _emit_debug_round_trace(self, from_node_name: str, node_name: str, status_text: str) -> None:
        arrow = f"{from_node_name} -> {node_name}" if from_node_name != "none" else node_name
        self._emit_debug_timeline(
            category="node",
            title=self.display_name,
            detail=f"{arrow} => {status_text}",
            level="INFO",
        )
        self._emit_debug_decision(
            source="operation",
            trigger=from_node_name,
            expression=node_name,
            operation=self.op_name,
            status=status_text,
        )

    def _get_enabled_debug_bus(self) -> DebugTraceBus | None:
        """获取已启用的调试总线，不存在或未启用时返回 None。"""
        bus = getattr(self.ctx, "debug_trace_bus", None)
        if bus is None or not bus.enabled:
            return None
        return bus

    def _emit_debug_decision(
        self,
        source: str,
        trigger: str,
        expression: str,
        operation: str,
        status: str,
    ) -> None:
        bus = self._get_enabled_debug_bus()
        if bus is None:
            return
        bus.add_decision(
            DecisionTraceItem(
                source=source,
                trigger=str(trigger or "-"),
                expression=str(expression or "-"),
                operation=str(operation or "-"),
                status=str(status or "-"),
            )
        )

    def _emit_debug_timeline(
        self,
        category: str,
        title: str,
        detail: str,
        level: str,
    ) -> None:
        bus = self._get_enabled_debug_bus()
        if bus is None:
            return
        bus.add_timeline(
            TimelineTraceItem(
                category=category,
                title=str(title or "-"),
                detail=str(detail or "-"),
                level=level,
            )
        )

    def _emit_debug_round_perf(self, elapsed_ms: float) -> None:
        bus = self._get_enabled_debug_bus()
        if bus is None:
            return
        bus.add_perf(
            PerfTraceItem(
                metric="operations",
                value=float(elapsed_ms),
                unit="ms",
                meta={"operation": self.op_name},
            )
        )

    def round_success(self, status: str | None = None, data: Any = None,
                      wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建成功的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的成功结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.SUCCESS, status=status, data=data)

    def round_wait(self, status: str | None = None, data: Any = None,
                   wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建等待的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的等待结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.WAIT, status=status, data=data)

    def round_retry(self, status: str | None = None, data: Any = None,
                    wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建重试的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的重试结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.RETRY, status=status, data=data)

    def round_fail(self, status: str | None = None, data: Any = None,
                   wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """创建失败的轮次结果。

        Args:
            status: 可选状态消息。默认为None。
            data: 可选返回数据。默认为None。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 具有指定参数的失败结果。
        """
        self._after_round_wait(wait=wait, wait_round_time=wait_round_time)
        return OperationRoundResult(result=OperationRoundResultEnum.FAIL, status=status, data=data)

    def _after_round_wait(self, wait: float | None = None, wait_round_time: float | None = None):
        """每轮操作后的等待。

        Args:
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。
        """
        wait_seconds = 0.0
        if wait is not None and wait > 0:
            wait_seconds = wait
        elif wait_round_time is not None and wait_round_time > 0:
            to_wait = wait_round_time - (time.time() - self.round_start_time)
            if to_wait > 0:
                wait_seconds = to_wait
        if wait_seconds <= 0:
            return
        # 主动等待先登记再睡，监视线程据此把这段等待排除在阻塞判定之外
        self._stall_record_expected_wait(wait_seconds)
        time.sleep(wait_seconds)

    def round_by_op_result(self, op_result: OperationResult, status: str | None = None, retry_on_fail: bool = False,
                           wait: float | None = None, wait_round_time: float | None = None) -> OperationRoundResult:
        """根据操作结果获取当前轮次结果。

        Args:
            op_result: 要转换的操作结果。
            status: 可选的状态覆盖值。如果提供，则优先使用此值代替 op_result.status。默认为None。
            retry_on_fail: 失败时是否重试。默认为False。
            wait: 等待时间（秒）。默认为None。
            wait_round_time: 等待直到轮次时间达到此值，如果设置了wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 转换后的轮次结果。
        """
        # 使用提供的 status 覆盖 op_result.status
        status = status if status is not None else op_result.status

        if op_result.success:
            return self.round_success(status=status, data=op_result.data, wait=wait,
                                      wait_round_time=wait_round_time)
        elif retry_on_fail:
            return self.round_retry(status=status, data=op_result.data, wait=wait,
                                    wait_round_time=wait_round_time)
        else:
            return self.round_fail(status=status, data=op_result.data, wait=wait,
                                   wait_round_time=wait_round_time)

    def round_by_find_and_click_area(
        self,
        screen: MatLike | None = None,
        screen_name: str | None = None,
        area_name: str | None = None,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        until_find_all: list[tuple[str, str]] = None,
        until_not_find_all: list[tuple[str, str]] = None,
        crop_first: bool = True,
        center_x: bool = False,
    ) -> OperationRoundResult:
        """在屏幕上查找并点击目标区域。

        Args:
            screen: 截图图像。默认为None（将截取新截图）。
            screen_name: 屏幕名称。默认为None。
            area_name: 区域名称。默认为None。
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            until_find_all: 点击直到找到所有目标 [(屏幕, 区域)]。默认为None。
            until_not_find_all: 点击直到未找到所有目标 [(屏幕, 区域)]。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别
            center_x: 模板区域点击时是否固定使用游戏中心点的 x 坐标

        Returns:
            OperationRoundResult: 点击结果。
        """
        if screen is None:
            screen = self.last_screenshot

        if screen_name is None or area_name is None:
            return self.round_fail('未指定画面区域')

        if until_find_all is not None and self.node_clicked:
            all_found: bool = True
            for (until_screen_name, until_area_name) in until_find_all:
                result = screen_utils.find_area(
                    ctx=self.ctx,
                    screen=screen,
                    screen_name=until_screen_name,
                    area_name=until_area_name,
                    crop_first=crop_first,
                )
                if result != FindAreaResultEnum.TRUE:
                    all_found = False
                    break

            if all_found:
                return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)

        if until_not_find_all is not None and self.node_clicked:
            any_found: bool = False
            for (until_screen_name, until_area_name) in until_not_find_all:
                result = screen_utils.find_area(
                    ctx=self.ctx,
                    screen=screen,
                    screen_name=until_screen_name,
                    area_name=until_area_name,
                    crop_first=crop_first,
                )
                if result == FindAreaResultEnum.TRUE:
                    any_found = True
                    break

            if not any_found:
                return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)

        time.sleep(pre_delay)
        click = screen_utils.find_and_click_area(
            ctx=self.ctx,
            screen=screen,
            screen_name=screen_name,
            area_name=area_name,
            crop_first=crop_first,
            center_x=center_x,
        )
        if click == OcrClickResultEnum.OCR_CLICK_SUCCESS:
            self.node_clicked = True
            self.update_screen_after_operation(screen_name, area_name)
            if until_find_all is None and until_not_find_all is None:
                return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
            else:
                return self.round_wait(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        elif click == OcrClickResultEnum.OCR_CLICK_NOT_FOUND:
            return self.round_retry(status=f'未找到 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)
        elif click == OcrClickResultEnum.OCR_CLICK_FAIL:
            return self.round_retry(status=f'点击失败 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)
        elif click == OcrClickResultEnum.AREA_NO_CONFIG:
            return self.round_fail(status=f'区域未配置 {area_name}')
        else:
            return self.round_retry(status='未知状态', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_find_area(
        self,
        screen: MatLike,
        screen_name: str,
        area_name: str,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """
        检查是否能在屏幕上找到目标区域。

        Args:
            screen: 截图图像。
            screen_name: 屏幕名称。
            area_name: 区域名称。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别

        Returns:
            OperationRoundResult: 匹配结果。
        """
        result = screen_utils.find_area(
            ctx=self.ctx,
            screen=screen,
            screen_name=screen_name,
            area_name=area_name,
            crop_first=crop_first,
        )
        if result == FindAreaResultEnum.AREA_NO_CONFIG:
            return self.round_fail(status=f'区域未配置 {area_name}')
        elif result == FindAreaResultEnum.TRUE:
            return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(status=f'未找到 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_find_area_binary(
        self,
        screen: MatLike,
        screen_name: str,
        area_name: str,
        binary_threshold: int = 127,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """
        使用二值化图像检查是否能在屏幕上找到目标区域。

        Args:
            screen: 截图图像。
            screen_name: 屏幕名称。
            area_name: 区域名称。
            binary_threshold: 二值化阈值，默认为127。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行识别

        Returns:
            OperationRoundResult: 匹配结果。
        """
        result = screen_utils.find_area_binary(
            ctx=self.ctx,
            screen=screen,
            screen_name=screen_name,
            area_name=area_name,
            binary_threshold=binary_threshold,
            crop_first=crop_first,
        )
        if result == FindAreaResultEnum.AREA_NO_CONFIG:
            return self.round_fail(status=f'区域未配置 {area_name}')
        elif result == FindAreaResultEnum.TRUE:
            return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(status=f'未找到 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)

    def scroll_area(
            self,
            screen_name: str | None = None,
            area_name: str | None = None,
            direction: str = 'down',
            start_ratio: float = 0.9,
            end_ratio: float = 0.1,
    ) -> None:
        """在指定区域内滚动屏幕。

        Args:
            screen_name: 屏幕名称。默认为None。
            area_name: 区域名称。默认为None。
            direction: 滚动方向，'down' 表示往下滚（从下往上滑），'up' 表示往上滚（从上往下滑）
            start_ratio: 起始位置比例（距顶部的比例）。默认0.9，即区域底部10%处
            end_ratio: 结束位置比例（距顶部的比例）。默认0.1，即区域顶部10%处
        """
        if screen_name is None or area_name is None:
            return

        area = self.ctx.screen_loader.get_area(screen_name, area_name)
        if area is None:
            return

        screen_utils.scroll_area(self.ctx, area, direction, start_ratio, end_ratio)

    def round_by_click_area(
            self, screen_name: str, area_name: str, click_left_top: bool = False,
            pre_delay: float = 0.0,
            success_wait: float | None = None, success_wait_round: float | None = None,
            retry_wait: float | None = None, retry_wait_round: float | None = None
    ) -> OperationRoundResult:
        """点击特定区域。

        Args:
            screen_name: 屏幕名称。
            area_name: 区域名称。
            click_left_top: 是否点击左上角。默认为False。
            pre_delay: 点击前等待时间（秒）。默认为0.0秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。

        Returns:
            OperationRoundResult: 点击结果。
        """
        area = self.ctx.screen_loader.get_area(screen_name, area_name)
        if area is None:
            return self.round_fail(status=f'区域未配置 {area_name}')

        to_click = area.left_top if click_left_top else area.center
        time.sleep(pre_delay)
        click = self.ctx.controller.click(pos=to_click, pc_alt=area.pc_alt, gamepad_key=area.gamepad_key)
        if click:
            self.update_screen_after_operation(screen_name, area_name)
            return self.round_success(status=area_name, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(status=f'点击失败 {area_name}', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr_and_click(
        self,
        screen: np.ndarray,
        target_cn: str,
        area: ScreenArea | None = None,
        lcs_percent: float = 0.5,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
        offset: Point | None = None,
        crop_first: bool = True,
        remove_whitespace: bool = False,
    ) -> OperationRoundResult:
        """使用OCR在区域内查找目标文本并点击。

        Args:
            screen: 游戏截图。
            target_cn: 要查找的目标文本。
            area: 要搜索的目标区域。默认为None（搜索整个屏幕）。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别
            lcs_percent: 文本匹配阈值。默认为0.5。
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。
            offset: 点击位置的偏移量。默认为None。
            remove_whitespace: 文本匹配前是否清洗空白字符。默认为False。

        Returns:
            OperationRoundResult: 点击结果。
        """
        if color_range is None and area is not None:
            color_range = area.color_range
        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(
            image=screen,
            rect=area.rect if area is not None else None,
            color_range=color_range,
            crop_first=crop_first,
        )
        if remove_whitespace:
            # 移除空白字符，提升文本匹配兼容性
            target_cn = str_utils.remove_whitespace(target_cn)
            # 清理OCR结果字典的键：移除所有键中的空白字符
            # 若清理后出现重复键，后遍历到的键值对会覆盖先遍历到的
            ocr_result_map = {
                str_utils.remove_whitespace(key): val
                for key, val in ocr_result_map.items()
            }

        to_click: Point | None = None
        ocr_result_list: list[str] = []
        mrl_list: list[MatchResultList] = []

        for ocr_result, mrl in ocr_result_map.items():
            if mrl.max is None:
                continue
            ocr_result_list.append(ocr_result)
            mrl_list.append(mrl)

        results = difflib.get_close_matches(gt(target_cn, 'game'), ocr_result_list, n=1)
        if results is None or len(results) == 0:
            return self.round_retry(f'找不到 {target_cn}', wait=retry_wait, wait_round_time=retry_wait_round)

        for result in results:
            idx: int = ocr_result_list.index(result)
            ocr_result = ocr_result_list[idx]
            mrl = mrl_list[idx]
            if str_utils.find_by_lcs(gt(target_cn, 'game'), ocr_result, percent=lcs_percent):
                to_click = mrl.max.center
                break

        if to_click is None:
            return self.round_retry(f'找不到 {target_cn}', wait=retry_wait, wait_round_time=retry_wait_round)

        if offset is not None:
            to_click = to_click + offset

        time.sleep(pre_delay)
        click = self.ctx.controller.click(to_click)
        if click:
            return self.round_success(target_cn, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(f'点击 {target_cn} 失败', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr_and_click_by_priority(
        self,
        target_cn_list: list[str],
        screen: MatLike | None = None,
        ignore_cn_list: list[str] | None = None,
        area: ScreenArea | None = None,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
        offset: Point | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """使用OCR按优先级在区域内查找文本并点击。

        Args:
            screen: 游戏截图。
            target_cn_list: 按优先级排序的目标文本列表。
            ignore_cn_list: 要忽略的文本列表。目标列表中的某些元素仅用于防止匹配错误，例如["领取", "已领取"]可以防止"已领取*1"匹配到"领取"，而"已领取"不需要实际匹配。默认为None。
            area: 要搜索的目标区域。默认为None。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。
            offset: 点击位置的偏移量。默认为None。

        Returns:
            OperationRoundResult: 点击结果。
        """
        if screen is None:
            screen = self.last_screenshot

        if color_range is None and area is not None:
            color_range = area.color_range
        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(
            image=screen,
            rect=area.rect if area is not None else None,
            color_range=color_range,
            crop_first=crop_first,
        )

        match_word, match_word_mrl = ocr_utils.match_word_list_by_priority(
            ocr_result_map,
            target_cn_list,
            ignore_list=ignore_cn_list
        )
        if match_word is not None and match_word_mrl is not None and match_word_mrl.max is not None:
            to_click = match_word_mrl.max.center

            if offset is not None:
                to_click = to_click + offset

            time.sleep(pre_delay)
            self.ctx.controller.click(to_click)
            return self.round_success(status=match_word, wait=success_wait, wait_round_time=success_wait_round)

        return self.round_retry(status='未匹配到目标文本', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr_and_click_with_action(
        self,
        target_action_list: list[tuple[str, OperationRoundResultEnum]],
        screen: MatLike | None = None,
        area: ScreenArea | None = None,
        pre_delay: float = 0.3,
        success_wait: float | None = None,
        success_wait_round: float | None = None,
        wait_wait: float | None = None,
        wait_wait_round: float | None = None,
        retry_wait: float | None = None,
        retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
        offset: Point | None = None,
        crop_first: bool = True,
    ) -> OperationRoundResult:
        """使用OCR按优先级查找文本并点击，支持为不同目标指定不同的返回动作。

        Args:
            target_action_list: 目标文本和动作的元组列表。列表顺序决定优先级。
                每个元组为 (目标文本, OperationRoundResultEnum)。
                支持的动作: SUCCESS（进入下一节点）、WAIT（继续当前节点）、RETRY（重试）。
                示例: [('出战', OperationRoundResultEnum.SUCCESS), ('下一步', OperationRoundResultEnum.WAIT)]
            screen: 游戏截图。默认为None（使用 last_screenshot）。
            area: 要搜索的目标区域。默认为None（搜索整个屏幕）。
            crop_first: 在传入区域时 是否先裁剪再进行文本识别。默认为True。
            pre_delay: 点击前等待时间（秒）。默认为0.3秒。
            success_wait: 匹配到 SUCCESS 动作后等待时间（秒）。默认为None。
            success_wait_round: 匹配到 SUCCESS 动作后等待直到轮次时间达到此值。默认为None。
            wait_wait: 匹配到 WAIT 动作后等待时间（秒）。默认为None。
            wait_wait_round: 匹配到 WAIT 动作后等待直到轮次时间达到此值。默认为None。
            retry_wait: 未匹配到任何目标时等待时间（秒）。默认为None。
            retry_wait_round: 未匹配到任何目标时等待直到轮次时间达到此值。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。
            offset: 点击位置的偏移量。默认为None。

        Returns:
            OperationRoundResult: 根据匹配目标返回对应的结果类型。
        """
        if screen is None:
            screen = self.last_screenshot

        if color_range is None and area is not None:
            color_range = area.color_range

        ocr_result_map = self.ctx.ocr_service.get_ocr_result_map(
            image=screen,
            rect=area.rect if area is not None else None,
            color_range=color_range,
            crop_first=crop_first,
        )

        # 从元组列表构建目标列表和动作映射
        target_cn_list = [target for target, _ in target_action_list]
        action_map = dict(target_action_list)

        match_word, match_word_mrl = ocr_utils.match_word_list_by_priority(
            ocr_result_map,
            target_cn_list,
        )

        if match_word is not None and match_word_mrl is not None and match_word_mrl.max is not None:
            to_click = match_word_mrl.max.center
            if offset is not None:
                to_click = to_click + offset

            time.sleep(pre_delay)
            self.ctx.controller.click(to_click)

            action = action_map.get(match_word, OperationRoundResultEnum.SUCCESS)
            if action == OperationRoundResultEnum.WAIT:
                return self.round_wait(status=match_word, wait=wait_wait, wait_round_time=wait_wait_round)
            elif action == OperationRoundResultEnum.RETRY:
                return self.round_retry(status=match_word, wait=retry_wait, wait_round_time=retry_wait_round)
            else:  # SUCCESS
                return self.round_success(status=match_word, wait=success_wait, wait_round_time=success_wait_round)

        return self.round_retry(status='未匹配到目标文本', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_ocr(
        self,
        screen: np.ndarray,
        target_cn: str,
        area: ScreenArea | None = None,
        lcs_percent: float = 0.5,
        success_wait: float | None = None, success_wait_round: float | None = None,
        retry_wait: float | None = None, retry_wait_round: float | None = None,
        color_range: list[list[int]] | None = None,
    ) -> OperationRoundResult:
        """使用OCR在区域内查找目标文本。

        Args:
            screen: 游戏截图。
            target_cn: 要查找的目标文本。
            area: 要搜索的目标区域。默认为None。
            lcs_percent: 文本匹配阈值。默认为0.5。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待直到轮次时间达到此值，如果设置了success_wait则忽略。默认为None。
            retry_wait: 失败后等待时间（秒）。默认为None。
            retry_wait_round: 失败后等待直到轮次时间达到此值，如果设置了retry_wait则忽略。默认为None。
            color_range: 文本匹配的颜色范围。默认为None。

        Returns:
            OperationRoundResult: 匹配结果。
        """
        if screen_utils.find_by_ocr(self.ctx, screen, target_cn,
                                    lcs_percent=lcs_percent,
                                    area=area, color_range=color_range):
            return self.round_success(target_cn, wait=success_wait, wait_round_time=success_wait_round)
        else:
            return self.round_retry(f'找不到 {target_cn}', wait=retry_wait, wait_round_time=retry_wait_round)

    def round_by_goto_screen(self, screen: np.ndarray | None = None, screen_name: str | None = None,
                             success_wait: float | None = None, success_wait_round: float | None = None,
                             retry_wait: float | None = 1, retry_wait_round: float | None = None,
                             screen_switch_debounce: float = 0) -> OperationRoundResult:
        """从当前屏幕导航到目标屏幕。

        Args:
            screen: 游戏截图。默认为None（将截取新截图）。
            screen_name: 目标屏幕名称。默认为None。
            success_wait: 成功后等待时间（秒）。默认为None。
            success_wait_round: 成功后等待时间减去当前轮执行时间。默认为None。
            retry_wait: 不成功时等待时间（秒）。默认为1。
            retry_wait_round: 不成功时等待时间减去当前轮执行时间。默认为None。
            screen_switch_debounce: 点击切换按钮后的防抖时间（秒）。默认为0。

        Returns:
            OperationRoundResult: 导航结果。
        """
        if screen is None:
            screen = self.last_screenshot

        debounce_source = self._goto_screen_debounce_source
        if screen_switch_debounce <= 0:
            self._goto_screen_debounce_source = None
            self._goto_screen_debounce_start_time = 0
            self._goto_screen_loading = False
            self._goto_screen_loading_start_time = 0
        elif debounce_source is not None and not self._goto_screen_loading:
            source_screen_visible = screen_utils.is_target_screen(
                self.ctx,
                screen,
                screen_name=debounce_source,
            )
            now = time.time()
            in_debounce = now - self._goto_screen_debounce_start_time < screen_switch_debounce
            if in_debounce and source_screen_visible:
                return self.round_wait('等待画面切换', wait=retry_wait, wait_round_time=retry_wait_round)
            if source_screen_visible:
                self._goto_screen_debounce_source = None
                self._goto_screen_debounce_start_time = 0
            else:
                self._goto_screen_loading = True
                self._goto_screen_loading_start_time = now

        current_screen_name = screen_utils.get_match_screen_name(self.ctx, screen)
        self.ctx.screen_loader.update_current_screen_name(current_screen_name)
        if current_screen_name is None:
            if self._goto_screen_loading:
                loading_time = time.time() - self._goto_screen_loading_start_time
                if loading_time < screen_switch_debounce:
                    return self.round_wait(Operation.STATUS_SCREEN_UNKNOWN, wait=retry_wait,
                                           wait_round_time=retry_wait_round)
                self._goto_screen_debounce_source = None
                self._goto_screen_debounce_start_time = 0
                self._goto_screen_loading = False
                self._goto_screen_loading_start_time = 0
            return self.round_retry(Operation.STATUS_SCREEN_UNKNOWN, wait=retry_wait, wait_round_time=retry_wait_round)
        if self._goto_screen_loading:
            in_debounce = time.time() - self._goto_screen_debounce_start_time < screen_switch_debounce
            if current_screen_name == self._goto_screen_debounce_source and in_debounce:
                self._goto_screen_loading = False
                self._goto_screen_loading_start_time = 0
                return self.round_wait('等待画面切换', wait=retry_wait, wait_round_time=retry_wait_round)
        self._goto_screen_debounce_source = None
        self._goto_screen_debounce_start_time = 0
        self._goto_screen_loading = False
        self._goto_screen_loading_start_time = 0
        log.debug(f'当前识别画面 {current_screen_name}')
        if current_screen_name == screen_name:
            return self.round_success(current_screen_name, wait=success_wait, wait_round_time=success_wait_round)

        route = self.ctx.screen_loader.get_screen_route(current_screen_name, screen_name)
        if route is None or not route.can_go:
            return self.round_fail(f'无法从 {current_screen_name} 前往 {screen_name}')

        result = self.round_by_find_and_click_area(screen, current_screen_name, route.node_list[0].from_area)
        if result.is_success:
            if screen_switch_debounce > 0:
                self._goto_screen_debounce_source = current_screen_name
                self._goto_screen_debounce_start_time = time.time()
            self.ctx.screen_loader.update_current_screen_name(route.node_list[0].to_screen)
            return self.round_wait(result.status, wait=retry_wait, wait_round_time=retry_wait_round)
        else:
            return self.round_retry(result.status, wait=retry_wait, wait_round_time=retry_wait_round)

    def update_screen_after_operation(self, screen_name: str, area_name: str) -> None:
        """点击某个区域后尝试更新当前画面。

        Args:
            screen_name: 屏幕名称。
            area_name: 区域名称。
        """
        area = self.ctx.screen_loader.get_area(screen_name, area_name)
        if area.goto_list is not None and len(area.goto_list) > 0:
            self.ctx.screen_loader.update_current_screen_name(area.goto_list[0])

    def check_and_update_current_screen(
        self,
        screen: np.ndarray | None = None,
        screen_name_list: list[str] | None = None,
        crop_first: bool = True,
    ) -> str:
        """
        识别当前画面的名称并保存起来。

        Args:
            screen: 游戏截图。默认为None。
            screen_name_list: 传入时只判断这里的画面。默认为None。
            crop_first: 是否先裁剪再进行文本识别

        Returns:
            str: 画面名称。
        """
        if screen is None:
            screen = self.last_screenshot
        current_screen_name = screen_utils.get_match_screen_name(
            self.ctx,
            screen,
            screen_name_list=screen_name_list,
            crop_first=crop_first,
        )
        self.ctx.screen_loader.update_current_screen_name(current_screen_name)
        return current_screen_name

    def check_screen_with_can_go(self, screen: np.ndarray, screen_name: str) -> tuple[str, bool]:
        """识别当前画面的名称并判断能否前往目标画面。

        Args:
            screen: 游戏截图。
            screen_name: 目标画面名称。

        Returns:
            tuple[str, bool]: 当前画面名称和能否前往目标画面。
        """
        current_screen_name = self.check_and_update_current_screen(screen)
        route = self.ctx.screen_loader.get_screen_route(current_screen_name, screen_name)
        can_go = current_screen_name == screen_name or (route is not None and route.can_go)
        return current_screen_name, can_go

    def check_current_can_go(self, screen_name: str) -> bool:
        """判断当前画面能否前往目标画面（需要已识别当前画面）。

        Args:
            screen_name: 目标画面名称。

        Returns:
            bool: 能否前往目标画面。
        """
        current_screen_name = self.ctx.screen_loader.current_screen_name
        route = self.ctx.screen_loader.get_screen_route(current_screen_name, screen_name)
        return route is not None and route.can_go

    @property
    def previous_node(self) -> NodeStateProxy:
        """
        获取一个代理对象，用于安全地访问上一个节点的执行状态和结果。

        在节点的执行函数中，可以通过 `self.previous_node` 来获取前一个节点的信息，
        这对于根据上一步的结果来决定当前步骤的行为非常有用。

        Returns:
            NodeStateProxy: 一个包含上一个节点状态和结果的代理对象。

        Example:
            @operation_node(name='处理节点')
            def process_node(self) -> OperationRoundResult:
                # 检查上一个节点是否成功，并且状态是'前置完成'
                if self.previous_node.is_success and self.previous_node.status == '前置完成':
                    print(f'来自节点: {self.previous_node.name}')
                    # 使用上一个节点返回的数据
                    prev_data = self.previous_node.data
                    # ... 进行处理 ...
                return self.round_success()
        """
        return NodeStateProxy(self._previous_node, self._previous_round_result)

    @property
    def current_node(self) -> NodeStateProxy:
        """获取当前执行的节点的代理对象。

        Returns:
            NodeStateProxy: 一个包含当前节点的代理对象。
        """
        return NodeStateProxy(self._current_node)
