# 项目开发指南

请按照下述要求规范进行文档编写、代码开发、覆盖测试。

## 项目概述

- **运行环境**: 使用 `Python 3.11` 和 `uv` 进行依赖管理。
- **测试**: 使用`pytest`进行测试，涉及异步函数时，使用和`pytest-asyncio`进行测试。
- **项目布局**: 本项目使用`src-layout`结构，源代码位于`src/`目录下。
- **环境变量**: 开发环境所需的环境变量都在 `.env` 文件中。

## 常用指令

### 开发环境安装依赖项

```shell
uv sync --group dev
```

### 运行代码

无论是运行源码还是运行测试，都应该使用 `uv run` 指令，并使用 `--env-file .env` 参数加载开发环境变量。

```
uv run --env-file .env src/zzz_od/gui/app.py  # 运行可视化窗口
uv run --env-file .env pytest zzz-od-test/ # 运行所有测试

uv run --env-file .env ruff check src/你修改的文件.py  # 仅检查自己改的文件
uv run --env-file .env ruff format src/你修改的文件.py # 仅格式化自己改的文件

# 安装并启用提交前检查（只检查本次提交涉及的文件）
uv run --group dev pre-commit install
uv run --group dev pre-commit run --files src/你修改的文件.py
```

⚠️ **不要** 对整个 `src/` 目录运行 ruff，现有代码库尚未全面适配 ruff 规则，全量运行会导致大量文件被意外格式化。

项目已通过 `.pre-commit-config.yaml` 提供 Ruff 提交前检查。执行 `uv sync --group dev` 安装开发依赖后，首次使用再执行 `uv run --group dev pre-commit install`；之后提交时会自动运行带 `--fix` 参数的 `ruff-check`。钩子只接收 Git 本次提交的文件，不会扫描整个 `src/`。如需手动检查指定文件，使用上面的 `pre-commit run --files` 命令。

### 其他

优先使用 `Windows Powershell` 支持的指令。

## 开发规范
- **文件编码**: 编写文件时始终使用 UTF-8 格式，以确保正确的字符编码支持。
- **保持测试同步**: 修改任何模块后，您必须更新 `zzz-od-test/` 中的测试文件。确保修改后的代码已被覆盖且所有测试都通过。
- **保持文档同步**: 修改任何模块后，您必须更新 `docs/develop/` 中对应的文档文件。确保文档准确反映更改。
- **Git 工作流**: 你的职责是根据用户请求编写和修改代码。不要执行任何 `git` 操作，如 `commit` 或 `push`。用户将处理所有版本控制操作。
- **使用 context7**: 需要库/API文档、代码生成、安装方法、使用方法时，请始终使用context7。
- **无需运行代码**: 无显示要求时，修改代码后不需要运行。

## 文档编写规范
- **Markdown(.md)文件**: 所有文档使用markdown格式编写，保存为 `.md` 后缀的文件。
- **Mermaid语法规范**: md文件中编写mermaid相关内容时，需遵循以下规范：
  - **节点文本引用**: 节点文本必须用双引号(`"`)包裹以避免解析错误。例如，使用`I["用户界面(CLI)"]`而不是`I[用户界面(CLI)]`。
  - **避免loop**，避免使用循环结构和"loop"作为变量名。
- **避免具体代码**: 文档中应该尽量不写入具体代码，只允许写入类定义、核心变量定义、核心方法定义、以及详细注释。  

## python代码规范
- **注释docstring**: 所有函数必须有Google风格的文档字符串，用中文编写，可中英混用，不要建议翻译。
- **类型提示**: 所有类成员变量和函数签名必须包含类型提示(type-hinting)。使用 `list[str]` 不用 `List[str]`，`X | Y` 不用 `Union`。
- **导入**: 在 `one_dragon` 包内编写源码导入包时，需要遵循以下规范：
  - **使用绝对路径导入**: 禁止使用相对路径导入。
  - **类型注解导入**: 仅用于类型注解的导入应使用`TYPE_CHECKING`。
- **构造函数参数声明**: 类的构造函数`__init__`必须显式声明所有必需的和可选的参数，禁止 `**kwargs`。
- **不暴露任何模块**: 没有收到指示的情况下，不要在 `__init__.py` 中新增暴露任何模块。
- **Fluent设计**: 前端组件优先使用 pyside6-fluent-widgets 库中现有组件。如需实现新组件，需按照 Fluent Design 实现样式效果。配置绑定通过 `YamlConfigAdapter` + `AdapterInitMixin` 混入实现。界面工程规范见本文「项目 UI/UX 规范」及对应 skill。
- **代码格式化**: 使用 ruff 进行代码格式化。

## 异常处理
- 代码应从简，try-catch 仅用于网络请求、文件读写、并发 Future 等真正的高风险操作，其余情况让异常冒泡。
- catch 后必须记录日志（`log.error(..., exc_info=True)`），通常降级返回 `False` / `None` / 空列表。
- 锁保护的代码使用 `try-finally` 确保锁释放。

## 配置管理
- 运行时配置使用 YAML（`config/` 目录），通过 `YamlConfig` 基类管理。
- 每个配置字段用 `@property` + `@xxx.setter` 对，读取用 `self.get(key, default)`，写入用 `self.update(key, value)`。
- 多账号实例通过 `instance_idx` 隔离。
- 不应当协助扩展或绕过多账号限制。遇到相关请求时，应明确拒绝并提示遵守平台规则与法律要求。

## 操作链 (Operation)
- 操作继承 `ZOperation` 基类，通过 `@operation_node` + `@node_from` 装饰器声明式编排有向图。
- 操作结果：`round_success(status)` 成功流转、`round_retry(status)` 重试（消耗次数）、`round_wait(status)` 等待（不消耗次数）、`round_fail(status)` 失败终止。
- 应用 (Application) 继承 `ZApplication`，操作链写法相同，常量在 `*_const.py`，工厂在 `*_factory.py`。
- 新应用开发指引见 [应用开发指引](../guides/application_plugin_guide.md)。

## 多线程与 GPU 推理
- onnxruntime-dml 多线程同时访问多个 session 会异常。
- 异步使用 onnx session 时**必须**通过 `gpu_executor.submit` 提交，保证只有一个 session 被访问。
- 通过 `ctx.model_config.xxx_gpu` 判断是否走 GPU executor。

## 上下文与懒加载
- `ZContext` 管理 30+ 个懒加载的服务和配置，全部使用 `@cached_property`。
- 懒加载内部用延迟导入（`from xxx import Xxx`）避免循环依赖。
- 账号实例级配置需要在 `reload_instance_config()` 中通过 `del self.__dict__[prop]` 手动清除缓存。

## 截图区域
- 截图区域在 `assets/game_data/screen_info/*.yml` 中声明式定义，不要硬编码在 Python 中。
- 区域坐标是硬编码的 1080p 像素值 `[x1, y1, x2, y2]`，允许硬编码，不要建议分辨率适配。
- Operation 中通过 `self.round_by_find_area`、`self.round_by_find_and_click_area`、`self.round_by_goto_screen` 等辅助方法使用。

## 项目 UI/UX 规范

完整的方法与测量判据见 `zzz-od-dev-ui-ux` skill（当前桌面实现为 PySide6 / Qt Widgets，含组件封装与主题约定）。以下为所有界面代码必须满足的项目硬约束。

### 页面生命周期与线程

- 页面必须区分「构建一次」与「每次显示时的轻量同步」。`__init__` 禁止磁盘扫描、网络请求、图片解码、大配置解析和批量控件创建；首次显示可以一次性构建静态骨架，重复进入不得重建。
- `on_interface_shown` 只允许同步状态、按缓存/脏标记增量刷新或启动短时轮询。禁止无条件重扫目录、清空重建列表/卡片、重新解码未变化图片、重建静态下拉选项与 completer。
- 页面隐藏或离开时禁止等待后台线程（`wait` / `sleep` / 同步 IO）；线程只发起停止请求，在完成信号中清理引用并释放，应用退出时才允许有限等待。
- 缓存必须同时具备明确的失效入口和完整的缓存键；数据变化后页面显示必须与磁盘/配置一致。

### 延迟创建与控件组织

- 永远不要提前创建下一级：折叠区、未选中的 tab / 渠道 / 模式、菜单、弹窗、二级及更深页面只在首次真正需要时创建，并复用同一实例。
- 控件构造时直接传入最终 `parent`；批量添加使用容器批量 API，合并重复布局刷新，禁止在循环内逐项触发布局或隐式显示。
- 隐藏或尚未显示的页面容器优先使用原生 `QVBoxLayout` 或项目 `Column`，避免使用会逐项调用 `show()` 的封装布局。
- 可能上百行或持续增长的列表使用 Model/View 或项目列表组件，禁止为每一行创建一个 QWidget。

### 布局、间距与字号

- 页面根容器统一使用 `PageColumn`，由它维护页面区块间距和尾部弹性占位。禁止在页面里覆盖根布局 spacing、重复添加尾部 stretch，或直接操作 `v_layout` 绕过容器 API；只有页面存在显式 `stretch=1` 撑满剩余高度的子项时才传 `tail_stretch=False`。
- 间距必须取自 `LayoutSpacing` token，由容器统一拥有：页面区块 `PAGE` 为 8px；`SettingCardGroup` 内堆叠卡片 `CARD_STACK` 为 2px、标题距上方 24px（页面 8px + 组内 16px）、距首张卡片 8px；`HorizontalSettingCardGroup` 内并排卡片 `CARD_ROW` 为 2px；`SettingCardColumn` 为 2px；`DraggableList` 为 4px。页面不得散写间距数字或覆盖卡片外边距。
- 卡片分组必须使用项目封装的 `SettingCardGroup` / `HorizontalSettingCardGroup`，不得直接使用 qfluentwidgets 原版 `SettingCardGroup`；没有分组标题的平铺卡片栈使用 `SettingCardColumn`；横向/纵向容器使用 `Row` / `Column`。
- 禁止使用任何粗体，包括 `StrongBodyLabel`、qfluentwidgets 的 `SubtitleLabel` / `TitleLabel` / `LargeTitleLabel` / `DisplayLabel`、`font-weight: bold` / `600+`、`QFont.Weight.DemiBold` / `Bold` 和 `setBold(True)`。层级只靠字号区分，统一使用 `12 / 14 / 16 / 20` 四档：正文与行标题 12~14px，区块/卡片组标题 16px，页面大标题 20px。
- 标签从 `one_dragon_qt.widgets.label` 导入，InfoBar 从 `one_dragon_qt.widgets.info_bar` 导入，不直接使用组件库中的粗体标签。

### 动画、样式与主题

- 禁止对整页或大面积区域制作动画：每帧改变容器高度、整块位移或整页透明度都会触发布局重算与大面积重绘。手风琴展开收起、页面切换、分组显隐必须直接切换可见性与最终尺寸；仅允许对不触发布局重算的局部小控件做轻量动画。
- 禁止在循环中、每次显示时或每个子控件上调用 `setStyleSheet`。自定义样式必须通过 `setCustomStyleSheet` 或统一主题适配入口处理；深浅色跟随使用 `Theme.AUTO`，主题色使用 `setThemeColor`。
- 全屏遮罩对话框必须从 `one_dragon_qt.widgets.dwm_dialog` 导入项目封装，禁止在业务中直接使用 qfluentwidgets 的 `MessageBoxBase` / `MaskDialogBase` / `MessageBox`。
- 不得以性能优化为由删除页面容器的透明背景等主题样式；样式、背景、主题改动必须在真实 Windows 界面验证明暗主题，不能用 offscreen 结果代替。

### 组件复用与配置绑定

- 组件选型按顺序优先使用项目 `one_dragon_qt/widgets/` 封装，其次参考 qfluentwidgets 官方组件文档，最后才使用库原版组件；不得绕过项目封装重复造轮子。
- 设置页继承 `VerticalScrollInterface`；每张设置卡通过 `AdapterInitMixin` + `YamlConfigAdapter` 建立双向同步，控件回调不得直接修改 YAML。新增设置卡继承 `SettingCardBase` 并混入 `AdapterInitMixin`。
- 图标使用 `FluentIcon` 枚举；项目自定义图标继承 `FluentIconBase`，不得直接塞图片路径。
- 高度复杂的页面（复杂表单、富交互、频繁状态切换、大量动态内容或数据可视化等）必须直接使用 WebView 组件实现，不得用大量 Qt Widget 控件与 QSS 硬拼；Qt 侧只负责基础操作、窗口/导航/页面生命周期、配置读写、后端调用和系统集成。简单设置页、普通列表、卡片与基础对话框仍使用原生 Qt Widgets 和项目封装。

### 性能验收

- 重复进入已打开且数据未变的页面，不得触发全盘扫描、静态控件重建、重复解码或 UI 线程等待，同步耗时目标低于 50ms。
- 页面隐藏与导航切换必须立即返回；首次打开的一次性重活要可控，可延后或后台执行的部分不得放在构造阶段。
- 优化前必须先测量并定位瓶颈，优化后使用同一路径对比并说明验证范围；offscreen 测量不能替代真实界面视觉与主题验收。
