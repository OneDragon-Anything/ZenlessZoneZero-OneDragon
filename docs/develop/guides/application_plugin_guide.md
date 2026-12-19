# 应用开发指引

> 本文档指引如何创建新应用并接入插件系统。架构细节请参考 [application_plugin_system.md](../one_dragon/modules/application_plugin_system.md)。
>
> AI 智能体新增 / 修改应用或插件时，配套使用 `zzz-od-dev-plugin` skill：[skills/zzz-od-dev-plugin/SKILL.md](../../../skills/zzz-od-dev-plugin/SKILL.md)。

---

## 快速开始

创建一个新应用只需以下文件：

```
src/zzz_od/application/my_app/    # 内置应用
├── __init__.py
├── my_app_const.py                # ★ 必需：常量定义
├── my_app_factory.py              # ★ 必需：工厂类
└── my_app.py                      # 应用实现
```

### 步骤 1: 创建 const 文件

```python
# my_app_const.py

APP_ID = "my_app"
APP_NAME = "我的应用"
DEFAULT_GROUP = True   # 是否默认进入一条龙列表
NEED_NOTIFY = True     # 是否需要通知

# 可选。只允许专用页面、父应用或系统代码按固定 app_id 调用时设为 True
# INTERNAL_APP = True
```

### 步骤 2: 创建工厂类

```python
# my_app_factory.py

from one_dragon.base.operation.application.application_factory import ApplicationFactory
from zzz_od.application.my_app import my_app_const
from zzz_od.application.my_app.my_app import MyApp


class MyAppFactory(ApplicationFactory):

    def __init__(self, ctx):
        ApplicationFactory.__init__(self, my_app_const)
        self.ctx = ctx

    def create_application(self, instance_idx, group_id):
        return MyApp(self.ctx)
```

**命名约定**:
- 推荐使用固定文件名：工厂 `factory.py`、常量 `const.py`（应用实现放 `app.py`），不再需要猜前缀
- 旧写法 `*_factory.py` / `*_const.py` 继续兼容，但不推荐新插件使用
- 同一目录最多各一个

完成后重启程序，系统会自动发现并注册你的应用。

---

## 创建第三方插件

第三方插件放在 `plugins/` 目录下：

```
plugins/my_plugin/
├── __init__.py              # 推荐添加
├── const.py                   # 推荐固定名；旧写法 my_plugin_const.py 仍兼容
├── factory.py                 # 推荐固定名；旧写法 my_plugin_factory.py 仍兼容
├── app.py                     # 应用实现
└── my_plugin.py
```

### const 文件

```python
# const.py

APP_ID = "my_plugin"
APP_NAME = "我的插件"
DEFAULT_GROUP = True
NEED_NOTIFY = True

# 可选，默认 False
# INTERNAL_APP = True
```

### 工厂类必须实现的方法

`create_application` 和 `create_config` 必须由插件实现，漏掉会在界面上暴露成异常。`create_run_record` 父类已经有默认实现：`DEFAULT_GROUP = True` 时返回按当前区服刷新时间每日重置的通用记录，否则返回 `None`。运行周期或完成判定和这个默认不同时需要覆盖；`DEFAULT_GROUP = False` 的应用需要普通每日完成记录时，也要覆盖并返回基础 `AppRunRecord`；覆盖后如果创建失败，异常会继续抛出，不会被改成通用记录。

### 插件元数据与封面

插件包根目录的 `plugin.json` 声明展示元数据，常量文件只保留身份和运行行为。客户端从 `plugin.json` 读取：

| 字段 | 用途 | 校验 |
| --- | --- | --- |
| `version` | 已安装版本，用于和插件商店比对是否有更新；缺失时不提示更新 | 字符串，不超过 32 字符 |
| `author.name` | 作者，列表和详情页显示 | 字符串，超过 200 字符截断 |
| `homepage` | 详情页主页链接；没有订阅记录时用来匹配插件商店条目 | 只接受 `https://` 地址，不超过 200 字符 |
| `summary` | 详情页简介 | 字符串，超过 500 字符截断 |
| `cover` | 封面，见下 | 见下 |

`plugin.json` 来自第三方：文件超过 64 KiB、不是合法 UTF-8 的 JSON 对象，或字段类型不对，都按「没有这项信息」处理，不影响插件加载。插件身份仍只认常量文件的 `APP_ID`，客户端不读 `plugin.json` 的 `id`。以前写在常量文件里的 `PLUGIN_AUTHOR`、`PLUGIN_HOMEPAGE`、`PLUGIN_VERSION`、`PLUGIN_DESCRIPTION` 已不再读取。

要上架插件商店时，`plugin.json` 还有必填字段和校验规则，见下面的「发布到插件商店」。

封面用 `cover` 字段指向包内图片：

```json
{
  "id": "my_plugin",
  "name": "我的插件",
  "version": "1.0.0",
  "summary": "插件功能描述",
  "author": {"name": "作者名"},
  "homepage": "https://github.com/author/my_plugin",
  "cover": "assets/cover.webp"
}
```

要求与约定：

- `cover` 必须是插件根目录内的相对路径，绝对路径与越界路径会被忽略。
- 格式用 WebP 或 JPG。PNG 的体积是 WebP 的数倍，而卡片实际只有 300×188，用不到这个精度，不建议使用。
- 尺寸至少 600×376，宽高比 16:10（卡片 300×188 的两倍），偏差不超过 3%。卡片按逻辑像素 300×188 布局，高分屏下会放大到物理像素，封面只给一倍大小会发虚。
- 单张控制在 512 KiB 以内。压缩建议：WebP 用 `cwebp -q 82 原图.png -o cover.webp`，JPG 按质量 85 导出；想先比较两种格式的体积，可以用 Squoosh 这类在线工具压一份对比后选小的那个。
- 封面是可选信息：没有 `plugin.json`、没有 `cover`、路径无效或文件不存在都不会报错，界面回退到按插件标识生成的默认封面。
- 发布到插件商店时，构建流程把 `cover` 一并带进市场索引 `plugins.json` 的同名字段，值可以是完整 URL，也可以是相对索引所在目录的路径（`covers/` 与索引同级，见 [资源下载源与候选回退](../one_dragon/modules/resource_download.md)），例如 `covers/my_plugin.webp`（不要以 `/` 开头）。客户端首次加载时下载并缓存到 `config/temp/plugin_covers/`，之后直接用缓存；下载失败的封面在插件商店点刷新后会重试。
- 插件商店里的每个版本都必须带 `sha256`。客户端下载后校验，没有校验值或校验不通过都不会安装。

### 工厂类

```python
# factory.py

from one_dragon.base.operation.application.application_factory import ApplicationFactory
from zzz_od.context.zzz_context import ZContext

from . import const
from .my_plugin import MyPlugin


class MyPluginFactory(ApplicationFactory):
    def __init__(self, ctx: ZContext):
        super().__init__(const)
        self.ctx = ctx

    def create_application(self, instance_idx, group_id):
        return MyPlugin(self.ctx)
```

### 第三方插件特性

- ✅ 相对导入可用：`from .utils import helper`
- ✅ 可导入主程序模块：`from one_dragon.xxx`、`from zzz_od.xxx`
- ✅ 支持嵌套子目录和子包
- ✅ 必须放在 `plugins/` 的子目录中（不能直接放在根目录）
- ✅ 支持插件仓库布局：直接 `git clone` 到 `plugins/<仓库>/`，仓库根放开发文件（测试、文档、前端工程等），插件本体放在 `plugins/<仓库>/<APP_ID>/`
  - 仓库里第一层同时有工厂文件（`factory.py`，旧写法 `*_factory.py`）和常量文件（`const.py`，旧写法 `*_const.py`）的子目录才是插件根；`plugin.json` 只是附加信息，不参与判定
  - 一个仓库只能有一个插件目录，有多个时整个仓库都不会加载
  - 仓库布局下插件目录名必须等于 `APP_ID`，否则加载失败；`plugin.json` 的内容不参与校验，插件身份只以常量文件里的 `APP_ID` 为准
  - 本机 `APP_ID` 重复时只加载先扫描到的，另一个报错并给出两个目录，请删除或停用其中一个

### 插件数据目录

插件需要持久化数据（缓存、用户数据、路由文件等）时，统一使用插件数据目录，不要写到插件目录或 `config/` 里：

- 在工厂类中用 `self.data_dir`（等价于 `ctx.get_plugin_data_dir(APP_ID)`，目录不存在时自动创建）
- 数据目录是 `plugin_data/<APP_ID>/`，与插件代码装在哪里无关，扁平布局和仓库布局之间挪动不会丢数据
- 本机 `APP_ID` 必须唯一，重复的插件只会加载先扫描到的那个，所以不同插件不会共用数据目录
- `plugin_data/` 与 `plugins/` 同级，已在 `.gitignore` 中忽略，不会被 git 追踪

```python
import json

class MyPluginFactory(ApplicationFactory):
    def __init__(self, ctx: ZContext) -> None:
        super().__init__(const)
        self.ctx = ctx

    def load_routes(self) -> list[dict]:
        """读取插件保存的路线数据。"""
        data_file = self.data_dir / 'routes.json'
        if not data_file.exists():
            return []
        return json.loads(data_file.read_text(encoding='utf-8'))
```

### 第三方依赖与集成启动器兼容

集成启动器使用 PyInstaller 冻结的 `.runtime/` 运行时，没有 `pip` / `uv` 环境，不能在用户端按需安装 Python 包。插件可直接导入的外部依赖以主程序实际打包进运行时的依赖为准（对应 `pyproject.toml` 生产依赖与 `deploy/module_manifest.py`，不含 `dev` 组依赖及 `deploy/hooks/hook-PySide6.QtQml.py` 排除的 `QtWebEngine`、`Qt3D` 等未启用重型 QML 插件）。

当插件需要主程序未内置的能力时，按以下四层原则处理：

1. **纯 Python 轻依赖（无 `.pyd` / `.dll`）——插件内置（Vendoring）**：直接放入插件包内子目录（如 `_vendor/`）并以相对导入调用，随插件 ZIP 一起分发（不超过商店 50 MiB 上限），不依赖主程序发版，也不污染全局 `sys.modules`。
2. **多插件通用的轻量原生或基础依赖——提 PR 纳入主程序**：经主仓评审后写入 `pyproject.toml`（动态加载 DLL/资源的包同步在 `deploy/hooks/` 补充 `hook-<pkg>.py`），由主程序在 `one_dragon` / `one_dragon_qt` 暴露稳定封装接口供插件调用；插件在 `plugin.json` 的 `compatibility` 中提高 `minAppVersion` / `minCoreApiVersion` 以匹配新版集成启动器。
3. **网页交互 / WebView 类需求——避免引入 Chromium 内核**：
   - 编辑器、可视化面板、配置工具优先起本地 `127.0.0.1` 随机端口 HTTP 服务（标准库 `http.server` 即可）并通过 `QDesktopServices.openUrl()` 拉起系统默认浏览器，零打包体积成本。
   - 若强需求客户端内嵌页面，应由主程序封装 Windows 系统级 Edge WebView2 运行时提供轻量宿主组件；**不将 `PySide6.QtWebEngine` 等重型浏览器内核打进集成启动器主包**。
4. **独立二进制 / 重型外部工具——外置按需下载**：首次使用时由插件下载到 `self.data_dir`（`plugin_data/<APP_ID>/`），校验 `sha256` 后以独立子进程（`subprocess`）交互，并在 `plugin.json` 的 `risk` 中如实声明 `network`、`process`，与主程序 Python 版本和 `.runtime/` 解耦。必须同进程加载的重型原生扩展原则上不合入主包。

---

## 发布到插件商店

插件商店让用户在插件管理页里直接浏览、订阅和更新插件。涉及三个仓库，各管一件事：

| 仓库 | 作用 |
| --- | --- |
| [`plugin-template`](https://github.com/OneDragon-Anyone/plugin-template)（插件模板仓） | 作者用它创建插件仓库。自带校验、打包脚本和发版工作流，推送 tag 自动发布 `<插件ID>.zip` |
| [`plugin-data`](https://github.com/OneDragon-Anyone/plugin-data)（数据仓） | 存放收录配置：每个已收录插件一个 `market/plugins/<id>.json`（仓库地址、标签、状态、审核记录）和 `market/policy.json`（限制与保留 ID） |
| [`plugin-market`](https://github.com/OneDragon-Anyone/plugin-market)（市场代码仓） | 构建脚本、提交机器人和商店网页，产出 `https://zzz-plugin-data.onedragon-anyone.top/api/v1/plugins.json`，客户端从这里读取插件列表 |

插件源码、Release 和更新都留在作者自己的仓库。作者只在首次上架时提交一次，之后每次发新 Release，商店会在几分钟内自动抓取、校验并更新索引。

### 作者仓库的结构

用模板仓库创建（GitHub 上点 **Use this template**）。模板的完整说明、改名清单和本地命令见它的 README，这里只列开发时必须遵守的规则：

```text
your-repo/
├── README.md                  # 必需，展示在商店详情页
├── LICENSE                    # 必需
├── .github/workflows/
│   ├── release.yml            # 推送 v* tag 时发布，调用官方可复用工作流
│   └── validate.yml           # 推送和 PR 时校验
├── scripts/                   # 本地调试用的校验和打包脚本
└── my_plugin/                 # 插件包，目录名 = 插件 ID，整体打进 zip
    ├── plugin.json            # 上架商店必需，商店网页和客户端读取的元数据
    ├── __init__.py
    ├── const.py               # APP_ID 等身份和运行行为
    ├── factory.py
    ├── app.py
    └── ...
```

- 仓库根目录下恰好一个子目录第一层同时有 `factory.py` 和 `const.py`，它就是插件包。旧写法 `*_factory.py` / `*_const.py` 继续兼容，不推荐。仓库根放开发用的文件（文档、测试、前端工程等），不会进安装包。
- 插件 ID 匹配 `^[a-z][a-z0-9_]*$`，运行时身份只认 `const.py` 的 `APP_ID`：`APP_ID == 插件包目录名 == plugin.json.id`，`APP_NAME == plugin.json.name`，不一致校验失败。保留 ID（`one_dragon`、`one_dragon_qt`、`zzz_od`、`plugins`、`plugin`、`test`、`example`、`sample_plugin`）不能使用。
- 一个仓库一个插件，一个插件注册一个应用（一个工厂）。插件里的子功能写成 `Operation`，由这个应用直接调用，不需要单独做应用。只有需要在应用列表里单独出现、单独配置或单独运行的功能，才做成另一个插件。
- 插件包内不能有 `requirements.txt`、`pyproject.toml`、`setup.py` 等依赖声明文件，只能使用一条龙主程序已有的依赖（需要额外依赖或 WebView 等能力时的处理方式见上文「第三方依赖与集成启动器兼容」）。
- `<id>.zip` 不超过 50 MiB，解压后总量不超过它的 10 倍；zip 里只有一个顶层目录（插件包），不能有符号链接、加密条目和不安全路径。

### plugin.json 字段

商店网页和客户端都读 `plugin.json`，`const.py` 只放身份和运行行为，两边没有重复要维护的字段。

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | 必须等于目录名和 `APP_ID` |
| `name`、`summary` | 是 | 非空字符串，商店列表展示；`name` 必须等于 `APP_NAME` |
| `version` | 是 | 展示用版本号，发版 tag 必须是 `v` + `version`。客户端用它判断已安装版本；含 `-`（如 `0.2.0-beta.1`）的发布标记为预发布，商店作为 beta 版展示 |
| `versionCode` | 是 | 正整数，**每次发版必须递增**，不能重复或回退；商店用它判断这次发布是否比已收录的新，不大于就拒收（`version_not_increased`） |
| `author.name`、`author.url` | 是 | 两个都要填，`url` 带 `http://` 或 `https://` |
| `homepage` | 是 | 插件仓库地址，带 `http://` 或 `https://`；客户端要求 `https://` 才使用 |
| `risk` | 是 | 数组，取值 `filesystem` `network` `account` `automation` `ocr` `yolo` `clipboard` `process`，如实声明，没有写 `[]` |
| `compatibility` | 是 | `minAppVersion`、`minCoreApiVersion`（整数）、`python` 三项都必填 |
| `cover` | 否 | 封面，规则见上一节，不超过 512 KiB |

`defaultGroup`、`needNotify`、`apps` 是已废弃的旧字段：新插件不要写，运行行为只写在 `const.py`；已上架插件的 json 里带着也不会被拒绝，校验只给 `WARN DEPRECATED_FIELD` 提示。

### 发布一个版本

1. 修改 `plugin.json` 的 `version`，`versionCode` 加 1，提交。
2. 打 tag 并推送：

```shell
git tag v0.2.0
git push origin v0.2.0
```

`Release Plugin` 工作流会校验仓库、确认 tag 等于 `v<version>`、打包 `<id>.zip`、再次校验 zip、创建 GitHub Release 并上传。

- 不要手动往 Release 上传或替换 zip。商店记录每个版本首次抓到的 sha256，替换附件会被标记 `asset_changed` 并继续使用旧记录。建议在仓库设置里开启不可变 Release（*Enable release immutability*）。
- 改坏了就发一个更大的 `versionCode`，不能重发同一个。
- 第一次使用模板时需要在仓库里启用 Actions，并把 `Settings → Actions → General → Workflow permissions` 设为 *Read and write permissions*。
- 工作流引用 `@v1`，跟随官方 v1 的修复；想锁定可以换成具体提交 sha。用 fork 或模板创建的仓库不会自动跟随模板更新，要手动替换 `release.yml` 和 `validate.yml`。

### 首次提交上架

1. 确认仓库里已有至少一个带 `<id>.zip` 附件的 Release。
2. 打开商店网页的 **提交插件** 页，粘贴仓库地址，确认预览，点 **提交**。
3. 页面打开预填好的 `[submission]` Issue，点 *Submit new issue*。
4. 机器人自动校验并开 PR，维护者审核合并后上架，进度在 Issue 里回复。

提交者必须是该插件仓库的管理员。商店对每位用户同时处理中的提交数有限制（见数据仓 `market/policy.json` 的 `rateLimit`，目前 24 小时内最多 3 个）。

### 商店怎么处理版本

- 构建时下载每个 Release 的 `<id>.zip`，用模板的校验脚本检查，通过的才会进索引；每个版本记录 sha256，客户端下载后校验，没有校验值或不一致都不会安装。
- 索引默认保留最近 10 个版本。安装包还会镜像到国内下载源（CNB），客户端按「资源」页选的下载源顺序挑选。
- 收录状态在数据仓的 `market/plugins/<id>.json` 的 `status` 字段：`listed` 正常；`deprecated` 展示并提示已弃用；`hidden` 不出现在列表；`suspended` 紧急下架，禁止安装和更新；`removed` 完全移除。
- 版本被拒收时，原因记录在该插件索引的 `warnings` 里，提交时机器人也会在 Issue 里回复，常见的有：

| 错误 | 含义 |
| --- | --- |
| `ID_MISMATCH` / `PACKAGE_MISMATCH` / `NAME_MISMATCH` | `APP_ID`、目录名、`plugin.json` 的 `id` 或 `name` 不一致 |
| `TAG_MISMATCH` | tag 不是 `v<version>` |
| `version_not_increased` | `versionCode` 没有大于已收录的最大值 |
| `DEPENDENCY_FILE` | 插件包里有依赖声明文件 |
| `INVALID_FIELD` / `INVALID_HOMEPAGE` / `INVALID_RISK` | `plugin.json` 字段缺失或格式不对 |
| `COVER_MISSING` / `COVER_TOO_LARGE` / `INVALID_COVER` | 封面文件不存在、超过 512 KiB 或格式不符 |
| `asset_changed` | Release 里的 zip 被替换过，商店继续使用旧记录 |

本地用模板的 `python scripts/validate_plugin.py --strict` 可以提前发现这些问题，CI 使用的是官方模板对应版本的脚本，与本地一致。

---

## 通过 GUI 导入插件

1. 打开 插件 → 插件管理
2. 点击“导入 ZIP”或“导入文件夹”
3. 选择插件压缩包、单个插件目录或包含多个插件的集合目录
4. 插件分别安装到 `plugins/<插件名>/` 并注册

### ZIP 包结构

一个可安装插件包必须在插件根目录直接放置一个主工厂文件（推荐 `factory.py`，旧写法 `*_factory.py`）和一个常量文件（推荐 `const.py`，旧写法 `*_const.py`）：

```
my_plugin.zip
└── my_plugin/                 # 插件根目录
    ├── __init__.py
    ├── my_plugin_const.py
    ├── my_plugin_factory.py   # 唯一 factory
    ├── my_plugin.py
    ├── src/
    │   └── ...
    └── assets/
        └── ...
```

ZIP 外层可以有仓库目录、发布目录或说明文件。导入器会把主 factory 所在目录作为插件根，只导入该目录的子树：

```
repository-main/
├── README.md                  # 不导入
├── registry.json             # 不导入
└── my_plugin/                 # 从这里开始导入
    ├── my_plugin_const.py
    ├── my_plugin_factory.py
    └── operations/
```

第三方插件只注册插件根第一层的主 factory。插件根子目录可以放置普通 Python 模块和资源，但其中的 `*_factory.py` 不会被自动发现或注册。

一个 ZIP 可以包含多个互不隶属的合法插件根。插件管理界面会把它视为插件集合，分别预览、安装、覆盖和报告结果：

```
plugin_bundle.zip
└── repository-main/
    ├── README.md              # 不安装
    ├── plugin_a/              # 安装到 plugins/plugin_a/
    │   ├── plugin_a_factory.py
    │   └── plugin_a_const.py
    └── plugin_b/              # 安装到 plugins/plugin_b/
        ├── plugin_b_factory.py
        └── plugin_b_const.py
```

如果 ZIP 根本身已经是合法插件根，整个 ZIP 只作为一个插件，根内更深的 factory 不会再拆成其他插件。集合中大小写不敏感的插件目录名重复时，整个来源会在写盘前被拒绝。

### 插件根和运行文件边界

主 factory 所在目录就是可安装插件根。导入器只安装该目录及其子树，插件运行所需的代码、资源和配置必须全部放在这个范围内。当前导入器不读取 `plugin.json` 来声明插件根、源码根或额外安装目录。

可以在插件根内使用 `src/`、`assets/` 等目录：

```
my_plugin/                     # 插件根
├── my_plugin_factory.py       # 主 factory
├── my_plugin_const.py
├── src/
│   └── ...
└── assets/
    └── ...
```

不能把运行资源放在主 factory 目录之外：

```
repository/
├── src/
│   └── my_plugin/
│       ├── my_plugin_factory.py   # 导入器会把这里识别为插件根
│       └── my_plugin_const.py
└── assets/                        # 位于插件根外，不会安装
```

源码仓库可以自由使用 `src-layout`、测试目录和构建脚本，但提供给插件管理器的 ZIP 必须包含一个自包含的运行包。可以在发布时整理成上面的 `my_plugin/` 结构，也可以在源码仓库中直接维护一个独立的运行包目录。

插件内的 Python 模块可以使用相对导入引用插件根内的代码；不能越过插件根依赖外部代码或文件。导入器不会修改原 ZIP，但插件根外的内容不会复制到 `plugins/`。

导入文件夹时，如果所选目录本身是合法插件根，就按单个插件处理；否则向下查找多个互不隶属的最外层合法插件根。集合目录本身和各插件根之外的文件不会复制到 `plugins/`。目录中的符号链接不能指向所属插件根之外，也不能形成复制循环；插件根第一层的 Python 文件不能是符号链接。

导入器会拒绝绝对路径、上级路径、重复落盘路径和文件/目录冲突；`__MACOSX`、`.DS_Store` 等系统元数据不会参与结构判断。一个 ZIP 中所有本次选中插件根的解压后总体积不能超过 512 MiB。每个插件独立使用临时目录和替换回滚，一个插件失败不会撤销同一来源中其他已成功插件；覆盖重试也只处理用户确认的插件。

插件管理、覆盖和删除都以 `plugins/<插件目录>/` 为单位，不要求插件目录名与 `APP_ID` 相同，但插件目录名必须唯一。

---

## 插件附带键鼠脚本

插件可在 const 中声明 `KEY_SIM_DIR`（相对插件目录的键鼠脚本目录名），脚本目录随插件一起分发、跟随插件更新：

```python
# const.py
KEY_SIM_DIR = 'scripts'   # 可选：插件附带键鼠脚本的目录名（相对插件目录）
```

```
my_plugin/
├── __init__.py
├── my_plugin_const.py
├── my_plugin_factory.py
├── my_plugin.py
└── scripts/                  # 目录名与 const 中 KEY_SIM_DIR 一致即可
    └── 我的脚本.yml          # operations 列表，格式同 config/key_sim/ 下的脚本
```

脚本格式与 `config/key_sim/` 下的脚本一致（`operations` 列表）。应用内直接用 `KeySimRunner(ctx, '我的脚本')` 执行，框架会按当前运行应用的 app_id 在工厂注册表里找到该插件声明的 `KEY_SIM_DIR`，在其目录内查找脚本。查找优先级：

1. 用户 `config/key_sim/我的脚本.yml`（用户可自定义，覆盖脚本）
2. 当前应用插件 `KEY_SIM_DIR` 指向目录内的 `我的脚本.yml`（该目录内结构自由组织，不限定子目录名；同名脚本重复时报错）
3. 仓库自带的 `config/key_sim/我的脚本.sample.yml`（回退）

---

## 运行时刷新

无需重启程序即可加载新插件或更新已有插件：

```python
ctx.refresh_application_registration()
```

刷新流程：清空注册 → 重新扫描 → 重载模块 → 重新注册 → 更新默认组。

---

## 应用入口

`DEFAULT_GROUP` 和可选字段 `INTERNAL_APP` 分别控制两个维度：

- `DEFAULT_GROUP`：是否默认进入一条龙列表。
- `INTERNAL_APP`：是否只能由专用页面、父应用或系统代码按固定 `app_id` 调用。省略时为 `False`。

| `DEFAULT_GROUP` | `INTERNAL_APP` | 行为 |
|:---:|:---:|---|
| `True` | `False` | 默认进入一条龙，也可在通用“应用运行”页面及后端、HTTP、MCP 的独立应用入口中选择 |
| `False` | `False` | standalone：不进入一条龙，可在上述通用独立应用入口中选择 |
| `False` | `True` | internal：不进入任何通用应用列表，只能由固定入口调用 |
| `True` | `True` | 非法组合，工厂加载失败 |

旧 const 缺少 `INTERNAL_APP` 时按 `False` 处理，因此旧的 `DEFAULT_GROUP=False` 应用会作为 standalone 应用。internal 应用必须显式声明 `INTERNAL_APP=True`。

`INTERNAL_APP` 只限制通用选择入口，不限制底层 `run_application()`；固定入口仍能运行 internal 应用。运行时会过滤已保存配置中的 internal 或未注册应用，但不会因此删除 YAML 中的原始 ID。

## 运行记录

工厂没有覆盖 `create_run_record()` 时：

- `DEFAULT_GROUP=True`：父工厂创建基础 `AppRunRecord`，使用工厂的 `APP_ID`、请求的账号实例和当前区服的 `game_refresh_hour_offset`。记录按游戏日重置，一条龙据此跳过当天已经成功的应用。
- `DEFAULT_GROUP=False`：默认没有运行记录，返回 `None`，不会因此抛出错误。

需要每周或其他周期重置、记录业务进度、自定义完成判定，或 `DEFAULT_GROUP=False` 的应用需要普通每日完成记录（返回基础 `AppRunRecord`）时，才覆盖 `create_run_record()`。覆盖方法本身抛出的创建错误仍会正常暴露。

手动运行和一条龙共享同一账号、同一应用的运行记录。手动入口不根据完成状态跳过执行，但手动成功后，一条龙会根据共享记录跳过当天已完成的应用。需要不同完成判断时提供自定义运行记录，不按运行入口另建一套每日状态。

应用组执行器本身没有注册工厂，构造时通过 `use_factory_run_record=False` 显式关闭获取工厂记录；普通应用不根据 ID 前缀判断是否需要记录。

---

## 开发版插件（plugins/.dev）

本地开发插件时，把插件放进 `plugins/.dev/<APP_ID>/`（也支持仓库布局 `plugins/.dev/<仓库>/<APP_ID>/`，可直接 `git clone` 到这里），不要覆盖商店安装的 `plugins/<APP_ID>/`。

- 开发版与商店版是**同一个插件**：同 `APP_ID`、同包名，配置、运行记录、`plugin_data` 共用。
- 两份并存时只加载一份，在插件管理页点进插件详情，用顶部的「商店版 / 开发版」分段控件选择。默认加载商店版。
- 只有开发版时照常加载，没有切换控件。
- 开发版的**插件目录**（直接放 `factory.py`、`const.py` 的那层）名字必须等于 `APP_ID`，否则加载失败；仓库布局下仓库目录名不限。仓库根本身就是插件时按扁平布局识别，clone 出来的文件夹名要等于 `APP_ID`。商店版只有仓库布局要求插件目录名等于 `APP_ID`，扁平布局不要求。
- 开发版加载失败不会自动回退到商店版，失败卡片会标明是「开发版加载失败」还是「商店版加载失败」。
- 商店的订阅、更新、卸载只作用于 `plugins/<APP_ID>/` 的商店版，不会碰 `plugins/.dev`。
- 商店装的插件如果是仓库布局（`plugins/<仓库>/<APP_ID>/`），更新时**原地覆盖这个目录**，不会在 `plugins/` 下另建一份平铺副本；旧版本改名为同级隐藏备份 `.<APP_ID>.backup-<uuid>`，位于 git 仓库内时保留，仓库根的 `.git` 与其他文件不动。开发中的仓库请放 `plugins/.dev/`，不要放在商店版目录里。
- 切换在没有任务运行时立即生效，有任务运行时推迟到任务结束。
- 插件之间互相 `import` 另一个插件时，导入到的是当前生效的那一份。

---

## 自定义插件目录

默认目录由 `OneDragonContext.application_plugin_dirs` 自动计算。如需额外目录，可在子类中覆盖：

```python
from functools import cached_property

class MyContext(OneDragonContext):

    @cached_property
    def application_plugin_dirs(self):
        from pathlib import Path
        from one_dragon.base.operation.application.plugin_info import PluginSource
        return [
            (Path(__file__).parent.parent / 'application', PluginSource.BUILTIN),
            (Path(__file__).parent.parent / 'plugins', PluginSource.THIRD_PARTY),
            (Path(__file__).parent.parent / 'custom_apps', PluginSource.THIRD_PARTY),
        ]
```

---

## 注意事项

1. **APP_ID 全局唯一**：重复的 APP_ID 会被拒绝，先注册者胜
2. **一模块一工厂**：每个 `_factory.py` 中只定义一个 `ApplicationFactory` 子类
3. **const 字段**：必须定义 `APP_ID`、`APP_NAME`、`DEFAULT_GROUP`、`NEED_NOTIFY`；`INTERNAL_APP` 可选，默认为 `False`
4. **入口组合**：`DEFAULT_GROUP` 和 `INTERNAL_APP` 不能同时为 `True`
5. **同目录冲突**：同目录下多个工厂文件（`factory.py` / `*_factory.py`）或常量文件（`const.py` / `*_const.py`）时整个目录被跳过
6. **第三方插件备份**：`plugins/` 被 gitignore，用户需自行备份
7. **设置界面**：如需为应用添加设置界面，请参考 [application_setting_guide.md](application_setting_guide.md)
