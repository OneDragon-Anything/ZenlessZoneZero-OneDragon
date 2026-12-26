# Screen Scope 设计方案

## 1. 背景与问题

### 现状
- 所有 70 个 screen 注册在全局 `ScreenContext` 中
- 应用通过硬编码字符串引用 screen（如 `'迷失之地-入口'`）
- `round_by_goto_screen` 调用 `get_match_screen_name` 时，BFS 遍历可能扫描全部 70 个 screen
- 每次 screen 匹配涉及 OCR 或模板匹配，开销大

### 三个核心问题

| 问题 | 原因 | 影响 |
|------|------|------|
| 插件无法管理 screen | screen 只从 `assets/game_data/screen_info/` 加载，无注入点 | 第三方插件无法定义画面 |
| 全局污染 | 所有 screen 同一命名空间，BFS 搜索和路由计算混杂不相关 screen | 识别变慢 |
| 全局跳转慢 | `round_by_goto_screen` 无范围限制，BFS 可能检查大量无关 screen | 每轮匹配耗时高 |

## 2. 设计方案

### 核心概念：全局 screen 与局部 screen

```
┌─────────────────────────────────────────────┐
│              ScreenContext                   │
│                                              │
│  ┌────────────────────┐  ┌───────────────┐  │
│  │   全局 screen       │  │  局部 screen   │  │
│  │   (app_id 为空)     │  │  (app_id 非空) │  │
│  │                    │  │               │  │
│  │  菜单              │  │  迷失之地-入口  │  │
│  │  大世界-普通        │  │  迷失之地-大世界│  │
│  │  快捷手册-训练      │  │  零号空洞-入口  │  │
│  │  快捷手册-作战      │  │  随便观-入口    │  │
│  │  ...               │  │  ...           │  │
│  └────────────────────┘  └───────────────┘  │
│                                              │
│  活跃范围 = 全局 ∪ 当前应用的局部              │
└─────────────────────────────────────────────┘
```

- **全局 screen**：YAML 中 `app_id` 为空。始终参与匹配，如菜单、大世界、快捷手册等导航骨架
- **局部 screen**：YAML 中 `app_id` 非空。仅在对应应用运行时参与匹配

### 自动推导机制

1. **reload 或插件画面重建后**自动计算全局集合：`_global_screen_names = {无 app_id 的 screen}`
2. **应用启动** 时 `enter_scope(app_id)`，自动收集 `app_id` 匹配的局部 screen
3. **应用停止** 时 `exit_scope()`，恢复全量匹配

无需代码中手动维护字符串列表。

## 3. 数据模型变更

### ScreenInfo 新增 `app_id` 字段

```yaml
# 全局 screen（不设 app_id 或为空）
- screen_id: menu
  screen_name: 菜单
  pc_alt: false
  area_list: ...

# 局部 screen（设置 app_id）
- screen_id: lost_void_entry
  screen_name: 迷失之地-入口
  app_id: lost_void            # ← 与 Application.app_id 一致
  pc_alt: false
  area_list: ...
```

`app_id` 默认为空字符串，完全向后兼容。

## 4. API 设计

### ScreenContext

```python
class ScreenContext:
    # ---- 插件画面来源 ----

    def set_extra_screen_source(self, source: Callable[[], list[tuple[Path, str]]] | None) -> None:
        """设置插件画面来源回调；每次重建现取，None 表示不注入"""

    def reload_extra_screens(self) -> bool:
        """只重建插件画面层（refresh 入口），不重载主配置"""

    def load_extra_screen_dir(self, dir_path: str, default_app_id: str = '') -> bool:
        """手工登记插件画面目录并立即重建（bagel ensure_screens 用）"""

    def unload_extra_screens(self) -> bool:
        """清空手工登记的插件画面来源并重建插件层"""

    def reload(self, from_memory: bool = False, from_separated_files: bool = False) -> bool:
        """重建主配置；from_memory=True 时不读、不重建插件目录"""

    # ---- Screen Scope 管理 ----

    def enter_scope(self, app_id: str) -> None:
        """进入应用 scope
        活跃范围 = 全局 screen + 该 app_id 的局部 screen
        仅当存在匹配的局部 screen 时才启用 scope
        """

    def exit_scope(self) -> None:
        """退出应用 scope，恢复全量匹配"""

    @property
    def active_screen_names(self) -> set[str] | None:
        """当前活跃的 screen 名称集合。None 表示全部活跃"""

    @property
    def active_screen_info_list(self) -> list[ScreenInfo]:
        """当前活跃的 ScreenInfo 列表"""

    def is_screen_active(self, screen_name: str) -> bool:
        """判断某个 screen 是否在活跃范围内"""
```

### Application 生命周期集成

```python
class Application(Operation):
    def handle_init(self):
        # 自动进入 scope（基于 self.app_id）
        self.ctx.screen_loader.enter_scope(self.app_id)
        ...

    def after_operation_done(self, result):
        # 自动退出 scope
        self.ctx.screen_loader.exit_scope()
        ...
```

应用无需额外代码，scope 通过 `app_id` + YAML `app_id` 字段自动匹配。

## 5. 匹配优化

### BFS 搜索优化

`get_match_screen_name_from_last` 中：
- 非活跃 screen **跳过匹配**（避免 OCR/模板匹配开销）
- 非活跃 screen **仍展开邻居**（保持图连通性，确保能找到活跃 screen）
- fallback 遍历仅搜索活跃 screen

### 效果估算

| 场景 | 改动前 | 改动后 |
|------|--------|--------|
| 迷失之地运行时 BFS 匹配范围 | ~70 screen | ~30 screen（全局 ~16 + 局部 ~14） |
| 每轮 OCR/模板匹配次数（最坏） | ~70 次 | ~30 次 |
| Floyd 路由计算 | O(70³) ≈ 34万次 | 不变（全局路由表共用） |

### 路由不变

全局路由表（Floyd）在 reload 或插件画面增删重建时计算，scope 不影响。
`round_by_goto_screen` 使用全局路由表查找路径，scope 仅影响 screen 识别的搜索范围。

## 6. 向后兼容性

| 场景 | 行为 |
|------|------|
| 所有 YAML 未设 `app_id`（当前现状） | 全部为全局 → `enter_scope` 无匹配 → 不启用 scope → 行为不变 |
| 部分 YAML 设了 `app_id` | 该应用启用 scope，其他应用不受影响 |
| 应用本身无匹配 screen | `enter_scope` 跳过 → 行为不变 |

**零风险渐进迁移**：全部不改 YAML 时与现在一模一样，改一个应用的 YAML 只影响该应用。

## 7. 迁移指南

### 步骤 1：给局部 screen 的 YAML 添加 `app_id`

以迷失之地为例，给 14 个 screen 各加一行：

```yaml
- screen_id: lost_void_entry
  screen_name: 迷失之地-入口
  app_id: lost_void              # ← 新增
  pc_alt: false
  area_list: ...
```

### 步骤 2：完成

无需修改任何 Python 代码。`Application.handle_init` 自动调用 `enter_scope(self.app_id)`，
匹配到 YAML 中 `app_id: lost_void` 的 screen，scope 自动生效。

### 建议迁移顺序

实际业务 screen 的 local 化范围与分层迁移顺序见
[screen_scope_rollout.md](screen_scope_rollout.md)。

## 8. 插件 Screen 加载

插件画面按「来源目录」登记，需要时全量重建；插件安装/卸载不触发主画面配置的 `reload`。
语义参考 MaaFramework `ProjectInterfaceV2` 的 `resource.path` 数组：资源按来源加载，
单个来源增删只重建资源层，不重载全局配置。

### 加载机制

```
OneDragonContext.init()
├── register_application_factory()         ← 扫描插件，填充 plugin_infos
└── screen_loader.reload()                 ← 一次建好主 screen YAML + 插件画面

refresh_application_registration()           ← 运行时安装/卸载/更新插件
├── clear_applications + discover_factories  ← 重新扫描
└── screen_loader.reload_extra_screens()     ← 只重建插件画面层，不 reload 主配置
```

- 来源是**拉取**的：`ScreenContext` 持有 `set_extra_screen_source(cb)` 回调，每次重建现取
  `plugin_infos`（`_plugin_screen_dirs()`），不需要调用方维护目录表。
- 插件画面目录来自 `PluginInfo.screen_info_dir`：插件可在 const 中声明 `SCREEN_INFO_DIR`
  （默认 `'screen_info'`，空串表示不附带画面）；`KEY_SIM_DIR` 与它共用
  `_read_relative_dir` 校验（非字符串/绝对路径/带盘符 anchor/含 `..`/`.` 都抛 `ImportError`，
  该插件计入 scan_failures，不中断其它插件扫描）。
- 手工注入（bagel `ensure_screens`）走 `load_extra_screen_dir()`，写
  `_manual_extra_screen_dirs`；`unload_extra_screens()` 只清手工表，回调提供的目录下次重建会回来。
- 插件来源目录与文件按路径排序。遇到重复 ID 或名称时保留基础画面，再保留先读取的插件画面。
  插件的 ID、名称或区域配置无效时，跳过该文件并记录路径。来源回调失败时，完整加载保留
  与新基础表不冲突的旧插件画面，单独刷新插件则保留原状态并报告失败。
- `reload(from_memory=True)` 仅按当前画面表顺序重建索引，不扫描插件目录。
  精准匹配采用首个命中的画面，因此重算索引和来源回调失败都必须保持已有插件的顺序。
- 完整加载先构造基础表、插件表和派生索引。失败时仍可读取原快照，暂停所有画面写入。
  只有从合并缓存或分档完整加载成功才能恢复写入。刷新插件、重算内存索引和应用初始化完成
  都不能代替基础配置加载成功。缺少缓存但存在分档时，应先从分档重建。

### 编辑与保存

- 后端和开发工具编辑画面副本。原始 ID 与来源路径由加载器登记，不能用编辑框中的新 ID
  推断删除目标。新建草稿没有已登记的分档，删除草稿只结束编辑。
- 写入前构造候选画面表、区域索引、路由及作用域。基础画面同时更新分档和合并缓存，
  插件画面只写所属目录。分档与加载时的 ID 不符时，拒绝编辑或删除。
  从缓存推导的基础分档不存在时，按原 ID 查找实际文件。只有唯一匹配项可以作为替代路径，
  多项匹配拒绝写入，没有匹配项时按仅分发缓存的场景处理。
- 新路径独占创建，已有文件用同目录临时文件替换。只改 ID 大小写时允许沿用同一目录项，
  指向同一文件的其它硬链接仍按已占用处理。仓库启用 `core.ignorecase` 时须用
  `git mv` 确认大小写变更已进入索引。
- 改名和删除在其它写入成功后才移除旧分档。成功后发布候选状态，失败时逆序恢复已改文件，
  保留原始 ID 供重试。若恢复失败则禁写并记录需检查的路径。这一机制处理进程内可捕获的
  写入错误，不保证断电或多个进程同时写入时的跨文件原子性。
- 重载记录调用方模块与行号，保存内部触发的内存重载只记调试日志。

### 插件目录结构

```
plugins/
  my_plugin/
    __init__.py
    my_plugin_const.py       # APP_ID = 'my_plugin'
    my_plugin_factory.py
    my_plugin.py
    screen_info/             # ← 默认目录（可用 const 的 SCREEN_INFO_DIR 改名；空串=不附带）
      my_screen.yml
```

### 插件 Screen YAML 示例

```yaml
# plugins/my_plugin/screen_info/my_screen.yml
screen_id: my_plugin_main
screen_name: 我的插件-主界面
# app_id 可省略，自动使用插件的 APP_ID
pc_alt: false
area_list:
  - area_name: 返回按钮
    id_mark: true
    pc_rect: [82, 13, 150, 90]
    template_id: back
    template_sub_dir: menu
    goto_list:
      - 大世界-普通
```

### 冲突处理

- 插件 screen_name 或 screen_id 与主 YAML / 先加载的插件画面冲突时，跳过并输出警告日志，不覆盖已有画面。
- `default_app_id` 仅在 YAML 未显式设置 `app_id` 时使用。
- `save()` 只写主配置：按 `_extra_screen_ids` 排除插件画面；插件画面自身的增删改走
  已登记的插件分档路径，不会把主配置写进插件 YAML。

## 9. 文件变更清单

| 文件 | 变更 |
|------|------|
| `src/one_dragon/base/screen/screen_info.py` | `ScreenInfo` 新增 `app_id` 字段 |
| `src/one_dragon/base/screen/screen_loader.py` | `ScreenContext` 新增 scope 管理、插件画面来源回调、按来源全量重建 + 原子替换 |
| `src/one_dragon/base/screen/screen_utils.py` | BFS 匹配适配活跃范围 |
| `src/one_dragon/base/operation/application/plugin_info.py` | `PluginInfo` 新增 `screen_info_dir`（const `SCREEN_INFO_DIR`，默认 `'screen_info'`） |
| `src/one_dragon/base/operation/application/application_factory_manager.py` | 抽 `_read_relative_dir`，`KEY_SIM_DIR` / `SCREEN_INFO_DIR` 共用校验 |
| `src/one_dragon/base/operation/application_base.py` | `Application` 生命周期自动 enter/exit scope |
| `src/one_dragon/base/operation/one_dragon_context.py` | 构造时注入插件画面来源回调；init/refresh 直接调 screen_loader |
