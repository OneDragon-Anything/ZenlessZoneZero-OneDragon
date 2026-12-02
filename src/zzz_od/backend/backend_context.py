"""后端服务层：传输无关地包装 ZContext，提供感知/操作方法。

本模块是后端 game 切片的地基：
- ``ZzzBackendContext`` 持有 ``ZContext``，管理其生命周期，并对外暴露与
  传输协议（HTTP/IPC 等）无关的感知/操作方法。
- ``BackendNotReadyError`` 在前置校验失败（ZContext 尚未就绪，或画面目录下的单画面 yml
  都在、画面加载器里却一个都没加载到）时抛出。

game 切片方法（``check_window``/``capture``/``analyze``）从
``ZContext`` 的控制器、OCR 服务、运行上下文中读取数据，并以 ``zzz_od.backend.schemas``
中的传输无关结构返回。运行类操作（``start_run``/``run_one_dragon``/
``run_standalone_app``/``query_status``/``stop``）统一委托给单个 ``RunSlot``，
槽内按 app / op 路径分派（详见 ``RunSlot``）。
"""

import asyncio
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from one_dragon.base.config.basic_game_config import TypeInputWay
from one_dragon.base.controller.pc_clipboard import PcClipboard
from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.application.application_run_context import (
    RunFinishReason,
)
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_area import ScreenArea, ScreenAreaType
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_match import find_screen_matches
from one_dragon.utils import cv2_utils, debug_utils, os_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import mask_text
from zzz_od.application.shiyu_defense import shiyu_defense_const
from zzz_od.backend.app_registry import _app_description
from zzz_od.backend.schemas import (
    AnalyzeScreenResult,
    ApplicationInfo,
    ApplicationListResult,
    AreaMutationResult,
    GotoScreenResult,
    InputTextResult,
    OcrText,
    PredefinedTeamItem,
    PredefinedTeamListResult,
    RunStatusResult,
    RunStopResult,
    ScreenAreaDetail,
    ScreenCreateResult,
    ScreenDeleteResult,
    ScreenDetailResult,
    WindowStatus,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.agent import Agent, AgentEnum, DmgTypeEnum

if TYPE_CHECKING:
    from cv2.typing import MatLike

    from one_dragon.base.operation.operation import Operation
    from one_dragon.base.screen.screen_loader import ScreenContext
    from zzz_od.application.shiyu_defense.shiyu_defense_config import ShiyuDefenseConfig
    from zzz_od.config.team_config import PredefinedTeamInfo


# agent_id(主 id)→ Agent 映射;team_config 存的是 agent_id 主 id,用于查 dmg_type 推导弱点。
_AGENT_MAP: dict[str, Agent] = {e.value.agent_id: e.value for e in AgentEnum}


# analyze_screen 返回的能力边界提示:本结果仅含 OCR + 模板匹配的部分识别,
# 提醒调用方(智能体)需要全面判断画面时,补一步视觉工具 / 多模态再看。
# 见 od-dev-write-backend skill §3.1(analyze_screen 感知与读图分工)。
_VISION_HINT = (
    '本结果仅包含 OCR 识别的文字与模板匹配的命中项,是画面的部分识别结果,'
    '不等同于对画面的完整视觉理解。需要全面判断画面时,请用视觉工具或多模态大模型再看一遍该画面。'
)

# goto_screen 每步点击后等转场动画的秒数,再截图识别下一画面(同 op 层 round_by_goto_screen
# 的 success_wait 口径)。ZZZ 实机标定:最慢一跳「大世界-普通→菜单」按下到可识别实测 1.44 秒,
# 加上截图时点(按下后约 1.61 秒)后余量不足,SR 的 1.5 会偶发截到过渡帧中断;取 2.0 留半秒余量。
# 其余各跳实测 1 秒内可识别;偏长的代价只是慢半拍,中断兜底文案带重试提示、现场(steps)不丢。
_GOTO_SCREEN_TRANSITION_WAIT: float = 2.0


def _iso(ts: float | None) -> str | None:
    """epoch 秒 → ISO 字符串(None 透传)。"""
    if ts is None:
        return None
    return datetime.fromtimestamp(ts).isoformat()


def _validate_pc_rect(pc_rect: list[int]) -> str | None:
    """校验 pc_rect=[x1,y1,x2,y2];合法返 None,否则返错误描述。"""
    if (not isinstance(pc_rect, list) or len(pc_rect) != 4
            or not all(isinstance(v, int) for v in pc_rect)):
        return f'pc_rect 非法(需 4 个整数): {pc_rect}'
    x1, y1, x2, y2 = pc_rect
    if not (0 <= x1 < x2 <= 1920 and 0 <= y1 < y2 <= 1080):
        return f'pc_rect 越界或非正(需 1920×1080 内、x2>x1、y2>y1): {pc_rect}'
    return None


class RunState(str, Enum):
    """运行槽状态。

    IDLE:从未运行;RUNNING:operation 活(含 stop 后退出中的间隙,统一报 RUNNING);
    SUCCESS/FAILED/STOPPED:终态(固化)。无 PAUSED(当前不可达)、无 STOPPING(框架无此态)。
    """

    IDLE = 'idle'
    RUNNING = 'running'
    SUCCESS = 'success'
    FAILED = 'failed'
    STOPPED = 'stopped'


class RunType(str, Enum):
    """运行单元类型:app 路径委托 run_application,op 路径槽自管生命周期。"""

    APPLICATION = 'application'
    OPERATION = 'operation'


class RunSlot:
    """单跑道运行槽:MCP/HTTP 共享,固化终态,运行中读 operation 实例。

    状态判据用固化字段 terminal_state(单一事实源),不读 run_context 推中间态。
    详见 docs/superpowers/specs/2026-07-02-mcp-async-operation-design.md。
    """

    def __init__(self, ctx: 'ZContext', thread_name_prefix: str = 'zzz_backend_run') -> None:
        self._ctx: ZContext = ctx
        self._lock: threading.Lock = threading.Lock()
        self._executor: ThreadPoolExecutor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=thread_name_prefix)
        self.source: str | None = None
        self.op_id: str | None = None          # 唯一标识(定位用):app 路径=app_id、op 路径=display_name 或类名
        self.run_type: RunType | None = None   # APPLICATION / OPERATION
        self.app: str | None = None            # 展示名(_run 内固化):op 路径=op.op_name、app 路径=get_application_name
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.terminal_state: RunState | None = None
        self.last_status: str | None = None
        self.failed_node: str | None = None
        self.future: Future | None = None
        self.current_op: Operation | None = None

    def is_running(self) -> bool:
        """当前槽是否有未完成的运行。"""
        with self._lock:
            return self.future is not None and not self.future.done()

    def has_history(self) -> bool:
        """当前槽是否有可查询的历史运行。"""
        with self._lock:
            return self.started_at is not None

    def _start(
        self,
        source: str,
        op_factory: 'Callable[[ZContext], Operation] | None' = None,
        app_id: str | None = None,
        instance_idx: int | None = None,
        group_id: str | None = None,
        display_name: str | None = None,
        refresh_config: 'Callable[[], None] | None' = None,
    ) -> tuple[bool, Future | None]:
        """触发运行(单跑道)。op_factory 与 app_id 二选一,互斥校验。

        - op 路径(op_factory):槽自管 start_running/execute/stop_running(open_game / 自定义 op)。
        - app 路径(app_id):委托 run_application(复用 GUI/CLI 共享入口)。

        check 与 submit 在同一把锁内原子,消除跨槽 check-then-act 竞态。

        Args:
            source: 触发方标识(如 ``"mcp"``/``"http"``)。
            op_factory: operation 构造器(op 路径,与 app_id 互斥)。
            app_id: 应用 id(app 路径,与 op_factory 互斥)。
            instance_idx: 账号实例下标;op 路径 None 时取 ctx.current_instance_idx。
            group_id: 应用组 id(app 路径)。
            display_name: op 路径定位标识(如 op_id);None 时 _run 内 fallback 类名。
            refresh_config: 配置刷新钩子(app 路径在 run_application 前、_start 已赢锁后调用)。

        Returns:
            (ok, future):ok=False 表示已有运行在进行(future=None);ok=True 表示已启动。

        Raises:
            ValueError: op_factory 与 app_id 同时传或同时缺省。
        """
        if (op_factory is None) == (app_id is None):
            raise ValueError('op_factory 与 app_id 必须二选一')
        with self._lock:
            if self.future is not None and not self.future.done():
                return False, None                         # 单跑道:已在跑就拒(拒绝路径不刷新配置)
            self.terminal_state = None
            self.last_status = None
            self.failed_node = None
            self.finished_at = None
            self.op_id = app_id or display_name            # app 路径=app_id;op 路径=display_name,未传则 _run 内 fallback 类名
            self.run_type = RunType.APPLICATION if app_id is not None else RunType.OPERATION
            self.app = None                                # 展示名待 _run 填
            self.source = source
            self.started_at = time.time()
            self.future = self._executor.submit(
                self._run, source, op_factory, app_id, instance_idx, group_id, refresh_config,
            )
            return True, self.future

    def _run(
        self,
        source: str,
        op_factory: 'Callable[[ZContext], Operation] | None',
        app_id: str | None,
        instance_idx: int | None,
        group_id: str | None,
        refresh_config: 'Callable[[], None] | None',
    ) -> OperationResult | None:
        """后台线程:按 app / op 分派执行,顶层 try/except/finally 固化终态。

        - app 路径:refresh_config → 委托 run_application → 读 last_application_result。
        - op 路径:start_running → op_factory(ctx) → op.execute() → stop_running。

        任何异常都固化终态(镜像原 RunSlot 安全网),避免卡 terminal_state=None/RUNNING。
        """
        ctx = self._ctx
        run_context = ctx.run_context
        result: OperationResult | None = None
        failed_node: str | None = None
        try:
            if app_id is not None:
                # —— app 路径:委托 run_application(共享入口)——
                if refresh_config is not None:
                    refresh_config()                       # 槽线程内、_start 已赢锁后、run_application 前(修刷新竞态)
                # 刷新后再读实例下标(refresh_config 可能切实例),修 instance_idx 回归
                run_context.current_instance_idx = ctx.current_instance_idx
                try:
                    self.app = run_context.get_application_name(app_id)   # 固化应用中文名
                except Exception:  # noqa: BLE001
                    self.app = app_id
                run_result = run_context.run_application(
                    app_id, run_context.current_instance_idx, group_id
                )
                if run_result.finish_reason == RunFinishReason.NOT_STARTED:
                    result = OperationResult(
                        success=False,
                        status=f'应用运行失败: {run_result.finish_reason}',
                    )
                else:
                    result = run_context.last_application_result
                    if result is None:
                        result = OperationResult(
                            success=False,
                            status=f'应用运行失败: {run_result.finish_reason}',
                        )
            else:
                # —— op 路径:槽自管生命周期(open_game / 自定义 op 通用)——
                run_context.current_instance_idx = instance_idx if instance_idx is not None else ctx.current_instance_idx
                if not run_context.start_running():
                    result = OperationResult(success=False, status='start_running 失败(有其它运行)')
                else:
                    op: Operation | None = None
                    try:
                        op = op_factory(ctx)
                        with self._lock:
                            self.current_op = op
                            if self.op_id is None:
                                self.op_id = op.__class__.__name__   # open_game 未传 display_name 时 fallback 类名
                            self.app = op.op_name or op.__class__.__name__   # 优先 Operation.op_name(中文),空时类名
                        result = op.execute()
                    except Exception as e:  # noqa: BLE001 execute 抛异常也兜住,避免卡 RUNNING
                        result = OperationResult(success=False, status=f'执行异常: {e}')
                    finally:
                        # 清除句柄前本地捕获失败节点(修 failed_node 丢失),与原 RunSlot 一致
                        failed_node = getattr(getattr(op, '_current_node', None), 'cn', None) if op is not None else None
                        with self._lock:
                            self.current_op = None
                        run_context.stop_running()
        except Exception as e:  # noqa: BLE001 兜底:refresh_config/run_application 等抛异常也固化,避免卡 RUNNING
            result = OperationResult(success=False, status=f'执行异常: {e}')
        finally:
            # —— 固化终态(任何路径都执行,镜像原 RunSlot finally)——
            terminal = (RunState.SUCCESS if (result is not None and result.success)
                        else RunState.STOPPED if (result is not None and result.status == '人工结束')
                        else RunState.FAILED)
            if failed_node is None:
                failed_node = self._node_name() or (result.status if result is not None else None)
            with self._lock:
                self.terminal_state = terminal
                self.last_status = result.status if result is not None else '执行异常'
                self.failed_node = failed_node if terminal == RunState.FAILED else None   # 仅 FAILED 记失败节点
                self.finished_at = time.time()
        return result

    def _node_name(self) -> str | None:
        """统一读进度句柄的当前节点(app 路径读 current_application,op 路径读 current_op)。"""
        op = self.current_op or self._ctx.run_context.current_application
        node = getattr(op, '_current_node', None) if op is not None else None
        return getattr(node, 'cn', None) if node is not None else None

    def _query_status(self) -> RunStatusResult:
        """查询运行状态。判据用固化 terminal_state(单一事实源),不读 run_context。

        终态:返固化 terminal_state + last_status/failed_node。
        运行中(started_at 非 None 且 terminal_state None):统一 RUNNING,
        进度读 progress = current_op or run_context.current_application(Application 也是 Operation)。
        空闲(从未运行,started_at None):返 idle。
        """
        with self._lock:
            if self.terminal_state is not None:
                duration = (self.finished_at - self.started_at) if (self.finished_at and self.started_at) else None
                return RunStatusResult(
                    state=self.terminal_state.value,
                    source=self.source, app=self.app,
                    started_at=_iso(self.started_at), duration_seconds=duration,
                    last_status=self.last_status, failed_node=self.failed_node,
                )
            source = self.source
            app = self.app
            started_at = self.started_at
            op = self.current_op
            if started_at is None:
                return RunStatusResult(state=RunState.IDLE.value, source=source)
        # 进度句柄:op 路径读 current_op,app 路径(current_op=None)读 run_context.current_application
        progress = op if op is not None else self._ctx.run_context.current_application
        node = getattr(progress, '_current_node', None) if progress is not None else None
        current_node = getattr(node, 'cn', None) if node is not None else None
        retry_count = getattr(progress, 'node_retry_times', None) if progress is not None else None
        duration = (time.time() - started_at) if started_at else None
        return RunStatusResult(
            state=RunState.RUNNING.value,
            source=source, app=app,
            started_at=_iso(started_at), duration_seconds=duration,
            current_node=current_node, retry_count=retry_count,
        )

    def _stop(self) -> tuple[bool, str | None]:
        """发出停止信号(run_context.stop_running 直接设 STOP,非阻塞)。

        operation 实际退出有过渡期(下一轮才退),期间 _query_status 仍报 running。

        Returns:
            (stopped, source):无运行 → (False, None);否则 (True, 被停运行的触发方)。
        """
        with self._lock:
            if self.future is None or self.future.done():
                return False, None
            source = self.source
        self._ctx.run_context.stop_running()
        return True, source


class BackendNotReadyError(Exception):
    """后端未就绪。

    当 ``ZContext`` 尚未完成初始化，或控制器/游戏窗口缺失，或画面目录下的单画面 yml
    都在、画面加载器里却一个都没加载到（合并缓存缺失或未正确加载）时抛出，
    用于在调用 game 切片方法前做统一的前置校验。
    """


class AnalyzeScreenError(Exception):
    """画面分析失败（窗口未就绪 / 截图失败 / 截图读取失败 / 识别内部异常）。

    失败走异常通道（MCP 层转 tool error、HTTP 层转错误响应），不占成功返回结构。
    """


class ScreenInfoError(Exception):
    """画面建档校验失败（area 增删的入参 / 引用校验：area_name 空 / pc_rect 非法 /
    模板不存在 / id_mark 不可自行匹配 / goto_list 目标画面不存在 / 画面或 area 未找到等；
    另含路由导航 ``goto_screen`` 的目标画面校验、新建画面 ``create_screen`` 的入参校验、
    删除画面 ``delete_screen`` 的引用方检查）。

    失败走异常通道，不占成功返回结构。
    """


class RunStartRefusedError(Exception):
    """运行受理被拒（单跑道已有运行在进行中）。

    调用方可据此行动（先 get_run_status 查现状，必要时 stop_run 后重试），
    走异常通道（MCP isError=True / HTTP 200 拒绝响应体）表达「本次启动意图未达成」。
    """


def _screen_not_found_error(screen_loader: 'ScreenContext', screen_name: str,
                            original: Exception) -> ScreenInfoError:
    """画面名未找到的统一包装：文案带「完全一致」提示 + 既有画面名示例 + 指路句。

    screen_loader.get_screen 未找到抛裸 Exception，各建档工具统一 catch 后
    经本函数转 ScreenInfoError，保证同族口径一致。示例段只列前 10 个既有画面名，
    指路句指向 ``list_screen_names``（列画面名全集的工具）。
    """
    known = '、'.join(sorted(s.screen_name for s in screen_loader.screen_info_list)[:10])
    return ScreenInfoError(
        f'画面名未找到: {screen_name}(须与 screen_info 的 screen_name 完全一致;'
        f'示例: {known} …可用 list_screen_names 工具查全量;'
        f'原始错误: {original})')


def _save_screenshot(image: 'MatLike') -> str:
    """将 RGB 截图以 BGR 写盘到 ``.debug/zzz_od_mcp/screenshot/``,返回绝对路径。

    Args:
        image: backend ``capture`` / ``analyze`` 截到的 RGB ``ndarray``。

    Returns:
        保存后的截图文件绝对路径。

    Raises:
        RuntimeError: ``cv2.imwrite`` 写盘失败时抛出。
    """
    import cv2

    screenshot_dir = Path(os_utils.get_path_under_work_dir('.debug', 'zzz_od_mcp', 'screenshot'))
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    img_path = screenshot_dir / f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.png"
    bgr_image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    if not cv2.imwrite(str(img_path), bgr_image):
        raise RuntimeError(f'截图写盘失败: {img_path}')
    return str(img_path)


class ZzzBackendContext:
    """后端 context：持有 ``ZContext``，管理生命周期，暴露传输无关方法。

    设计要点：
        - 生命周期方法（``start``/``shutdown``）通过 ``asyncio.to_thread``
          在线程池中调用 ``ZContext`` 的同步初始化/清理逻辑，避免阻塞事件循环。
        - ``ctx`` 属性仅供同进程内部使用，不应通过适配器对外暴露原始 context。
        - 除运行槽委托入口（``start_run`` / ``query_status`` / ``stop``）、运行受理被拒时的文案装配
          （``run_refusal_response`` / ``run_refusal_error``，只读运行状态）与生命周期方法
          （``start`` / ``shutdown``）外，对外方法在进入业务逻辑前先调用 ``_ensure_ready`` 校验。
    """

    def __init__(self, ctx: ZContext) -> None:
        """初始化后端 context。

        Args:
            ctx: 被包装的 ``ZContext`` 实例，由调用方负责构造并注入。
        """
        self._ctx: ZContext = ctx
        self.run_slot: RunSlot = RunSlot(ctx)

    @property
    def ctx(self) -> ZContext:
        """底层 ``ZContext``（仅同进程内部使用，不对外通过适配器暴露）。"""
        return self._ctx

    def _ensure_ready(self) -> None:
        """前置校验：确认 ``ZContext`` 已完成初始化、可运行应用。

        Raises:
            BackendNotReadyError: 当 ``ctx.ready_for_application`` 为 False 时抛出。
        """
        if not self._ctx.ready_for_application:
            raise BackendNotReadyError('ZContext 未就绪（ready_for_application=False）')

    def _refresh_runtime_config(self) -> None:
        """刷新外部 GUI 可能已经写入 YAML 的运行配置。

        MCP server 是独立进程，GUI 修改配置后不会自动更新本进程内的
        ``YamlConfig`` / ``ApplicationFactory`` 缓存。运行前刷新一次，可减少
        独立应用选择、体力计划、自动战斗配置等与 GUI 设置不一致的问题。
        """
        # one_dragon_config 是 cached_property；删除缓存后会从 YAML 重新构造。
        if 'one_dragon_config' in self._ctx.__dict__:
            del self._ctx.__dict__['one_dragon_config']
        active_instance = self._ctx.one_dragon_config.current_active_instance
        active_instance_idx = getattr(active_instance, 'idx', None)
        if isinstance(active_instance_idx, int) and active_instance_idx != self._ctx.current_instance_idx:
            # GUI 改了当前启用实例时，server 进程要同步切到同一个实例再运行。
            self._ctx.current_instance_idx = active_instance_idx
            self._ctx.reload_instance_config()
            self._ctx.on_switch_instance()
        else:
            self._ctx.reload_instance_config()
        # 应用配置和运行记录在工厂里有缓存；运行前清掉，下一次读取会落到最新 YAML。
        self._ctx.run_context.clear_application_cache()
        self._ctx.app_group_manager.clear_config_cache()

    def check_window(self) -> WindowStatus:
        """检查游戏窗口状态。

        读取控制器上当前的游戏窗口信息，封装为传输无关的 ``WindowStatus`` 返回。
        窗口矩形不可用时，坐标/尺寸字段为 None。

        Returns:
            游戏窗口状态（标题、有效性、激活态、缩放、客户区矩形）。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪，或控制器/游戏窗口未初始化时抛出。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or controller.game_win is None:
            raise BackendNotReadyError('控制器或游戏窗口未初始化')
        game_win = controller.game_win
        rect = game_win.win_rect
        return WindowStatus(
            win_title=game_win.win_title,
            is_win_valid=game_win.is_win_valid,
            is_win_active=game_win.is_win_active,
            is_win_scale=game_win.is_win_scale,
            x=rect.x1 if rect is not None else None,
            y=rect.y1 if rect is not None else None,
            width=rect.width if rect is not None else None,
            height=rect.height if rect is not None else None,
        )

    def capture(self) -> 'MatLike':
        """截取游戏当前画面。

        通过控制器对游戏窗口进行截图，返回 RGB ``ndarray``。

        Returns:
            截图图像（RGB ``MatLike``）。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪、游戏窗口未就绪或截图返回 None 时抛出。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or not controller.is_game_window_ready:
            raise BackendNotReadyError('游戏窗口未就绪')
        image = controller.get_screenshot(independent=False)
        if image is None:
            raise BackendNotReadyError('截图返回 None')
        # 打码 UID:对齐 controller.screenshot()(框架流程截图本就经 fill_uid_black 打码,
        # backend 截图供 MCP/HTTP 落盘 / 外传,同样不能带账号信息)。
        return controller.fill_uid_black(image)

    @staticmethod
    def _resolve_screenshot(screenshot: str) -> 'tuple[MatLike | None, str]':
        """把 screenshot(绝对路径或 debug 图名)解析为(图像, 解析后完整路径)。

        绝对路径按路径读;否则当 ``.debug/images`` 下的 debug 图名,自动补 ``.png``。
        图像读不到时返回 ``(None, 解析后路径)``,由调用方报错。

        Args:
            screenshot: 截图绝对路径,或 ``.debug/images`` 下的图名(不带后缀)。

        Returns:
            (image, resolved_path):image 为 RGB ndarray,文件不存在/不可读时为 None。
        """
        if Path(screenshot).is_absolute():
            resolved = screenshot
        else:
            resolved = debug_utils.get_debug_image_path(screenshot)
        return cv2_utils.read_image(resolved), resolved

    def analyze(self, screenshot: str | None = None, save_image: bool = False) -> AnalyzeScreenResult:
        """分析画面:截图 + 全图 OCR + 画面匹配(精准/模糊)。

        screenshot 省略 → 截当前游戏画面(需游戏窗口就绪);精准命中回写
        ``ctx.screen_loader.update_current_screen_name``,为下次 BFS 提供起点。
        screenshot 传入 → 解析指定截图,**无需游戏窗口就绪**:绝对路径按路径读,
        纯名字到 ``.debug/images/<名字>.png`` 读;读不到抛 AnalyzeScreenError
        (异常文本带解析后完整路径)。**不回写**识别状态(离线 / 可能是旧图,不污染实时识别)。

        save_image=True(**仅实时模式生效**)→ 把截到的内存图落盘到
        ``.debug/zzz_od_mcp/screenshot/``,路径写入 ``screenshot_path`` 返回,
        供调用方喂给 vision 复用(省掉第二次截图)。离线模式忽略(调用方本就有路径)。

        Args:
            screenshot: 截图绝对路径,或 ``.debug/images`` 下的图名(不带后缀);
                None 表示实时截当前画面。
            save_image: 实时模式下是否把截图落盘并回传路径(默认 False)。

        Returns:
            分析结果:OCR 文本列表、画面匹配列表、
            screenshot_path(本次新存的截图路径,实时+save_image=True 时有值)、
            vision_hint(能力边界提示,成功返回恒带)。

        Raises:
            BackendNotReadyError: ZContext 未就绪时抛(前置校验)。
            AnalyzeScreenError: 窗口未就绪 / 截图失败 / 读图失败 / 识别内部异常;
                异常文本带现场(解析后路径、已落盘截图路径等,供排障)。
        """
        self._ensure_ready()
        should_save: bool = save_image and screenshot is None
        saved_path: str | None = None
        if screenshot is None:
            controller = self._ctx.controller
            if controller is None or not controller.is_game_window_ready:
                raise AnalyzeScreenError('游戏窗口未就绪')
            image = controller.get_screenshot(independent=False)
            if image is None:
                raise AnalyzeScreenError('截图失败')
            # 打码 UID:对齐 controller.screenshot(),analyze 的 OCR / 画面匹配不依赖 UID 区域。
            image = controller.fill_uid_black(image)
            write_back = True
        else:
            image, resolved = self._resolve_screenshot(screenshot)
            if image is None:
                raise AnalyzeScreenError(f'读取截图失败: {resolved}')
            write_back = False
        try:
            if should_save:
                saved_path = _save_screenshot(image)  # 写盘失败转 AnalyzeScreenError,已落盘路径带进现场
            # crop_first=False:与下方 find_screen_matches 内 find_area_with_detail(color_range=None)复用
            # 同一份全图 OCR 缓存(cache key 含 crop_first;True/False 不复用会触发两次全图 OCR)。
            # rect=None 时 crop_first 不影响 OCR 结果(都全图),只改 cache key。
            ocr_result_list = self._ctx.ocr_service.get_ocr_result_list(image=image, crop_first=False)
            ocr_texts = [
                OcrText(text=r.data, x=int(r.x), y=int(r.y), width=int(r.w), height=int(r.h))
                for r in ocr_result_list
            ]
            screens = find_screen_matches(self._ctx, image)
            if write_back and screens and screens[0].is_precise:
                self._ctx.screen_loader.update_current_screen_name(screens[0].screen_name)
            return AnalyzeScreenResult(ocr_texts=ocr_texts, screens=screens,
                                       screenshot_path=saved_path, vision_hint=_VISION_HINT)
        except Exception as e:  # noqa: BLE001 识别/存盘内部异常统一转 AnalyzeScreenError(已落盘路径随文案带出)
            if saved_path is not None:
                raise AnalyzeScreenError(f'{e}(截图已落盘: {saved_path})') from e
            raise AnalyzeScreenError(str(e)) from e

    def upsert_screen_area(
        self,
        screen_name: str,
        area_name: str,
        pc_rect: list[int],
        text: str = '',
        lcs_percent: float = 0.5,
        template_sub_dir: str = '',
        template_id: str = '',
        template_match_threshold: float = 0.7,
        color_range: list[list[int]] | None = None,
        goto_list: list[str] | None = None,
        id_mark: bool = False,
        gamepad_key: str | None = None,
        area_type: ScreenAreaType | str | None = None,
    ) -> AreaMutationResult:
        """按 area_name 在指定 screen 插入或更新一个 area(写 yml + reload)。操作类。

        area_name 已存在 → 整体更新;不存在 → 追加。写回 screen_info yml 并重载,
        下次 analyze_screen 即生效。无需游戏窗口在线。

        Args:
            screen_name: 目标画面名(中文,对齐 get_screen / analyze 返回)。
            area_name: 区域名(同 screen 内唯一,作匹配键)。
            pc_rect: ``[x1, y1, x2, y2]``,1920×1080 内、x2>x1、y2>y1。
            text: 文本区域的固定目标文本；动态文本区域可留空。
            lcs_percent: 文本匹配阈值。
            template_sub_dir / template_id: 模板引用;template_id 非空时模板必须存在,否则阻断。
            template_match_threshold: 模板匹配阈值。
            color_range: 文本识别前的颜色过滤范围。
            goto_list: 交互后可能跳转的画面名列表;每个画面名须与既有画面的 screen_name
                完全一致(不支持先写边、后建画面的前向引用),要指向未建档的画面先用
                ``create_screen`` 建画面。
            id_mark: 是否画面唯一标识；区域必须可自行匹配。
            gamepad_key: 手柄动作名。
            area_type: 区域类型；支持 none、text、template，None 表示按本次传入的 text / template_id 推断，不沿用既有同名 area 的类型；显式值优先于推断，与 text / template_id 矛盾时报错。

        Returns:
            变更结果:目标画面名、area 名、实际动作(inserted/updated)、变更后 area 总数。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪(初始化在画面加载之前失败)——加载器为空
                或不完整,不拦则报错只落在「画面名未找到」的表象上,掩盖未初始化的真实原因。
            ScreenInfoError: 入参 / 引用校验失败时抛出(area_name 空 / pc_rect 非法 /
                显式 area_type 与 text / template_id 矛盾 / 模板不存在 / id_mark 不可自行匹配 /
                goto_list 目标画面不存在 / 画面名未找到
                ——未找到的文案带既有画面名示例,见 ``_screen_not_found_error``)。
        """
        self._ensure_ready()
        if not area_name:
            raise ScreenInfoError('area_name 不能为空')
        rect_msg = _validate_pc_rect(pc_rect)
        if rect_msg is not None:
            raise ScreenInfoError(rect_msg)
        area = ScreenArea(
            area_name=area_name,
            area_type=area_type,
            pc_rect=Rect(int(pc_rect[0]), int(pc_rect[1]), int(pc_rect[2]), int(pc_rect[3])),
            text=text,
            lcs_percent=lcs_percent,
            template_id=template_id,
            template_sub_dir=template_sub_dir,
            template_match_threshold=template_match_threshold,
            color_range=color_range,
            goto_list=goto_list or [],
            id_mark=id_mark,
            gamepad_key=gamepad_key,
        )
        # 类型专属字段挂错类型会被 ScreenArea.to_dict 按类型裁剪、落盘即丢(text/模板字段只随各自类型写盘),
        # 故「字段非空但类型对不上」在写入前拒绝;text 型空 text 是动态 OCR 范围、template 型空 template_id
        # 不丢数据,放行。
        if area.text and area.area_type != ScreenAreaType.TEXT:
            raise ScreenInfoError(
                f'area_type={area_type!r} 与 text 矛盾:类型 {area.area_type.value} 下 text 不参与识别、'
                "落盘时被丢弃;改传 area_type='text',或去掉 text")
        if area.template_id and area.area_type != ScreenAreaType.TEMPLATE:
            src = 'text 与 template_id 同时非空(推断为 text 型)' if area_type is None else f'area_type={area_type!r}'
            raise ScreenInfoError(
                f'{src} 与 template_id 矛盾:类型 {area.area_type.value} 下 template_id 落盘时被丢弃;'
                "改传 area_type='template',或去掉 template_id")
        if (area.is_template_area and area.template_id
                and self._ctx.template_loader.load_template(
                    area.template_sub_dir,
                    area.template_id,
                ) is None):
            raise ScreenInfoError(f'模板不存在: {area.template_sub_dir}/{area.template_id}')
        if id_mark and not area.can_match:
            raise ScreenInfoError('id_mark 只能用于可自行匹配的文本或模板区域')
        # goto_list 是画面路由图的边。名字写错的边要到路由图构建时才被 log.error + 静默跳过
        # (ScreenContext.init_screen_route),运行时与「没建档的边」不可区分——goto_screen 的
        # 「无路径」中断会对它给出「补建档」这个不对症的指引,所以写入前拦下并列出既有画面名。
        known = {s.screen_name for s in self._ctx.screen_loader.screen_info_list}
        bad_goto = [g for g in (goto_list or []) if g not in known]
        if bad_goto:
            sample = '、'.join(sorted(known)[:10])
            raise ScreenInfoError(
                f'goto_list 目标画面不存在: {bad_goto}(画面名须与 screen_info 的 screen_name 完全一致;'
                f'示例: {sample} …可用 list_screen_names 工具查全量)')
        try:
            screen_info = self._ctx.screen_loader.get_screen(screen_name)  # 未找到抛裸 Exception
        except Exception as e:  # noqa: BLE001 裸 Exception 统一转 ScreenInfoError(带画面名示例)
            raise _screen_not_found_error(self._ctx.screen_loader, screen_name, e) from e
        action = screen_info.upsert_area(area)
        self._ctx.screen_loader.save_screen(screen_info)
        return AreaMutationResult(screen_name=screen_name, area_name=area_name,
                                  action=action, area_count=len(screen_info.area_list))

    def delete_screen_area(self, screen_name: str, area_name: str) -> AreaMutationResult:
        """按 area_name 删除指定 screen 的一个 area(写 yml + reload)。操作类。

        Args:
            screen_name: 目标画面名。
            area_name: 要删除的区域名;不存在则报错。

        Returns:
            变更结果:目标画面名、area 名、实际动作(deleted)、变更后 area 总数。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪(初始化在画面加载之前失败)——加载器为空
                或不完整,不拦则报错只落在「未找到」的表象上,掩盖未初始化的真实原因。
            ScreenInfoError: 入参 / 引用校验失败时抛出(area_name 空 /
                画面名未找到——文案带既有画面名示例,见 ``_screen_not_found_error`` /
                area 未找到)。
        """
        self._ensure_ready()
        if not area_name:
            raise ScreenInfoError('area_name 不能为空')
        try:
            screen_info = self._ctx.screen_loader.get_screen(screen_name)  # 未找到抛裸 Exception
        except Exception as e:  # noqa: BLE001 裸 Exception 统一转 ScreenInfoError(带画面名示例)
            raise _screen_not_found_error(self._ctx.screen_loader, screen_name, e) from e
        if not screen_info.remove_area_by_name(area_name):
            raise ScreenInfoError(f'未找到 area: {area_name}')
        self._ctx.screen_loader.save_screen(screen_info)
        return AreaMutationResult(screen_name=screen_name, area_name=area_name,
                                  action='deleted', area_count=len(screen_info.area_list))

    def delete_screen(self, screen_name: str) -> ScreenDeleteResult:
        """删除整个画面档(含全部 area;删分档 yml + 重写合并缓存 + reload)。操作类(改画面建档),不可逆,无需游戏在线。

        按画面名定位,传给加载器的是画面 **ID**:加载器的同名方法 ``ScreenContext.delete_screen`` 按画面 ID 删,
        对不存在的画面 ID 是静默空操作——画面名查找是回执与报错成立的前提。删的是加载器记着的
        当前 / 上一个画面时,这两条记录清空。

        仍被其他画面的跳转边(goto_list)指向时拒绝并列出引用方(``画面名.区域名``,排序)。画面删掉后指向它的
        跳转边成了坏边,后果分两层。轻的一层:路由图建边时把坏边跳过并记一条错误日志
        (``ScreenContext.init_screen_route``),沿它的路径静默消失。重的一层:画面识别出错——operation 层的
        ``check_and_update_current_screen`` / ``round_by_goto_screen`` 与 ``goto_screen`` 都经
        ``screen_utils.get_match_screen_name`` 识别画面,它从加载器记着的当前画面沿跳转边扩散,走到坏边的
        目标名时取画面档那一步抛裸异常,整次识别失败;所以删掉一个被引用的画面,凡是能沿边走到引用方的画面,
        识别都会出错。目标画面自己的 area 指向自己不算引用方,这些边随画面一起消失。本方法与并发的
        ``upsert_screen_area`` 之间没有互斥:引用方检查之后、删除之前写入的指向本画面的跳转边会留成坏边。

        只删画面档本身。不动这个画面的 area 引用过的模板图片(模板可能被别的画面共用,工具分不出来);
        不检查代码里对该画面名的引用(operation 里写死的画面名),需要时由调用方清理——漏查的一种后果是
        应用代码把画面记录写成已被删掉的画面名,下一次画面识别抛异常。

        加载器比磁盘旧时(GUI 与 server 同跑、GUI 改过档而 server 没重启):这次删除照常用 server 内存里的
        画面表重写合并缓存,磁盘上有、内存里没有的画面会从合并缓存里掉出(分档文件还在,GUI 画面管理页
        「更新合并配置文件」的「更新」能从分档重建);被删画面的分档文件在磁盘上已被换成同一个画面 ID 的
        另一个画面时,删掉的是磁盘上现在那个文件。调用方没有任何工具能确认 server 启动后有没有人在 GUI 里
        改过档,拿不准就先重启 MCP server 再删。

        Args:
            screen_name: 要删除的画面名(与画面建档的 screen_name 完全一致)。

        Returns:
            删除结果:画面 ID / 画面名 / 随画面一并删除的 area 数。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪时抛出。就绪校验挡的是「初始化在画面
                加载之前失败」(``OneDragonContext.init`` 吞异常、``ready_for_application``
                保持 False,server 照常对外服务)——不校验则同样的失败报成误导性的「画面名未找到」。
                挡不到合并缓存 ``_od_merged.yml`` 缺失:那种状态加载器同样为空,本方法删的是已加载的画面、
                画面名查找是前置,找不到就到不了写盘,不另加防线。
            ScreenInfoError: screen_name 为空 / 画面名未找到(文案带既有画面名示例,见
                ``_screen_not_found_error``)/ 画面仍被其他画面的跳转边引用(文案列出引用方与处置步骤)。
        """
        self._ensure_ready()
        if not screen_name:
            # 排在画面名查找之前:空入参走查找会报成「画面名未找到 + 须完全一致」,不对症
            raise ScreenInfoError('screen_name 不能为空')
        loader = self._ctx.screen_loader
        try:
            screen_info = loader.get_screen(screen_name)  # 未找到抛裸 Exception
        except Exception as e:  # noqa: BLE001 裸 Exception 统一转 ScreenInfoError(带画面名示例)
            raise _screen_not_found_error(loader, screen_name, e) from e
        # 引用方按「画面名.区域名」列出并排序,调用方可逐个去改;目标画面自己的 area 指向自己不算引用方(这些边随画面消失)
        referrers = sorted(
            f'{other.screen_name}.{area.area_name}'
            for other in loader.screen_info_list if other.screen_name != screen_name
            for area in other.area_list if screen_name in (area.goto_list or []))
        if referrers:
            # 处置句写成「先读回、再带上全部字段只改 goto_list」而非「改掉 goto_list」:agent 被拒后照做的是这一句,而
            # upsert_screen_area 对同名 area 整体覆盖,只重传 goto_list 会把引用方区域的其余字段清成缺省值
            raise ScreenInfoError(
                f'画面仍被跳转边引用,未删除: {referrers}'
                f'(先用 get_screen_detail 读回这些画面,再用 upsert_screen_area 带上这些 area 的全部字段、只改 goto_list:'
                f'upsert_screen_area 对同名 area 整体覆盖,只传 goto_list 会把文本 / id_mark 等未传字段清成缺省值;改完再删除画面)')
        screen_id = screen_info.screen_id
        removed_area_count = len(screen_info.area_list)
        # 加载器比磁盘旧时(GUI 改过档而 server 没重启):这一句用 server 内存里的画面表全量重写合并缓存,磁盘上有、内存里
        # 没有的画面会从合并缓存里掉出(分档文件还在,可从分档重建);写档前从磁盘重读属框架级欠账,本方法不单独加防线。
        loader.delete_screen(screen_id)
        # 被删画面若是加载器记着的当前 / 上一个画面,两条记录是画面识别的扩散起点:留着则下一次识别在第一个节点就取不到
        # 画面档、抛裸异常,agent 也没有干净的办法把记录拨回去,所以清掉。不走 update_current_screen_name(None)——它会把
        # 当前值抄给「上一个」,抄过去的还是被删画面名。标定见 zzz-od-test/test/zzz_od/backend/backend_context/test_delete_screen.py
        if loader.current_screen_name == screen_name:
            loader.current_screen_name = None
        if loader.last_screen_name == screen_name:
            loader.last_screen_name = None
        return ScreenDeleteResult(screen_id=screen_id, screen_name=screen_name,
                                  removed_area_count=removed_area_count)

    def create_screen(self, screen_id: str, screen_name: str, app_id: str | None = None,
                      pc_alt: bool = False) -> ScreenCreateResult:
        """创建一个新画面(空 area_list;写 yml + reload)。操作类(改画面建档),无需游戏在线。

        screen_id 不与既有冲突、screen_name 唯一;创建后用 ``upsert_screen_area`` 加 area。
        画面级属性(app_id / pc_alt)建后不可改:MCP 工具面没有修改画面级属性的工具。

        Args:
            screen_id: 画面 ID(英文 snake_case,作 yml 文件名)。查重按小写比较:
                它直接拼成 ``<screen_id>.yml`` 落盘,Windows 文件名不区分大小写,按原样
                比较会让仅大小写不同的两个 id 落成同一个分档文件。
            screen_name: 画面名(中文,画面识别的匹配键,须唯一)。
            app_id: 所属应用 id;None / 空串 = 全局画面,任何运行期都参与画面匹配;
                填应用 id = 局部画面,只在自带局部画面的应用运行时参与匹配。
            pc_alt: 本画面 PC 端点击是否需按住 Alt 解锁光标。

        Returns:
            新建画面结果(screen_id / screen_name)。

        Raises:
            BackendNotReadyError: 加载器状态的前置条件失败,两种原因——① ``ZContext`` 未就绪:
                就绪校验挡「初始化在画面加载之前失败」,不校验则查重空过、写盘把合并缓存
                改写成只剩新画面;它挡不到合并缓存 ``_od_merged.yml`` 缺失,那条由 ② 堵。
                ② 空加载器防线:画面目录下有分档 yml、加载器里却一个分档画面都没有;真首次
                建档(目录下也没有分档)放行,挡不到插件画面 id 与主仓分档主名相撞的情形。
            ScreenInfoError: screen_id / screen_name 为空、screen_id 格式非法
                (只允许英文、数字、下划线,且以英文或数字开头)、screen_id 已存在、画面目录下已存在
                同名分档文件而画面未加载(加载器比磁盘旧;按小写比较,同 screen_id 查重,排在它之后),
                或 screen_name 已存在。
        """
        self._ensure_ready()
        loader = self._ctx.screen_loader
        # 空加载器防线(就绪校验挡不到的一条):合并缓存 _od_merged.yml 缺失时 ScreenContext.reload
        # 按空配置加载、不抛异常,加载器里没有分档画面而 ready_for_application 为 True;此时放行,
        # save_screen 会用内存里的画面表全量重写合并缓存,把既有建档改写成只剩新建的那一个画面。
        # 判据不取「加载器为空」:插件自带的画面由 load_extra_screen_dir 追加进同一个 screen_info_list,
        # 合并缓存缺失时加载器可以不为空,而写盘时 save 跳过插件画面——只判「为空」就放行照样改写。
        # 按小写比较的理由同下方 screen_id 查重。
        separated_ids = {f.stem.lower() for f in loader.yml_file_dir.iterdir()
                         if f.suffix == '.yml' and f.name != '_od_merged.yml'}
        loaded_ids = {s.screen_id.lower() for s in loader.screen_info_list}
        # 残余边界:插件画面 id 与主仓分档主名相撞时判据放行——插件画面登记在私有集合
        # _extra_screen_ids,公开属性上区分不出,加不了这道区分。
        if separated_ids and not (separated_ids & loaded_ids):
            # 恢复要两步:「更新」在 GUI 进程里从分档重写合并缓存文件;server 是独立进程,画面
            # 加载器只在初始化时读合并缓存文件,之后写档触发的重载读的是内存,不会自己读到重建后的文件。
            raise BackendNotReadyError(
                f'画面加载器里没有分档画面,但画面目录下存在 {len(separated_ids)} 个分档 yml'
                '(合并缓存 _od_merged.yml 缺失或未正确加载);此时新建画面会把合并缓存改写成只剩新画面。'
                '请在 GUI 开发工具的画面管理页点「更新合并配置文件」的「更新」从分档重建合并缓存,'
                '再重启 MCP server 后重试')
        if not screen_id or not screen_name:
            raise ScreenInfoError('screen_id / screen_name 不能为空')
        # 首字符不许下划线:避开合并缓存的保留名 _od_merged;不许路径分隔符与 ..:screen_id 直接作文件名。
        if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_]*', screen_id) is None:
            raise ScreenInfoError(
                f'screen_id 格式非法: {screen_id}(只允许英文、数字、下划线,且以英文或数字开头;作 yml 文件名)')
        if screen_id.lower() in loaded_ids:
            raise ScreenInfoError(f'screen_id 已存在: {screen_id}')
        # 磁盘查重兜内存查重的盲区:画面加载器只在进程初始化时读合并缓存文件、之后写档触发的重载读的是
        # 内存,加载器里的画面表可以比磁盘旧;磁盘上已有 <screen_id>.yml 而加载器没有这个画面时内存查重
        # 空过,save_screen 随即用新建的空画面重写该分档。复用防线算好的 separated_ids,本步不读盘。
        if screen_id.lower() in separated_ids:
            raise ScreenInfoError(
                f'画面目录下已存在分档文件 {screen_id}.yml,但画面未加载(合并缓存 _od_merged.yml 未包含它);'
                '此时新建会把该文件覆盖成空画面。请先在 GUI 开发工具的画面管理页点「更新合并配置文件」的「更新」'
                '并重启 MCP server 后重试,或换一个 screen_id')
        if screen_name in {s.screen_name for s in loader.screen_info_list}:
            raise ScreenInfoError(f'screen_name 已存在: {screen_name}')
        screen_info = ScreenInfo({
            'screen_id': screen_id, 'screen_name': screen_name,
            'app_id': app_id or '', 'pc_alt': pc_alt, 'area_list': [],
        })
        loader.save_screen(screen_info)
        return ScreenCreateResult(screen_id=screen_id, screen_name=screen_name)

    def list_screen_names(self) -> list[str]:
        """列出全部画面名(排序后,只读,无副作用)。无需游戏在线。

        供 ``goto_screen`` 选导航目标与 ``upsert_screen_area`` 填 goto_list 时查全量;
        screen_name 是画面建档的匹配键,须完全一致。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪时抛出。就绪校验挡的是「初始化在画面
                加载之前失败」(``OneDragonContext.init`` 吞异常、``ready_for_application``
                保持 False,server 照常对外服务)——不校验会静默返回空列表。挡不到合并缓存
                ``_od_merged.yml`` 缺失:那种状态加载器同样为空,本方法只读、没有破坏路径,
                仍返回空列表,不另加防线。
        """
        self._ensure_ready()
        return sorted(s.screen_name for s in self._ctx.screen_loader.screen_info_list)

    def get_screen_detail(self, screen_name: str) -> ScreenDetailResult:
        """读取单个画面档全集(只读):画面级属性 + 全部 area(含 goto_list)+ 路由图可达画面。无需游戏在线。

        ``analyze`` 只回当前帧命中的 area,本方法回建档全集:核对画面建档、查「从这里能 goto 到哪」、
        看候选画面的 id_mark 配置用。area 字段集与 ``upsert_screen_area`` 能写的字段一致——该写入对同名
        area 是整体覆盖(``ScreenInfo.upsert_area``),读回的档不全时照着回写会丢字段。``goto_neighbors``
        是路由图(Floyd 预计算的任意两点最短路径,``ScreenContext.init_screen_route``)上从本画面可达的全部
        画面,**含多跳**,不只是本画面 goto_list 直接列出的目标;一跳直达的目标看 ``areas[].goto_list``。

        Args:
            screen_name: 画面名(与画面建档的 screen_name 完全一致)。

        Returns:
            画面档全集:画面级属性(screen_name / screen_id / app_id / pc_alt)、按建档顺序的全部 area、
                路由图可达画面名(排序)。不返回 area 级 pc_alt:它是画面级 pc_alt 抄到每个 area 上的
                运行时派生副本(yml 不落这个字段;加载画面时抄一次,``ScreenInfo.upsert_area`` 挂载
                区域时抄送),读它得不到画面级之外的信息;对外只有画面级 pc_alt 一个口径。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪时抛出。就绪校验挡的是「初始化在画面
                加载之前失败」(``OneDragonContext.init`` 吞异常、``ready_for_application``
                保持 False,server 照常对外服务)——不校验则画面名查找的失败被包装成「画面名未找到」
                而示例表是空的,文案指向画面名写错,实际是上下文没起来。挡不到合并缓存
                ``_od_merged.yml`` 缺失:那种状态加载器同样为空,本方法只读、没有破坏路径,
                仍走画面名未找到,不另加防线。
            ScreenInfoError: 画面名未找到(文案带既有画面名示例,见 ``_screen_not_found_error``)。
        """
        self._ensure_ready()
        try:
            screen_info = self._ctx.screen_loader.get_screen(screen_name)  # 未找到抛裸 Exception
        except Exception as e:  # noqa: BLE001 裸 Exception 统一转 ScreenInfoError(带画面名示例)
            raise _screen_not_found_error(self._ctx.screen_loader, screen_name, e) from e
        # color_range / goto_list 直取拿到的是加载器里活区域上的可变容器(goto_list 还是路由图的边):返回副本,
        # 调用方改返回值时改不到建档。MCP 通道另有 from_backend 里 asdict 的深拷贝兜底,副本是给不经 MCP 的
        # 进程内调用方留的;其余字段是不可变的标量、None 或现拼的列表,直取。
        areas = [
            ScreenAreaDetail(
                area_name=a.area_name,
                area_type=a.area_type.value,
                id_mark=a.id_mark,
                pc_rect=[a.rect.x1, a.rect.y1, a.rect.x2, a.rect.y2],
                text=a.text,
                lcs_percent=a.lcs_percent,
                template_id=a.template_id,
                template_sub_dir=a.template_sub_dir,
                template_match_threshold=a.template_match_threshold,
                color_range=None if a.color_range is None else [list(pair) for pair in a.color_range],
                goto_list=list(a.goto_list),
                gamepad_key=a.gamepad_key,
            )
            for a in screen_info.area_list
        ]
        route_map = self._ctx.screen_loader.screen_route_map.get(screen_name, {})
        goto_neighbors = sorted(
            to for to, route in route_map.items()
            if to != screen_name and route is not None and route.can_go)
        return ScreenDetailResult(
            screen_name=screen_name, screen_id=screen_info.screen_id, app_id=screen_info.app_id,
            pc_alt=screen_info.pc_alt, area_count=len(areas), areas=areas, goto_neighbors=goto_neighbors)

    def _find_area_click_point(self, image: 'MatLike', screen_info: ScreenInfo,
                               area: ScreenArea) -> Point | None:
        """在截图内定位 area 的可点击点(1080p 画面坐标);找不到返 None。

        与 op 层 ``screen_utils.find_and_click_area`` 同一套匹配逻辑(文本走 OCR + LCS、
        模板走 ``crop_and_match_template``),只定位不点击;纯定位区(无 text 无 template)
        直接回 ``area.center``。模板命中值是裁剪图内的坐标,加 ``area.rect.left_top``
        换算回画面坐标。

        Args:
            image: 游戏截图,RGB ``ndarray``(``controller.get_screenshot`` 的产物,原样喂给
                OCR / 模板匹配,不另做通道转换)。
            screen_info: area 所属的画面档;本方法只按 area 定位,不读它。
            area: 要定位的区域,取自画面档(``screen_loader.get_area``)。
        """
        if area.is_text_area:
            ocr_result_list = self._ctx.ocr_service.get_ocr_result_list(
                image=image, rect=area.rect, color_range=area.color_range)
            for ocr_result in ocr_result_list:
                if str_utils.find_by_lcs(gt(area.text, 'game'), ocr_result.data,
                                         percent=area.lcs_percent):
                    return ocr_result.center
            return None
        if area.is_template_area:
            mrl = self._ctx.tm.crop_and_match_template(
                image, area.rect, area.template_sub_dir, area.template_id,
                threshold=area.template_match_threshold)
            if mrl.max is None:
                return None
            return mrl.max.center + area.rect.left_top
        return area.center

    def goto_screen(self, target_screen_name: str, max_steps: int = 10) -> GotoScreenResult:
        """沿建档 goto_list 路由导航到目标画面。操作类(会实际点击游戏)。

        复用 op 层 round_by_goto_screen 的同一套路由图(screen_loader 用 Floyd 预计算),
        供 MCP agent 手工导航用。路由取决于画面档 goto_list 的建档完整度:「无路径」中断
        = 两画面间的跳转边未建档,补 area 的 goto_list 而非硬试坐标。
        每步点击后等 ``_GOTO_SCREEN_TRANSITION_WAIT`` 秒转场再识别。

        Args:
            target_screen_name: 目标画面名(与 screen_info 的 screen_name 完全一致)。
            max_steps: 最多点击次数(防路由环 / 坏边打转)。

        Returns:
            导航结果:arrived=True 到达;False 为正常中断结果(current_screen / steps
                带现场,reason 带原因)——导航中断是带现场的业务多态,不走异常通道。

        Raises:
            BackendNotReadyError: ``ZContext`` 未就绪或游戏窗口未就绪。
            ScreenInfoError: 目标画面不存在;或目标画面没有可匹配的 id_mark(到达判定
                不可能成立)。两步目标校验都排在任何点击之前。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or not controller.is_game_window_ready:
            raise BackendNotReadyError('游戏窗口未就绪')
        # 目标校验两步都排在任何点击之前;只读建档数据,但排在窗口就绪校验之后,调用仍需游戏在线。
        # 存在性用画面名全集判,不依赖 screen_loader.get_screen 的裸 Exception。
        known = {s.screen_name for s in self._ctx.screen_loader.screen_info_list}
        if target_screen_name not in known:
            raise ScreenInfoError(f'目标画面不存在: {target_screen_name}(用 list_screen_names 查全量)')
        # 画面识别的判据是「存在可匹配的 id_mark 且全部命中」(screen_utils.is_target_screen),
        # 没有可匹配 id_mark 的画面永远识别不到,以它为目标时到达判定不可能成立;不预检会先沿
        # 路由点若干次,再以「无路径 / 未命中 / 无法识别」之一中断,指引不对症。
        target_info = self._ctx.screen_loader.get_screen(target_screen_name)
        if not any(a.id_mark and a.can_match for a in target_info.area_list):
            raise ScreenInfoError(
                f'目标画面没有可匹配的 id_mark,无法确认到达: {target_screen_name}'
                '(先用 upsert_screen_area 给它补 id_mark 区域)')
        steps: list[str] = []
        current: str | None = None

        def interrupted(reason: str) -> GotoScreenResult:
            """导航中断的统一出口(带现场,业务多态而非异常)。"""
            return GotoScreenResult(arrived=False, current_screen=current,
                                    steps=steps, reason=reason)

        # 循环前不调 controller.active_window()(手动输入族 click_game 等会在动作前调):游戏窗口
        # 不在前台时第一跳可能只起到激活窗口的作用,下一轮重新识别后再点同一出口,多耗一步。
        for _ in range(max(1, max_steps)):
            # 对齐 analyze:controller.get_screenshot 返 ndarray;
            # controller.screenshot() 返 (image, 时间) 元组,不能直接喂识别。
            image = self._ctx.controller.get_screenshot(independent=False)
            if image is None:
                return interrupted('截图失败')
            current = screen_utils.get_match_screen_name(self._ctx, image)
            if current is None:
                return interrupted(
                    '当前画面无法识别(过渡帧、未建档、当前画面档没有可匹配的 id_mark,或有可匹配 id_mark 但本帧未命中);'
                    '过渡帧可稍后重试;未建档可先 analyze_screen 判现状;'
                    '已建档但没有可匹配 id_mark 的画面重试无用,用 click_game 手动点击离开或用 upsert_screen_area 补 id_mark;'
                    '有可匹配 id_mark 但重试后仍未命中时,用 analyze_screen 看候选画面、get_screen_detail 看候选画面的 id_mark 配置:'
                    'id_mark 本身不稳定就换成每次进该画面都稳定出现的一条,'
                    '当前是候选画面的另一种状态时,该画面换不到不被遮挡的稳定 id_mark 才为这种状态新建画面并设它自己的 id_mark,'
                    '能换就换,或用 click_game 手动点击离开(id_mark 须全部命中才识别,追加不生效)')
            self._ctx.screen_loader.update_current_screen_name(current)
            if current == target_screen_name:
                return GotoScreenResult(arrived=True, current_screen=current, steps=steps, reason=None)
            route = self._ctx.screen_loader.get_screen_route(current, target_screen_name)
            if route is None or not route.can_go or not route.node_list:
                return interrupted(
                    f'路由图中无 {current} -> {target_screen_name} 的路径(画面档 goto_list 未建档)')
            node = route.node_list[0]
            screen_info = self._ctx.screen_loader.get_screen(current)
            area = self._ctx.screen_loader.get_area(current, node.from_area)
            to_click = self._find_area_click_point(image, screen_info, area)
            if to_click is None:
                return interrupted(
                    f'画面 {current} 与建档不符:area {node.from_area} 未命中(画面可能已流转,重试或 analyze_screen 核对)')
            # pc_alt 取 area.pc_alt or screen_info.pc_alt:锁光标画面的出口 area 通常不单设 pc_alt,
            # 只按 area 判会落空。gamepad_key 原样透传 area 的值,与 op 层 find_and_click_area 同口径
            # (screen_utils.py):后台模式下带键的出口 area 走手柄动作而不是鼠标消息。
            # SR 蓝本此处不传 gamepad_key,ZZZ 有意偏离以对齐 op 层。
            if not self._ctx.controller.click(to_click, pc_alt=area.pc_alt or screen_info.pc_alt,
                                              gamepad_key=area.gamepad_key):
                return interrupted(f'点击 {current}/{node.from_area} 失败')
            steps.append(f'{current} --{node.from_area}--> {node.to_screen}')
            self._ctx.screen_loader.update_current_screen_name(node.to_screen)
            time.sleep(_GOTO_SCREEN_TRANSITION_WAIT)  # 等转场动画,下一轮截图再识别
        return interrupted(f'超过 max_steps={max_steps} 步未到达 {target_screen_name}(路由可能成环)')

    def close_game(self) -> str:
        """关闭游戏(发关闭窗口信号,秒级,不走运行槽)。

        controller.close_game() 内部 try/except 吞异常(log)、不返成功标志,
        故无法区分关成功/失败 —— 返「已发送关闭信号」,用 check_game_window 验证。

        Returns:
            '已发送关闭游戏信号,可用 check_game_window 验证'。

        Raises:
            BackendNotReadyError: ZContext 未就绪或游戏窗口未就绪时抛。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or not controller.is_game_window_ready:
            raise BackendNotReadyError('游戏窗口未就绪')
        controller.close_game()
        return '已发送关闭游戏信号,可用 check_game_window 验证'

    def click_game(self, x: int | float, y: int | float, press_time: float = 0.1, pc_alt: bool = False) -> bool:
        """点击游戏窗口内指定坐标(1080p 游戏空间,同源 screen_info pc_rect)。操作类。

        坐标经控制器自动缩放到真实屏幕。坐标不在游戏窗口内时控制器返 False(不点击)。

        Args:
            x, y: 默认分辨率(1920×1080)下的游戏窗口坐标。
            press_time: >0 时长按若干秒。
            pc_alt: 点击前是否先按住 Alt 解锁光标。大世界等 ``pc_alt=true`` 画面必需
                (绝区零会锁光标,不按 Alt 点击落空);其余画面保持 False。

        Returns:
            True=点击已发出;False=坐标不在游戏窗口内,未点击(正常结果,非错误)。

        Raises:
            BackendNotReadyError: ZContext 未就绪或游戏窗口未就绪时抛。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or not controller.is_game_window_ready:
            raise BackendNotReadyError('游戏窗口未就绪')
        controller.active_window()
        return controller.click(Point(int(x), int(y)), press_time=press_time, pc_alt=pc_alt)

    def key_tap(self, key: str, press_time: float = 0.0) -> str:
        """键盘按键:``press_time=0`` 短按(tap),``press_time>0`` 长按(press→保持→release)。操作类。

        覆盖框架 ``btn_controller`` 能发的键:移动 ``w``/``a``/``s``/``d``、交互 ``f``、
        ``esc``、``space`` 等。键名沿用框架约定。需游戏窗口就绪。

        Args:
            key: 按键名(如 ``'w'``/``'f'``/``'esc'``/``'space'``)。
            press_time: >0 时长按若干秒(如移动长按 1-2s);=0 短按。

        Returns:
            确认文案(「已按下 <key>」/长按附时长)。

        Raises:
            BackendNotReadyError: ZContext / 游戏窗口未就绪时抛。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or not controller.is_game_window_ready:
            raise BackendNotReadyError('游戏窗口未就绪')
        controller.active_window()
        if press_time > 0:
            controller.btn_controller.press(key, press_time=press_time)
            return f'已长按 {key}(press_time={press_time}s)'
        controller.btn_tap(key)
        return f'已按下 {key}'

    def drag(self, x1: int | float, y1: int | float, x2: int | float, y2: int | float, duration: float = 1.0) -> str:
        """鼠标按住拖拽:从 (x1,y1) 拖到 (x2,y2),持续 duration 秒。操作类。

        1080p 游戏空间坐标(同 screen_info ``pc_rect``)。覆盖刮刮卡刮开、八卦收集
        来回拖、咖啡拖动等。需游戏窗口就绪。

        Args:
            x1, y1: 起点坐标(1920×1080)。
            x2, y2: 终点坐标。
            duration: 拖拽持续秒数(默认 1.0)。

        Returns:
            确认文案(「已拖拽 (x1,y1)→(x2,y2)」)。

        Raises:
            BackendNotReadyError: ZContext / 游戏窗口未就绪时抛。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or not controller.is_game_window_ready:
            raise BackendNotReadyError('游戏窗口未就绪')
        controller.active_window()
        controller.drag_to(Point(int(x2), int(y2)), start=Point(int(x1), int(y1)), duration=duration)
        return f'已拖拽 ({int(x1)},{int(y1)})→({int(x2)},{int(y2)})'

    def input_text(self, text: str, use_clipboard: bool | None = None) -> InputTextResult:
        """向当前焦点输入框输入文本(账号/密码等)。操作类。

        use_clipboard=None → 跟随 ``game_config.type_input_way``(同 ``EnterGame``);
        True/False → 强制剪贴板/逐键。输入前激活游戏窗口(键盘注入 / Ctrl+V 均需前台焦点)。

        Args:
            text: 要输入的文本。
            use_clipboard: True=剪贴板(copy_and_paste,支持中文/特殊字符);
                False=逐键(controller.input_str);None=跟随全局配置。

        Returns:
            实际输入方式与脱敏文本。

        Raises:
            BackendNotReadyError: ZContext 未就绪或游戏窗口未就绪时抛。
        """
        self._ensure_ready()
        controller = self._ctx.controller
        if controller is None or not controller.is_game_window_ready:
            raise BackendNotReadyError('游戏窗口未就绪')
        use_cb = self._resolve_use_clipboard(use_clipboard)
        controller.active_window()
        if use_cb:
            PcClipboard.copy_and_paste(text)
            method = 'clipboard'
        else:
            controller.input_str(text)
            method = 'keyboard'
        return InputTextResult(method=method, masked_text=mask_text(text))

    def _resolve_use_clipboard(self, use_clipboard: bool | None) -> bool:
        """解析输入方式:非 None 原样返回;None 读 game_config.type_input_way(== CLIPBOARD 则 True)。"""
        if use_clipboard is not None:
            return use_clipboard
        return self._ctx.game_config.type_input_way == TypeInputWay.CLIPBOARD.value.value

    def start_run(
        self,
        source: str,
        op_factory: 'Callable[[ZContext], Operation]',
        display_name: str | None = None,
    ) -> tuple[bool, Future | None]:
        """触发运行(op 原语入口,供 open_game 等经适配器调用)。

        单跑道委托 ``run_slot._start``(op 路径):已有运行在进行时返回 ``ok=False``，
        适配器据此 raise 受理拒绝（``RunStartRefusedError``，见 ``run_refusal_error``）；
        其余由 RunSlot 在后台线程内执行 operation。
        单跑道互斥由 ``run_slot._start`` 锁内 check-then-submit 原子保证。

        Args:
            source: 触发方标识，如 ``"mcp"``/``"http"``。
            op_factory: operation 构造器，由适配器提供。
            display_name: op 路径定位标识(如 op_id);None 时 _run 内 fallback 类名。

        Returns:
            ``(ok, future)``：``ok=False`` 表示已有运行在进行(``future=None``)；
            ``ok=True`` 表示已启动，``future`` 可供阻塞 await 取结果。
        """
        return self.run_slot._start(source, op_factory=op_factory, display_name=display_name)

    def run_one_dragon(self, source: str) -> tuple[bool, Future | None]:
        """按当前一条龙配置启动完整一条龙运行(app 路径,经 ``_start_app``)。"""
        self._ensure_ready()
        return self._start_app(source, application_const.ONE_DRAGON_APP_ID, application_const.DEFAULT_GROUP_ID)

    def run_standalone_app(self, source: str, app_id: str | None = None) -> tuple[bool, Future | None]:
        """启动独立应用；app_id 为空时使用 GUI 当前选中的独立应用(app 路径,经 ``_start_app``)。"""
        self._ensure_ready()
        target_app_id = app_id or self._ctx.standalone_app_config.active_app_id
        if not target_app_id:
            raise BackendNotReadyError('未选择独立应用')
        if not self._ctx.run_context.is_app_registered(target_app_id):
            raise BackendNotReadyError(f'应用 {target_app_id} 未注册')
        if not self._ctx.run_context.is_app_standalone_available(target_app_id):
            raise BackendNotReadyError(f'应用 {target_app_id} 只能通过固定入口运行')
        return self._start_app(source, target_app_id, application_const.DEFAULT_GROUP_ID)

    def _start_app(self, source: str, app_id: str, group_id: str) -> tuple[bool, Future | None]:
        """app 路径统一入口:委托 ``run_slot._start`` 的 app 分派。

        ``refresh_config`` 作为钩子注入槽线程:仅在 ``_start`` 赢锁后、``run_application``
        前执行(拒绝路径不进 ``_run``,不刷新),修原 ``run_one_dragon``/``run_standalone_app``
        的刷新竞态;``instance_idx`` 由 ``_run`` 在刷新后重读(可能切实例)。

        Args:
            source: 触发方标识。
            app_id: 应用 id(同时作唯一标识 op_id)。
            group_id: 应用组 id。

        Returns:
            ``(ok, future)``:``ok=False`` 表示单跑道已有运行在跑。
        """
        return self.run_slot._start(
            source, app_id=app_id, group_id=group_id,
            instance_idx=self._ctx.current_instance_idx,
            refresh_config=self._refresh_runtime_config,
        )

    def list_applications(self) -> ApplicationListResult:
        """列出当前实例可运行应用和独立应用选择状态(只读路径,不刷新配置)。"""
        self._ensure_ready()
        configured_active_app_id = self._ctx.standalone_app_config.active_app_id
        active_standalone_app_id = (
            configured_active_app_id
            if self._ctx.run_context.is_app_standalone_available(configured_active_app_id)
            else None
        )
        standalone_app_ids = {
            app_id
            for app_id in self._ctx.standalone_app_config.app_list
            if self._ctx.run_context.is_app_standalone_available(app_id)
        }
        group_config = self._ctx.app_group_manager.get_one_dragon_group_config(self._ctx.current_instance_idx)
        enabled_map = {item.app_id: item.enabled for item in group_config.app_list}

        # 固定入口应用不通过通用应用总览暴露。
        app_ids = self._ctx.run_context.standalone_apps

        applications: list[ApplicationInfo] = []
        for app_id in app_ids:
            factory = self._ctx.run_context._application_factory_map.get(app_id)
            try:
                app_name = self._ctx.run_context.get_application_name(app_id)
            except Exception:  # noqa: BLE001 应用列表用于展示，跳过异常名称
                app_name = app_id
            try:
                app_description = _app_description(factory) if factory is not None else ''
            except Exception:  # noqa: BLE001 应用列表用于展示，跳过异常描述
                app_description = ''
            applications.append(ApplicationInfo(
                app_id=app_id,
                app_name=app_name,
                description=app_description,
                enabled_in_one_dragon=enabled_map.get(app_id, False),
                in_standalone_list=app_id in standalone_app_ids,
                is_active_standalone=app_id == active_standalone_app_id,
            ))
        return ApplicationListResult(
            current_instance_idx=self._ctx.current_instance_idx,
            active_standalone_app_id=active_standalone_app_id,
            applications=applications,
        )

    def list_predefined_teams(self) -> PredefinedTeamListResult:
        """列出当前实例的预备编队(只读,过滤 ``TeamConfig`` 自动补的占位)。

        返回真实配队(idx/name/auto_battle/agent_id_list/weakness_list);
        ``weakness_list`` 为中文弱点(防卫战配置优先,没配取角色伤害属性);
        ``idx`` 可直接喂给 ``ChoosePredefinedTeam`` op 的 ``target_team_idx_list``。

        快照语义(对齐 ``list_applications``):读当前进程缓存的 ``team_config``,
        不主动刷新;GUI 改 yml 后需重载实例 / 跑 app 触发刷新缓存才反映。
        """
        self._ensure_ready()
        team_cfg = self._ctx.team_config
        raw_count = len(team_cfg.get('team_list', []))  # yml 真实队数(不含自动补的占位)
        teams: list[PredefinedTeamItem] = []
        for t in team_cfg.team_list[:raw_count]:
            teams.append(PredefinedTeamItem(
                idx=t.idx, name=t.name, auto_battle=t.auto_battle,
                agent_id_list=list(t.agent_id_list),
                agent_name_list=[getattr(_AGENT_MAP.get(aid), 'agent_name', aid) for aid in t.agent_id_list],
                weakness_list=self._weakness_of_team(t),
            ))
        return PredefinedTeamListResult(
            current_instance_idx=self._ctx.current_instance_idx,
            teams=teams,
        )

    def _get_shiyu_defense_config(self) -> 'ShiyuDefenseConfig | None':
        """取当前实例的防卫战配置(app 未注册 → None;已注册则加载失败向上抛,不吞)。

        先用 ``is_app_registered`` 判(对齐 ``list_applications``),避免框架裸 ``Exception``
        下宽 ``except`` 把 YAML / 类型 / I/O 加载错误也当「未配置」静默吞掉、错误回退弱点。
        """
        if not self._ctx.run_context.is_app_registered(shiyu_defense_const.APP_ID):
            return None
        return self._ctx.run_context.get_config(
            app_id=shiyu_defense_const.APP_ID,
            instance_idx=self._ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )

    def _weakness_of_team(self, team: 'PredefinedTeamInfo') -> list[str]:
        """推导队伍弱点(中文):① 防卫战配置的 weakness_list 优先;② 没配取角色伤害属性。"""
        # ① 防卫战配置
        defense_cfg = self._get_shiyu_defense_config()
        if defense_cfg is not None:
            dc = defense_cfg.get_config_by_team_idx(team.idx)
            if dc is not None and dc.weakness_list:
                weakness = [w.value for w in dc.weakness_list if w != DmgTypeEnum.UNKNOWN]
                if weakness:
                    return weakness
        # ② 没配 → 角色伤害属性(去重,跳过 unknown)
        weakness: list[str] = []
        for agent_id in team.agent_id_list:
            if agent_id == 'unknown':
                continue
            agent = _AGENT_MAP.get(agent_id)
            if agent is not None and agent.dmg_type != DmgTypeEnum.UNKNOWN:
                if agent.dmg_type.value not in weakness:
                    weakness.append(agent.dmg_type.value)
        return weakness

    def query_status(self) -> RunStatusResult:
        """查询当前或最近一次运行状态(单槽,直接委托)。"""
        return self.run_slot._query_status()

    def run_refusal_response(self, hint: str) -> dict:
        """start 类入口被拒（``_start`` 返回 ok=False）时的统一拒绝响应（HTTP 用）。

        Args:
            hint: 各入口按自身协议给出的下一步提示（如先 get_run_status 查现状）。

        Returns:
            ``{started: False, error, source, hint}``；source 为当前/最近运行触发方。
        """
        st = self.query_status()
        return {
            'started': False,
            'error': '已有运行在进行中',
            'source': st.source,
            'hint': hint,
        }

    def run_refusal_error(self, hint: str) -> RunStartRefusedError:
        """start 类入口被拒时的统一拒绝异常（MCP 用，与 HTTP 的 dict 响应同文案）。

        Args:
            hint: 下一步提示（如「先 get_run_status 查状态，必要时 stop_run 后重试」）。

        Returns:
            装配好文案的异常（调用方 raise）。
        """
        st = self.query_status()
        return RunStartRefusedError(f'已有运行在进行中(当前/最近运行来源: {st.source};{hint})')

    def stop(self) -> RunStopResult:
        """停止当前运行(单槽)。无运行时 stopped=False(幂等正常结果,目标态已成立)。

        Returns:
            停止结果:是否发出停止信号、被停运行的触发方(无运行时 None)。
        """
        stopped, source = self.run_slot._stop()
        return RunStopResult(stopped=stopped, source=source if stopped else None)

    async def start(self) -> None:
        """启动服务：在线程池中初始化 ``ZContext``，不阻塞事件循环。

        ``ZContext.init()`` 是同步且可能较重的初始化流程（含 OCR/onnx 模型加载、
        控制器构建等）。通过 ``asyncio.to_thread`` 将其放到默认线程池执行，
        保证事件循环可继续调度其它协程。

        注意：
            ``ctx.init_async()`` 返回 None（fire-and-forget），不可 await；
            要等待初始化真正完成，必须使用 ``asyncio.to_thread(ctx.init)``。
        """
        await asyncio.to_thread(self._ctx.init)

    async def shutdown(self) -> None:
        """关闭服务：在线程池中释放 ``ZContext`` 持有的资源。

        ``ZContext.after_app_shutdown()`` 是同步的清理流程（遥测、战斗上下文、
        框架服务等），同样通过 ``asyncio.to_thread`` 避免阻塞事件循环。
        """
        await asyncio.to_thread(self._ctx.after_app_shutdown)
