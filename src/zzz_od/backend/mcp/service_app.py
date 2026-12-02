"""MCP 应用运行工具：一条龙、独立应用、应用列表与自定义 operation 运行入口。"""

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from zzz_od.backend import operation_flow, operation_registry
from zzz_od.backend.backend_context import ZzzBackendContext
from zzz_od.backend.schemas import (
    AmbiguousCandidatesOut,
    AmbiguousMatchesOut,
    ApplicationListResultOut,
    FlowAmbiguousResult,
    FlowOut,
    OperationDescOut,
    OperationListOut,
    PredefinedTeamListResultOut,
    RunFinishOut,
    RunFinishResult,
    RunStartOut,
    RunStartResult,
)

if TYPE_CHECKING:
    from one_dragon.base.operation.operation_base import OperationResult


def make_run_one_dragon(backend: ZzzBackendContext) -> Callable:
    """构造 ``run_one_dragon`` tool。"""
    async def run_one_dragon(
        block: Annotated[bool, Field(description="False=立刻返回用 get_run_status 查进度(默认);True=阻塞到一条龙结束")] = False,
    ) -> RunStartOut | RunFinishOut:
        """按当前 GUI/配置的一条龙设置启动完整一条龙运行。长耗时(全套应用,可达小时级)。操作类(会控制游戏)。

        跑全套已启用应用用本 tool;单个应用用 run_standalone_app;单个 operation
        用 run_operation。单跑道:已有运行时受理被拒(RunStartRefusedError,
        可先 stop_run 再重试)。消耗周限资源的玩法(防卫战/恶名狩猎等)先向用户确认再跑。
        """
        ok, future = backend.run_one_dragon('mcp')
        if not ok:
            raise backend.run_refusal_error('先 get_run_status 查状态,或 stop_run 停止')
        if not block:
            # 长耗时自动化默认不阻塞 MCP 调用，避免 agent 等待期间失去交互能力。
            st = backend.query_status()
            return RunStartOut.from_backend(RunStartResult(app=st.app, started_at=st.started_at))
        # block=True 只返回最终摘要，不把运行日志塞进 tool 输出。
        result: OperationResult | None = await asyncio.wrap_future(future)
        if result is None:
            return RunFinishOut.from_backend(
                RunFinishResult(success=False, status='一条龙运行结束,但未返回结果'))
        return RunFinishOut.from_backend(RunFinishResult(
            success=result.success,
            status='一条龙运行成功' if result.success else f'一条龙运行失败: {result.status}'))
    return run_one_dragon


def make_run_standalone_app(backend: ZzzBackendContext) -> Callable:
    """构造 ``run_standalone_app`` tool。"""
    async def run_standalone_app(
        app_id: Annotated[str | None, Field(description="独立应用 ID;None=用 GUI「应用运行」当前选中项")] = None,
        block: Annotated[bool, Field(description="False=立刻返回用 get_run_status 查进度(默认);True=阻塞到结束")] = False,
    ) -> RunStartOut | RunFinishOut:
        """启动单个独立应用。操作类(会控制游戏)。

        单个应用用本 tool;全套用 run_one_dragon;单个 operation 用 run_operation。
        可运行应用清单用 list_applications 查。单跑道:已有运行时受理被拒
        (RunStartRefusedError,可先 stop_run 再重试)。消耗周限资源的玩法
        (防卫战/恶名狩猎等)先向用户确认再跑。
        """
        ok, future = backend.run_standalone_app('mcp', app_id=app_id)
        if not ok:
            raise backend.run_refusal_error('先 get_run_status 查状态,或 stop_run 停止')
        if not block:
            # 独立应用也可能跑很久，默认立刻返回并交给 get_run_status 轮询。
            st = backend.query_status()
            return RunStartOut.from_backend(RunStartResult(app=st.app, started_at=st.started_at))
        # block=True 只返回最终摘要，不把运行日志塞进 tool 输出。
        result: OperationResult | None = await asyncio.wrap_future(future)
        if result is None:
            return RunFinishOut.from_backend(
                RunFinishResult(success=False, status='独立应用运行结束,但未返回结果'))
        return RunFinishOut.from_backend(RunFinishResult(
            success=result.success,
            status='独立应用运行成功' if result.success else f'独立应用运行失败: {result.status}'))
    return run_standalone_app


def make_list_applications(backend: ZzzBackendContext) -> Callable[[], ApplicationListResultOut]:
    """构造 ``list_applications`` tool。"""
    def list_applications() -> ApplicationListResultOut:
        """列出当前实例可运行应用、独立应用列表和当前选中项。观察类(只读,不刷新配置)。

        列应用用本 tool;列可运行 operation 用 ``list_operations``。
        """
        return ApplicationListResultOut.from_backend(backend.list_applications())
    return list_applications


def make_get_predefined_teams(backend: ZzzBackendContext) -> Callable[[], PredefinedTeamListResultOut]:
    """构造 ``get_predefined_teams`` tool。"""
    def get_predefined_teams() -> PredefinedTeamListResultOut:
        """列出当前实例的预备编队(只含真实配队,框架自动补的占位项已过滤)。观察类(只读,不改任何状态)。

        按下标选配队用 ``run_operation(zzz_od.operation.choose_predefined_team.ChoosePredefinedTeam,
        {target_team_idx_list:[idx]})``。读当前进程缓存、不主动刷新;GUI 改了配队 yml 后需
        重载实例(如跑一次一条龙 / 独立应用)才反映。
        """
        return PredefinedTeamListResultOut.from_backend(backend.list_predefined_teams())
    return get_predefined_teams


# op_id 两种形态的说明:run_operation / describe_operation / describe_operation_flow 三个工具的
# op_id 走同一套解析,共用一段说明,免得三处各写一份后漂移。
_OP_ID_FORMS = (
    'operation 定位标识 <module>.<ClassName>,可从 list_operations 获取;'
    '也可只传类名短名(大小写敏感;短名依赖 server 进程内的扫描缓存,只覆盖可运行 op,'
    '新写的 op 要等 server 重启后才查得到;应用类与 *Base 基类不在缓存里,只能用完整 op_id)'
)


def make_list_operations(backend: ZzzBackendContext) -> Callable[..., OperationListOut]:
    """构造 ``list_operations`` tool(自定义 operation 运行入口)。"""
    def list_operations(
        query: Annotated[str, Field(description="子串过滤 op_id(大小写不敏感),类名与模块路径里的词都能当关键字,如 'Transport' / 'hollow_zero';空=全量")] = "",
    ) -> OperationListOut:
        """列出可运行的自定义 operation(扫描 ``operation/``、``hollow_zero/`` 与 ``application/`` 承载包)。观察类(纯反射,不实例化,不改任何状态)。

        列 operation 用本 tool;列应用用 ``list_applications``。返回每项的 op_id
        (``<module>.<ClassName>``)与构造参数 schema:用 ``describe_operation`` 看单个
        详情,用 ``run_operation`` 按 op_id 运行。全量清单较长(每项带参数 schema),
        找特定 op 时带 ``query`` 过滤;``total`` 是过滤前的全量数。
        """
        result = operation_registry.scan_operations(backend.ctx)
        return OperationListOut.from_backend(
            operation_registry.filter_operation_list(result, query))
    return list_operations


def make_describe_operation(backend: ZzzBackendContext) -> Callable[[str], OperationDescOut | AmbiguousMatchesOut]:
    """构造 ``describe_operation`` tool(自定义 operation 运行入口)。"""
    def describe_operation(
        op_id: Annotated[str, Field(description=f'{_OP_ID_FORMS};命中多个同名类时返回全部候选')],
    ) -> OperationDescOut | AmbiguousMatchesOut:
        """描述单个 operation 的参数 schema。观察类(纯反射,不实例化,不改任何状态)。

        返回的 description 是该 op 的语义唯一来源(做什么/起终点画面/副作用/参数语义),
        先读它再决定怎么传参。类名短名命中多个同名类时返回全部候选(ambiguous),
        未找到时报错附相似类名建议。
        """
        payload = operation_registry.describe_operation(backend.ctx, op_id)
        if payload.get('ambiguous'):
            return AmbiguousMatchesOut.model_validate(payload)
        return OperationDescOut.model_validate(payload)
    return describe_operation


def make_describe_operation_flow(backend: ZzzBackendContext) -> Callable[[str, bool], FlowOut | AmbiguousCandidatesOut]:
    """构造 ``describe_operation_flow`` tool(自定义 operation 运行入口)。

    核心函数纯反射不依赖 backend.ctx,签名保留 backend 与既有工厂对齐
    (挂接层统一注入模式);MCP / HTTP 同契约走同一核心函数,本工具只做 MCP 面的 Out 包装。
    """
    def describe_operation_flow(
        op_id: Annotated[str, Field(description=f'{_OP_ID_FORMS}。完整形态实时解析,接受任意 Operation 子类含 Application')],
        mermaid: Annotated[bool, Field(description="True 时额外返回 mermaid 字段(flowchart 源码,渲染交给客户端);默认 False 不占返回体")] = False,
    ) -> FlowOut | AmbiguousCandidatesOut:
        """查看单个 operation 的节点流转图(节点/边/诊断)。观察类(只读,不改任何状态),无需游戏在线。

        改 op 的编排审查用(维护类工具,不是完成游戏内容的工具)。describe_operation 看参数 schema,
        本 tool 看节点怎么流转(怎么走/失败走哪/收尾在哪),两者互补;op_id 传完整形态或类名短名,
        与 describe_operation / run_operation 同一套解析。改 op 前先看图了解现状,改完再看图核对。
        纯静态提取零副作用,可在运行前发现断名边/多起点等编排错误。
        工具反映的是 server 进程已加载的代码:改了 op 源码后要先重启 server 再查,否则看到的是旧图。
        """
        payload = operation_flow.describe_operation_flow(op_id, mermaid=mermaid)
        if isinstance(payload, FlowAmbiguousResult):
            return AmbiguousCandidatesOut.from_backend(payload)
        return FlowOut.from_backend(payload)
    return describe_operation_flow


def make_run_operation(backend: ZzzBackendContext) -> Callable:
    """构造 ``run_operation`` tool(自定义 operation 运行入口)。

    按 op_id 运行任意 operation;args 以构造参数 ``cls(ctx, **args)`` 烤进闭包。
    resolve_unique_op + validate_args 在调用方线程先校验,通过后才提交单跑道运行槽。
    """
    async def run_operation(
        op_id: Annotated[str, Field(description=f'{_OP_ID_FORMS};命中多个同名类时报错并列出候选')],
        args: Annotated[dict | None, Field(description="构造参数 dict;JSON 标量/列表/字典,@dataclass+from_dict 参数(如 ChargePlanItem)传 dict 自动反序列化;其余复杂数据类走 application")] = None,
        block: Annotated[bool, Field(description="False=立刻返回用 get_run_status 查进度(默认);True=阻塞到结束")] = False,
    ) -> RunStartOut | RunFinishOut:
        """按 op_id(package.path.ClassName)或类名短名运行任意 operation;args 传构造参数。操作类(会控制游戏)。

        单个 operation 用本 tool;全套用 run_one_dragon;单个应用用
        run_standalone_app。短名命中多个同名类时拒绝并列出候选(防误运行);
        复杂参数先用 describe_operation 看参数与传法。单跑道:已有运行时受理
        被拒(RunStartRefusedError)。读游戏状态用观察类工具
        (如 analyze_screen),别为拿数据造读数 op——op 占单跑道,不是读数接口。
        """
        cls = operation_registry.resolve_unique_op(op_id)
        err = operation_registry.validate_args(cls, args or {})
        if err:
            raise ValueError(err)
        # @dataclass+from_dict 参数的 dict 值反序列化为实例(如 ChargePlanItem)
        coerced_args = operation_registry.coerce_dataclass_params(cls, args or {})
        # 闭包把 cls + args bake 进 op_factory(槽只认统一签名 op_factory(ctx) → Operation)
        def op_factory(ctx):  # noqa: ANN202 闭包签名固定 Callable[[ZContext], Operation]
            return cls(ctx, **coerced_args)
        # display_name 用解析后的完整 op_id:短名传入时也能在运行状态/日志定位到具体 op
        ok, future = backend.run_slot._start(
            'mcp', op_factory=op_factory,
            display_name=f'{cls.__module__}.{cls.__name__}',
        )
        if not ok:
            raise backend.run_refusal_error('先 get_run_status 查状态,或 stop_run 停止')
        if not block:
            st = backend.query_status()
            return RunStartOut.from_backend(RunStartResult(app=st.app, started_at=st.started_at))
        # block=True 只返回最终摘要,不把运行日志塞进 tool 输出。
        result: OperationResult | None = await asyncio.wrap_future(future)
        if result is None:
            return RunFinishOut.from_backend(
                RunFinishResult(success=False, status='operation 运行结束,但未返回结果'))
        # data 是节点编排内部传值通道,偶随顶层 op 透出;非读数接口,无数据为 None
        return RunFinishOut.from_backend(RunFinishResult(
            success=result.success,
            status='operation 运行成功' if result.success else f'operation 运行失败: {result.status}',
            data=result.data))
    return run_operation
