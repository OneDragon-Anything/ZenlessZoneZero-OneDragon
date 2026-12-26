# 后端服务层架构

> `ZzzBackendContext` 是 `ZContext` 之上的传输无关 backend。它不关心调用方来自 MCP、HTTP 还是 GUI 管理页，只提供稳定的业务方法和运行状态。

## 概览

```mermaid
flowchart TB
    Entry["entry/server.py"] --> Backend["backend_context.py<br/>ZzzBackendContext + RunSlot"]
    Backend --> ZContext["ZContext<br/>截图/OCR/控制器/Application"]
    Backend --> RunSlot["RunSlot(单跑道)<br/>app 路径委托 run_application<br/>op 路径自管 start_running/execute/stop_running"]
    Backend --> OpRegistry["operation_registry.py<br/>自定义 op 扫描/op_id 解析/args 校验"]
    Backend --> OpFlow["operation_flow.py<br/>op 节点流转图:静态提取/诊断/渲染"]
    Backend --> Schemas["schemas.py<br/>传输无关 dataclass"]
    Backend --> MCPBase["mcp/app.py<br/>基础 MCP tools"]
    Backend --> MCPService["mcp/service_app.py<br/>应用运行 + 自定义 op tools"]
    MCPBase --> MCPPrompts["mcp/prompts.py<br/>MCP prompts"]
    Backend --> HTTPBase["http/routes.py<br/>基础 HTTP routes"]
    Backend --> HTTPService["http/service_routes.py<br/>应用运行 + 自定义 op routes + /health"]
```

## 模块布局

```text
src/zzz_od/backend/
  schemas.py             # 传输无关 dataclass（AnalyzeScreenResult / RunStopResult / AreaMutationResult 等）
                         # + MCP 输出模型 *Out(BaseModel)（字段语义经 outputSchema 对模型可见）
  backend_context.py     # ZzzBackendContext + RunSlot（单槽，app/op 分派）+ 异常件与拒绝 helper
  operation_registry.py  # 自定义 op 扫描 / op_id 解析 / args 校验（纯反射，不实例化）
  operation_flow.py      # op 节点流转的静态提取 / 诊断 / 渲染
  mcp/
    app.py               # create_mcp_server + 基础 game tools
    service_app.py       # list_applications / run_one_dragon / run_standalone_app / list_operations / describe_operation / describe_operation_flow / run_operation
    config_app.py        # 配置七件套（ConfigError 异常通道 + *Out / str 确认文案）
    prompts.py           # MCP prompt 案例与注册
  http/
    routes.py            # register_http_routes + 基础 /game/* handler
    service_routes.py    # /health + 应用运行 + 自定义 op HTTP handler
  entry/
    server.py            # create_app / uvicorn 入口
```

## ZzzBackendContext

`ZzzBackendContext` 持有一个 `ZContext`，由服务入口注入。除运行槽委托入口（`start_run` / `query_status` / `stop`）、运行受理被拒时的文案装配（`run_refusal_response` / `run_refusal_error`，只读运行状态）与生命周期方法（`start` / `shutdown`）外，对外方法在进入业务逻辑前先检查 `ctx.ready_for_application`。

| 方法 | 作用 | 返回 |
|---|---|---|
| `check_window()` | 查询游戏窗口状态 | `WindowStatus` |
| `capture()` | 截取当前游戏画面 | RGB `MatLike` |
| `analyze()` | 截图 + OCR + 画面匹配 | `AnalyzeScreenResult`；失败 raise `AnalyzeScreenError` |
| `create_screen(...)` | 新建空画面档（无 area，写 yml + reload，无需游戏在线）；画面级属性 `app_id` / `pc_alt` 建后不可改。写入前校验 `screen_id` 格式，并按加载器内存里的画面表对 `screen_id`（不区分大小写）与 `screen_name` 查重 | `ScreenCreateResult`；校验失败 raise `ScreenInfoError` |
| `upsert_screen_area(...)` / `delete_screen_area(...)` | 画面 area 增删（写 yml + reload，无需游戏在线）；`upsert_screen_area` 写入前校验 `goto_list` 的目标画面都已建档（不支持先写跳转边、后建画面） | `AreaMutationResult`；校验失败 raise `ScreenInfoError` |
| `get_screen_detail(...)` | 读取单个画面档全集（画面级属性 + 全部 area + 路由图可达画面；只读，无需游戏在线） | `ScreenDetailResult`；画面名未找到 raise `ScreenInfoError` |
| `delete_screen(...)` | 删除整个画面档（删分档 yml + 重写合并缓存 + reload，无需游戏在线）；仍被其他画面的跳转边指向时拒绝并列出引用方 | `ScreenDeleteResult`；校验失败 raise `ScreenInfoError` |
| `list_screen_names()` | 列出服务进程已加载的全部画面名（排序，只读，无需游戏在线）；供选 `goto_screen` 的目标与填 `goto_list` 时查全量 | `list[str]` |
| `goto_screen(...)` | 沿建档路由（area 的 `goto_list` 构成的路由图，与 op 层 `round_by_goto_screen` 共用同一张）逐跳点击，导航到目标画面（需游戏窗口就绪）；点击前校验目标画面存在且有可匹配的 `id_mark`，每步点击后等转场再识别下一画面。`max_steps` 是点击预算：只限制点击次数，每次点击后都会识别，预算用完且未到达才中断 | `GotoScreenResult`；目标校验失败 raise `ScreenInfoError`；导航中断（无路径 / 当前画面无法识别 / 出口 area 未命中 / 点击失败 / 预算用尽未到达等）是 `arrived=False` 的正常结果、带现场（`current_screen` / `steps` / `reason`），不 raise |
| `click_game(...)` / `key_tap(...)` / `drag(...)` / `input_text(...)` | 鼠标点击 / 键盘按键 / 拖拽 / 文本输入（需游戏窗口就绪） | `bool`（False=不在窗口内）/ 确认文案 `str` / 确认文案 `str` / `InputTextResult` |
| `start_run(source, op_factory, display_name=None)` | 启动 operation（op 路径，供 `open_game` / `run_operation` 经适配器调用） | `(ok, future)`；`ok=False` 时适配器 raise `RunStartRefusedError` |
| `run_one_dragon(source)` | 按当前配置启动完整一条龙（app 路径） | `(ok, future)` |
| `run_standalone_app(source, app_id=None)` | 启动独立应用（app 路径） | `(ok, future)` |
| `list_applications()` | 列出当前实例可运行应用和独立应用选择状态（只读，不刷新配置） | `ApplicationListResult` |
| `query_status()` | 查询当前或最近一次运行状态（单槽，直接委托） | `RunStatusResult` |
| `stop()` | 发出停止信号（单槽） | `RunStopResult`（`stopped=False` = 无运行的幂等正常结果） |
| `close_game()` | 发关闭窗口信号，不走运行槽 | `str` |

画面写入还受[画面加载与保存约定](../../screen_scope_design.md#编辑与保存)约束。应用已就绪时，
若基础配置加载失败，仍须拒绝写入并通过 `ScreenInfoError` 报告失败。区域增删只编辑副本，
保存成功后才能在后续查询和其它保存中看到结果。

### 错误通道与异常件

失败走异常通道（MCP 层转 tool error、HTTP 层转受控错误响应），成功返回体只含有效数据、不带 success/error 机制字段。异常件（定义在 `backend_context.py`，`ConfigError` 在 `mcp/config_app.py`）：

| 异常 | 语义 | 消费方 |
|---|---|---|
| `BackendNotReadyError` | `ZContext` / 控制器 / 游戏窗口未就绪（含画面建档方法的入口就绪检查） | MCP 透传 + HTTP 503 |
| `AnalyzeScreenError` | `analyze` 各失败分支统一归它（窗口未就绪 / 截图失败 / 读图失败 / 识别内部异常），异常文本带现场 | MCP 透传 + HTTP 503 |
| `ScreenInfoError` | 画面建档校验失败（area 增删入参 / 引用校验 / `goto_list` 目标画面校验；路由导航的目标画面校验——目标画面不存在或没有可匹配的 `id_mark`；新建画面的入参校验；删除画面的引用方检查——画面仍被其他画面的跳转边指向），画面名未找到经 `_screen_not_found_error` 统一构造文案（带既有画面名示例） | 仅 MCP 通道（HTTP 无 area / 画面档读取 / 删除 / 导航 / 新建画面端点） |
| `RunStartRefusedError` | 运行受理被拒（单跑道已有运行）——backend 保 `(ok, future)` 契约不 raise，适配器 ok-check 后 raise `run_refusal_error(hint)` / HTTP 用 `run_refusal_response(hint)` 构造同文案拒绝响应 | MCP raise / HTTP 拒绝 JSON |
| `ConfigError` | 配置读写校验失败（文案带可用值或提示） | 仅 MCP 通道（HTTP 无 config 端点） |

> 自定义 operation 运行入口（`list_operations` / `describe_operation` / `run_operation` / `describe_operation_flow`）不经过 `ZzzBackendContext` 方法，而是由 MCP / HTTP 适配器直接调用 `operation_registry`（扫描 / 解析 / 校验）+ `operation_flow`（节点流转图）+ `run_slot._start`（op 路径），详见 [http.md](http.md)。

## 运行槽

`ZzzBackendContext` 只持有**一个** `RunSlot`，所有运行（一条龙 / 独立应用 / `open_game` / 自定义 op）都经 `run_slot._start` 进入同一条单跑道。槽只做两件事：**单跑道调度** + **终态固化**；执行序列在槽内按 app / op 分派。

| 路径 | 触发入口 | 执行序列 | 进度句柄 | 结果来源 |
|---|---|---|---|---|
| **app** | `run_one_dragon` / `run_standalone_app` | 委托 `run_application`（复用 GUI/CLI 共享入口，内含 `start_running` / 绑定 / `execute` / `stop_running`） | `run_context.current_application` | `run_context.last_application_result` |
| **op** | `open_game` / `run_operation`（自定义 op） | 槽自己 `start_running → op_factory(ctx) → op.execute() → stop_running` | 槽内 `current_op` | `op.execute()` 返回值 |

- **单跑道互斥**收进 `_start` 锁内：`future` 未完成检查与 `executor.submit` 在同一把锁中原子完成（check-then-submit），消除跨槽 check-then-act 竞态；框架层 `run_context.start_running` 不可重入是第二重保证。
- **字段**（单一事实源）：`source`、`op_id`（app 路径=app_id、op 路径=`package.path.ClassName` 或类名）、`run_type`（`APPLICATION` / `OPERATION`）、`app`（展示名，`_run` 内固化）、`started_at` / `finished_at`、`terminal_state`、`last_status`、`failed_node`、`current_op`（op 路径回填，app 路径为 `None`）。
- **终态固化**：`_run` 用顶层 try/except/finally 包裹，任何路径（含 `refresh_config` / `run_application` 抛异常）都固化 `terminal_state`，避免卡 `RUNNING`。
- **进度读取**统一：`_query_status` 在运行态读 `progress = current_op or run_context.current_application`（Application 也是 Operation，都有 `_current_node` / `node_retry_times`）；终态读固化的 `terminal_state`。
- **配置刷新**：app 路径把 `_refresh_runtime_config` 作为 `refresh_config` 钩子注入 `_run`（槽线程内、`_start` 已赢锁后、`run_application` 前执行）——拒绝路径不进 `_run`，因此不刷新，修原跨方法刷新竞态；`current_instance_idx` 在刷新后重读（可能切实例）。`list_applications` 是只读路径，**不**刷新配置。
- **stop**：`_stop` 对未完成运行调 `run_context.stop_running()` 发信号；operation 实际退出有过渡期，期间 `_query_status` 仍报 `running`（`RunState` 无 `STOPPING` 态，沿用现状）。

`ZzzBackendContext.query_status()` 和 `ZzzBackendContext.stop()` 各自塌缩为一次 `run_slot._query_status()` / `_stop()`，不再跨槽仲裁。

## 自定义 operation 运行入口

`operation_registry.py` 提供「按 operation 运行」的通用能力（不框死为调试；当前主用于开发者复现 bug 时逐个 op 精确定位，未来智能体可经此自由组合 op）：

- `scan_operations(ctx, refresh=False)`：扫描 `zzz_od.operation` + `zzz_od.hollow_zero` + `zzz_od.application` 承载包，三重过滤（`__module__` 守卫 + 显式抽象基类集 + `*Base` 兜底 + 排除 `Application` 子类），纯反射 `__init__` 参数（**不实例化**），结果缓存。
- `filter_operation_list(result, query='')`：按 `query` 子串过滤扫描结果（大小写不敏感、首尾空白忽略，匹配完整 `op_id`——类名是它的后缀，模块路径里的词也可作关键字；空 = 全量），返回 `OperationListQueryResult`（`total` 是过滤前的全量数，`failures` 不参与过滤）。MCP `list_operations` 与 HTTP `GET /game/operations` 共用，单源保证两侧契约一致。
- `resolve_op_class(op_id)`：按 `<dotted module path>.<ClassName>` 解析出 Operation 子类（`importlib` + `__module__` 守卫 + `issubclass(cls, Operation)`）。
- `match_short_name(name)`：类名短名匹配——只在扫描缓存里按类名精确匹配（大小写敏感），返回命中的扫描条目（0 条 / 1 条 / 多条）；入参含点（完整 op_id 形态）时返回 `None`，由调用方改走 `resolve_op_class`。短名的覆盖面就是 `scan_operations` 的清单，应用类与基类不在缓存里，只能用完整 op_id 查。
- `resolve_unique_op(identifier)`：运行入口的唯一解析——入参含点按完整 op_id 走 `resolve_op_class`（不读扫描缓存）；不含点按类名短名查 `match_short_name`，唯一命中返回该类，多命中抛 `ValueError` 并列出全部候选 op_id（防误运行），未找到抛带相似类名建议的 `ValueError`。
- `validate_args(cls, args)`：校验必填参数齐全 + 参数类型可传入(JSON 标量/列表/字典,或 `@dataclass`+`from_dict` 可从 dict 反序列化);其余复杂数据类拒绝(提示走 application)+ 值可 JSON 序列化。
- `coerce_dataclass_params(cls, args)`：实例化前把 `@dataclass`+`from_dict` 参数的 dict 值用 `from_dict` 反序列化为实例(如 `ChargePlanItem`);`run_operation` 构造 op 前调用,使这类参数可经 JSON dict 传入。
- `describe_operation(ctx, op_id)`：纯反射返回 op 的参数 schema(每个参数标 `json_serializable` + `coercible`——后者表示 `@dataclass`+`from_dict` 可从 dict 反序列化;整体 `debuggable` = 必填参数都可传入)。`op_id` 同样支持完整形态或类名短名：短名唯一命中返回单条描述且 `op_id` 回填完整形态；多命中返回 `{ambiguous, count, matches[]}` 全部候选——只读工具把候选全摆出来让调用方挑，不像运行入口那样拒绝；未找到同样抛带相似类名建议的 `ValueError`。

`run_operation` 在适配器侧组合上述能力：`resolve_unique_op` + `validate_args` 先校验，通过后把 `cls` + `args` 烤进闭包 `op_factory = lambda ctx: cls(ctx, **args)`，提交 `run_slot._start`（op 路径，`display_name` = 解析后的完整 op_id，短名传入时运行状态里也能定位到具体 op）。槽只认统一签名 `op_factory(ctx) → Operation`，对 `open_game` 与自定义 op 一视同仁。MCP 与 HTTP 两个适配器都按这条链走，`op_id` 契约相同。

`operation_flow.py` 提供节点流转图的静态提取，是 `describe_operation_flow` 工具与 `GET /game/operations/flow` 端点的能力来源，同样不经过 `ZzzBackendContext` 方法：

- `extract_operation_flow(cls, mermaid=False)`：对任意 `Operation` 子类（含 Application 子类与基类）做类级反射，读 `@operation_node` / `@node_from` 挂在函数属性上的注解，返回节点、边、诊断与文本图。不实例化：实例化路径的编排校验要等 `execute` 才执行，而且构造函数会造出有副作用的依赖。
- `describe_operation_flow(op_id, mermaid=False)`：op_id 到图的入口，MCP 与 HTTP 两个适配器都调它。`op_id` 支持两种形态——完整 `<module>.<ClassName>` 走 `resolve_op_class` 实时解析；不含点的类名短名走 `match_short_name`，只在扫描缓存里匹配。
- 短名的边界来自缓存（`describe_operation` / `run_operation` 的短名同样受此约束）：缓存只收可运行 op，应用类与基类只能用完整 op_id 查；缓存是进程级的、没有刷新入口，新写的 op 类用完整 op_id 随时可查，用短名要等 server 重启。
- 多命中与失败：短名命中多个同名类时返回候选 op_id 列表（正常结果，调用方换完整 op_id 重查）；短名未找到、完整 op_id 解析失败都抛 `ValueError`，适配器把它转成 tool error 或 `200 + {error}`。
- 诊断分两级：`error` 级与运行时建图必炸一一对应，回归测试锁「全部类零 error」；`warn` 级是运行时静默的结构问题，可以是有意写法，不进回归断言。
- 返回值是传输无关 dataclass：单命中 `FlowResult`，多命中 `FlowAmbiguousResult`；MCP 面经 `FlowOut` / `AmbiguousCandidatesOut` 包装，HTTP 面直接 `asdict`，两边键名一致。
- 图是静态声明，反映 server 进程已加载的代码，不是某次运行的实际路径；改了 op 源码要先重启 server 才看得到新图。

## 适配器

MCP 与 HTTP 只做传输适配：

- MCP 基础工具在 `mcp/app.py`，应用运行 + 自定义 op 工具在 `mcp/service_app.py`，prompt 在 `mcp/prompts.py`。
- HTTP 基础端点在 `http/routes.py`，应用运行 + 自定义 op 和 `/health` 在 `http/service_routes.py`。
- 应用运行类 tool / 端点只调 `ZzzBackendContext` 公开方法；自定义 op 类 tool / 端点额外经 `operation_registry` 校验后调 `run_slot._start`（op 路径）；节点流转图 tool / 端点（`describe_operation_flow` / `GET /game/operations/flow`）直接调 `operation_flow.describe_operation_flow`，不调运行槽，backend 未就绪时也可调。

## 进程模型

- `entry/server.py` 是 headless server 入口，会创建独立 `ZContext`。
- GUI 主程序仍是另一个入口；「开发工具 -> MCP 服务」页面启动的是本机 server 子进程。
- 当前只保证同一 backend 进程内的运行互斥；GUI 主进程与外置 server 子进程之间不做跨进程互斥。

## 路线图（尚未实现）

- 事件推送：WebSocket / SSE 或 MCP notifications。
- 多实例：`list_instances` / `switch_instance`。
- 更多 game 感知与交互 tool。
- 更完整的 AI 操作范式。

## 相关文档

- [README.md](README.md) - 总览
- MCP 适配器：`src/zzz_od/backend/mcp/`（开发方法论归 `od-dev-write-backend` skill）
- [http.md](http.md) - HTTP 适配器
- [entry.md](entry.md) - 服务入口
