# 集成启动器（RuntimeLauncher）详细设计文档

## 概述

集成启动器把 Python 运行时和第三方依赖放在 `.runtime/` 中，同时保留可独立更新的安装目录 `src/`。为了在外部源码损坏时仍能修复环境，发行包还携带一套完整内置源码。

集成启动器分为三层：

- **启动内核**：冻结在 exe 中的最小代码，负责参数、版本、源码选择、启动监控和进程级回退。
- **外部源码**：安装目录 `src/`，正常模式使用，可由 Git 更新。
- **内置源码**：`.runtime/builtin_src/src/`，构建时从完整 `src/` 复制，只用于恢复模式。

正常模式和恢复模式每次只能选择一棵业务源码树，不按模块混合加载，也不在同一进程中热切换。

## 目录结构

```text
安装目录/
├── OneDragon-RuntimeLauncher.exe
├── .runtime/
│   ├── module_manifest.py
│   ├── builtin_src/
│   │   ├── manifest.json
│   │   └── src/
│   │       ├── one_dragon/
│   │       ├── one_dragon_qt/
│   │       ├── zzz_od/
│   │       └── onnxocr/
│   └── ... Python DLL、pyd 和第三方依赖
└── src/
    ├── one_dragon/
    ├── one_dragon_qt/
    ├── zzz_od/
    └── onnxocr/
```

`RuntimeLauncher.zip` 不带安装目录的外部 `src/`，但必须带 `.runtime/builtin_src`。两个 WithRuntime 包同时带外部 `src/` 和内置源码。

## 冻结启动内核

启动内核源码位于 `src/one_dragon/launcher/runtime_launcher_bootstrap/`，与统一版本模块 `src/one_dragon/version.py` 一起冻结在 exe 中。通用层只定义 `RuntimeLauncherProfile` 抽象基类；具体项目在自己的代码层继承它，提供入口模块、显示名称、必要源码文件和冻结白名单。绝区零实现位于 `src/zzz_od/win_exe/runtime_launcher_profile.py`，冻结入口位于 `src/zzz_od/win_exe/runtime_launcher_bootstrap.py`。

启动内核负责：

1. 解析 GUI、一条龙、版本和内部恢复参数。一条龙参数（关闭游戏、关机/休眠/睡眠三选一、账号实例）与原始 exe 启动器共用 `one_dragon.launcher.launch_options`，`-v` 固定以 UTF-8 输出版本号；`--runtime-recovery` 只在集成启动器中添加且不显示在帮助里。
2. 输出冻结版本号。
3. 校验外部源码必要入口。
4. 在 `sys.path` 中只激活选中的源码根。
5. 激活源码后再调用项目的源码同步，并动态导入业务入口。
6. 记录应用是否越过 ready 边界。
7. ready 前失败时写入错误日志，并用新进程进入恢复模式。
8. 校验内置源码版本、运行时标识、文件大小和 SHA-256。

### 冻结边界（最小内核）

exe 里只冻结启动内核本身，其余代码全部来自磁盘源码树。冻结白名单由 profile 的 `frozen_module_trees` 声明：

- 公共部分固定为 `one_dragon.launcher.runtime_launcher_bootstrap`、`one_dragon.launcher.launch_options` 和 `one_dragon.version`；`application_launcher`、`exe_launcher`、`launcher_base` 依赖业务代码，不冻结；
- 绝区零追加 `zzz_od.win_exe.runtime_launcher_bootstrap` 和 `zzz_od.win_exe.runtime_launcher_profile`；
- 白名单模块的父包（`one_dragon`、`zzz_od`、`zzz_od.win_exe`）只冻结 `__init__`。

同步、Git、下载、更新、启动器替换事务、恢复编排和全部业务代码都不冻结：正常模式从外部 `src/` 加载，可以随代码更新一起修复；恢复模式从内置 `builtin_src` 加载，版本一致性由与 exe 同一次构建生成的 SHA-256 清单保证。

白名单内的模块（启动内核、profile、项目冻结入口）只能依赖标准库、第三方依赖和白名单内的其他模块。需要业务依赖的代码（例如 profile 的 `sync_source()`）必须在函数内部延迟导入，且只在源码激活之后执行。外部源码会直接导入冻结版本的白名单模块（例如 `runtime_layout` 中的常量），而已发布的启动器不会随代码更新，所以外部源码只能使用最老受支持启动器里已经存在的名称：白名单模块中被外部源码使用的名称只增不改，新增名称在所有受支持启动器都带上它之前不能被外部源码依赖（例如给 `SourceSyncError` 加必填参数、从 `runtime_layout` 导入新常量）。违反时旧启动器会在导入或构造时失败，被当作非同步错误进入恢复模式。清单兼容检查只覆盖第三方依赖，不覆盖这类第一方耦合。

spec 用 `collect_submodules` 列出全部第一方模块，减去白名单后作为 `excludes`，因此函数内的延迟导入也不会被 PyInstaller 收进 PYZ。Analysis 之后 spec 会检查 `analysis.pure`：出现白名单外的第一方模块（`one_dragon*`、`one_dragon_qt*`、`zzz_od*`、`onnxocr*`）时打印模块名并让构建失败，同时打印实际冻结的第一方模块清单，便于审查。

### 冻结包如何找到磁盘子模块

PyInstaller 6.21 的冻结查找器处理冻结包时，只在 PYZ 和 `_MEIPASS/<包路径>` 中查找子模块。没有打进 PYZ 的子模块（例如 `one_dragon.base.operation.one_dragon_context`、`one_dragon_qt.*`）只能通过追加到包 `__path__` 的磁盘目录找到。因此激活源码时：

1. 从 `sys.path` 移除两棵候选源码树，再把选中的源码根追加到末尾；
2. 给 `sys.modules` 中所有已加载的包追加选中源码里的同名目录，同时更新 `__spec__.submodule_search_locations`，并移除另一棵候选源码树的旧路径；
3. 在 `PathFinder` 前插入 `SourcePackageFinder`，对之后才首次导入、且选中源码中存在同名目录的包做同样的追加；
4. 调用 `importlib.invalidate_caches()`。

冻结路径始终排在前面，所以白名单模块使用冻结版本，磁盘源码只补齐未冻结的模块。顺序约束：冻结包必须在追加源码路径之前已经导入（启动内核和项目入口的顶层导入会加载它们），否则磁盘上的同名模块（例如 `one_dragon.version`）可能先于冻结版本被加载，启动器会显示源码里的占位版本。

## 源码选择

启动内核通过 `runtime_layout` 中定义的环境变量把选择结果传给业务代码：

- `ONE_DRAGON_SOURCE_ROOT`：当前唯一启用的源码根。
- `ONE_DRAGON_RUNTIME_MODE`：`external` 或 `recovery`。

`one_dragon.utils.runtime_source` 提供统一读取接口。正常模式只激活安装目录 `src/`；恢复模式只激活 `.runtime/builtin_src/src/`。

恢复模式设置 `sys.dont_write_bytecode = True`，不在内置快照中写入 `pyc`。

## 正常启动与 ready

正常启动顺序：

1. 校验安装目录 `src/` 和必要入口。
2. 激活外部源码。
3. 处理上次中断的启动器替换事务（`LauncherUpdateTransaction.restore_interrupted()`）。事务代码不冻结，所以放在激活源码之后、同步和导入业务入口之前；GUI、一条龙和恢复模式都只在启动内核这里执行一次。原始启动器（`OneDragon-Launcher.exe`）仍由主窗口在启动时处理。
4. 调用项目 profile 的 `sync_source()`。需要自动同步的项目自行实现；默认实现不改源码。
5. 如果源码发生变化，清除本轮从外部源码加载的模块并刷新导入缓存。
6. 动态导入 `zzz_od.win_exe.runtime_launcher`。
7. 启动 GUI 或命令行一条龙。
8. 完整上下文初始化成功后，由业务入口回调启动内核标记 ready。

GUI 的 ready 定义为：窗口已经创建，且 `ZContext.init()` 完整成功。命令行一条龙的 ready 定义为同步上下文初始化成功。

完整成功由 `OneDragonContext.init(raise_on_error=True)` 表达：初始化任一步骤失败都会抛出异常；若其他线程正在初始化，会等待其结束后再完整初始化一次。`ready_for_application` 仍在 `init_for_application()` 和运行记录刷新之后置为 True，含义不变。只有集成启动器传入 `on_ready` 时 GUI 才按上述规则在失败时退出；源码方式运行保持原行为，初始化失败只记录日志，窗口继续可用。

ready 前的导入、窗口创建或上下文初始化失败会触发恢复进程；源码同步失败按下一节处理。GUI 在 ready 前被用户正常关闭时按正常退出处理，不触发恢复。ready 后的运行错误只显示错误并退出，不自动切换源码。ready 之后业务入口主动 `sys.exit()`（例如 `-o --instance 99` 的参数错误）按正常命令行结果处理，直接返回其退出码，不弹对话框，避免卡住无人值守的定时任务。

## 源码同步失败后的启动

`sync_source()` 失败时，启动内核先清除本轮同步加载的源码模块，再按异常判断：

- 抛出的 `SourceSyncError` 标记 `source_intact=True`，并且外部源码入口文件校验仍然通过：不阻塞启动，继续用现有外部源码正常启动。绝区零的同步代码在两种情况下标记源码完好：所有代码源都无法访问（没有进入检出）；或者同步前后 HEAD 提交和未提交改动快照完全一致（工作区没有被改动）。
- 其他情况（工作区已经变化、无法读取工作区状态、非 `SourceSyncError` 的异常、入口文件已不完整）：视为源码可能只更新了一半，直接进入恢复模式。
- 已有仓库更新时远程不可用、本地有改动或运行环境不兼容等情况，`sync_source()` 本来就不抛异常，只记录警告并继续使用当前代码，也不弹提示。

继续启动时，失败信息（阶段、原因摘要、尝试同步的 tag 或分支）以 JSON 写入环境变量 `ONE_DRAGON_SOURCE_SYNC_FAILURE`，只描述本次启动：启动内核每次正常启动都会先清除它，不写入文件，也不跨启动保留。详细错误仍写在控制台和业务日志里，便于排查。

主窗口第一次显示后读取该环境变量，存在时在右上角弹出不会自动消失、可以关闭的警告 InfoBar，内容包括失败原因和当前继续使用的代码版本，并带“进入恢复模式”按钮。只要本次同步失败就提示，不做去重，也不记录“已关闭”。点击按钮会先正常关闭主窗口（与手动关闭一样处理下载任务和资源释放），关闭被接受后再用 `--runtime-recovery` 重新拉起集成启动器。源码方式运行没有这个环境变量，不会提示。

## 界面重启

代码同步完成后的“立即重启”、语言切换等入口统一通过 `app_utils.start_one_dragon()` 启动新进程。集成启动器重新运行当前 exe；源码模式运行工作目录中的 `OneDragon-Launcher.exe`。

启动时直接传递可执行文件参数列表，以项目目录作为工作目录，并创建独立控制台，避免路径中的空格或特殊字符被命令解释器处理。仅在创建进程成功后退出当前程序；创建失败时保留当前程序并抛出异常。

新进程的环境副本必须设置 `PYINSTALLER_RESET_ENVIRONMENT=1`，让 PyInstaller 将其作为独立程序初始化，避免复用旧进程的运行时环境。不要修改当前进程的环境变量。此要求见 [PyInstaller 重启说明](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#using-sys-executable-to-spawn-subprocesses-that-outlive-the-application-process-implementing-application-restart)。

## 恢复模式

恢复模式由同一个 exe 以内部参数启动，但只加载内置源码。恢复窗口保留项目标题栏，使用固定布局的恢复页面，不再套用纵向滚动资源管理页面；页面左侧显示 160×160 Logo，右侧显示 320×60 一键重装按钮、正式版/测试版通道选择和设置入口，执行时切换为进度环、状态文字和取消按钮，不创建代码同步、启动器下载、OCR 或业务模型卡片。

恢复页面打开后在后台查询各通道最新版本。只有存在高于最新正式版的测试版时才显示通道下拉框，选项带版本号（如“正式版 v2.6.1”“测试版 v2.7.0-beta.2”）；测试版不可用或查询失败时下拉框保持隐藏，固定重装正式版。测试版用 `packaging.version` 与最新正式版比较，不高于正式版的测试标签一律视为不可用。点击重装后，服务从代码仓库读取标签并按版本从新到旧检查启动器附件：正式版只尝试稳定标签；测试版先尝试测试标签，全部不存在时再尝试稳定标签。某个标签的启动器附件在所有配置源都返回 404 时自动顺延到下一候选；网络错误或无法确认附件状态时直接报错，不误判为版本不存在。选中可用附件后，下载和代码检出始终使用同一个锁定 tag，不请求 Release 的 `latest` 地址。工作区存在未提交改动时才弹覆盖确认；确认范围绑定当时的路径、状态、暂存对象和文件内容。下载或远程拉取期间工作区发生任何变化时，真正检出代码前必须重新确认，不能沿用第一次授权。确认后锁定界面，只允许查看进度和取消，取消完成后才恢复设置。最终检出前仍可取消；进入代码检出后进入不可取消的提交阶段，必须继续完成启动器替换，避免代码与启动器版本不一致，此时界面会禁用取消按钮。流程先下载、解压并校验启动器包，再用 GitService 的 `fetch_tag` 拉取同一 tag（不改动工作区），比对工作区快照确认后用 `checkout_commit` 检出（HEAD 分离指向该 tag 的提交，不移动本地分支），最后执行启动器替换并重启。未知来源的旧 exe/.runtime 备份不自动删除。恢复业务核心不依赖 Qt，通过回调通知窗口；进度、阶段、下载源、错误和取消按钮直接显示在恢复窗口内，不再弹出下载队列窗口。

外部源码启动失败原因继续写入启动日志，不在恢复页面上额外叠加说明区或错误文本框。

恢复入口 `zzz_od.win_exe.recovery_app.main(launcher_version)` 只提供项目名称、重启方式和 `RecoveryContext`，窗口由公共的 `one_dragon_qt.windows.recovery_window.run_recovery_app()` 创建：它在正常退出、窗口初始化失败或事件循环异常时都会释放上下文；关闭窗口时先请求取消一键重装，任务未结束（包括不可取消的检出和替换阶段）就继续等待，不会中断文件替换。

`RecoveryContext` 继承轻量的 `OneDragonEnvContext`，只提供项目配置、环境配置、下载、Git 和更新服务；项目和仓库配置优先读取启动器自带的版本，避免损坏的外部配置让恢复界面也无法启动；创建 `GitService` 时关闭模块清单兼容检查。它不继承 `OneDragonContext`，因此不会注册应用、创建 OCR session、控制器、键鼠监听、Overlay、推送服务或自动化运行上下文。

恢复窗口只提供下载设置、版本选择、一键重装和窗口内进度状态，不提供主页、一条龙、应用运行、开发工具、账号或其他设置入口。恢复模式也不加载安装目录第三方插件。

## 内置源码完整性清单

`deploy/generate_builtin_source.py` 在构建后复制完整 `src/`，忽略 `__pycache__` 和 `pyc`，并生成 `.runtime/builtin_src/manifest.json`。

清单记录：

- 清单格式版本；
- 集成启动器发行版本；
- Python 实现、主次版本、平台和机器架构组成的运行时标识；
- 由项目 profile 声明的恢复模式必要入口；
- 每个文件的相对路径、大小和 SHA-256。

恢复启动前由 `BuiltinSourceValidator` 逐项校验。版本、运行时标识、必要入口、文件摘要或清单外文件不一致时，恢复模式停止启动并显示致命错误，不递归回退。启动监督器只负责选择源码树并调用校验器。

## 模块清单机制

`module_manifest.py` 继续保留。它与内置源码完整性清单职责不同：

- 构建时作为 PyInstaller 的第三方依赖种子；
- 外部源码更新前，用于确认新源码是否需要当前 `.runtime` 中不存在的依赖。

尊重 `sys.path` 只能决定模块从哪棵源码树加载，不能保证对应第三方依赖已经打包。因此，只要外部源码仍能独立更新，模块清单兼容检查就不能删除。

`OneDragon-RuntimeLauncher.spec` 在 Analysis 阶段运行 `generate_module_manifest.py`，同时取得第一方包名用于生成冻结边界的 `excludes`。`module_manifest.py` 仍作为数据文件写入 `.runtime/`，供 `GitService` 比较目标代码清单。

### 兼容性检查

`module_manifest.py` 文件记录了打包时所有源码文件的外部依赖 import 语句。这个文件既打包进 `.runtime/`（作为本地清单），又提交到 git 仓库（作为远程清单）。它记录的是源码直接引用的导入，不是打包产物包含的全部模块；PyInstaller 还会递归收集这些依赖引用的模块，并通过 hook 补充模块和文件。

代码更新时，职责分为两部分：

- `one_dragon.envs.runtime_compatibility` 负责读取冻结运行时的打包清单、解析导入要求并探测新增依赖，不依赖 Git 仓库、提交 ID 或更新流程。
- `GitService` 负责从目标提交读取清单并调用兼容性检查；不兼容时，在首次同步、更新或回滚修改工作区前停止，保留现有同步结果与提示。

兼容性检查先比较清单内容，相同则直接允许更新；不同时通过 AST 提取导入要求，不执行清单代码：

- 仅换行、注释、顺序、别名或导入分组改变，以及删除导入，不阻止更新。
- 本地清单已有的导入作为打包基准，不重复加载，避免为了检查重新导入全部可选依赖。
- 对目标清单新增的导入，使用当前冻结解释器的正常导入机制检查。即使模块没有写在本地清单中，只要已由 PyInstaller 递归收集或通过 hook 打包，仍可使用。
- `from package import name` 同时检查已有属性和可导入的子模块，不能只看顶层包存在。缺少模块、导入名称，或导入时发生 DLL 等加载错误，均阻止更新，并将具体依赖和异常写入日志。
- 两份清单不同时，解析失败、相对导入或通配符导入无法可靠比较，继续阻止更新；当前生成器只产生绝对、具名导入。

检查只导入当前运行时中的新增依赖，不执行目标版本的业务源码，也不修改模块搜索路径。新增依赖的初始化代码会在检查时运行；冻结模块继续从 EXE 加载，磁盘源码仅补齐未冻结模块。

此检查只能确认新增导入在当前运行时可用，不能证明依赖版本、函数签名、运行行为、动态导入或资源文件完全兼容。依赖升级、增加尚未打包的依赖或资源时，仍应更新整个集成启动器。

官方依据：[onedir 的依赖复用条件](https://pyinstaller.org/en/stable/operating-mode.html#bundling-to-one-folder)明确区分只改代码与新增、替换、升级依赖；[依赖分析](https://pyinstaller.org/en/stable/operating-mode.html#analysis-finding-the-files-your-program-needs)说明递归收集；[hidden imports](https://pyinstaller.org/en/stable/when-things-go-wrong.html#listing-hidden-imports)说明静态分析不能发现全部动态导入。这里放宽的是“清单文字必须相同”的限制，不是让旧运行时自动升级依赖。

### 生成时机与 CI

- **打包时**：spec 文件通过 `importlib` 动态加载 `generate_module_manifest.py`，在 Analysis 阶段生成 `module_manifest.py`
- **CI 自动构建**：`build-running-resources.yml` 工作流每次推送到 main 或者 pr 更新时运行 `generate_module_manifest.py`，如果清单有变化则自动提交
- **CI 兼容性检查**：`runtime-compatibility.yml` 在推送到 main 或手动触发时，下载最新正式版 RuntimeLauncher。检查脚本提取 EXE 内的 PYZ 和冻结导入器，使用同版本 Python 加载 `.runtime` 中的标准库、扩展模块和 DLL，再调用同一套新增导入检查。确认不兼容时打开或评论同一个未关闭 issue，并提醒仓库变量 `COMPATIBILITY_NOTIFY_USER` 指定的 GitHub 用户；变量缺失、为空或不是合法用户名时，Action 失败且不打开 issue。下载、解压或检查进程异常同样只让 Action 失败，不打开 issue。

检查只使用发布列表中第一个非草稿、非预发布版本；该正式版缺少 RuntimeLauncher 资产时直接失败，不回退到较旧版本。两个 CI 下载脚本仅在协议、主机名和有效端口均相同时保留 Authorization，其他来源的重定向移除凭据；携带凭据的 HTTPS 请求重定向到 HTTP 时直接拒绝。兼容性子进程开启 UTF-8，并在检查期间持有 `.runtime` 的 DLL 搜索目录句柄。

## 恢复重装后的状态

- 恢复重装检出的是固定 tag，HEAD 处于分离状态，不移动本地分支。下次正常启动开启自动更新时，会按配置分支重新同步，可能切到分支最新提交，不一定是恢复时选的版本（例如选了正式版，但 main 更靠前）。
- 仓库由 `fetch_tag` 新建时，没有本地分支，每次启动都会走首次运行路径并按内置版本号重新拉取 tag。
- 同步后仍不能启动会再次进入恢复模式，形成循环；此时应在恢复页重装更高版本或手动处理。
- 没有仓库、空仓库或 HEAD 尚未出生时，工作区快照视为空，不提示覆盖确认，也不对安装目录做哈希。
- 版本通道查询在临时裸仓库中进行，不改写正式仓库的 origin 地址，可以和重装并发；所有代码源都查询失败时抛出错误，恢复页显示网络错误，而不是“没有可用版本”。
- 替换启动器前，恢复服务先确认没有遗留备份、暂存目录和安装目录在同一磁盘，不满足时在改动代码之前失败。没有事务标记的旧备份在现有启动器完整时直接清理。

## 与更新服务的边界

普通模式的资源下载、暂存、替换和回滚仍由 `UpdateService` 与现有资源下载页面负责。附件是否存在由 `launcher_asset_probe` 探测；`UpdateService` 只负责校验暂存包、调用替换事务并在成功后清理旧版本遗留文件和暂存目录。`LauncherUpdateTransaction.apply()` 一次完成“写事务标记 → 备份 → 放入新 exe 和 .runtime → 标记待清理 → 收尾”，任一步失败按标记回滚；改名 `.runtime` 前会先导入回滚、写日志和重启可能用到的标准库模块，避免改名后无法再从 `.runtime` 加载。恢复模式的一键重装由不依赖 Qt 的 `RecoveryRepairService` 按选版本、下载校验、确认检出、替换启动器四步编排：它固定同一个 Git tag，检查具体 Release 附件，下载并校验暂存包，按同一 tag 检出代码，最后调用 `UpdateService` 执行备份、替换和回滚。替换事务的标记只在回滚或备份清理确实完成后删除；文件占用等错误导致事务未完成时保留标记，下次启动继续处理。

资源管理页和恢复页共用 `DownloadSourceSettingsGroup` 维护下载源与代理设置。资源页额外保留立即获取免费代理和资源自动下载；恢复页只把同一组件放进设置弹窗。

恢复窗口只通过 Qt 适配器接收恢复服务回调，不复用下载队列弹窗；进度、阶段、下载源、错误和取消操作直接显示在窗口内。`RuntimeLauncher.zip` 中的 `.runtime` 必须包含完整内置源码和对应清单，使最终替换时运行时、内置源码和启动内核保持同一发行版本。

## 回退到旧版启动器包

不阻止用户回退到更早的 `RuntimeLauncher.zip`。暂存包校验只检查 exe 和 `.runtime` 存在；没有 `.runtime/builtin_src` 的旧包允许安装，回退后启动器没有恢复模式，行为与该旧版本一致。只有包里带了 `builtin_src/src/` 却缺少 `manifest.json` 时才认为包不完整并拒绝。

## 发行产物

| 文件 | 内容 | 用途 |
|---|---|---|
| `{version}-WithRuntime-Full.zip` | exe + `.runtime` + 外部 `src` + 内置源码 + 模型 | 首次部署，模型齐全 |
| `{version}-WithRuntime.zip` | exe + `.runtime` + 外部 `src` + 内置源码 | 首次部署，模型按需下载 |
| `RuntimeLauncher.zip` | exe + `.runtime` + 内置源码，不含外部 `src` | 已有环境就地升级 |

发布整理脚本和内置源码生成脚本通过 `deploy/runtime_launcher_build.py`（可用 `--build-config` 替换）读取项目 profile，在打包前确认外部入口、恢复入口、内置清单和发行版本一致。profile 只依赖标准库，因此这两个脚本不需要安装项目运行时依赖。`RuntimeLauncher.zip` 通过排除顶层 `src/` 保留“只有内置源码”的更新包结构；内置快照位于 `.runtime` 内，不会被排除。

## 关键文件

| 文件 | 说明 |
|---|---|
| `src/one_dragon/launcher/runtime_launcher_bootstrap/launcher.py` | 冻结启动内核 |
| `src/one_dragon/launcher/launch_options.py` | 启动器共用的命令行参数 |
| `src/one_dragon/launcher/runtime_launcher_bootstrap/profile.py` | 定义项目 profile 抽象基类和公共冻结白名单 |
| `src/zzz_od/win_exe/runtime_launcher_profile.py` | 提供绝区零入口、显示名称、必要源码文件和冻结白名单 |
| `src/zzz_od/win_exe/runtime_launcher_bootstrap.py` | 使用绝区零 profile 启动通用内核 |
| `src/one_dragon/version.py` | 统一发行版本 |
| `src/one_dragon/launcher/runtime_launcher_bootstrap/runtime_identity.py` | 运行时标识 |
| `src/one_dragon/launcher/runtime_launcher_bootstrap/builtin_manifest.py` | 内置清单协议 |
| `src/one_dragon/launcher/runtime_launcher_bootstrap/builtin_source_validator.py` | 内置源码清单校验 |
| `src/one_dragon/envs/launcher_asset_probe.py` | 启动器附件存在性探测 |
| `src/one_dragon/envs/launcher_update_transaction.py` | 启动器备份、回滚和清理事务 |
| `src/one_dragon_qt/widgets/setting_card/download_source_settings_group.py` | 资源页和恢复页共用的下载源与代理设置 |
| `deploy/generate_builtin_source.py` | 生成完整内置源码和 SHA-256 清单 |
| `deploy/OneDragon-RuntimeLauncher.spec` | 按 profile 白名单冻结启动内核，排除其余第一方模块并做构建断言 |
| `deploy/runtime_launcher_build.py` | 项目构建适配，声明 profile 和冻结入口脚本 |
| `src/one_dragon/launcher/runtime_launcher_bootstrap/build.py` | 构建适配声明与加载器 |
| `src/one_dragon/launcher/runtime_launcher_bootstrap/runtime_layout.py` | 目录布局、文件名和环境变量约定 |
| `src/one_dragon/launcher/runtime_launcher_bootstrap/source_packages.py` | 给冻结包追加磁盘源码搜索路径 |
| `src/zzz_od/win_exe/source_sync.py` | 绝区零外部源码同步策略 |
| `src/one_dragon/utils/runtime_source.py` | 当前源码根和模式读取接口 |
| `src/zzz_od/win_exe/runtime_launcher.py` | 正常业务动态入口 |
| `src/zzz_od/win_exe/recovery_app.py` | 绝区零恢复模式入口，只提供项目信息 |
| `src/zzz_od/context/recovery_context.py` | 恢复专用轻量上下文 |
| `src/one_dragon_qt/windows/recovery_window.py` | 公共恢复窗口和恢复模式 Qt 宿主 |
| `src/one_dragon/envs/recovery_repair_service.py` | 不依赖 Qt 的恢复重装流程 |
| `src/one_dragon_qt/services/recovery_repair_adapter.py` | 恢复服务的 Qt 回调适配 |
| `src/one_dragon_qt/view/recovery_repair_interface.py` | 固定布局恢复界面、进度和取消操作 |
