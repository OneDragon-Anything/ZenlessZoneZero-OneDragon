# 一条龙项目 UI/UX 规范 设计说明

## 1. 为什么需要这个 skill

项目使用 PySide6 + `qfluentwidgets`，界面主要是 Qt Widgets。此前本地已有：

- `qfluentwidgets`（后并入本 skill）：组件封装、配置绑定与主题样式约定；
- `zzz-od-dev-qml-best-practice`：QML / Qt Quick 的性能与架构规范；
- `zzz-od-ui-design`：视觉与信息层级规范。

但缺少面向界面的项目级 UI/UX 工程规范，尤其是：

- 页面生命周期中「只构建一次」与「每次显示刷新什么」的边界；
- 切页/隐藏回调中线程收尾和阻塞的禁令；
- 数据扫描、模板图片解码、下拉选项/completer 重建、卡片列表重建等隐性成本；
- 如何测量与验收切页性能。

结果是同类问题容易反复出现：新页面把扫描磁盘和重建控件写进 `on_interface_shown`，或在隐藏时同步等线程退出，单次看似合理，叠加后表现为“点一个页面要等半天”。

另外，本次会话最初直接修改代码而没有先整理规范，用户明确指出流程不妥。因此补上这份规范，并保留已做的代码优化，不回滚；后续优化以这份规范为依据。

## 2. 定位与边界

- **管**：项目 UI/UX 原则、视觉与交互一致性、页面架构、页面生命周期、控件构建/复用、数据缓存与失效、线程与事件循环、样式应用成本、性能剖析与审查（当前实现栈为 PySide6 / Qt Widgets）。
- **不管**：配置建模（归 `new-config`）。QML 与 `zzz-od-ui-design` 仅用于 QML 迁移分支，不进入一条龙主线 skill。
- **写法原则**：遵循公共 skill `od-dev-writing-skills`：
  - `SKILL.md` 只给智能体看，使用祈使句 + 判据，写方法论与原则，不写具体项目案例、具体文件路径、易变行号；
  - `design.md` 只给维护者看，记录为什么做、边界、关键决策理由、本次实测依据和落点；
  - `SKILL.md` 不引导去读 `design.md`。

## 3. 关键决策

### 3.1 放在根目录 `skills/zzz-od-dev-ui-ux/`

- 与现有开发类 skill 按同一命名规则（`zzz-od-dev-*`）查找；定位是项目 UI/UX 规范，而不是某个技术栈的最佳实践，当前落地实现为 Qt Widgets。
- 初版曾落在本地 `.pai/skills/`，初名 `zzz-od-dev-qt-widget-best-practice`；现整理为仓库根 `skills/` 单一源随 git 提交，各工具通过目录 junction 挂载，本地 `.pai/skills/` 不再保留独立副本。
- 主线 UI 的视觉、间距、字号规范直接并入本 skill；QML 专属的 `zzz-od-dev-qml-best-practice`、`zzz-od-dev-qml-ui` 和 QML 版 `zzz-od-ui-design` 不迁移到主线 skill。

### 3.2 规范与方法论拆开

- 把“为什么不能做”“怎么权衡”留在 `design.md`，避免 `SKILL.md` 变成经验故事集。
- `SKILL.md` 保留可执行的判据（如“重复进入无数据变化的页面不重建/不重扫”“隐藏回调禁止 wait”），并给出阈值意识与验收清单。
- 不把某次具体页面卡顿数据写进 `SKILL.md`，防止代码优化后文档迅速过期；具体证据放在本文第 4 节，仅作建立规范时的依据。

### 3.3 引用而非复制相邻 skill

- 组件封装、配置绑定与主题约定并入本 skill 第 1.1 节；通用组件库 API 交给上游文档与安装包源码，不在项目 skill 重复维护。
- QML 侧已有正典，不把 Widgets 结论混入 QML skill。

### 3.4 保留已有代码改动，不回滚

首次整理规范时工作区已经落地了 6 个源文件改动（MCP 页面、模板工具、模板加载、插件商店、Agent 模板生成、模板基本信息），方向符合本规范，保留在工作区；剩余页面按同一规范继续审查优化，没有回滚已有改动。

### 3.5 按规范继续排查后的改动分类

在规范落盘后按同一判据继续处理了以下问题，原则都是“消除每显示一次的重复工作、避免 UI 线程阻塞、保持状态/缓存失效正确”：

- 公共控件：`ComboBox` / `EditableComboBox` 的 `set_items` 在选项内容未变化时跳过重建，completer 只在选项文本变化时重建；`ComboBoxSettingCard` / `EditableComboBoxSettingCard` 选项未变化时跳过清空重建，标签样式按 `(文本, 主题)` 去重；`AdapterInitMixin` 把两段 `singleShot(0)` 合并为一次异步应用，同时保留代际取消语义（迁移测试已回归通过）。
- 设置页：`predefined_team_interface` 的 20 张队伍卡共享代理人选项列表，并用配置签名跳过未变化的整页初始化；`charge_plan_interface` / `notorious_hunt_setting_interface` 的卡片列表在配置对象和计划签名未变时不再清空重建；世界巡逻相关页面共用上下文服务，`WorldPatrolService` 首次加载数据并缓存，保存大图数据时直接在内存中替换对应项。
- 空洞相关页面：迷失之地的藏品/调查策略静态数据、枯萎之都的空洞数据服务增加首次加载守卫，避免每次 `on_interface_shown` 重读 YAML；这两个场景的首次读取成本只发生一次。
- 首页：`BaseThread.stop()` 改为非阻塞请求并在完成后清理引用；`aboutToQuit` 时才做有上限的 `stop_and_wait()`，普通切页不再等待后台线程。

按 offscreen 同步切换打点复测：`predefined_team_interface` 重复切页从约 72ms/24ms 降到约 15ms；`lost_void_setting` / `lost_void_challenge` / `withered_setting` / `withered_challenge` / `notorious_hunt` / `charge_plan` / `suibian_temple` / 三个 combined setting / 世界巡逻三个子页的重复显示均在 0–15ms 量级，所有已测页面重复切页同步耗时低于 50ms；首页隐藏切换与退出收尾测试无阻塞、无 `QThread` 销毁告警。offscreen 仅能验证同步事件处理成本，不代表真实绘制/GPU 性能；上述改动尚未替代真实界面逐页视觉验收。

### 3.6 设置页首次切换卡顿优化与透明背景教训

在用户反馈“切设置页 tab 超级卡”后，针对四个设置页（游戏设置 / 脚本环境 / 通知设置 / 自定义设置）做了专项优化：

- 游戏设置页 5 个折叠手风琴（Overlay、后台模式、启动参数、键盘按键、手柄按键）改为首次展开时才构建子卡片；此前首次切页会一次性构造约 634 个子控件 / 92 张卡片。
- 通知设置页只构建当前选中渠道的卡片，其他 25 个推送渠道在首次选中时再构建；此前即使只显示 SMTP，也会把全部隐藏渠道的字段卡片和特殊卡片一次性建完。
- 四个页面的设置卡片构造时直接传入最终 `parent`，避免无 parent 创建出临时顶层窗口后再重挂。
- 环境设置页内容容器从 qfluentwidgets `VBoxLayout` 切换到项目 `Column`，避免隐藏页面构建时逐项隐式 `show()`。
- `ExpandSettingCardGroup` 增加批量添加接口和 Show/Hide/Resize/LayoutRequest 刷新合并，避免每次事件都同步重算高度和分隔线。

**透明背景教训**：优化过程中曾删除 `VerticalScrollInterface` 中 `top_wrapper` / `wrapper` / `content_widget` 的 `QWidget { background-color: transparent; }` 样式以减少首次 polish 成本。offscreen 对比未能发现异常，但真实 Windows 界面出现页面黑底、分组标题看不清。原因在于真实平台的系统调色板/主题与 offscreen 不同，删除透明样式后普通 QWidget 按原生调色板填充。恢复这三处透明样式后黑底消失，用户实测切页非常流畅；首次切页同步耗时反而略高于删除版本（环境约 92ms、通知约 63ms、自定义约 51ms、游戏约 83ms，重复切换 2–3ms），但相对优化前约 1.5s 已大幅下降，且透明容器避免大块背景反复覆盖绘制。规范据此明确：不能为性能删除既有透明/主题样式；样式优化必须真实 Windows 明暗主题验证，offscreen 截图不能作为样式正确性的依据。

### 3.7 全页面铺开排查

用户要求把同一套规范用到所有页面后，继续按「重复进入不重建/不重扫、不可见分支懒构建、构造直传 parent、用签名/元数据失效」四类问题排查其余页面：

- 自动战斗配置列表 `get_auto_battle_op_config_list` 被多个设置页的显示回调重复调用；原实现每次 `listdir`/排序并创建对象。改为按目录路径缓存排序后的模板名元组，以目录 `mtime_ns` 判失效，每次返回新的 `ConfigItem` 对象，避免调用方误改缓存。
- 插件管理页每次显示和行情异步返回都会清空并重建全部已安装插件卡片；改为对插件元数据、封面路径与修改时间、市场条目、订阅/更新状态、失败加载信息生成数据签名，签名不变直接返回，同时保留封面就绪、安装/卸载/更新后的失效重建。
- 隐藏分支懒构建扩展到体力计划的双倍活动配置卡、资源管理页的代理地址/免费代理卡，以及运行记录、多账户、世界巡逻、兑换码等页面的分组和卡片构造；`ExpandSettingCardGroup` 的懒加载仍保证只构建一次。
- 页面构造时直接传入最终容器 parent，覆盖通知设置、源配置、多账户管理、世界巡逻设置、体力计划、兑换码、MCP 服务页等，减少无 parent 控件产生的临时顶层窗口和后续重新挂载。
- 世界巡逻路线列表、Agent 模板生成页列表、模板工具页、漏洞/空心数据服务等继续复用已有签名/目录缓存；配置对象或列表内容未变化时不再清空刷新。
- 按全页面审计继续消除剩余重复显示成本：
  - 指令调试页的指令模板列表改为按目录树 `mtime_ns` 缓存；迷失之地/枯萎之都设置页的挑战配置下拉改为按目录 `mtime_ns` 缓存配置名，不再每次显示都构造并读取全部 YAML；完整配置对象接口也复用配置名列表。
  - Agent 模板生成页按 `HEAD` 提交 OID 缓存已提交代理人集合、按六类模板目录 `mtime_ns` 缓存本地代理人列表，只在列表编辑动作或 Git 提交变化后重算（文件 stat 签名仍用于排序与刷新判断）。
  - 画面管理页区域表格、模板管理页点位表格增加显示数据签名，签名一致时跳过删除重建行内按钮/下拉框/单元格，仍刷新参数区。
  - 资源管理页与安装引导页的代码/安装卡状态检查增加 30 秒最小间隔节流，避免反复切页重复启动检查线程与远端 git 拉取；显式安装完成/同步/切分支等动作仍立即触发刷新。

验证记录：对上述及公共控件修改文件运行 `ruff check` 通过；离屏验证覆盖带 parent 的 qfluentwidgets 卡片/按钮构造、`ExpandSettingCardGroup` 只懒加载一次、自动战斗/指令模板列表缓存命中与新增文件后失效、挑战配置名目录 mtime 缓存与新增文件后失效；`zzz-od-test` 相关测试 `test_setting_migration_env.py`（3 通过）、`test_all_template_read.py` / `test_standalone_app_run_interface.py` / `test_app_run_card.py`（4 通过）、世界巡逻服务（3 通过）、体力计划配置（36 通过），以及修正后合并复测的 `test_setting_migration_env.py` + 体力计划配置（39 通过）均通过；修改模块离屏导入与兑换码卡片实例化检查通过。此阶段仍未在真实 Windows GUI 中逐页验证明暗主题与交互；历史透明样式教训仍适用。

### 3.8 卡片与页面间距收口

用户先反馈“到处都是自写的列表间距，多出不统一”，随后指出“容器也应该是一个组件，统一好，不要到处写”，在看到 8px / 16px 的统一结果后又指出“这个间距异常宽大，我觉得一定不是微软的标准”。校正后按 Fluent / WinUI 的实际组件标准由容器分层持有间距：

- 项目 `SettingCardGroup` 封装将堆叠 `SettingsCard` 间距设为 `LayoutSpacing.CARD_STACK` = 2px，对齐 WinUI `SettingsCardGroup` / qfluentwidgets 原生默认，不再使用 8px。
- 新增 `SettingCardColumn` 共享容器（继承 `Column`，固定 `CARD_STACK` = 2px），迁移通知设置、委托助手、体力计划、战斗助手、零号空洞、世界巡逻、兑换码及各 devtools 控制面板中没有分组标题的平铺卡片栈；这些页面此前绕过 `SettingCardGroup`，使用默认 8px `Column` 或手写 `QVBoxLayout`（6/12px），导致页面间卡片间距不一致。
- `DraggableList` 统一拥有卡片列表间距与对齐：列表间距 `CARD_LIST` = 4px（Fluent 紧凑档），列表和 `DraggableListItem` 边距为 0；删除 `AppRunList`、`SelectableAppList`、`NotoriousHuntSettingInterface` 等调用方的列表 spacing / 卡片 margin 覆盖。
- `HorizontalSettingCardGroup` 固定横向并排卡片间距 `CARD_ROW` = 2px（与纵向卡片栈共用同一卡片网格间距），等高 50px、等宽拉伸；`拿命验收` 设置弹出框（Flyout）中手写 `QHBoxLayout` + 8px 的双卡行也改用该组件。移除调用方手写的 `spacing=6`。
- `PageColumn` 作为页面根容器，固定 `LayoutSpacing.PAGE` = 8px，替代此前所有页面根项统一 16px 的偏宽设置；页面级容器不再由各页面传入 spacing。
- 两栏设置页（世界巡逻、零号空洞、枯萎之都、委托助手）改为 `Row` + 两个 `Column` 容器；共享运行页与战斗助手页的根/分栏布局也改用 `Column` / `Row`，去掉页面局部 `setSpacing(10/12)`。
- 手风琴 `ExpandSettingCardGroup` 内部子卡片仍保留紧凑行与分隔线，不视作页面级卡片列表。

验证记录：对全部修改文件执行 `python -m compileall`；离屏构建并测量主要页面容器：`PageColumn` 间距 8px、`SettingCardGroup` 堆叠卡片间距 2px、`SettingCardColumn` 堆叠卡片间距 2px、`HorizontalSettingCardGroup` 横向间距 2px（通知设置、脚本环境、恶名狩猎、体力计划与拿命验收设置弹出框）；通知设置、委托助手、体力计划、脚本环境四页离屏截图中卡片贴合紧密且分区间距一致。`DraggableList` 实测 `一条龙运行` item 位置 `y=0/54/108`（高 50，间隔 4px）、`体力计划` item 位置 `y=0/94/188`（高 90，间隔 4px），列表左右边距收口到容器宽度、无额外缩进；两栏页面左右列各 685px、间距 8px，战斗助手右栏 350px。离屏检查未出现页面孤儿控件或布局回归。真实 Windows GUI 的明暗主题与交互仍未逐页验证。

### 3.9 下一级控件按需创建

按 `SKILL.md` 4.1 的「永远不要提前创建下一级」排查各层级的立即创建，把已选中/已展开/已点击才可见的子树改为首次使用时创建并复用：

- 菜单与对话框：运行卡片 `RoundMenu` 及 `Action`、代码编辑器模板变量菜单、主窗口下载队列对话框、资源管理页代码设置与版本记录控件（弹窗仍然复用同一实例）。
- 模式与分支页：战斗助手闪避助手页、安装引导高级步骤页、目录选择器进度页、设置页游戏手柄的 Xbox / DS4 动作键与按键卡片分支。
- 分类与分页列表：公告卡片三个分类列表只先建默认分类；插件商店与插件管理按数据描述符登记条目，只创建当前页卡片并缓存已访问页；管理页数据未变时继续跳过重建。
- 已确认无需改动的候选：展开设置分组已走 `ExpandSettingCardGroup.set_lazy_loader`，多选下拉菜单、Agent 模板菜单、世界巡逻大地图录制弹窗与 devtools 弹出窗均在点击时创建。

验证记录：对 14 个修改文件运行 `ruff check` 通过；离屏脚本覆盖上述懒创建入口、重复调用复用与插件分页只建当前页，全部断言通过；`test_app_run_card.py` 通过。仍存在的结构候选是 `PivotNavigatorInterface` 在构造时立即创建所有子页面外壳（多数子页面内容已借助 `VerticalScrollInterface(content_widget=None)` 延迟到首次显示，但子页面对象的轻量外壳仍会提前建立），后续若继续收紧需要把子页面创建改成工厂并在切换时实例化；本次未改动该结构。真实 Windows GUI 交互仍未验证。

### 3.10 不做整页动画

手风琴展开/收起尝试过“高度裁切 + 淡入”替代 qfluentwidgets 原有的滚轮滑入；即使把 Qt 动画计时周期从默认 16ms 调到 9ms（约 120 fps 上限），实测整组展开仍只有 11–12 个 tick、平均约 20ms/帧。移除父布局同步、移除 `QGraphicsOpacityEffect` 后帧耗时没有改善，说明瓶颈不是动画类型或透明度合成，而是每帧改变外层容器高度导致整页布局重算与大面积重绘。

Qt Widgets 没有面向整页合成/布局动画的高效管线，这类动画本质上不支持流畅的逐帧重排。最终按用户决策去掉手风琴动画，展开/收起即时切换；并在 `SKILL.md` 5.3 与第 9 节补充禁令：不对整页或大面积区域做每帧触发布局重算的动画，只允许局部小控件做轻量动画。

### 3.11 字号收口与去粗体

用户反馈设置页“外观”等大字不符合规范。核对后确认两处偏差：qfluentwidgets `SettingCardGroup` 默认把分组标题设为 20px，而项目字号阶梯规定区块/卡片组标题为 16px；此前去粗体时部分区块标题误升到 `SubtitleLabel` 20px 或 `TitleLabel` 28px。Qt 在 Windows 上对中文字体使用合成伪粗体，因此统一禁用粗体，层级只靠 `12 / 14 / 16 / 20` 字号档位与颜色区分。项目 `SettingCardGroup` 覆写标题为 16px Normal，插件商店、空洞挑战配置、图像分析参数区等区块标题统一为 16px Normal，页面标题统一为 20px Normal；标签迁移到 `one_dragon_qt.widgets.label`，`InfoBar` 标题 QSS 去掉粗体。此口径成为项目主线唯一的字号阶梯，后续新增页面按该阶梯取值。设置卡片组标题按「对上远、对下近」关系排布：标题距上方内容 24px（父布局 `PAGE` 8px + 组内 `top_spacing` 16px），距本组首张卡片 8px，避免标题被上一组吸走。

### 3.12 页面纵向间距标准（PageColumn 尾部占位）

用户反馈 MCP 服务页的 `服务操作 / 当前运行状态 / 运行消息` 区块间距忽大忽小、没有容器标准。原因是 `PageColumn` 没有尾部弹性占位时，Qt 会把滚动视口的剩余高度按子项平分到各布局单元格，而带内部 stretch 的 `SettingCardGroup` 被拉高后，空白落在分组内部，表现为随分组内容高度变化的假间距；逐项 `AlignTop` 也只对齐控件本身，不能阻止单元格被拉高。

统一口径：`PageColumn` 默认持有尾随 `addStretch(1)`，`add_widget` / `add_stretch` 自动插到占位之前，`clear_widgets` 保留占位；页面不再各自 `add_stretch(1)`，最后一个普通按钮也不再借用 `stretch=1` 消耗剩余高度。只有需要某个子项显式撑满剩余空间的页面（如 `devtools_screen_manage_interface` 左侧区域表格）才传 `tail_stretch=False`。同时项目 `SettingCardGroup` 纵向 sizePolicy 设为 `Maximum`，避免分组被父布局拉长。离屏实测 MCP 页四个分组 `y=0/210/316/422`、间距恒为 8px（加分组内 `top_spacing=16` 即标题距上一组 24px），不再随内容高度变化。

### 3.13 合并组件库约定，只保留一个 Qt Widget skill

`zzz-od-dev-qfluentwidgets` 与原 `zzz-od-dev-qt-widget-best-practice` 的触发场景高度重叠（写设置页、改卡片、调样式、排查界面问题都会同时命中），拆成两个 skill 只会让调用方在「工程原则」与「组件约定」之间反复切换。组件库部分又已收缩为项目封装、配置绑定与主题约定，规模不需要独立成篇，因此并入本 skill 第 1.1 节；上游组件 API 与示例不复制进仓库。后续项目界面类约定统一维护在本 UI/UX 规范 skill，不再新增平行的组件库或技术栈 skill。

### 3.14 复杂页面边界：WebView 承载复杂交互，Qt 只做基础操作

高度复杂的页面用 Qt Widgets 逐控件堆叠成本高、样式与状态同步容易失控，也偏离项目 UI/UX 一致性的维护能力。因此规范明确页面技术选型边界：复杂表单、富交互、频繁状态切换、大量动态内容或数据可视化直接使用 WebView 组件实现；Qt 侧收敛到窗口、导航、生命周期、配置、后端调用与系统集成等基础操作，简单设置页/列表/卡片仍保持原生 Qt Widgets。两侧通过窄接口通信，视觉与交互仍遵守同一套 UI/UX 规范。

## 4. 建立规范所依据的诊断数据（本地 offscreen 剖析）

> 以下为本次排查时在本机 offscreen 环境下用 `cProfile` / 同步切换打点得到的观测值，不构成性能承诺；offscreen 不覆盖实际绘制开销，也不替代真实界面观感验证。

### 4.1 已确认并修复的热点

1. **MCP 服务页离开阻塞**
   - 现象：离开页面时 `on_interface_hidden` 调用 `_wait_runner_finished()`，对后台 `QThread` 执行 `wait(5000)`，拖住 UI 线程约 3.8 秒，是切页“等半天”的最直接来源之一。
   - 对应原则：隐藏/离开回调只停止轮询，不等待后台线程；线程完成信号里清理引用并 `deleteLater()`。

2. **模板工具页每次显示全盘扫描 + 立即解码图片**
   - 现象：每次进入重新扫描模板目录、重复 `stat`/路径解析；`TemplateInfo` 构造时立即读取 raw/mask 图；重复显示成本约 678ms–1.3s。
   - 对应原则：目录结果缓存 + 修改入口失效；模板图片懒加载；路径解析复用缓存；扫描用一次 `os.scandir`。
   - 实测：首次显示从约 873ms/1.3s 降到约 380ms；重复显示约 4.1ms。

3. **插件商店页每次显示重建卡片**
   - 现象：即使已有数据快照，每次 `on_interface_shown` 仍调用 `refresh_cards()` 重建卡片，重复显示约 168ms。
   - 对应原则：静态/未变化内容只构建一次，用就绪标记跳过重复构建。
   - 实测：重复显示降到约 2.7ms。

4. **Agent 模板生成页重复遍历目录**
   - 现象：重复显示约 72.5ms，`_local_agent_ids` 每次对约 1835 个目录项做 `iterdir()` + `is_dir()` 造成大量 `stat`。
   - 对应原则：目录遍历改用 `os.scandir` 并利用目录项属性；该页改动已完成但本次文档整理前尚未记录重新实测值，后续补测。

5. **设置四页首次切换构建过重 + 透明背景误删**
   - 现象（优化前 offscreen）：游戏设置首次约 883ms（立即构建所有折叠手风琴内部约 634 个子控件 / 92 张卡片）；通知设置接入真实 25 个推送渠道后首次约 348ms（只显示 SMTP 却构建全部渠道卡片）；环境约 131ms；自定义约 90ms。卡片先无 parent 创建再挂布局、环境页 qfluentwidgets `VBoxLayout.addWidget` 隐式 show 所有分组也增加成本。
   - 对应原则：不可见分支按需构建；构造时直传最终 parent；批量添加并合并重复布局刷新；隐藏容器优先原生布局。
   - 实测（offscreen 同步耗时）：优化后首次普通切换环境约 76–92ms、通知约 55–63ms、自定义约 39–51ms、游戏约 55–83ms（区间取决于透明背景样式是否应用），重复切换约 2–3ms；游戏、通知首次切页耗时从总计约 1.2s 降到约 0.15s。
   - 回归教训：为省首次 polish 删除 `VerticalScrollInterface` 的透明背景样式后，offscreen 对比在默认调色板下没有报出问题，但真实 Windows 界面出现黑底/错色；恢复透明样式后显示正常且用户体感非常流畅。对应 `SKILL.md` 第 6 节和第 8.1 节：透明样式属于功能需求，不能作为性能优化删除；offscreen 无法验证真实平台调色板与主题效果。

### 4.2 尚未结构性解决的首开重页面（记录为后续候选）

- `predefined_team_interface` 首次显示约 1.1s（20 个 TeamSettingCard、约 405 次 QSS apply、配置首次解析等），重复显示约 27ms。
- `devtools_template_helper_interface` 首次约 380ms；`resource_manager` 首次约 294ms；`agent_template_generator` 首次约 374ms。
- 这些首开成本主要是一次性控件/样式构建；按规范应确保其不发生重复进入时，若继续优化需先剖析 QSS/控件构造热点，不能凭感觉删功能或改成不安全的延迟加载。
- 注意：配置适配 Mixin 中的两段 `QTimer.singleShot(0)` 存在测试依赖（`zzz-od-test/test/qml/test_setting_migration_env.py` 中检查执行顺序），不要在没有迁移对应测试的情况下合并/删除；这也是 `SKILL.md` 第 7 节提醒的“先确认外部依赖再优化时序”的来源。

### 4.3 规范中的阈值来源

- “重复切页同步耗时目标 < 50ms”：对应实测中修复后大多数页面同步切换为 2–15ms，而卡顿页面为几十到上千毫秒；50ms 用作“不产生明显卡顿感”的工程目标线。
- “首次构建允许一次性成本，但要可解释”：上述首开重页面说明单纯禁止一切慢操作不现实，关键是区分一次性构建与每次进入的成本。

## 5. 参考依据

- Qt 官方文档：Model/View 编程（大列表避免逐行 QWidget）、`QThread` 与线程亲和性（跨线程 UI 更新走信号/排队连接）、`QTimer` 与事件循环。
- KDAB 关于 Qt Style Sheets 成本的分析（QSS 重复解析/polish 开销，推荐使用控件自身属性/主题机制代替热路径 `setStyleSheet`）。
- 项目内约定：`AGENTS.md`（1080p、ruff 仅改后文件、GUI 优先复用 `pyside6-fluent-widgets`、QSS 用现有主题适配）、`new-config`（配置建模）。

## 6. 落点与后续维护

- 规范文件：`skills/zzz-od-dev-ui-ux/SKILL.md`
- 设计依据：`skills/zzz-od-dev-ui-ux/design.md`
- 后续按规范继续审查的对象包括：各页面 `on_interface_shown` 的全量重建/重扫、`EditableComboBox` 等公共组件的重复 `set_items` 成本、QSS 在循环中的重复应用、`QThread.wait` / `processEvents` 阻塞、定时器/`singleShot` 事件洪泛，以及缓存失效路径。
- 维护规则：新增具体踩坑记录或实测数据放本文，不回填进 `SKILL.md`；如果规范本身变化，再更新 `SKILL.md` 并同步本文决策说明。
