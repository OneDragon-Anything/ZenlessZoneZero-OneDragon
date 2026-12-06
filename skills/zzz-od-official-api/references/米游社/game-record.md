# 账号数据接口（game_record）

> 查「自己账号」的游戏内数据：主页总览/角色名册/角色明细/实时便笺。常规的角色名册与全角色明细查询优先 MCP `mys_get_characters` / `mys_get_roster_detail`（已封装登录/签名/映射）；要 MCP 未透传的字段、未封装的端点（总览/便笺）时按本文档直连。出参数字码的中文语义见 [码表.md](码表.md)。

## 目录

- §1 请求形态（URL 前缀/请求头/DS 签名/登录态）
- §2 角色定位（role_id/server）
- §3 端点清单（总览/名册/明细/便笺）
- §4 错误码与处置
- §5 已知坑

## 1. 请求形态

### 1.1 URL 前缀与命名空间

```
https://api-takumi-record.mihoyo.com/event/game_record_zzz/api/zzz/<端点>
```

⚠️ 命名空间是 `event/game_record_zzz/api/zzz/`（record 与 zzz 之间有下划线）。统一 `game_record/app/nap/` 命名空间对绝区零不存在（全部 404），别用。

### 1.2 请求头（每个请求都要）

| 头 | 值 |
|---|---|
| `User-Agent` | 桌面版 Chrome UA |
| `x-rpc-client_type` | `5` |
| `x-rpc-app_version` | 米游社 App 版本号（例：`2.11.1`；随版本更新） |
| `x-rpc-device_id` | 设备标识 UUID——**持久固定**（存在本地设备文件，与登录态同源；每次随机换新是风控信号） |
| `x-rpc-platform` | `4` |
| `x-rpc-device_fp` | 设备指纹（可选；缺省时其余头照常） |
| `Referer` | `https://webstatic.mihoyo.com/` |
| `DS` | 按下文 §1.3 现算 |
| `Cookie` | 登录 cookie（来源见 §1.4） |

设备头缺失会显著提高触发人机验证挑战的概率（同样的请求，请求头不带全时部分端点直接回挑战信号，带全则正常）。

### 1.3 DS 签名（game_record DS2）

DS 是米哈游接口的动态签名请求头。DS 头值 = `{t},{r},{md5hex}`，三段逗号拼接：

- `t` = 秒级时间戳
- `r` = [100001, 200000] 内随机整数
- `md5hex` = 对下面这个串取 MD5 的十六进制值（小写）：

```
salt=xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs&t={t}&r={r}&b={b}&q={q}
```

- `b` = 请求 body 原文；GET 恒为空串。
- `q` = URL 参数的规范化串。规则：参数按 key 码点序排序；每对做 `application/x-www-form-urlencoded` 编码（`key=value`），对间用 `&` 拼接。编码细节与 JS `URLSearchParams.toString()` 逐字节一致：空格 → `+`；仅 `A-Za-z0-9*-._` 原样保留；其余字节（含 `~`/`!`）一律大写十六进制百分号编码。同一参数出现多次（数组参数）按出现顺序展开成多对。
- **URL 里的参数串与 q 必须同一来源产出**——两侧不一致签名就废。
- 带方括号的参数名（`id_list[]`）：方括号也要百分号编码（`%5B%5D`）。

### 1.4 登录态

Cookie 带米游社 web 登录态（`ltoken_v2` 族：`account_id`/`cookie_token_v2`/`ltoken_v2`/`ltmid_v2` 等成组）。登录态经 MCP `mys_login` 建立，落在项目配置目录的会话文件（本机运行时数据）；过期后重调 `mys_login`。cookie 是凭据：不进日志、不进回复原文、不写进任何文档。

## 2. 角色定位（role_id/server）

下面四个端点都要 `role_id`（游戏内数字 uid）与 `server`（区服，国服为 `prod_gf_cn`）。来源：

```
GET https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=nap_cn
```

（同 §1 请求头；注意这个接口在 `api-takumi.mihoyo.com` 域，不在 §1.1 的 record 域。）返回 `data.list[]`，每条含 `game_uid`（即 role_id）/`region`（即 server）/`is_chosen`。多角色取 `is_chosen` 为 true 的，否则取第一条。

## 3. 端点清单

### 3.1 主页总览 index

```
GET <URL前缀>/index?role_id={role_id}&server=prod_gf_cn
```

出参 `data`：`stats`（活跃天数/等级等概览统计）、`avatar_list`（已拥有角色简表）、`buddy_list`（邦布）、`game_data_show`（展示位）、`area_collections`（区域探索度）。

### 3.2 角色名册 avatar/basic

```
GET <URL前缀>/avatar/basic?role_id={role_id}&server=prod_gf_cn
```

出参 `data.avatar_list[]`：全部已拥有角色的基础字段（id/name/level/rarity（字母 `S`/`A` 分级）/rank/element_type/sub_element_type/profession 等）。字段少，一次拿全；数字码语义查 [码表.md](码表.md)。

### 3.3 角色明细 avatar/info（单 id 硬约束）

```
GET <URL前缀>/avatar/info?id_list[]={单个id}&need_wiki=true&role_id={role_id}&server=prod_gf_cn
```

- ⚠️ **一次只能带一个 id**：多个 id 同请求返回 -400005（「网页异常」）——服务端硬限制，不是参数写法问题。查多名角色就逐个请求，间隔 ≥ 0.4 秒（防风控）。
- `need_wiki=true` 打开附带内容：四本 wiki 词典（角色/装备/音擎/攻略）、官方养成计算器跳转链接、推荐词条（`equip_plan_info`）——附带内容都在 `avatar_list[]` 条目内，词典与跳转链接的具体键名未逐一探明，用时直读响应。
- 出参 `data.avatar_list[]`（单元素）关键字段位置：
  - 同名册的基础字段 + `rank`/`ranks[]`（潜能：`ranks[].is_unlocked` 的解锁数与 `rank` 一致）
  - `skill_awaken.awaken_level` = 影画层数（0-6）。潜能与影画是**两套独立进度**
  - `weapon`：音擎（id/name/level/star/rarity + 被动名 + `main_properties`/`sub_properties` 词条）；未装备为 null
  - `equip`：驱动盘（`equipment_type` 槽位 1-6、名称带槽位标记例：`山大王[1]`；`main_properties` 主词条、`properties` 副词条数组含强化次数）
  - `skills`：技能（type/level/描述）；type 码查码表
  - `properties`：面板属性行（基础值/加成值/最终值；属性名是**响应内联中文**，无需查表）
  - 词条与面板的属性名同样内联中文（`property_name` 字段直出）

### 3.4 实时便笺 note

```
GET <URL前缀>/note?role_id={role_id}&server=prod_gf_cn
```

出参 `data` 主要字段：`energy`（电量）/`vitality`（活跃度）/`vhs_sale`（录像带）/`card_sign`（刮刮卡）/`bounty_commission`（悬赏委托）/`survey_points`（调查点数）/`abyss_refresh`（深渊刷新时间）/`coffee`（咖啡）/`weekly_task`（每周任务）/`member_card`（会员卡）；`temple_running`/`cafe_state` 两个键的语义未确证，用时按响应值判断。

## 4. 错误码与处置

| 信号 | 含义 | 处置 |
|---|---|---|
| `10035` / `1034` / `10041` / `10053` / `-1101`、响应头 `x-rpc-aigis` | 人机验证挑战 | **停直发**，不重试；降频等冷却；要数据就回退官方页面路径（米游社 ZZZ 板块的战绩页，页面内可看总览与便笺） |
| `-100` / `10001` | 登录态失效 | 重走 `mys_login` 建立登录态 |
| `2xxx`/`-4xxxx` 业务码 | 接口业务错误（例：-400005 多 id 请求） | 按各端点文档的参数约束修正 |

判读技巧：同一登录态下别的端点正常、唯独某个端点回挑战信号，说明登录态与签名算法都没问题，是该端点风控更严——先核对请求头是否带全（§1.2），再降频或回退页面，别反复试。

## 5. 已知坑

- 多 id 同请求 -400005（§3.3，单 id 硬约束）。
- 命名空间 `game_record/app/nap/` 全 404（§1.1）。
- 潜能（`rank`）与影画（`skill_awaken.awaken_level`）独立：新版本起重复获取角色先给潜能、潜能满 6 层后再进影画；早期获取的角色可能影画 > 0 而潜能低——两个字段都要读，别用一个推另一个。
- 面板属性行的百分比字段带 `%` 后缀、数值字段不带——解析时别统一剥 `%`。
