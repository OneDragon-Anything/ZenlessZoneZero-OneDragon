"""应用运行卡死监测。

独立于操作线程的监视线程按单调时钟巡检操作线程发布的无锁快照，分别判定线程阻塞、
长 WAIT 与循环无进展，并通过故障记录模块触发与异常相同的归档链。监视器只上报判据，
不停止、不重试、不改变原有游戏控制流程。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from one_dragon.utils.log_utils import log

DEFAULT_POLL_INTERVAL_SECONDS: float = 1.0
"""监视线程巡检间隔（秒）。"""

DEFAULT_HEARTBEAT_TIMEOUT_SECONDS: float = 300.0
"""节点未声明超时时，心跳停止更新的判定阈值（秒）。"""

DEFAULT_WAIT_TIMEOUT_SECONDS: float = 300.0
"""节点未声明超时时，连续 WAIT 的判定阈值（秒）。"""

DEFAULT_LOOP_TIMEOUT_SECONDS: float = 300.0
"""节点未声明超时时，循环无进展的判定阈值（秒）。"""

NODE_TIMEOUT_GRACE_SECONDS: float = 5.0
"""节点自身超时由框架先处理，监控阈值在其上留出的宽限（秒）。"""

LOOP_MAX_PERIOD: int = 6
"""循环判据支持的最长节点周期。"""

LOOP_MIN_REPEAT_COUNT: int = 3
"""同一环形节点序列连续出现的最少次数，避免仅凭偶发重复节点判死。"""

LOOP_HISTORY_LENGTH: int = LOOP_MAX_PERIOD * LOOP_MIN_REPEAT_COUNT
"""保留最长周期达到判定次数所需的完整历史。"""

CATEGORY_THREAD_BLOCKED: str = '线程阻塞'
CATEGORY_LONG_WAIT: str = '长 WAIT'
CATEGORY_LOOP_NO_PROGRESS: str = '循环无进展'


def _current_run_id() -> str | None:
    """读取当前线程绑定的运行标识；故障记录模块不可用或读取失败时返回 None。

    运行标识由故障记录模块用 ContextVar 绑定在应用执行线程上，所以必须在操作线程里
    取值并随快照传给监视线程，监视线程自己取不到。
    """
    try:
        from one_dragon.base.debug import fault_records
    except ImportError:
        return None
    getter = getattr(fault_records, 'current_run_id', None)
    if not callable(getter):
        return None
    try:
        return getter()
    except Exception:
        return None


def _default_stall_reporter(run_id: str, node: str, reason: str) -> bool:
    """调用故障记录模块的卡死上报入口，按 run_id 触发同一归档链。

    返回是否实际登记：运行已结束或已清理时不上报并返回 False，避免日志误报已归档。
    """
    from one_dragon.base.debug import fault_records

    return fault_records.report_stall(run_id, node, reason)


@dataclass(frozen=True, slots=True)
class OperationActivity:
    """单个 Operation 在某一时刻的执行快照。

    写侧由会话经探测通道串行化（暂停/恢复事件可能落在其它线程），读侧只读不可变
    对象引用，不需要加锁。
    """

    operation_name: str
    """操作显示名，用于判据文案。"""

    run_id: str
    """操作线程绑定的运行标识，空串表示当前不在应用运行内。"""

    node: str
    """当前节点名称。"""

    node_timeout_seconds: float | None
    """当前节点声明的超时秒数，节点未声明时为 None。"""

    heartbeat_at: float
    """最近一次轮次开始的心跳时刻（单调时钟）。"""

    expected_wait_until: float
    """主动等待（显式 wait / wait_round_time）的截止时刻（单调时钟），无等待时为 0。"""

    paused: bool
    """操作是否处于暂停状态。"""

    wait_started_at: float | None
    """连续 WAIT 首次开始的时刻（单调时钟），当前非 WAIT 时为 None。"""

    wait_status: str | None
    """最近一轮 WAIT 的状态文本。"""

    wait_rounds: int
    """连续 WAIT 的轮数。"""

    progress_at: float
    """最近一次业务进展的时刻（单调时钟）。进展包含进入新节点、节点返回状态变化与显式声明。"""

    recent_rounds: tuple[tuple[str, str], ...]
    """最近若干轮的 (节点名, 结果|状态文本)，供循环判据使用。"""

    round_count: int
    """已完成的轮次数。"""

    pending_wait_seconds: float = 0.0
    """本轮已登记的显式等待时长，切换操作时一并清零。"""

    session_id: int = 0
    """所属监测会话标识，用于并发写入时定位栈内条目，避免误改其它会话的栈顶。"""


@dataclass(frozen=True, slots=True)
class StallJudgement:
    """一次疑似卡死判定，detail 中写明判据。"""

    category: str
    node: str
    detail: str


class OperationProbe:
    """操作线程与监视线程之间的快照通道。

    写侧用锁串行化多会话写入（暂停/恢复回调可能来自事件总线线程），读侧只读不可变
    快照的整对象引用、不获取该锁：即使操作线程阻塞在任意锁上，监视线程仍能读到快照。
    """

    def __init__(self) -> None:
        self._writer_lock: threading.RLock = threading.RLock()
        self._stack: tuple[OperationActivity, ...] = ()

    @property
    def activity(self) -> OperationActivity | None:
        """当前正在执行的操作快照；嵌套操作取最内层，无操作时为 None。"""
        stack = self._stack
        return stack[-1] if stack else None

    def push(self, activity: OperationActivity, now: float) -> None:
        """压入新操作快照；嵌套子操作接管时刷新父操作心跳并清空其连续 WAIT 基线。"""
        with self._writer_lock:
            stack = self._stack
            if stack:
                parent = self._reset_wait_baseline(
                    stack[-1],
                    heartbeat_at=now,
                    expected_wait_until=0.0,
                )
                stack = stack[:-1] + (parent,)
            self._stack = stack + (activity,)

    def replace_session(self, activity: OperationActivity) -> bool:
        """把指定会话的最新快照写回它在栈内的位置；会话已弹出时忽略并返回 False。"""
        with self._writer_lock:
            stack = self._stack
            for index in range(len(stack) - 1, -1, -1):
                if stack[index].session_id == activity.session_id:
                    self._stack = stack[:index] + (activity,) + stack[index + 1:]
                    return True
            return False

    def pop(self, session_id: int, now: float, progress_at: float) -> None:
        """弹出指定会话的快照；回到父操作时刷新父操作心跳、传递进展并清空连续 WAIT 基线。"""
        with self._writer_lock:
            stack = self._stack
            index = next(
                (i for i in range(len(stack) - 1, -1, -1) if stack[i].session_id == session_id),
                None,
            )
            if index is None:
                return
            stack = stack[:index] + stack[index + 1:]
            if index == len(self._stack) - 1 and stack:
                parent = stack[-1]
                parent = self._reset_wait_baseline(
                    parent,
                    heartbeat_at=max(parent.heartbeat_at, now),
                    expected_wait_until=0.0,
                    progress_at=max(parent.progress_at, progress_at),
                )
                stack = stack[:-1] + (parent,)
            self._stack = stack

    @staticmethod
    def _reset_wait_baseline(
        activity: OperationActivity,
        *,
        heartbeat_at: float,
        expected_wait_until: float,
        progress_at: float | None = None,
    ) -> OperationActivity:
        """切出/切回操作时清掉连续 WAIT 基线，避免把其它操作耗时算成该节点的连续 WAIT。"""
        replacements: dict[str, object] = {
            'heartbeat_at': heartbeat_at,
            'expected_wait_until': expected_wait_until,
            'wait_started_at': None,
            'wait_status': None,
            'wait_rounds': 0,
            'pending_wait_seconds': 0.0,
        }
        if progress_at is not None:
            replacements['progress_at'] = progress_at
        return replace(activity, **replacements)


class OperationStallSession:
    """一次 Operation.execute 的心跳、等待与进展记录器。

    暂停/恢复回调可能由事件总线线程触发，因此所有写入都经探测通道的写锁串行化；
    每次写入整体替换不可变快照，监视线程只读快照引用、不参与该锁。
    """

    def __init__(
        self,
        probe: OperationProbe,
        operation_name: str,
        *,
        run_id: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._probe: OperationProbe = probe
        self._clock: Callable[[], float] = clock
        self._run_id: str = run_id if run_id is not None else (_current_run_id() or '')
        self._session_id: int = id(self)
        self._visited_nodes: set[str] = set()
        self._node_last_status: dict[str, str] = {}
        self._ended: bool = False
        self._owned_monitor: StallMonitor | None = None

        now = clock()
        initial = OperationActivity(
            operation_name=operation_name,
            run_id=self._run_id,
            node='初始化',
            node_timeout_seconds=None,
            heartbeat_at=now,
            expected_wait_until=0.0,
            paused=False,
            wait_started_at=None,
            wait_status=None,
            wait_rounds=0,
            progress_at=now,
            recent_rounds=(),
            round_count=0,
            session_id=self._session_id,
        )
        self._probe.push(initial, now)

    @property
    def _activity(self) -> OperationActivity:
        """写锁内读取栈中最新快照，保留子操作切换时重置的计时和进展。"""
        return next(
            item for item in reversed(self._probe._stack)  # noqa: SLF001
            if item.session_id == self._session_id
        )

    def _publish(self, activity: OperationActivity) -> None:
        """发布会话最新快照；会话已结束后忽略，避免迟到回调把旧快照重新压回栈内。"""
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            self._probe.replace_session(activity)

    def _reset_baselines(self, now: float) -> OperationActivity:
        """暂停恢复或重新布防时重置全部计时基线，避免把排除区间算进阈值。"""
        return replace(
            self._activity,
            paused=False,
            heartbeat_at=now,
            expected_wait_until=0.0,
            wait_started_at=None,
            wait_status=None,
            wait_rounds=0,
            progress_at=now,
            recent_rounds=(),
            pending_wait_seconds=0.0,
        )

    def begin_round(self, node: str, timeout_seconds: float | None, *, paused: bool = False) -> None:
        """记录一轮开始：刷新心跳，并在进入此前未访问的节点时记为业务进展。"""
        if paused:
            self.record_pause()
            return
        now = self._clock()
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            activity = self._activity
            if activity.paused:
                activity = self._reset_baselines(now)
                self._visited_nodes.clear()
                self._node_last_status.clear()
            visited = node not in self._visited_nodes
            if visited:
                self._visited_nodes.add(node)
            self._publish(
                replace(
                    activity,
                    node=node,
                    node_timeout_seconds=timeout_seconds,
                    heartbeat_at=now,
                    expected_wait_until=0.0,
                    paused=False,
                    progress_at=now if visited else activity.progress_at,
                )
            )

    def record_round_result(self, result_name: str, status: str) -> None:
        """记录一轮结果：更新连续 WAIT、业务进展判定与循环判据历史。"""
        now = self._clock()
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            activity = self._activity
            node = activity.node
            progress_at = activity.progress_at
            wait_started_at = activity.wait_started_at
            wait_rounds = activity.wait_rounds
            wait_status = activity.wait_status

            if result_name == 'WAIT':
                if wait_started_at is None:
                    # 首轮 WAIT 之前的显式等待也属于本轮，起点回拨并计入已等待时长
                    wait_started_at = now - activity.pending_wait_seconds
                    wait_rounds = 0
                wait_rounds += 1
                wait_status = status
            else:
                wait_started_at = None
                wait_rounds = 0
                wait_status = None
                last_status = self._node_last_status.get(node)
                if last_status is not None and last_status != status:
                    # 同一节点观察到的状态发生变化，说明情况在推进，计为业务进展
                    progress_at = now
                self._node_last_status[node] = status

            recent = activity.recent_rounds + ((node, f'{result_name}|{status}'),)
            if len(recent) > LOOP_HISTORY_LENGTH:
                recent = recent[-LOOP_HISTORY_LENGTH:]

            self._publish(
                replace(
                    activity,
                    pending_wait_seconds=0.0,
                    wait_started_at=wait_started_at,
                    wait_rounds=wait_rounds,
                    wait_status=wait_status,
                    progress_at=progress_at,
                    recent_rounds=recent,
                    round_count=activity.round_count + 1,
                )
            )

    def record_expected_wait(self, seconds: float) -> None:
        """登记显式等待（主动等待）：先登记再睡，阻塞判定不计入这段等待时间。"""
        if seconds <= 0:
            return
        now = self._clock()
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            activity = self._activity
            self._publish(
                replace(
                    activity,
                    pending_wait_seconds=activity.pending_wait_seconds + seconds,
                    expected_wait_until=max(activity.expected_wait_until, now + seconds),
                )
            )

    def record_pause(self) -> None:
        """记录暂停：暂停期间监视线程不做卡死判定；会话已结束时忽略。"""
        now = self._clock()
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            self._publish(
                replace(
                    self._activity,
                    paused=True,
                    heartbeat_at=now,
                    expected_wait_until=0.0,
                )
            )

    def record_resume(self) -> None:
        """记录恢复：重置全部计时基线；会话已结束时忽略，恢复后重新布防。"""
        now = self._clock()
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            self._publish(self._reset_baselines(now))

    def mark_progress(self) -> None:
        """业务层声明的进展信号，用于合法长循环排除误报；会话已结束时忽略。"""
        now = self._clock()
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            self._publish(replace(self._activity, progress_at=now))

    def end(self) -> None:
        """结束一次操作执行：弹出快照；重复调用无副作用。"""
        with self._probe._writer_lock:  # noqa: SLF001 - 同模块共享写入串行化
            if self._ended:
                return
            self._ended = True
            self._probe.pop(self._session_id, self._clock(), self._activity.progress_at)


def _detect_node_cycle(
    rounds: tuple[tuple[str, str], ...],
) -> tuple[tuple[str, ...], int] | None:
    """从最近轮次中找出连续重复的环形节点序列。

    返回 (循环节点序列, 连续重复次数)；重复次数不足 LOOP_MIN_REPEAT_COUNT 时返回 None。
    只看节点名：仅重复节点不判死，还需调用方叠加无业务进展时长与进度信号。
    """
    names = tuple(node for node, _ in rounds)
    length = len(names)
    max_period = min(LOOP_MAX_PERIOD, length // LOOP_MIN_REPEAT_COUNT)
    for period in range(1, max_period + 1):
        tail = names[-period:]
        repeats = 0
        index = length
        while index >= period and names[index - period:index] == tail:
            repeats += 1
            index -= period
        if repeats >= LOOP_MIN_REPEAT_COUNT:
            return tail, repeats
    return None


class StallMonitor:
    """按单调时钟巡检执行快照的卡死监视器。"""

    def __init__(
        self,
        probe: OperationProbe,
        *,
        clock: Callable[[], float] = time.monotonic,
        run_id_getter: Callable[[], str | None] | None = None,
        stall_reporter: Callable[[str, str, str], None] | None = None,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        heartbeat_timeout: float = DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
        wait_timeout: float = DEFAULT_WAIT_TIMEOUT_SECONDS,
        loop_timeout: float = DEFAULT_LOOP_TIMEOUT_SECONDS,
        node_timeout_grace: float = NODE_TIMEOUT_GRACE_SECONDS,
    ) -> None:
        self._probe: OperationProbe = probe
        self._clock: Callable[[], float] = clock
        self._run_id_getter: Callable[[], str | None] | None = run_id_getter
        self._stall_reporter: Callable[[str, str, str], bool | None] = (
            stall_reporter or _default_stall_reporter
        )
        self._poll_interval: float = poll_interval
        self._heartbeat_timeout: float = heartbeat_timeout
        self._wait_timeout: float = wait_timeout
        self._loop_timeout: float = loop_timeout
        self._node_timeout_grace: float = node_timeout_grace
        self._reported: bool = False
        self._stop_event: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """启动后台监视线程，重复调用无副作用。"""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name='one_dragon_stall_monitor',
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """通知后台监视线程退出并等待收尾。"""
        self._stop_event.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            try:
                self.check_once()
            except Exception:
                log.error('卡死监视巡检异常', exc_info=True)

    def check_once(self) -> StallJudgement | None:
        """巡检一次；返回本次新上报的判定，没有新上报时返回 None。

        后台线程与测试都走这个入口，测试可以直接推进假时钟逐次巡检。
        """
        activity = self._probe.activity
        if activity is None or activity.paused:
            # 无操作或暂停期间不做卡死判定；恢复后由首轮巡检重新布防
            self._reported = False
            return None
        now = self._clock()
        judgement = self._detect(activity, now)
        if judgement is None:
            # 卡死条件已消失（恢复进展或切换节点），下一次卡死可以重新上报
            self._reported = False
            return None
        if self._reported:
            return None
        self._reported = True
        self._report(activity, judgement)
        return judgement

    def _detect(self, activity: OperationActivity, now: float) -> StallJudgement | None:
        node = activity.node
        # 节点自带超时时由框架先处理超时，监控阈值在其上加宽限；未声明时用默认阈值
        node_limit = (
            activity.node_timeout_seconds + self._node_timeout_grace
            if activity.node_timeout_seconds is not None
            else None
        )

        # 1. 线程阻塞：心跳停止更新。显式主动等待的截止时刻不计入阻塞时长。
        heartbeat_base = max(activity.heartbeat_at, activity.expected_wait_until)
        blocked_elapsed = now - heartbeat_base
        blocked_limit = node_limit if node_limit is not None else self._heartbeat_timeout
        if blocked_elapsed >= blocked_limit:
            return StallJudgement(
                category=CATEGORY_THREAD_BLOCKED,
                node=node,
                detail=(
                    f'{CATEGORY_THREAD_BLOCKED}：节点「{node}」已 {blocked_elapsed:.1f}s 未更新心跳'
                    f'（阈值 {blocked_limit:.1f}s）'
                ),
            )

        # 2. 长 WAIT：连续 WAIT 的累计时长超过阈值
        if activity.wait_started_at is not None and activity.wait_rounds > 0:
            wait_elapsed = now - activity.wait_started_at
            wait_limit = node_limit if node_limit is not None else self._wait_timeout
            if wait_elapsed >= wait_limit:
                return StallJudgement(
                    category=CATEGORY_LONG_WAIT,
                    node=node,
                    detail=(
                        f'{CATEGORY_LONG_WAIT}：节点「{node}」连续 {activity.wait_rounds} 轮处于 WAIT'
                        f'（状态：{activity.wait_status or "无"}），已等待 {wait_elapsed:.1f}s'
                        f'（阈值 {wait_limit:.1f}s）'
                    ),
                )

        # 3. 循环无进展：同一环形节点序列连续重复，且长时间没有业务进展
        cycle = _detect_node_cycle(activity.recent_rounds)
        if cycle is not None:
            sequence, repeats = cycle
            loop_elapsed = now - activity.progress_at
            loop_limit = node_limit if node_limit is not None else self._loop_timeout
            if loop_elapsed >= loop_limit:
                return StallJudgement(
                    category=CATEGORY_LOOP_NO_PROGRESS,
                    node=node,
                    detail=(
                        f'{CATEGORY_LOOP_NO_PROGRESS}：节点序列「{" -> ".join(sequence)}」'
                        f'连续循环 {repeats} 次，已 {loop_elapsed:.1f}s 无新进展'
                        f'（阈值 {loop_limit:.1f}s）'
                    ),
                )
        return None

    def _report(self, activity: OperationActivity, judgement: StallJudgement) -> None:
        reason = f'{judgement.detail}（操作 {activity.operation_name}）'
        try:
            run_id = activity.run_id or (
                self._run_id_getter() if self._run_id_getter is not None else ''
            ) or ''
            if not run_id:
                log.error('疑似卡死但当前没有运行标识，未登记故障记录：%s', reason)
                return
            registered = self._stall_reporter(run_id, judgement.node, reason)
        except Exception:
            log.error('疑似卡死登记失败：%s', reason, exc_info=True)
            return
        if registered is False:
            log.error('疑似卡死未登记故障记录（运行已结束或不存在）：%s', reason)
            return
        log.error('疑似卡死已登记：%s', reason)


_thread_state = threading.local()


def enter_operation_stall(operation_name: str) -> OperationStallSession:
    """进入一次 Operation 执行。

    同一执行线程最外层启动监视线程并持有它，嵌套操作共享同一个探测通道。
    """
    state: tuple[OperationProbe, StallMonitor] | None = getattr(
        _thread_state, 'stall_state', None
    )
    owned_monitor: StallMonitor | None = None
    if state is None:
        probe = OperationProbe()
        owned_monitor = StallMonitor(probe)
        owned_monitor.start()
        state = (probe, owned_monitor)
        _thread_state.stall_state = state
    probe = state[0]
    session = OperationStallSession(probe, operation_name)
    session._owned_monitor = owned_monitor  # noqa: SLF001 - 同模块内绑定归属
    return session


def exit_operation_stall(session: OperationStallSession) -> None:
    """退出一次 Operation 执行；最外层退出时停止监视线程并清理线程状态。"""
    session.end()
    owned_monitor = session._owned_monitor  # noqa: SLF001 - 同模块内取回归属
    if owned_monitor is None:
        return
    session._owned_monitor = None  # noqa: SLF001 - 同模块内释放归属
    owned_monitor.stop()
    _thread_state.stall_state = None
