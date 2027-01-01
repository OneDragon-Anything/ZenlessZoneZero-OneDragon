# AGENTS.md

## 1. 项目概述

- 绝区零一条龙（ZenlessZoneZero-OneDragon）：面向 Windows（`win32`）的绝区零自动化工具。Python 3.11、uv、PySide6、1080p 基准、YAML 配置、`src-layout` + `package = false`。
- 测试仓 `zzz-od-test/` 独立 clone 在根目录（gitignore），查测试须显式指定路径；相关仓库见 [repositories.md](docs/develop/setup/repositories.md)，外部贡献者需 fork。

### 1.1 目录结构

```text
ZenlessZoneZero-OneDragon/
├── src/
│   ├── one_dragon/      # 公共框架：配置/环境/工具/YOLO
│   ├── one_dragon_qt/   # 公共 Qt GUI 框架与组件
│   ├── onnxocr/         # OCR 引擎
│   └── zzz_od/          # 绝区零业务：application/operation/context/gui
├── config/              # 运行时配置（YAML）
├── assets/
│   ├── game_data/screen_info/  # 画面建档：<screen_id>.yml
│   └── template/        # 模板图
├── docs/
│   ├── game/            # screens/、gameplay/、mechanics/
│   ├── develop/         # harness/、one_dragon/、spec/、guides/、setup/、testing/、zzz/
│   └── 运维指南/
├── skills/<name>/       # ZZZ 专属 skill
├── plugins/ # 商店插件(gitignore，会被覆盖)
│   └── .dev/<APP_ID>/ # 开发版(目录名=APP_ID)
├── service/ deploy/ tools/ # 服务/打包/脚本(ci,mcp)
└── zzz-od-test/         # 独立测试仓（不入本仓）
```

`one_dragon` / `one_dragon_qt` / `onnxocr` 为跨项目公共包，禁 import `zzz_od`。

### 1.2 常用命令

```shell
uv sync --group dev
uv run --env-file .env src/zzz_od/gui/app.py
uv run --env-file .env pytest zzz-od-test/
uv run --env-file .env ruff check src/你修改的文件.py
uv run --env-file .env ruff check --fix src/你修改的文件.py
```

- 命令带 `--env-file .env`（`package = false`，`PYTHONPATH` 等由 `.env` 提供；从 `zzz-od-test/.env.sample` 复制到根目录改名 `.env`）。
- 只对自己改的文件跑 `ruff check`，禁对整个 `src/` 运行。
- 命令按当前终端 shell 编写；仓库 CI / hook 脚本基于 PowerShell 7（`pwsh`，默认 UTF-8），勿按 Windows PowerShell 5.1 假设。

### 1.3 关键架构

- `ZContext`（继承 `OneDragonContext`）管理懒加载服务与配置；实例级配置变更须走 `reload_instance_config()`。
- `Operation` 为基础操作单元，节点组成的执行链称“流转 / flow”；操作链基于 `ZOperation` / `Operation` 与 `round_*` 接口，业务流程由 `ZApplication` 与 `XxxAppFactory` 组装。

## 2. 功能开发优先路径

- **碰游戏流程/机制（新功能 / debug / 修 bug）先理解再动手**：先读 gameplay + screen doc + screen_info + 相关代码；缺失或过期按 `od-dev-screen-onboarding` 补档，别凭猜改（判据见 [development_workflow.md](docs/develop/development_workflow.md)）。
- 链路：① 画面建档（`od-dev-screen-onboarding`，分工见 [doc_organization.md](docs/develop/harness/doc_organization.md)）→ ② 开发（`ZApplication` + `ApplicationFactory` + `Operation`）→ ③ 测试（`zzz-od-test/`，见 [testing/](docs/develop/testing/)）→ ④ PR（assign **DoctorReid / ShadowLemoon**，走 `od-dev-pr-finishing`）→ ⑤ 配套（模型仓 / 用户可见变化才更 blog）。
- 优先做成 `ZApplication`（`src/zzz_od/application/`）+ `ApplicationFactory`，勿硬塞主线；内置应用/插件改动（开发版放 `plugins/.dev/<APP_ID>/`，勿改商店版 `plugins/`）先走 `zzz-od-dev-plugin`；设置页沿用 setting card、`YamlConfigAdapter`、`AdapterInitMixin`。

## 3. Operation 最佳实践

`Operation` 由 `@operation_node` 节点与 `@node_from` 边编排，按 `round_success` / `round_wait` / `round_retry` / `round_fail` 流转。**最小结构、截图时机、常用模式与检查清单见 [zzz-od-dev-state-machine](skills/zzz-od-dev-state-machine/SKILL.md)**（完整方法论另见 skill `od-dev-write-operation`）。以下硬约束需牢记：

- 写节点先答三问：当前画面是什么、这步要做什么操作、做完留在本屏还是切屏。
- [父子操作与目标结果](docs/develop/one_dragon/modules/operation.md#5-父子操作与目标结果)：同一目标的重试由一层负责。子操作最终失败时，父操作默认传递原始失败。只有能改变失败条件且有明确上限时才可恢复后再试，禁止无条件转为 `RETRY` 或 `WAIT`。
- 按原目标是否达成判定结果。重试后验证成功算完成，按预期跳过不算失败，执行失败后放弃须保留未完成原因。后续目标或收尾成功不得覆盖先前未完成的目标。
- [循环与等待](docs/develop/one_dragon/modules/operation.md#4-循环与等待)按业务目标判断进展。被动等待要明确唤醒条件并响应停止，不能仅凭画面不变判定失败。主动操作须用新观察验证结果，持续无效时有限重试、恢复或退出。`WAIT` 不消耗重试次数，禁止通过等待、切换节点或重进子操作无限重置次数或期限。
- 入口先 `check_and_update_current_screen(screen, screen_name_list=[...])` 锚定再分支，不在集合则失败或导航；中途转移优先 `until_find_all` / `until_not_find_all`（点了≠成了）。`until_find_all` 多锚优先（防单区域与别画面同位形近互判），`until_not_find_all` 验原态消失；不传 until = 点了即成功，等于没验转移。
- 跨画面导航用 `round_by_goto_screen` 独占节点（已建档且 `goto_list` 连通）；点元素优先 `round_by_find_and_click_area`（用 screen_info，禁写死坐标）。
- 禁 ESC 关闭/返回/退出/跳过，改点控件；其余按键尽量不用，用时注释原因（兼容手机模拟器）。
- 翻页用 `controller.drag_to(end, start, duration)`（终点在前、禁滚轮、方向实机验证、按两行/两列重叠标定，确认后落固定像素常量、不做运行时计算）；回顶用短 duration 大范围快拖几次到顶，不逐屏判顶——仅列表特别长时才配顶部标志/首屏不变判顶退出。
- `round_*` 的 wait 显式声明；`wait_round_time` = 总时长减本轮已耗时。
- 改 op 前后用 MCP `describe_operation_flow` 核对节点流转图。

## 4. Application 最佳实践

- `ZApplication` → `Application` → `Operation`，节点遵守 §3。
- 自底向上：先写完子 op 并 `run_operation` 单独跑通，再串成 app，`run_standalone_app` 端到端跑。
- hub 模式：首尾均回主界面；检测窗口/进游戏由框架自动插入，app 不写。
- 常量放 `*_const.py`，工厂放 `*_factory.py`；完整步骤见 `od-dev-write-application` 与 [application_plugin_guide.md](docs/develop/guides/application_plugin_guide.md)。

## 5. 画面识别

- **screen_info 唯一事实源**（`assets/game_data/screen_info/<screen_id>.yml`）：会遇到的画面都要建档，要识别/交互/读取的内容都建成 area；尽量设 1–2 个独有 `id_mark`（`is_precise`），只有找不到不冲突稳定锚的浮层（如点空白关闭的弹窗）才不设。**禁手改分 yml**（读 `_od_merged.yml`），一律走 MCP。
- **判定用框架**：`screen_utils.is_target_screen` / `get_match_screen_name`（op 内 `check_and_update_current_screen`），禁手写截图+OCR 比对。失败先 `analyze_screen` + 看图 + 查日志；未建档先 `od-dev-screen-onboarding`。
- **1920×1080 统一坐标**（离线非 1080p 图除外），禁硬编码操作坐标。
- **图像统一 RGB(A)**：cv2 为 BGR，读后转 RGB、存前转回；读写走 `cv2_utils`（`read_image`/`save_image`，兼容中文路径），禁跨口径传递；处理函数 docstring 注明通道口径；模板用 `TemplateLoader`，webp 无损。
- **`analyze_screen` 四层纪律**：① `areas[]` 命中才可信（`unmatched_areas`=不在屏）；② OCR 只给坐标不给业务结论；③ 视觉直读坐标须裁剪复验，像素级定位用 OpenCV；④ 看图补盲区，禁自由解读图标/头像/资源语义。

## 6. MCP

- 固定用 `tools/mcp/start_mcp_server.ps1` 启动/重启；开发 MCP、HTTP `/game/*`、backend 走 `od-dev-write-backend`。
- **改任何 Python 代码须重启 server 才生效**；日志 `.debug/zzz_od_mcp/main_server.log`（就绪标志 = 尾部 `Uvicorn running`），GUI 日志 `.log/log.txt`。
- 更新 screen_info 必须用 MCP 工具（`upsert_screen_area` / `delete_screen_area` 等）。
- 单跑道单人单实例：运行中会拒绝新运行与重启（先查状态，必要时 `stop_run`）；GUI 与 server 不同时改配置/画面档。

## 7. Skills

- 创建/修改 skill 须按 `od-dev-writing-skills`；ZZZ 专属放 `skills/<name>/`，junction 挂载到 agent 目录（如 `.agents/skills/`）。
- **玩家 skill**：无 `dev` 中缀，不假设克隆了仓库，仅提 MCP 与其他玩家 skill；**开发者 skill**：带 `dev` 中缀，可提源码/文档/开发者 skill。

### 7.1 本仓技能（`skills/`）

- `zzz-od-dev-app-conventions`：新增/修改或评审应用、操作、设置页及画面区域配置
- `zzz-od-dev-character`：新增可自动战斗角色（Agent 定义、模板、自动战斗配置）
- `zzz-od-dev-cv-method`：新增 CV 流水线步骤与目标状态解读方式
- `zzz-od-dev-plugin`：新增/修改内置应用、第三方插件或插件接入配置
- `zzz-od-dev-state-machine`：Operation 状态机开发（见 §3）
- `zzz-od-dev-template-color`：采集模板颜色区间（RGB/HSV）与核对 `color_range`
- `zzz-one-dragon-player`：玩家侧，配合一条龙自动完成游戏日常
- `zzz-od-official-api`：米哈游官方接口手册（常规查询优先 MCP `mys_*`）
- `agent-auto-battle-config` / `agent-definition` / `new-config`（无前缀遗留）：自动战斗 YAML 语法、角色模板配置、新建模板/YAML 并合并

### 7.2 公共技能（外部 `od-dev-*`）

- `od-dev-screen-onboarding`（画面建档）· `od-dev-write-operation`（Operation 方法论）· `od-dev-write-application`（Application 步骤）· `od-dev-write-backend`（MCP/HTTP/backend）· `od-dev-run-iteration`（完整迭代）· `od-dev-pr-finishing`（PR 收尾）· `od-dev-writing-skills`（写 skill）· `od-dev-writing-agent-instructions`（改 `AGENTS.md`/`.local`）

## 8. 开发硬约束

- ONNX 异步调用须经 `one_dragon.utils.gpu_executor.submit`，禁并发直调多 session。
- 所有函数签名与类成员变量带类型注解（`list[str]`、`X | Y`）；禁相对导入，仅类型注解用 `TYPE_CHECKING`；`__init__.py` 默认不暴露模块；构造函数显式声明参数，禁 `**kwargs`。
- 路径用 `pathlib`，字符串用 f-string；复杂数值/图像循环优先 numpy 向量化；GUI 复用 `pyside6-fluent-widgets`；配置落 YAML + `YamlConfig` 子类。
- 项目 UI/UX 规范（当前实现为 PySide6 / Qt Widgets）必须遵守，详见 [agent_guidelines.md](docs/develop/spec/agent_guidelines.md) 的「项目 UI/UX 规范」：
  - 页面只构建一次，`on_interface_shown` 只做轻量同步；禁止每次显示重扫目录、重建静态控件或重新解码图片；隐藏/离开禁止等待后台线程。
  - 永远不要提前创建下一级，折叠区、未选中分支、菜单、弹窗、后续页面只在首次真正需要时创建并复用。
  - 禁止整页或大面积区域动画；手风琴、切页、分组显隐即时切换。
  - 禁止使用任何粗体，层级只用 `12 / 14 / 16 / 20` 字号档；页面根容器用 `PageColumn`，间距取自 `LayoutSpacing`，卡片分组用项目 `SettingCardGroup` / `HorizontalSettingCardGroup`，不得散写间距。
  - 自定义样式用 `setCustomStyleSheet`，不直接 `setStyleSheet`；全屏遮罩对话框使用 `one_dragon_qt.widgets.dwm_dialog`；配置绑定使用 `YamlConfigAdapter` + `AdapterInitMixin`。
  - 高度复杂页面直接使用 WebView 组件实现，Qt 只负责基础操作与宿主集成；简单页面仍用原生 Qt Widgets。
  - 界面性能优化先测量再改，重复进入无变化页面同步耗时目标低于 50ms；样式与主题改动必须经过真实 Windows 明暗主题验证。
  - 详细方法与判据见 `zzz-od-dev-ui-ux` skill。
- 对外真实动作（停机 / 写 flag / 截图 / 外部 IO）做成可注入回调且默认无操作，禁默认自动用真实现；静态数据跨表一致性校验禁放 import/构建期，归测试。
- 1080p 可按既有模式硬编码坐标，不做分辨率适配；禁 `git add` 模型文件（`models/`）。
- OCR 相似匹配优先 `one_dragon.utils.str_utils`，已知结构文本按规则修复（如 `x/y` 的 `/` 误识为 `1`）。

### 8.1 关键节点日志

凡是会改变目标、下一步动作或任务结局的判断，都要留下依据。仅凭同一次运行的日志，应能还原当时的目标、实际观察、生效条件、决策理由和验证结果，即使任务最终成功也能查明选择依据。

**记录关键判断**

- 进入节点时交代目标和影响执行的前置条件。识别时区分期望目标、本轮观察与程序推断，未识别到不能断言目标不存在。
- 选择或跳过时说明候选范围、取舍规则和最终理由。降级或兜底时说明原路径受阻的条件、替代路径及采用理由。
- 发出操作时说明对象、动作和目的。成功时写清实际命中的标志或规则、为何足以判定成功及下一步。只发送了指令时不得宣称目标已达成。
- 等待或重试时写清期望遇到什么、本轮实际遇到什么、哪个条件仍未满足，以及为何等待或再次操作。重试须能查到当前次数和上限。
- 失败时保留未达成的目标、最后一次判断依据、原始原因和最终去向。重试耗尽须能追溯 `RETRY` 转为 `FAIL` 后是恢复还是终止。

**等级和上下文**

- `INFO` 简述进度、关键决策及理由、已验证的结果和恢复。重复观察和逐轮控制细节留在 `DEBUG`，避免相同状态反复刷屏。
- `DEBUG` 须足以重做复杂判断。按需记录原始识别结果、参与判断的配置和动态状态、候选筛选前后差异、规则命中情况、排序及最终取舍。区分被过滤的候选、未命中的规则和未执行的规则，标明实测值与估算值的来源。
- `WARNING` 用于预期外但仍有可用路径的降级。`ERROR` 用于程序错误或任务无法完成。`CRITICAL` 用于关键服务不可用、程序无法继续运行。正常等待、预算内的常规重试、预期业务分支和主动停止本身不报错。

**框架职责与故障留证**

- 业务代码记录框架无法推断的判断依据。框架统一记录节点、原始结果、重试决策、耗时和流转去向。已有信息不重复打印，不为触发归档额外报错。
- 每次应用运行独立采集完整 `DEBUG` 日志，子操作与异步任务继承运行归属。展示等级和界面合并不得影响采集。
- 异常保留原始堆栈，同一错误向上传播时不重复打印堆栈或截图。错误或卡死发生时立即记下日志序号，在恢复前只取一张现场截图。子操作不单独打包。应用最终失败，或子操作重试超过上限后用户手动停止，才发布一条反馈并归档一次。最终成功或其他停止均释放临时现场，不计未读、不高亮。归档包含全程日志、最终结果和各次错误现场。正常运行不缓存诊断截图，缺图仍保留日志，打包重试不得补拍，归档成功后清理临时材料。
- 禁止记录密码、令牌、Cookie 或完整配置。截图遮蔽 UID，反馈前提醒用户检查个人信息，未经用户操作不得上传诊断包。

## 9. 注释规范

注释、docstring、生成文件内嵌说明同判，用中文：

- 写「为什么」而非「怎么做」，脱离对话也可重建推导；单主题按「结论→出处→边界」写，≤3 行。
- 引用须持久索引（文件路径 / 符号名 / 纯语义描述），禁会话局部标识符（轮次号 / `rN` / `批N` / `[N]`）。
- 禁变更史（何时改 / 从 A 改 B，归 git）；自动生成文件只留当前语义 + 版本历史表。
- 禁调试过程叙事（发现现象 / 排查踩坑 / 「日期 + 实机」/ 具体角色或关卡案例）。
- 整型索引/槽位字段（`idx` / `slot` / `index` 等）须注明坐标系与取值时机；期望校验字段（`expect` / 锚定）另注写入端；与其他模块存在同名动作类时须在类头声明坐标系差异。

## 10. 文档规范

- **内容归属**：聚合面（总表/完整流程/模块地图）与规范（必须/禁止）进文档；单点实现/动机与一次 grep 可见细节归代码注释；现状违例/待修归进度或 TODO；迁移内容旧处删除或留一句指针。
- 直白表述，禁自造黑话或内部缩写，首次出现的术语给定义+例子，游戏词用真名；章节标题带序号（`## 1.` / `### 1.1`）；git 文档禁个人本机内容。
- **知识四文档分工**：`docs/game/gameplay/`（玩法）、`docs/game/mechanics/`（跨画面机制）、`docs/game/screens/`（单画面）、`docs/develop/zzz/application/<app_id>/`（自动化方案），互引见 [doc_organization.md](docs/develop/harness/doc_organization.md)。
- **设计正文 as-built 无状态**：数值/权重/阈值只写常量名，不写进度、变更史或现状快照；改代码同步更设计文档；复杂功能/架构调整走 `od-dev-run-iteration`。
- **双层文档流**：正本 `docs/develop/zzz/application/<app_id>/`（进 git，自足）+ 增量层 `.temp/changes/{active,archive}/<立项日期-主题>/`（gitignore，易失）。**铁律**：`.temp/changes/` 之外的长期存活物（代码/注释/正本/docs/测试）禁引其内容与路径。

## 11. 测试规范

写/改测试前先读 [docs/develop/testing/README.md](docs/develop/testing/README.md)；本节只留高频违错：

- **只测核心**：新功能锁设计约定，存量锁真实故障；写不出锁的期望表现的一律不写（琐碎逻辑、逐字段断言、语言自带保证）；不断言会随正常调整变动的统计数值；能合并就合并；慢计算/贵加载单测内只算一次；默认串行。
- **文件镜像**：`src/foo/bar.py` → `zzz-od-test/test/foo/test_bar.py`（>800 行或 >40 条按方法拆目录），文件名禁批次号/review 号。
- **基础设施**：`test_context` 为全测试共享单例，改属性须用 `monkeypatch.setattr`（并桩掉调用链碰到的模块级全局）；自带 OCR 缓存、日志隔离、状态守卫、外网拦截。
- **流程测试**：用 `zzz-od-test/test/harness/fixture_controller.py`（不连真游戏），运行态用 `enter_running_state` / `reset_running_state`（禁直改 `_run_state`），等待包 `with fast_sleep(op): op.execute()`（须传 `op`）。
- **硬约束**：① 零真实副作用（落盘进 `tmp_path`，项目内仅 `.temp/pytest_cache/`、`config/99/`）；② 测试红先判代码错还是测试过时，禁盲改期望；③ 提交前 grep 消费点/断言、跑 `ruff check` + 相关测试（暂存区用 `git diff --cached --stat` 检查），提交后 `git show --stat` 复核入库面 = 申报面（无法本地验证须说明）；④ **禁源码扫描测试**。

## 12. 提交流程与协作边界

- 默认不要主动执行 `git commit`、`git push`、`git reset`、删分支等版本控制操作，除非用户明确要求。
- `git add` 一律逐文件点名，禁 `add -A` 和目录级 add——粗粒度 add 会静默卷入并行批的在飞改动。
- 测试改动在独立仓 `zzz-od-test` 提交:主仓 `git add zzz-od-test/...` 会被 `.gitignore` **静默跳过**(不报错但未加入)→ 须在测试仓里逐文件点名提交,如 `git -C zzz-od-test add test/你修改的文件.py && git -C zzz-od-test commit`,否则 PR 丢测试。
- **两仓协同**(涉及测试仓改动时,主仓 + 测试仓配对;详见 [development_workflow.md](docs/develop/development_workflow.md) §4):
  - **同分支**:测试仓建同名分支(`feat/xxx` ↔ `feat/xxx`),测试改动落测试仓,不进主仓。
  - **配对提交**:主仓 commit + `git -C zzz-od-test commit` 同步推进,别只提交一仓。
  - **同开关联 PR**:开主仓 PR 时同开测试仓 PR,PR 描述互相挂链接(**跨仓链接用 `OneDragon-Anything/<repo>#<N>` 或完整 URL,禁裸 `#N`** —— 裸 `#N` 会被 GitHub 识别成本仓而非目标仓);别让测试仓分支挂着改动却没开 PR(主仓合了才补测试仓 = 漏)。
  - **合并顺序:测试仓先 → 主仓后**(主仓 main 的 test-check clone 测试仓 main,测试仓先合才稳)。
- 如果用户明确要求切换分支，先 `stash` 当前改动，再切换。
- **commit / PR 规范**(依据 [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/)):
  - **单个迭代 commit**(开发过程,会被 squash 压掉):写清这步干嘛即可,不强制格式;建议带 type 前缀(`fix:` / `docs:` / `chore:` / `wip:`)方便扫,但不要求 scope / 长度 / body。判据:不看 diff 也能知道这步干了啥(✅ `fix: Y 坐标分母` ❌ `update`)。
  - **PR title**:`type(scope): subject`(≤50、祈使句、无句号;type ∈ `feat / fix / docs / refactor / test / chore / perf / build / ci / style`,scope = 模块;PR 号不进 subject,squash 自动追加 `(#NNNN)`)—— = squash/merge commit 标题。
  - **PR description**(开 PR 时作者写,= commit body):写:
    - **为什么改**(why):解决什么问题 / 目标 + 非显然的决策(为什么这么做);1-3 句,不写实现细节(how 看代码)。
    - **改动要点**(what):拆成两部分写,**一条改动对应「改前 → 改后」两段**:
      - **改动前的情况**:只写被改动的那部分,旧的实现 / 表现 / 效果是什么。
      - **改动后的提升**:只写本 PR 合并后的最终结果,新的实现 / 提升是什么。
    - 写法:分行、动宾简短,只说实质改动,不展开 how;不写开发过程中的尝试、版本对比、参考过什么(读者不知道你中途换过几版,这类内容进不了 PR)。**严禁写 PR 每一步改了什么，只允许写 PR 前后的区别**。
    - **测试情况**(比改动说明更重要,是 reviewer 判断 PR 质量的重要指标,写细):写清是否经过测试。测过就附测试过程 —— 用什么环境 / 数据、跑了什么、结果如何;有截图就贴截图(PR 正文可直接上传图片)。没测就明说没测、缺什么前提。
    - **是否建议 reviewer 亲自测试**:建议的,写明要复现什么、怎么测;不需要的说明理由(如纯文档 / 配置 / 注释改动)。无论是否建议 reviewer 亲自测试,都须给出准确的复现 / 体验方法(从哪开始、做什么、看什么)——即使自测很确定、不要求 reviewer 测也一样,给不出复现方法就等于 PR 没掌握准确的可复现路径。
    - **关联**:`Closes #N`(本仓 issue)/ 测试仓 PR 用 `OneDragon-Anything/zzz-od-test#N`(跨仓全名,禁裸 `#N`)。
  - **merge 时**:commit message = PR title + description(取整段 desc)。作者按上面写好就直接 merge;不符合规范时(贡献者没按规范写、缺 why 等),合并者 merge 时编辑 commit message(网页 squash 框)按规范编写 —— why + 改动要点 + 关联。commit message 不写「测试情况」「是否建议 reviewer 亲自测试」:这两项只在 PR 评审期有用,合并后没人再从 commit 历史里读,缺了也不算不合规范。
  - **rebase / 直推**(无 merge commit,不进 squash/merge):靠 commit 本身规范。
- Review 关注逻辑错误、运行时崩溃、死循环、资源泄漏；不要为风格问题大改现有代码。
- 仅在 Review 时对照[应用日志规范](docs/develop/one_dragon/modules/logger.md)，检查本次改动涉及的关键节点能否从日志还原判断依据。
- 提交 PR 后，review comment 需要逐条回复或修正。

## 13. 自维护指南

修改 `AGENTS.md` / 个人 `.local` 按 `od-dev-writing-agent-instructions` skill 处理。

## 深入阅读

- 开发环境与打包：[docs/develop/README.md](docs/develop/README.md)；启动器：[runtime_launcher.md](docs/develop/one_dragon/runtime_launcher.md)
- 详细编码规范：[agent_guidelines.md](docs/develop/spec/agent_guidelines.md)
- 框架架构：[one_dragon_architecture.md](docs/develop/one_dragon/one_dragon_architecture.md)（模块文档在 `docs/develop/one_dragon/modules/`）
- 应用 / 插件开发：[application_plugin_guide.md](docs/develop/guides/application_plugin_guide.md)
- 设置界面开发：[application_setting_guide.md](docs/develop/guides/application_setting_guide.md)
- AI 协作 harness：[harness/README.md](docs/develop/harness/README.md)
- 游戏业务设计：`docs/develop/zzz/` · 知识库：`docs/game/` · 后端 / MCP：`docs/develop/zzz/backend/`
