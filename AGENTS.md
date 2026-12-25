# AGENTS.md

## 1.项目概述

- 项目：绝区零一条龙（ZenlessZoneZero-OneDragon），面向 Windows 的绝区零自动化工具。
- 语言与环境：Python 3.11、uv、PySide6。
- 代码布局：`src-layout`，源码在 `src/`，运行时配置在 `config/`，资源在 `assets/`，开发文档在 `docs/develop/`。
- 运行基准：1080p；配置以 YAML 为主。
- 测试仓库独立维护：`zzz-od-test/` 需要单独 clone 到仓库根目录（已被 gitignore）。
- AI 查测试要显式指定 `zzz-od-test/` 路径，默认搜索会跳过 .gitignore。
- 相关仓库全貌（测试仓 / yolo 训练仓 / 数据集 / 官网 blog）见 [repositories.md](docs/develop/setup/repositories.md)；外部贡献者需 fork 后开发。

### 1.1.目录结构

ZenlessZoneZero-OneDragon/
├── src/                                # 源码（src-layout）
│   ├── one_dragon/                     # 公共框架（游戏无关）：配置 / 环境 / 工具 / YOLO
│   ├── one_dragon_qt/                  # 公共 Qt GUI 框架与公共组件
│   ├── onnxocr/                        # OCR 引擎
│   └── zzz_od/                         # 绝区零业务：application / operation / context / gui 等
├── config/                             # 运行时配置（YAML）
├── assets/
│   ├── game_data/
│   │   └── screen_info/                # 画面建档：<screen_id>.yml（识别用 area / 模板 / OCR 配置，机器读）
│   └── template/                       # 模板图（按功能分目录）
├── docs/
│   ├── game/                           # 玩法建档：人读 + AI 理解的游戏知识（细则见 docs/game/README.md）
│   │   ├── screens/                    #   画面知识 doc（与 screen_info 对齐）
│   │   ├── gameplay/<玩法>.md          #   玩法总览 doc
│   │   └── mechanics/                  #   跨玩法机制 doc
│   ├── develop/                        # 开发文档
│   │   ├── harness/                    #   AI 编码 harness 工程
│   │   ├── one_dragon/                 #   公共框架架构
│   │   ├── spec/                       #   详细编码规范
│   │   ├── guides/                     #   应用 / 设置界面开发指引
│   │   ├── setup/                      #   环境搭建与 AI 工具接入
│   │   ├── testing/                    #   测试方法论
│   │   └── zzz/                        #   游戏业务文档
│   │       ├── application/            #     玩法应用设计文档
│   │       └── backend/                #     后端服务（MCP / HTTP）
│   └── 运维指南/
├── skills/<name>/                      # ZZZ 专属 skill（zzz-od- 前缀，提交）
├── plugins/                            # 第三方插件
├── service/                            # 战斗服务脚本
├── deploy/                             # 打包构建脚本（说明见 docs/develop/README.md §3）
├── tools/                              # 辅助脚本（ci / mcp）
└── zzz-od-test/                        # 测试仓库（独立 git 仓，不入本仓）

`one_dragon` / `one_dragon_qt` / `onnxocr` 是游戏无关的公共框架包（OneDragon 系列跨项目共享），绝区零业务只在 `zzz_od/`。公共包里不要 import 业务包。

### 1.2.常用命令

```shell
uv sync --group dev
uv run --env-file .env src/zzz_od/gui/app.py
uv run --env-file .env pytest zzz-od-test/
uv run --env-file .env ruff check src/你修改的文件.py
uv run --env-file .env ruff check --fix src/你修改的文件.py
```

- 命令都带 `--env-file .env`：项目是 `package = false`，源码不会自动进模块搜索路径，`PYTHONPATH` 等环境变量由 `.env` 提供。`.env` 的做法：把测试仓的 `zzz-od-test/.env.sample` 复制到主仓根目录，改名为 `.env`。
- 只对自己修改的文件运行 `ruff check`。
- 不要对整个 `src/` 目录运行 ruff，现有仓库尚未全面适配。
- 优先使用 Windows PowerShell 可直接执行的命令。

### 1.3.关键架构

- `ZContext`（继承 `OneDragonContext`）管理懒加载服务与配置；实例级配置变更要走 `reload_instance_config()`。
- 这里的 `Operation` 指框架里的基础操作单元；文档里提到的“流转 / flow”是由这些 `Operation` 节点组成的执行链。
- 操作链基于 `ZOperation` / `Operation` 编排，状态流转沿用现有 round 系列接口与节点声明方式；业务流程由 `ZApplication` 与各 `XxxAppFactory` 组装。

## 2.功能开发优先路径

**涉及游戏流程的改动(新功能 / debug / 修 bug)—— 先理解玩法 + 画面,再动手;知识缺失主动补档**:
- 先读 gameplay(玩法机制)+ screen(画面)doc + screen_info + 相关代码,弄清「自动化当前走到哪个画面、按什么玩法逻辑走」。
- 知识缺失 / 过期(没建档、doc 陈旧、screen_info 没该画面)→ 主动按 skill 补档(画面 `od-dev-screen-onboarding`),别凭猜改。
- 判据:改动碰自动化与游戏的交互 / 游戏机制 → 适用;纯代码改动(重构 / 性能 / UI / 基建)不适用。详细判据见 [development_workflow.md](docs/develop/development_workflow.md)。
- 为什么:不理解就改 → 只覆盖一种情况、漏另一种 → 回归(battle_fail rect 教训)。

游戏自动化功能的开发链路(涉及游戏流程的 bug 修复 / debug 也走这流程;纯代码改动不强制):

1. **画面建档**(涉及新画面时):按 `od-dev-screen-onboarding` skill 截图 / 分析 / 建模 / 留档。功能知识按**四文档分工**(gameplay 玩法 / mechanics 通用机制 / screen 画面 / develop application 自动化,见 [doc_organization.md](docs/develop/harness/doc_organization.md))。
2. **开发**:做成 `Application`(`ApplicationFactory` 接入)+ `Operation`,复用现有配置 / 界面模式。
3. **测试**:用留档截图在测试仓补流程测试(见 [testing/](docs/develop/testing/))。
4. **提 PR**:assign **DoctorReid / ShadowLemoon**,按 `od-dev-pr-finishing` skill 走 review / resolve。
5. **配套(按需)**:模型 → [yolo/dataset 仓](docs/develop/setup/repositories.md);使用说明 → blog(**用户可见变化**才更新)。

功能开发的其他约定：

- 新功能优先评估是否应做成 `ZApplication`，放在 `src/zzz_od/application/`，并通过 `ApplicationFactory` 接入。
- 新增 / 修改内置应用或第三方插件时（本地开发的插件放 `plugins/.dev/<APP_ID>/`，不要放 `plugins/<APP_ID>/`），先触发 `zzz-od-dev-plugin` skill。
- 不要直接把新流程硬塞进主线逻辑；先复用现有 Application、Operation、配置体系与界面组件。
- 新的设置界面优先沿用现有 setting card、`YamlConfigAdapter`、`AdapterInitMixin` 等模式。

## 3.Operation 最佳实践

- `Operation` 由多个节点组成，每个节点是一个由 `@operation_node` 装饰的函数。
- 多个节点之间，由 `@node_from` 来编排整个 `Operation` 下的节点执行顺序。
- 写一个节点先想清楚三件事：当前画面是什么、这个节点要做什么操作、做完之后画面是留在本屏还是切到别的屏。
- op 的入口节点必须先做画面级判定：`check_and_update_current_screen(screen, screen_name_list=[预期画面集合])` 确认当前画面在集合内再走分支；不在集合内显式失败（或转导航节点），禁止靠逐个 area 试命中推断所在画面。
- 中途的画面转移验证优先 until：入口已锚定画面，中途操作都是预期内的转移，`until_find_all` 用目标画面的标志证据才算成功（多锚优先，防单区域与其他画面同位形近互判；点了≠成了），`until_not_find_all` 验证原态消失。
- 如果一个节点是做跨画面的导航，优先使用 `round_by_goto_screen`，使用规范是：
  - 起点/终点/沿途画面全部已建档且可识别；
  - 画面之间的跳转关系已由 `goto_list` 建立；
  - `round_by_goto_screen` 独占一个节点实现；
- 如果是找元素、点按钮，避免全屏进行图像匹配或者 OCR 找字，优先使用 `round_by_find_and_click_area`，使用规范是：
  - 坐标存在 screen_info（建 area），按「画面名 + 区域名」找，不要在代码里写死坐标；
  - 涉及画面切换变动等的操作（点关闭、点确认跳转），把「切换证据」直接写进 until 参数；
  - `until_find_all=[(目标画面, 区域名)]` —— 目标画面的标志出现才算成功（例：点「开始战斗」→ 等战斗画面标志出现）；
  - `until_not_find_all=[(画面, 区域名)]` —— 刚点的按钮/弹窗消失才算成功（例：点「关闭」→ 等弹窗区域消失）。
  - 不传 until 时点击成功就立刻 `round_success`，等于没验证转移。「点了」≠「成了」：点击可能没生效，下一个节点会在错误画面上继续跑，流程卡死；
- 禁用键盘 ESC 关闭/返回/退出/跳过，一律 screen_info 建档后点画面上的控件；其余按键（移动/交互）也尽量不用，确需用时注释声明原因。理由：前向兼容手机模拟器（无键盘）。
- 列表滚动/翻页一律用拖拽（`controller.drag_to`），不用鼠标滚轮（游戏列表对滚轮的支持不确定，且拖拽前向兼容手机模拟器）。`drag_to(end, start, duration)` 终点在前、起点在后（start 省略 = 从当前鼠标位置起拖），duration 为拖拽耗时；手指移动方向决定滚动方向（标准触摸语义：手指上滑 = 向列表深处翻页），方向先实机验证再写死，别凭参数直觉推。
- 翻页拖距测试期按「相邻两屏重叠量」标定：纵向列表至少留两行、横向列表至少留两列的内容重叠 —— 鼠标 DPI/窗口尺寸使同一像素拖距的实际位移因机而异，重叠量是防跳行漏扫的标定口径；标定确认后代码落固定像素常量即可，不做运行时重叠计算。
- 回到列表顶部：短 duration 的快速、大范围拖拽，通常几次即可到顶，不做逐屏识别判顶；仅列表特别长、次数不好估计时，才配合「列表顶部标志/首屏内容不再变化」判顶退出。
- round 系列函数的 wait 参数一律**显式声明**，按实机动画过渡时间填写，不使用默认值：
  - `round_success/round_wait/round_retry/round_fail` 用 `wait`；`round_by_find_and_click_area` 用 `pre_delay`（点击前）/`success_wait`（成功后）/`retry_wait`（重试间隔）；`round_by_goto_screen` 用 `success_wait`/`retry_wait`。
  - `wait_round_time` 语义 = 「等待总时长减去本轮已耗时」，不是「再睡多久」。
- op 的节点流转用 MCP 的 `describe_operation_flow` 查看：一张图列出全部节点、分支和跳转关系。改 op 前先看图了解现状，改完再看图核对——新加的分支有没有拦断原有路径、边有没有接错，以图为准，不凭记忆。核对符合预期后，再做下一个改动；不符合就先修到符合，不往上叠加。
- 完整方法论（round 结果语义、节点粒度、循环结构选型、调试纪律）见 skill `od-dev-write-operation`。

## 4.Application 最佳实践

- app 类继承自 Operation（`ZApplication` → `Application` → `Operation`），app 内的节点同样遵循 §3 Operation 最佳实践（round_* 调用、wait 参数、until 验证、节点粒度等）。
- 写 app 自底向上：先把用到的各个 op 写完、`run_operation` 单独跑通，再写 app 把它们串起来，最后 `run_standalone_app` 端到端跑。别先搭 app 壳再慢慢填 op——出问题时分不清是 op 错还是串联错。
- app 节点图遵循 hub 模式：第一个节点先回到最通用的画面（主界面，即 hub），流程从主界面出发，最后一个节点回主界面。单独跑还是一条龙连跑，起止状态都确定，app 之间在主界面干净交接。检测游戏窗口/进游戏由框架自动插入，app 里不写。
- 每个应用的常量在 `*_const.py`，工厂在 `*_factory.py`；完整步骤（const / run_record / config / factory / app 五件套、GUI、run-record）见 skill `od-dev-write-application`，内置应用与第三方插件的开发指引见 [application_plugin_guide.md](docs/develop/guides/application_plugin_guide.md)。

## 5.画面识别

- **所有画面都应建档到 screen_info**（`assets/game_data/screen_info/<screen_id>.yml`）：bot 会遇到、需要交互的画面都要建档保存；需要识别、交互、读取的内容都要建成 area——screen_info 是画面识别与交互的唯一事实源。
- **每个画面尽量找到自己独有的 id_mark 组合**：id_mark = 画面独有的稳定元素（文本或模板），组合内全部命中才算精准匹配（`is_precise`）；通常 1-2 个即可，别把所有 area 都标成 id_mark。只有少数没有独有稳定锚的浮层（如点击空白处关闭的弹窗）找不到不冲突的 id_mark，才不设。
- **画面判定优先用框架方法，别手写截图 + OCR 比对**：判断「是不是目标画面」用 `screen_utils.is_target_screen`；识别「当前在哪个画面」用 `screen_utils.get_match_screen_name`（op 内用 `check_and_update_current_screen`，识别并保存结果）。
- 运行失败、流程卡死、结果和预期不符时，第一步先看实际画面（`analyze_screen` + 亲自看图）和详细日志，再分析原因。陌生/未建档画面先走 `od-dev-screen-onboarding` 建档，再继续修——别凭猜改。
- 视觉大模型负责画面理解，辅助新画面建档以及对已建档内容纠错。
- **坐标系统一**：框架提供的截图、画面识别、鼠标点击等，均统一至 1920×1080。唯一例外：离线分析外部传入的非 1080p 图片时，返回坐标是该图的像素空间。
- **坐标单一真相源**：所有识别、点击的坐标区域都要使用 screen_info 保存、获取，避免代码中硬编码。
- **不能单独修改 screen_info 的 yml 文件**：运行时加载的是合并缓存（`_od_merged.yml`），手改分 yml 不更新缓存 = 改了也白改。
- **图像数据全项目统一按 RGB(A) 流转**。cv2 一族（imread/imdecode/imencode/imwrite）输入输出恒为 BGR：cv2 读入后立即 cvtColor 转 RGB 再进入后续处理，存盘前转回 BGR，或直接走框架 cv2_utils.save_image（RGB 口径）。禁止跨口径传递：cv2 产物不转换不得交给 RGB 口径函数/存盘函数，RGB 数据不得直接交给 cv2 写盘函数；图像处理函数的 docstring 必须声明输入输出的通道口径。
- 图片读写一律走框架 `cv2_utils`（read_image/save_image：兼容中文路径、统一 RGB 口径），临时调试脚本与 fixture 归档同样适用；裸 cv2.imwrite 中文路径静默失败。
- 模板资产：模板读取优先走框架服务（TemplateLoader），裁模板用 webp 无损归档。

### 5.1. 如何看懂游戏画面

用 `analyze_screen` 解读画面时，信息可信度分四层，按此纪律解读：

- **建档命中才可信**：返回 `areas[]` 的命中项是识别层按建档 area 实测的结果，area 名携带建档时确认过的语义——只有这里说「这一块是什么」才能作为操作依据。`unmatched_areas` 表示建档了但当前未命中，说明该元素此刻不在画面上，不是建档错了。
- **OCR 只提供坐标，不提供结论**：开启 OCR 的价值是给出「哪里有什么字」的精确坐标，弥补看图定位不准；没有建档背书时，不从 OCR 文本推断业务含义（属于什么按钮、数字是什么资源），推断只能当待验证线索，验证靠建档确认或向负责人求证。
- **视觉直读的坐标是预估值，落地前必须验证**：视觉大模型（含自己看图）读出的像素坐标通常不准。凡要把视觉坐标落地使用（建 pc_rect、裁模板、点击定位），先按该坐标裁剪、再读裁剪图，确认目标元素完整落在裁剪区内（无偏移、无截半），不符则按偏差修正后重验。需要像素级精准的场景（模板裁剪、小目标、批量元素定位），直接用 OpenCV 等传统算法（模板匹配、轮廓/几何检测、颜色阈值）取准确坐标，别靠目测。方法论见 skill `od-dev-screen-onboarding`。
- **亲自看图补建档盲区**：用了 analyze_screen 也要亲自看图，目的是发现建档未覆盖的信息：新增或改版元素、布局位移、未建档浮层。看图时禁止自由解读图标、头像、资源的业务含义——agent 的游戏知识是落后的，这部分语义只能以建档提醒为准；看图发现的内容建档确认后才可信。

## 6.MCP

- 项目的游戏理解、操作能力和一条龙相关配置能力通过 MCP server 暴露，通过 MCP+skill 让游戏玩家能畅玩游戏，让开发者可以快速迭代、调试内容。
- 固定使用 `tools/mcp/start_mcp_server.ps1` 启动、重启 MCP（默认 dev 模式）。
- 开发/修改 MCP 工具、HTTP /game/* 端点、backend 方法 → `od-dev-write-backend` skill。
- 改了任何 Python 代码，都要重启项目 MCP server 才生效。「改完跑、行为没变」先想到这条，别先怀疑改动没写对。
- server 日志：运行/op 日志 `.log/mcp_server.log`（**启动成功的判定标志 = 尾部出现「Uvicorn running」**，写判活/启动脚本以它为准）；stdout 兜底（启动现场/崩溃）`.log/stdout.log`；GUI 的在 `.log/log.txt`。
- 更新 screen_info 必须用 MCP 工具（`upsert_screen_area` / `delete_screen_area` 等）。
- server 同一时间只跑一个运行（单跑道），运行中再发起会被拒绝，重启同样被拒——先查运行状态，必要时 `stop_run` 停掉再重启。
- server 按单人单实例设计：同一时间只有一个 agent 连接；GUI 与 server 不同时改配置 / 画面档。不为多 agent 并发、GUI 与 server 同时写入做互斥。

## 7.Skills

- 创建、修改 skill 时,需严格按照 `od-dev-writing-skills` 进行。
- skill 分两类:
  - **游戏玩家 skill**: 教 agent 完成游戏内容;名字无 `dev` 中缀,目标环境只有 skill 挂载 + 项目 MCP server,**不保证克隆了仓库**,只能提及项目 MCP 工具与其他玩家 skill。
  - **开发者 skill**: 教 agent 开发本项目;名字带 `dev` 中缀,可提及源码路径 / 项目文档 / 开发者 skill。
- ZZZ 项目专属 skill: `skills/<name>/`
- 挂载: junction skill 目录 → 所用 agent 读 skill 的目录(例如 `.agents/skills/`)。

## 8.开发硬约束

- ONNX session 的异步调用必须通过 `one_dragon.utils.gpu_executor.submit`，不要并发直调多个 session。
- 所有函数签名、类成员变量都要有类型注解；使用 `list[str]`、`X | Y`。
- 禁止相对导入；仅类型注解使用 `TYPE_CHECKING` 导入。
- `__init__.py` 默认不要暴露模块，除非已有明确模式或收到明确要求。
- 构造函数显式声明参数，不要用 `**kwargs`。
- 路径操作使用 `pathlib`，字符串格式化使用 f-string。
- 复杂循环与数值运算，优先转换为 numpy 向量化计算，别用 Python 循环逐元素处理（性能差数量级）。
- GUI 优先复用 `pyside6-fluent-widgets` 与现有项目组件，保持 Fluent Design。
- 项目 UI/UX 规范（当前实现为 PySide6 / Qt Widgets）必须遵守，详见 [agent_guidelines.md](docs/develop/spec/agent_guidelines.md) 的「项目 UI/UX 规范」：
  - 页面只构建一次，`on_interface_shown` 只做轻量同步；禁止每次显示重扫目录、重建静态控件或重新解码图片；隐藏/离开禁止等待后台线程。
  - 永远不要提前创建下一级，折叠区、未选中分支、菜单、弹窗、后续页面只在首次真正需要时创建并复用。
  - 禁止整页或大面积区域动画；手风琴、切页、分组显隐即时切换。
  - 禁止使用任何粗体，层级只用 `12 / 14 / 16 / 20` 字号档；页面根容器用 `PageColumn`，间距取自 `LayoutSpacing`，卡片分组用项目 `SettingCardGroup` / `HorizontalSettingCardGroup`，不得散写间距。
  - 自定义样式用 `setCustomStyleSheet`，不直接 `setStyleSheet`；全屏遮罩对话框使用 `one_dragon_qt.widgets.dwm_dialog`；配置绑定使用 `YamlConfigAdapter` + `AdapterInitMixin`。
  - 高度复杂页面直接使用 WebView 组件实现，Qt 只负责基础操作与宿主集成；简单页面仍用原生 Qt Widgets。
  - 界面性能优化先测量再改，重复进入无变化页面同步耗时目标低于 50ms；样式与主题改动必须经过真实 Windows 明暗主题验证。
  - 详细方法与判据见 `zzz-od-dev-ui-ux` skill。
- 配置改动优先落到 YAML 与对应 `YamlConfig` 子类，不要随意散落硬编码配置。
- 模块怎么写才方便测试：对外的真实动作（停机 / 写 flag / 截图 / 外部 IO）一律做成可注入回调——默认什么都不做，真实现由运行入口在启动时传入，测试不注入就零副作用；禁「默认没传入就自动用真实现」的写法（测试会沿调用链深处触发真实动作，mock 入口也拦不住）。
- 仓库内静态数据（注册表/词表/overlay）间的一致性校验（孤儿键/词表闭合/跨表互恰），禁放 import 期/构建期，一律归测试。
- 1080p 坐标属于项目既有前提，可以按现有模式硬编码，不要额外做分辨率适配设计。
- 模型文件（`.onnx` 等）走运行时资源下载，`.gitignore` 已忽略 `models/`，勿 `git add` 模型文件。
- OCR 结果优先使用 `one_dragon.utils.str_utils` 和目标文本做相似匹配,避免 OCR 精度问题;识别结构已知的文本,应用规则修复识别结果,例如 x/y 场景的 `/` 会被误识别成 `1`。

## 9.注释规范

代码注释、docstring、生成文件内嵌说明同判。

- 注释与 docstring 用中文，保持现有项目风格。
- 注释写「为什么」而非复述代码「怎么做」；写给脱离本对话的读者——他只看代码与注释就要能重建你的推导：结论从哪来（出处/算法/验证）、边界在哪、什么情况下会失效。写完自检：哪句话他只能靠猜？
- **引用必须是持久索引**：注释里禁出现会话局部标识符（轮次号 / rN / 批N / `[N]` 之类只在当次会话有意义的编号）；出处要么写成持久索引（文件路径、符号名），要么写成纯语义描述（如「25 局实机 HP 轨迹校准」），二者取一。
- **一条注释一个主题，按「结论→出处→边界」摆放**：语义、校准数据、决策依据不挤进同一句；超出三行的续写说明内容放错位置了。
- **变更史不进注释**：「何时改的 / 从什么改成什么 / 勘误过程」归 git 历史；注释只留当前值成立的理由 + 指针。自动重生成的文件，其内嵌说明同此收敛——只留当前语义 + 版本历史表，由生成器模板保证，禁止逐批续写叙述链。
- **调试过程叙事禁入**：问题何时发现、当时的错误表现、排查经过、「踩坑—修复」叙述——整体不入注释（归 commit message 与进度账本）。与「变更史」的区别：变更史说「代码从 A 改成 B」，调试叙事说「某次运行发现 X、现象是 Y」——两者同判，后者常以「出处」的形式绕过上一条，此处明令。判据：把这段删掉，剩下的约束/事实依然完整成立 → 该删。实证出处写成「实测行为 + 语义描述」（如「列表展开态下点击其他行槽位不切换选中行」），禁「日期 + 实机」式标记，禁具体角色名 / 关卡名案例叙事；可复核的标定挂持久指针（fixture / 测试文件路径）。
- **索引/槽位字段必须带定义注释**：凡 dataclass 或函数参数中带索引、槽位、序号语义的整型字段（`idx`/`slot`/`index` 等），注释必须声明**坐标系**（哪个容器的下标 / 画面物理槽位及基）与**取值时机**（生成期快照 / 执行期现读 / 恒稳）；期望校验类防线字段（`expect`/锚定）另须注明**写入端**。新增此类字段而无定义注释 = 改完再补，不进 commit；与其它模块存在同名动作类时，须在类头声明双方坐标系差异。

## 10.文档规范

**内容归属判据(什么进文档,什么进代码)**——写或审任何项目文档(设计文档 / dev skill references)前,按以下判据定归属:

- **聚合面进文档**:要看全需要跳多个文件的内容——总表、完整流程、模块地图——进文档;单点事实(某函数读什么、某常量多少、谁调谁)一次定位就能看全,归代码 + docstring。
- **规范进文档**:判断代码对错的尺子——契约、规范、禁令,写明「必须怎样 / 禁止怎样」——进文档;代码只显示现状,不携带「必须」。
- **代码一眼能查的不进文档**:一次 grep 或一次跳转可见的实现细节(字段坐标系、取值时序、调用链、逐文件清单)与单点动机(为什么是这个值、为什么这样排他),归代码注释、跟着被解释的对象住。
- 现状违例与待修登记不进规范文档,归进度追踪 / 代码 TODO;规范文档只留终态规范,至多一句指针。
- 内容从一处迁往另一处时,旧处删除或降为一句指针。

- 写文档用直白表述，禁自造黑话或项目内部缩写（行业通用术语可用），首次出现的项目术语给定义 + 例子，游戏内容词按游戏内真名引用不改动。注释规范见上节，同判据。
- **章节标题带序号**（`## 1.` / `### 1.1`），方便引用与区分（如「见 3.2」）；单一大节的短文档可免。
- **git 追踪的文档只记录项目级使用内容，禁止个人本机内容**。
- **知识归位（任何玩法 app 通用）**：描述游戏的知识按四文档分工落位——玩法机制 → `docs/game/gameplay/<名>.md`，跨画面的通用机制 → `docs/game/mechanics/<名>.md`，单个画面 → `docs/game/screens/<名>.md`，各写什么、怎么互引见 [doc_organization.md](docs/develop/harness/doc_organization.md)；描述我们的系统 → 玩法设计文档区（见下方「双层文档流」）；实现进度住迭代目录的 tasks.md，不进任何 git 文档。判据：随游戏版本变 → game 子树；随架构变 → 设计文档区；随 commit 变 → 迭代目录（易失，见「双层文档流」）。
- **设计正文 as-built 无状态**：只写结构 / 语义 / 接口契约 / 数据流 / 边界 / 动机与约束；数值 / 权重 / 阈值只写常量名（单一源在代码）。进度标记、变更历史（归 git 历史）、状态位、会失效的现状快照禁入正文；正文只在架构变化时修改。
- 修改代码后，同步更新对应的设计文档；复杂功能、架构调整或新自动化流程，走 skill `od-dev-run-iteration` 的完整迭代流程（先设计后实现）。
- **双层文档流（设计文档区的通用模式）**：双层 = **docs 正本层**与 **`.temp/changes/` 增量层**——正本区放设计文档的正式版本，写的是「系统现在就是这么设计的」，架构改了就更新它、永远与代码现状一致（内部按需自划分）；增量层放每次迭代的全部过程件（设计 / 任务 / 对抗报告 / 交付物），gitignore、易失，收口后正本自足、目录移入归档。玩法应用模块正本区的固定路径 = `docs/develop/zzz/application/<app_id>/`；迭代目录 = `.temp/changes/active/<立项日期-主题>/`（收口后移入 `.temp/changes/archive/`）。迭代全流程（探索 → 立项与设计 → 对抗与定稿 → 实施 → 正本更新 → 收口，含各步的门与全部文档模板）见 skill `od-dev-run-iteration`（公共 skills 仓，本项目已挂载）。目录结构范例：

  ```
  docs/develop/zzz/application/<app_id>/     # 正本区（进 git，永续）
  └── xxx/                                      # 【自由】其余正本按模块需要组织，无规定结构

  .temp/changes/                                # 增量层（gitignore，易失）
  ├── active/<立项日期-主题>/                    #   活跃迭代（目录构成见 skill）
  └── archive/<立项日期-主题>/                   #   已收口归档
  ```

  **铁律**：`.temp/changes/` 会不定期、无理由删减（gitignore 临时区，天然易失）——**它之外的一切长期存活物（代码含注释、正本文档、docs 其余文档、测试等）禁引其内容与路径（长期引用），正本必须自足**；迭代内工件（任务书指针 / 验收对照）引用本迭代的文档**合法**，寿命 = 迭代。设计文档区不再设 changes 目录，新迭代一律走 `.temp/changes/`。

## 11.测试规范

写/改任何测试前先读 [docs/develop/testing/README.md](docs/develop/testing/README.md)（单一源；本节只保留最高频违错）。

### 11.1.第一原则：测试只覆盖核心内容，极致运行效率

自动化没法靠人肉回归，测试就是质量底线——但**只测核心**。每条测试锁的都是「这段代码应该怎么表现」，来源只有两个：

- **新功能**：锁设计约定——功能按设计文档应该怎么表现（关键路径 + 设计明确处理的边界），测试随功能一起写，就是可执行的设计说明；设计里没约定的行为不要瞎测。
- **存量功能**：锁真实故障——出过的事故、真实可能发生且后果严重的故障形态（卡死一条龙、登录失败、认错画面）。

写不出锁的期望表现的，一律不写：琐碎逻辑、构造完对象逐字段断言、语言自带保证、与其他测试重复的内容。由此：

1. **测试要少**：两条测同一件事 = 冗余，能合并就合并。测试越堆越多，真正的失败越容易被淹没——漏看的红等于没有测试。
2. **慢计算与贵加载只算一次**：OCR / 识别 / 模拟这类慢计算、大文件解析 / 整帧解码这类贵加载，同一条测试里只跑一次，结果存下来给所有断言共用，别每个断言各算一遍。
3. **默认不用并行测试**，串行为准。

### 11.2.测试文件组织

- **文件镜像**：一个 src 的 py 文件对应一个测试文件，测试路径与 src 同源（`src/foo/bar.py` → `zzz-od-test/test/foo/test_bar.py`）；单文件 >800 行或 >40 条测试按被测方法拆目录（`zzz-od-test/test/foo/bar/test_<方法名>.py`）；批次号 / review 号禁入文件名。

### 11.3.测试基础设施

1. **conftest.py**——pytest 自动加载的公共设施：提供全测试共享的 `test_context`。
   - `test_context` 是这次测试运行里**所有测试共用的同一个对象**：A 测试改了它的属性，B 测试拿到的就是改过的值——「单跑能过、全量必挂」的假随机失败就来自这。改它的属性必须用 `monkeypatch.setattr`（测试结束自动还原），别裸赋值。
   - 被测生产代码内部还会改模块级全局（注册的 handler、闩锁、计数器、缓存），这些不会自动还原——setup 时要把调用链上会碰到的全局一并桩掉，只桩你直接传的参数不够。
   - `test_context` 自带 OCR 结果缓存、日志隔离、共享状态守卫、外网拦截；模型、环境、推送三个共用配置在测试里只驻内存，改它们不会写进 `config/` 下的真实文件。细则见测试方法论文档第 2 节。
2. **fixture_controller.py**——op / app 流程测试 harness：假游戏控制器、看门狗、运行态前置复位、`fast_sleep`（用法见 11.4）。

### 11.4.Operation / Application 测试规范

1. **流程测试不连真游戏**：用 harness（`zzz-od-test/test/harness/fixture_controller.py`）代替——按你写的剧本演：每步给哪张截图当画面、点击落在哪个区域就推进到下一步；op 在上面跑完整流程，所有点击/输入都有记录供断言，轮次太多会自动停（防卡死）。
2. 框架的运行依赖 context 状态，测试必须先把状态设对，进入「运行中」状态用 `enter_running_state`，测试收尾复位用 `reset_running_state`；别直接改 `_run_state` 字段。
3. **跳过框架等待**：跑 op 包一层 `with fast_sleep(op): op.execute()`——框架的点击前/轮次间等待是给真机等画面用的，测试里画面是 mock 的、无需等待；不包的话这些等待照真实睡，一条测试大半时间耗在干等上。要传 `op`：op 所在模块里直接写的等待，只有传了 `op` 才跳得过。

### 11.5.高频违错硬约束

1. **测试零真实副作用**：不碰真实环境——项目目录内不写任何文件（落盘只进 pytest 的 `tmp_path`）、不发真实网络请求；断言依据一律来自测试自造的输入或提交进仓的 fixture，不读本机易失产物。会写项目目录内的只有两处：`.temp/pytest_cache/` 是 pytest 的缓存目录，放 OCR 结果缓存和它自己的记录；`config/99/` 是测试专用实例目录。
2. **测试红了，先判断再改**：断言的是结果的「应该的样子」（结构、状态文案这类），不断言会随正常调整变动的统计数值。测试红 = 实际行为和预期不一致，先判断是代码错了还是测试过时了：代码错就修代码；确认代码是对的，才更新测试期望。禁止不加判断直接改期望值让测试变绿。
3. **同步更新与提交前验证**：修改代码后同步更新 `zzz-od-test/` 测试；提交前① 改常量 / 签名 / 数据字段先 grep 消费点与测试断言值；② `ruff check` + 直接受影响测试；③ 相关测试全量一次通过才提交；④ 提交后 `git show --stat` 复核入库面 = 申报面。无法在本地完成的验证，要明确说明缺什么前提。
4. **源码扫描测试一律禁止**：不在测试里读取/扫描源码做断言——退役符号墓碑、依赖方向守卫、包布局守卫等同样禁止，无例外。

## 12.提交流程与协作边界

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
    - 写法:分行、动宾简短,只说实质改动,不展开 how;不写开发过程中的尝试、版本对比、参考过什么(读者不知道你中途换过几版,这类内容进不了 PR)。
    - **测试情况**:写清是否经过测试。测过就附测试过程 —— 用什么环境 / 数据、跑了什么、结果如何;有截图就贴截图(PR 正文可直接上传图片)。没测就明说没测、缺什么前提。
    - **是否建议 reviewer 亲自测试**:建议的,写明要复现什么、怎么测;不需要的说明理由(如纯文档 / 配置 / 注释改动)。
    - **关联**:`Closes #N`(本仓 issue)/ 测试仓 PR 用 `OneDragon-Anything/zzz-od-test#N`(跨仓全名,禁裸 `#N`)。
  - **merge 时**:commit message = PR title + description(取整段 desc)。作者按上面写好就直接 merge;不符合规范时(贡献者没按规范写、缺 why 等),合并者 merge 时编辑 commit message(网页 squash 框)按规范编写 —— why + 改动要点 + 关联。commit message 不写「测试情况」「是否建议 reviewer 亲自测试」:这两项只在 PR 评审期有用,合并后没人再从 commit 历史里读,缺了也不算不合规范。
  - **rebase / 直推**(无 merge commit,不进 squash/merge):靠 commit 本身规范。
- Review 关注逻辑错误、运行时崩溃、死循环、资源泄漏；不要为风格问题大改现有代码。
- 提交 PR 后，review comment 需要逐条回复或修正。

## 13.自维护指南

修改 **AI 入口文件**(`AGENTS.md` / 个人本地 `.local`),按 `od-dev-writing-agent-instructions` skill 处理。

## 深入阅读

只在当前任务确实需要时继续看这些文档：
- 开发环境与打包：[docs/develop/README.md](docs/develop/README.md)；集成启动器见 [runtime_launcher.md](docs/develop/one_dragon/runtime_launcher.md)
- 详细编码规范：[agent_guidelines.md](docs/develop/spec/agent_guidelines.md)
- 框架与模块架构：[one_dragon_architecture.md](docs/develop/one_dragon/one_dragon_architecture.md)（整体架构），各模块文档在 `docs/develop/one_dragon/modules/`
- 应用插件开发指引：[application_plugin_guide.md](docs/develop/guides/application_plugin_guide.md)
- 应用设置界面开发指引：[application_setting_guide.md](docs/develop/guides/application_setting_guide.md)
- AI 协作 harness（知识分层 / 上下文工程）：[harness/README.md](docs/develop/harness/README.md)
- 游戏业务与专项设计：`docs/develop/zzz/`
- 游戏知识库（给智能体理解游戏）：`docs/game/`（画面 `screens/` + 玩法 `gameplay/` + 通用机制 `mechanics/`）
- 后端服务 / MCP 对外能力：`docs/develop/zzz/backend/`（入口 README）
