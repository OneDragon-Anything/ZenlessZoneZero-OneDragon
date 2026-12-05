# 后端服务层（Backend Context）

> `docs/develop/zzz/backend/` 的入口。绝区零一条龙的运行层（`ZContext`）之上的**传输无关**后端，把游戏感知 / 操作能力经 MCP 与 HTTP 对外暴露。本文为「总」，各「分」文档见下方索引。

## 是什么

一个 **headless 服务进程**：自己持有 `ZContext`，通过 `ZzzBackendContext` 收敛成传输无关方法，再由 MCP、HTTP 两个适配器并行对外暴露。GUI 是另一个独立入口，不经过本层。

三层：

| 层 | 内容 |
|---|---|
| Layer 0 | `ZContext`（截图 / OCR / YOLO / 控制器 / 执行引擎），不改动 |
| 收敛层 | `ZzzBackendContext`：持有 ctx、管生命周期、感知 / 操作方法 |
| 适配器 | MCP（`@mcp.tool`）+ HTTP（`/game/*`），并行、共享 backend |

```mermaid
flowchart LR
    GUI["GUI 开发工具<br/>MCP 服务页"] -->|启动/停止/探测| Entry["entry/server.py"]
    CLI["uv run ... server"] --> Entry
    Entry --> Backend["ZzzBackendContext"]
    Backend --> ZContext["ZContext"]
    Backend --> RunSlot["RunSlot（单跑道）<br/>app 路径委托 run_application / op 路径自管生命周期"]
    Backend --> Schemas["schemas.py"]
    Backend --> MCP["mcp/app.py<br/>mcp/service_app.py"]
    Backend --> HTTP["http/routes.py<br/>http/service_routes.py"]
    MCP --> Client["MCP 客户端"]
    HTTP --> Tooling["HTTP 客户端/skill/脚本"]
```

当前已实现：

- 游戏感知与操作：窗口状态、截图、画面分析、进游戏、关闭游戏、读取画面档（`get_screen_detail`）、删除画面（`delete_screen`）、画面导航（`goto_screen`）、列出画面名（`list_screen_names`）、新建画面（`create_screen`）。
- 应用运行：列出应用、一条龙运行、独立应用运行。
- 自定义 operation 运行：`list_operations` / `describe_operation` / `run_operation`，按 `op_id`（完整 `<module>.<ClassName>` 或类名短名）定位运行任意 operation（调试定位 + 未来 agent 自由组合 op）；`list_operations` 可带 `query` 按子串过滤清单（全量清单每项带参数 schema，较长）；`describe_operation_flow` 查看单个 operation 的节点流转图。
- 统一状态：`query_status` / `stop` 覆盖 app 路径与 op 路径两类后台运行（单槽 `RunSlot`）。
- 配置读写：`list_app_configs` / `describe_config` / `get_config` / `set_config` / `add_config_item` / `delete_config_item` / `update_config_item` 七个工具，按 `app_id`（如体力计划 `charge_plan`）路由到各配置自己的领域方法，写入前校验（副本合法性、计划项次数范围）、不合法拒绝；其中 `update_config_item` 按 `plan_id` 原位替换计划项、保持列表顺序（计划列表的顺序就是执行顺序，删了再加默认挪到队尾），`add_config_item` 可用 `idx` 参数指定插入位置（不传追加到队尾），`set_config` 对布尔字段会把字符串 `'true'` / `'false'` 矫正成真布尔落盘。仅 MCP 通道（HTTP 无 config 端点）。
- 米游社账号接入：登录/登出、角色名册与角色养成全量明细（`mys_*` 工具组，见 [mys.md](mys.md)）。
- 对外协议：MCP streamable-http、MCP prompts 与 HTTP `/game/*` / `/health`。
- GUI 辅助：开发工具中的「MCP 服务」页可探测、启动、停止、重启本机 server，显示当前运行状态、滚动展示 server 日志并复制 MCP 地址。

## 怎么跑

命令行启动：

```shell
uv run --env-file .env python -m zzz_od.backend.entry.server --port 23001
```

如果项目根目录没有 `.env`，可省略 `--env-file .env`：

```shell
uv run python -m zzz_od.backend.entry.server --port 23001
```

GUI 启动：打开「开发工具 -> MCP 服务」，使用同一条入口命令在本机启动 `zzz_od.backend.entry.server` 子进程。

启动后：

- MCP：`http://127.0.0.1:23001/mcp`
- HTTP 探测：`http://127.0.0.1:23001/health`

## 文档索引（总—分）

| 文档 | 内容 |
|---|---|
| `od-dev-write-backend` skill | **开发方法论**：tool 设计原则 / 实现规范 / 工具集实践推荐 / 日志（公共仓 OneDragon-Skills，经 `.agents/skills/` junction 挂载） |
| [architecture.md](architecture.md) | `ZzzBackendContext` 架构、生命周期、方法、资源约束、进程模型 |
| [http.md](http.md) | HTTP `/game/*` 适配器 |
| [entry.md](entry.md) | 服务入口、运行方式、接入 MCP 客户端 |

> 各文档末尾有「路线图（尚未实现）」段落，列 run-as-service / 事件桥 / 多实例 / GUI 收敛等待办。

## 相关文档

- [一条龙整体架构](../../one_dragon/one_dragon_architecture.md) - Layer 0 运行层
- [AI 编码助手接入](../../setup/ai_coding.md) - MCP / skill 接入
- [AI Coding Harness 工程](../../harness/README.md) - 方向 B 路线图
