# 一条龙架构

> 相关文档：[初始化流程](initialization.md) | [应用插件系统](modules/application_plugin_system.md) | [操作模块](modules/operation.md) | [通知配置](modules/notify.md) | [CV 流水线架构](modules/cv_pipeline_architecture.md)

本文说明一条龙框架当前的核心组件和运行流程。应用发现、设置界面和插件开发的细节以对应专项文档为准。

## 核心上下文

### OneDragonContext

`OneDragonContext` 是运行期的总上下文，负责组织以下能力：

- 环境配置、账号实例配置和事件总线
- OCR、模板匹配、画面配置与输入控制器
- 应用工厂发现、应用注册和应用组配置
- 应用运行状态、运行记录、通知与推送

项目上下文在此基础上补充游戏配置、控制器和业务服务。例如绝区零使用 `ZContext`。

## 识别与控制

### ScreenContext

`ScreenContext` 负责加载画面和区域配置、维护画面路由，以及按应用限制可用画面范围。内置画面从合并后的 YAML 加载，插件可以通过自己的 `screen_info` 目录追加画面。

### OCR

- `OcrMatcher`：执行文字识别和文本匹配。
- `OcrService`：封装 OCR 调用并缓存同一截图、区域和颜色范围的识别结果。

### 模板匹配

- `TemplateLoader`：加载并缓存模板资源。
- `TemplateMatcher`：执行普通模板匹配和特征匹配。

### ControllerBase

`ControllerBase` 定义截图和输入控制接口。具体项目根据平台提供控制器实现，例如 PC 控制器负责查找游戏窗口并发送键鼠或手柄输入。

### 拖拽时序

`drag_to(end, start=None, duration=0.5, *, timing=None)` 提供前后台共用的拖拽接口。`DragTiming`（`one_dragon.base.controller.drag_timing`）表示按下等待（`press_wait`）、移动时间（`move_duration`）和松开前等待（`release_wait`）；各字段以秒为单位，必须是有限的非负数。传入 `timing` 后忽略 `duration`，移动时间仍至少为 0.1 秒。前台底层函数 `drag_mouse` 使用相同参数。

不传 `timing` 时，`PcControllerBase` 使用以下默认时序：

| 模式 | 按下等待 | 移动时间 | 松开前等待 |
|------|----------|----------|------------|
| 前台 | 不等待 | `max(duration - 0.2, 0.1)` | 0.2 秒 |
| 后台 | 0.02 秒，不计入 `duration` | `max(duration - 0.2, 0.1)` | 0.2 秒 |

默认值只覆盖不关心时序的通用拖拽。需要更长按下等待或终点等待的场景在自己的调用点显式传入 `timing`，例如预备编队选择和预备编队角色识别：

```python
TEAM_DRAG_TIMING: DragTiming = DragTiming(press_wait=0.6, move_duration=0.3, release_wait=1.0)
```

因此 #2599 引入的全局 0.6 秒按下等待和 1.0 秒终点等待不再作为公共默认值，未传 `timing` 的拖拽调用点都回到上表时序。上述时间不包含模式切换、输入调用和节点额外等待。

## 应用系统

### ApplicationFactoryManager

`ApplicationFactoryManager` 扫描内置应用和第三方插件，加载应用工厂并记录插件信息。运行时刷新应用时也由它重新发现工厂和卸载旧模块。

### ApplicationFactory

每个应用通过 `ApplicationFactory` 提供以下内容：

- 应用实例
- 应用配置
- 运行记录

### ApplicationRunContext

`ApplicationRunContext` 负责：

- 注册应用工厂并按需创建应用、配置和运行记录
- 记录当前应用、实例、应用组和运行状态
- 管理应用运行及相关事件
- 同步运行应用，并通过线程池提供异步运行入口
- 产出统一的 `ApplicationRunResult`，区分正常完成、停止、失败和未启动等原因
- 通过 `last_run_result` 保存最近一次已经确定的运行结果，用于重复停止和并发收口时复用首次结果，避免重复派发 STOP 事件或覆盖结束原因

`ApplicationRunResult` 描述运行生命周期结果；应用自身 `execute()` 返回的 `OperationResult` 保存在 `last_application_result`，供需要读取应用具体执行状态的调用方使用。两者分别回答“运行如何结束”和“应用执行返回了什么”。

### ApplicationGroupManager

`ApplicationGroupManager` 根据 `instance_idx` 和 `group_id` 加载并缓存 `ApplicationGroupConfig`。默认一条龙应用组会与当前注册的默认应用列表同步。

### GroupApplication

`GroupApplication` 按配置顺序执行应用组：

1. 读取当前实例的应用组配置。
2. 跳过未启用或运行记录已完成的应用。
3. 设置当前应用和应用组上下文后执行应用。
4. 恢复上层上下文并继续下一个应用。

### 一条龙结束后动作

一条龙运行界面的“结束后”配置支持无操作、关闭游戏、关机、休眠、睡眠等收尾动作。
GUI 使用 `after_done` 配置表达是否执行运行后操作及具体动作；CLI 则使用命令行参数描述动作（`--close-game`、`--shutdown`、`--hibernate`、`--sleep`）。CLI 在 `ApplicationRunContext.run_application()` 返回后调用 finalizer；GUI 在 `AppRunner.finished` 回调中读取当时的 `after_done` 后调用同一 finalizer，根据 `ApplicationRunResult.finish_reason` 判定。
`COMPLETED`（正常完成）和 `FAILED`（运行失败）都会执行结束后动作，避免无人值守时失败后电脑和游戏一直开着；`STOPPED`（手动停止）与 `NOT_STARTED`（未启动）不执行。

一条龙命令行支持 `--result <文件>`。直接运行应用模块时可传此参数，使用 EXE 启动器时须同时指定 `--onedragon`。相对路径以调用时的工作目录为准。应用启动器在初始化上下文前创建报告，随进度原子替换，采用无 BOM 的 UTF-8 编码。文件被占用时会短暂重试替换，最终写入失败时记录警告，运行照常进行。

- 报告包含 `schema`（当前为 `1`）、`status`、`message`、`started_at`、`ended_at` 与 `instances`。运行状态从 `running` 变为 `completed`、`failed`、`stopped` 或 `not_started`，取决于首次确定的结束原因。`message` 记录该原因的可用说明。
- `instances` 只记录已进入应用组的账号，按运行顺序排列，每项包含 `index`、`name` 和 `apps`。因切换账号失败等原因未到达应用组时，失败见顶层 `status` 和 `message`。`apps` 按应用组顺序列出已启用的应用，每项包含 `id`、`name`、`status`、`message`、`started_at` 和 `ended_at`。应用状态为 `pending`（未到达）、`running`、`success`、`failed`、`stopped` 或 `already_done`（运行记录已完成）。单个应用失败时，应用组仍按原流程继续。应用未成功时，`message` 使用可用的操作状态。时间使用带本地时区偏移的 ISO 8601 格式，尚无记录的时间和消息为 `null`。
- 指定 `--result` 时，运行状态为 `completed` 且所有应用为 `success` 或 `already_done` 才返回 `0`，其余运行结果返回 `1`。省略此参数时沿用原退出行为。`--instance` 指定的多个账号仅有部分存在时，跳过找不到的账号，退出码不反映这类跳过，调用方应将 `instances` 与请求的账号对照。要读取 EXE 启动器的运行退出码，调用方须以管理员身份运行。自动提权会让首个进程立即返回 `0`，提权后的进程负责写报告。若提权后的启动器在调用应用启动器前失败，不会写入新报告，旧文件可能仍在。调用方应在运行前删除旧文件，或检查 `started_at`。

## 核心流程

### 初始化

1. 创建项目上下文并调用 `init()` 或 `init_async()`。
2. 首次初始化时发现并注册应用工厂，更新默认应用组。
3. 初始化 OCR，加载内置和插件画面配置。
4. 加载当前账号实例配置并创建控制器。
5. 执行项目级应用初始化。
6. 标记上下文可运行，并刷新当前实例的运行记录。

### 运行应用

`run_application()` 会等待上下文初始化完成，检查应用注册和运行状态，然后创建应用并同步执行。运行期间会维护当前应用、实例和应用组信息，结束后保存结果并清理运行状态。

`run_application_async()` 只负责把同一同步入口提交到线程池，避免阻塞调用线程。

### 一条龙运行

一条龙会按照“运行实例”的设置依次完成各账号任务，多账号运行时自动切换登录。每个账号的默认应用组配置和运行记录相互独立。切换登录只在“全部实例”运行设置下生效：国服 / B服 / 国际服是三个不同的游戏客户端，各自保留一套登录状态，只有同客户端类型的实例多于一个时才需要强制重新登录以登录到正确账号；跨客户端类型的实例直接沿用对应客户端已保存的登录状态。

每个实例都可以在“账号管理 → 当前账户设置”中单独开启“强制重新登录”。开启后，流程进入 `EnterGame` 时会使用该实例的账号配置重新登录；如果登录信息未配置完整，则跳过强制重新登录并使用游戏当前登录状态；已经进入大世界且不需要执行登录流程时不会主动登出。

### 刷新应用注册

`refresh_application_registration()` 会清空已有注册、重新发现应用工厂、重新加载插件画面、更新默认应用组并清除相关配置缓存。该流程用于运行时加载或更新插件，不需要重启上下文。
