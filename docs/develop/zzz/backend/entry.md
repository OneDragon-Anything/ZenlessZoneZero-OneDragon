# 服务入口

> `ZzzBackendContext` 的进程入口：装配 backend + MCP / HTTP 适配器，uvicorn 运行。

## 命令行运行

```shell
uv run --env-file .env python -m zzz_od.backend.entry.server --host 127.0.0.1 --port 23001
```

如果项目根目录没有 `.env`，可省略 `--env-file .env`：

```shell
uv run python -m zzz_od.backend.entry.server --host 127.0.0.1 --port 23001
```

启动流程：

1. 创建 `ZContext()`。
2. 创建 `ZzzBackendContext(ctx)`。
3. `await backend.start()` 在线程池中执行同步初始化。
4. 注册 MCP `/mcp` 和 HTTP 路由（`/health`、`/game/*`，含应用运行与自定义 op 端点，详见路由总览）。
5. `uvicorn.serve` 监听本机端口。
6. 关闭时调用 `backend.shutdown()`。

## 脚本启动 / 重启

`.\tools\mcp\start_mcp_server.ps1` 是本地启动 / 重启的首选入口，行为：

1. **并发单飞锁**：同一时刻只允许一个脚本实例走「清理 + 启动」全流程，防止两会话同时启动造成双实例。
2. **预检清理**：发现旧 server 进程（命令行含 `zzz_od.backend.entry.server`，只匹配本项目、不影响 SR 侧）→ 全部停止，等端口释放；15 秒未释放中止启动。
3. **分离启动**：server 挂独立进程树（隐藏窗口），stdout/stderr 重定向 `.debug/zzz_od_mcp/main_server.log`，脚本发出即退出。
4. **就绪等待**：轮询日志出「Uvicorn running」即就绪（冷启动 30~60 秒，上限 90 秒）；`-NoWait` 跳过等待。退出码：0 就绪 / 1 清理失败 / 2 就绪等待超时。

⚠️ 重启会杀死运行中的 op——重启前先经 MCP `get_run_status` 确认无运行中 run。

## 路由总览

同一进程同时挂载 MCP（tool-call）和 HTTP（REST）两套适配器，共享同一个 `ZzzBackendContext`：

| 适配器 | 入口 | 能力 |
|---|---|---|
| MCP | `POST /mcp`（streamable-http） | 感知/操作 + 应用运行 + 自定义 op 运行 + 米游社账号 + 帮助指南（工具面以 MCP 客户端连上后列到的 tool 为准，不单独维护清单） |
| HTTP | `GET /health` | 本机服务探测（GUI「MCP 服务」页用） |
| HTTP | `GET /game/window` `/game/capture` `/game/analyze` | 窗口状态 / 截图 / 画面分析 |
| HTTP | `POST /game/enter?block=` | 打开游戏（op 路径） |
| HTTP | `GET /game/applications` | 应用列表（只读） |
| HTTP | `POST /game/run/one-dragon?block=` `/game/run/standalone?app_id=&block=` | 一条龙 / 独立应用（app 路径） |
| HTTP | `GET /game/operations?query=` `/game/operations/describe?op_id=` `/game/operations/flow?op_id=&mermaid=` | 自定义 op 列表（可按 `query` 过滤）/ 单个 op 参数 schema / 单个 op 节点流转图 |
| HTTP | `POST /game/run/operation?op_id=&block=` | 运行自定义 op（`args` 走 body；业务失败 200+body） |
| HTTP | `GET /game/status` `/game/stop` `/game/close` | 运行状态 / 停止 / 关闭游戏 |

路由分两层注册：`http/routes.py` 注册基础 `/game/*` handler，`http/service_routes.py` 注册应用运行、自定义 op 与 `/health`。每个端点的语义见 [http.md](http.md)。

CLI 参数：

- `--host`：默认 `127.0.0.1`。
- `--port`：默认 `23001`。

## GUI 启动

GUI 的「开发工具 -> MCP 服务」页面提供本机 server 管理：

- 探测：请求 `http://127.0.0.1:<port>/health`。
- 启动：在项目根目录执行 `uv run python -m zzz_od.backend.entry.server --port <port>`；如果项目根目录存在 `.env`，会自动补上 `--env-file .env`。
- 停止 / 重启：查找并管理 `zzz_od.backend.entry.server` 进程。
- 日志：`.debug/zzz_od_mcp/main_server.log`，默认关闭 uvicorn access log，避免状态轮询刷屏。
- MCP 地址：`http://127.0.0.1:<port>/mcp`。
- 当前运行状态：请求 `http://127.0.0.1:<port>/game/status`。

页面会低频轮询 `/game/status`，并尾读 `.debug/zzz_od_mcp/main_server.log` 到消息框；这些日志只用于 GUI 展示，不通过 MCP tool 返回给 agent。GUI 会过滤自身轮询、`GET /mcp` 探测和 Windows 连接重置这类噪音，并限制消息框保留行数，避免长时间打开后卡顿。

这个 GUI 页面管理的是一个本机 server 子进程，不是把 MCP server 嵌进 GUI 主进程。当前不做 GUI 主进程与 server 子进程之间的跨进程运行互斥。

## 接入 MCP 客户端

主 server 是标准 streamable-http，任何 MCP 客户端都可挂载；先按上文启动本机 server，再在客户端新增服务器（只支持 streamable HTTP，不是 STDIO；本机接口无鉴权，不需要 token / 标头）：

- **Claude Code**：`claude mcp add --transport http zzz_od http://127.0.0.1:23001/mcp`
- **Codex GUI**：名称 `zzz_od`、类型 `Streamable HTTP`、URL `http://127.0.0.1:23001/mcp`，令牌 / 标头 / 启动命令留空（界面要求 JSON 时标头填 `{}`）

MCP 客户端只负责连接已启动的 server；启动 / 停止 / 重启由 GUI「MCP 服务」页、命令行或 `tools\mcp\start_mcp_server.ps1` 负责。

## 开机自启

`.\tools\mcp\create_mcp_server_startup_shortcut.ps1` —— 在 Startup 文件夹建主 server 快捷方式（`ZZZ OD MCP Server.lnk`），登录后在登录态（Session 1）自动调 `tools\mcp\start_mcp_server.ps1` 起主 server（23001）。卸载即删该 `.lnk`。

自启与手动跑的是同一个脚本，日志重定向到同一个 `.debug/zzz_od_mcp/main_server.log`（与 GUI 一致）。

## `.env`

`uv run --env-file .env ...` 会要求项目根目录存在 `.env`。如果本地没有 `.env`，命令会在启动前报错。GUI 启动会先判断 `.env` 是否存在；命令行手动启动时，开发环境可以按项目需要创建 `.env`，或在不需要环境变量的场景下省略 `--env-file .env`。

## 进程模型

- server 进程独立持有一个 `ZContext`。
- 每个进程内通过运行槽保证同进程单跑道。
- 常驻 `ZContext` 可避免 OCR / YOLO 冷启动成本。

## 依赖

- `mcp==2.0.0`：MCPServer / streamable-http。
- `uvicorn==0.52.1`：ASGI server。

## 相关文档

- [architecture.md](architecture.md) - backend 生命周期和进程模型
- [http.md](http.md) - HTTP 端点
- MCP/HTTP 开发方法论（tool 设计 / 实现 / 工具集实践 / 日志）：`od-dev-write-backend` skill（公共仓 OneDragon-Skills，本项目经 `.agents/skills/` junction 挂载）
