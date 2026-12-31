# mys（米游社账号接入：zzz_od 封装与 MCP 工具）

> 权威版本文档：与 `src/zzz_od/mys/`、`src/zzz_od/backend/mcp/mys_tools.py` 实现保持一致。
> 通用层（登录/客户端/会话/设备身份）见 [one_dragon/mys README](../../one_dragon/mys/README.md)；
> 协议规格（端点/签名/头集/验证分支）见 [miyoushe-api-flow.md](../../one_dragon/mys/miyoushe-api-flow.md)；
> 密码登录人机验证分支见 [login-verification-research.md](../../one_dragon/mys/login-verification-research.md)。
> 实现自 SR 仓（StarRailOneDragon）同构移植（2026-11-26），框架级差异见 §5。

## zzz_od/mys（绝区零特有封装）

`ZzzMysClient(client: MysClient, store: SessionStore)`——组合通用 client，提供两个口径：

- `get_characters() -> list[ZzzCharacter]`（轻口径名册，`avatar/basic` 一次调用）：
  1. **过期短路**：会话已标记过期 → 直接 `MysSessionExpired`（不发注定失败的请求）
  2. 角色定位：`role.json` 缓存（`{role_id, server}`）→ 无缓存则 `ROLE_LIST_URL?game_biz=nap_cn` 自动发现（is_chosen 优先、role_id 字符串化）并写缓存
  3. `avatar/basic` → `data.avatar_list` 映射 `ZzzCharacter`（**冻结字段集**：id/name/level/rarity（'A'/'S' 字母）/rank（潜能层数）/element_type/element_cn/sub_element_type/sub_element_cn/profession/profession_cn/camp_cn——中文名接口层直出，消费方零查表；icon 等 URL 大字段不透传）
- `get_characters_detail() -> list[ZzzCharacterDetail]`（全量明细，**`avatar/info?id_list[]=<id>&need_wiki=true` 逐角色单 id**——⚠️ 多 id 同请求实测返回 -400005「网页异常」（2026-11-26 变体矩阵实证），社区实现同为单 id 循环；逐角色间隔 0.4s 防限频，全程约半分钟；任一角色失败整体 `MysApiError` 上抛，不静默缺角）：
  1. 过期短路同上；角色定位同上
  2. `avatar/basic` 取 id 序 → 逐 id `avatar/info`（`need_wiki=true` 打开四本 wiki 词典与养成链接等富字段）
  3. `ZzzCharacterDetail` **冻结字段集**（轻口径字段 + 六组明细）：
     - `weapon`（音擎）：id/name/level/star（星级 1-5）/rarity/talent_title（被动名）/main/sub（词条二元组）——被动正文（富文本）不透传；未装备为 None
     - `discs`（驱动盘，0-6 件）：id/name（含槽位标记如 `山大王[1]`）/pos（equipment_type 1-6）/set_name/suit_own（该角色佩戴此套件数）/suit_desc_2/suit_desc_4（两档套装文案）/rarity/level/main/subs（词条三元组 name_cn/value/times 强化次数）
     - `set_effects`（已激活套装效果）：按佩戴件分组统计，own>=2 出 2 件档、own>=4 追加 4 件档；own=1 散件不产出
     - `potentials`（潜能六层详情）：pos/name/desc/is_unlocked（解锁状态全量透传）
     - `mindscape_level`（影画层数 0-6）+ `mindscape_titles`（已开影画层名列表）
     - `skills`（恒 6 条）：type_code/type_cn/level/titles（分支标题；效果正文富文本不透传）
     - `properties`（面板属性行）：name_cn/base/add/final（响应内联中文，百分比带 %）
     - 词条与面板中文名**响应内联直出**（`property_name` 字段）——ZZZ 无 SR 侧的属性词典查表层

### 潜能/影画双轨语义（2026-11-26 实测定谳）

| 响应字段 | 游戏语义 | 观察依据 |
|---|---|---|
| `rank` / `ranks[]` | **潜能**（0-6） | `ranks[].is_unlocked` 解锁数恒等 `rank`；A 级与 2.0 后角色常见满潜能 |
| `skill_awaken.awaken_level` | **影画**（0-6） | 与 rank 独立（格莉丝 rank=2/影画 6；零号·安比 rank=0/影画 6）；2.0 起抽卡 dup 先给潜能、潜能满后再进影画；2.0 前抽的老卡影画保留 |
| `awaken_state` | 影画是否展示 | `AwakenStateActivated` ⟺ awaken_level>0（观察一致），映射层不透传（可由 mindscape_level 推导） |

## 码表与语义（zzz_codes.py）

映射口径 = 2026-11-26 实机快照（43 角色全量）取值域 + 仓库 `zzz_od.game_data.agent` 枚举 + 公开资料三方印证；miss 一律兜底文案 + warning 不抛异常（官方预占码位习惯），新码等快照后补表勿猜。

| 码域 | 表 | 实证要点 |
|---|---|---|
| `element_type` | 200 物理 / 201 火 / 202 冰 / 203 电 / 204 **风** / 205 以太 / 300 **流明** | 204=风（维琳娜 3.0 首位风属性）；205=以太（薇薇安/耀嘉音/卢西娅均以太）；300=流明（蕾米埃尔技能文 + 仓库 `DmgTypeEnum.LUMIFLUX='流明属性'` 双印证） |
| `sub_element_type` | 0 无 / 1 **烈霜** / 2 **玄墨** / 4 **凛刃** | 基础属性家族下的特化变体（雅=冰+烈霜、仪玄=以太+玄墨、叶瞬光=物理+凛刃）；⚠️ sub 码与 element 码是两套独立编号，禁混查 |
| `avatar_profession` | 1 强攻 / 2 击破 / 3 异常 / 4 支援 / 5 防护 / 6 命破 | 角色归属实证（朱鸢强攻、青衣击破、简异常、丽娜支援、凯撒防护、仪玄命破）；仓库 `AgentTypeEnum` 另有「锋御」快照未见，码未知走兜底 |
| `skill_type` | 0 普攻 / 1 特殊技 / 2 闪避 / 3 连携技 / 5 核心被动 / 6 快速支援 | 各码 title 首词实证；4 未观测（语义未知）；等级域实测 1-16（核心被动满 7）如实透传 |

## ZZZ game_record API 面（2026-11-26 实机调研沉淀）

会话前提：国服 web 会话 cookie（`ltoken_v2` 族，自 SR 仓播种，米哈游账号跨游戏通用）。DS2（4X salt）+ 桌面 Chrome UA + `x-rpc-client_type=5` 全端点可用，与 SR 侧同一请求管线。

| 端点（基座 `https://api-takumi-record.mihoyo.com`） | 方法 | 参数 | 实测 |
|---|---|---|---|
| `/binding/api/getUserGameRolesByCookie` | GET | `game_biz=nap_cn` | ✅ 角色发现（返回 nap 角色的 game_uid/region/is_chosen） |
| `/event/game_record_zzz/api/zzz/index` | GET | `role_id`, `server=prod_gf_cn` | ✅ 主页总览（stats/avatar_list/buddy_list/game_data_show/area_collections 等） |
| `/event/game_record_zzz/api/zzz/avatar/basic` | GET | `role_id`, `server` | ✅ 名册轻口径（43 角色基础字段） |
| `/event/game_record_zzz/api/zzz/avatar/info` | GET | `id_list[]=<单个id>`, `need_wiki=true`, `role_id`, `server` | ✅ 单角色养成全量明细 + 四本 wiki 词典（avatar/equip/weapon/strategy）+ 官方养成计算器链接（cultivate_index/cultivate_equip）+ 推荐词条（equip_plan_info）；**多 id → -400005** |
| `/event/game_record_zzz/api/zzz/note` | GET | `role_id`, `server` | ✅ 实时便笺（energy 电量/vitality 活跃度/vhs_sale 录像带/card_sign 刮刮卡/bounty_commission 赏金/survey_points/abyss_refresh 深渊/coffee/weekly_task/member_card/temple_running/cafe_state） |
| `/event/nap_cultivate_tool/user/avatar_basic_list` | GET | `uid`, `region` | ⚠️ 养成计算器角色列表；需 `e_nap_token`（见下） |
| `/event/nap_cultivate_tool/user/batch_avatar_detail_v2` | POST | `uid`, `region`；body `{"avatar_list": [{avatar_id, is_teaser, ...}]}` 每批 ≤10 | ⚠️ 批量角色明细（数据面与 avatar/info 同源）；需 `e_nap_token` |

⚠️ 命名空间注意：ZZZ 用 `event/game_record_zzz/api/zzz/`（record 与 zzz 之间有下划线），**不在**统一 `game_record/app/nap/` 命名空间（后者全 404）。

> 接口的直连调用手册（DS 签名算法/头集/出参字段位置/码表/坑）的正典在玩家侧 skill `skills/zzz-od-official-api/`（本表是实现调用点速查；新接口探索也沉淀到该 skill）。

### e_nap_token（养成计算器鉴权，未打通，留档）

`nap_cultivate_tool` 端点不吃 web 会话 cookie（-100 未登录），需要业务 token `e_nap_token`，自举链（Seelie 用户脚本 + yuzubot 双源印证）：

1. **cookie_token（v1）→ POST `https://api-takumi.mihoyo.com/common/badge/v1/login/account`**（Cookie 带 `account_id` + `cookie_token`，body `{game_biz: nap_cn, lang: zh-cn, region, uid}`）→ 响应 Set-Cookie 下发 `e_nap_token`
2. 国际版同链路用普通登录 cookie 即可自举成功（yuzubot 实证）；**国服实测 -100**：国服自举要 v1 `cookie_token`，而 v1 需经 **stoken** 链换取（`getCookieAccountInfoBySToken`）——stoken 只有 App 扫码登录才下发，web 密码登录（本框架 loginByPassword）不给

结论：要打通养成计算器端点（批量明细/养成材料计算），需先补「扫码登录拿 stoken」能力；当前角色养成数据走 `avatar/info` 已全覆盖，此链路留档待后续立项。

**「接口没返回还是没记录」定谳（2026-11-27 调研收口）**：缺 v1 `cookie_token`/`stoken` 是**鉴权体系不给 web 密码登录会话**，不是采集遗漏——

1. `loginByPassword` 响应 Set-Cookie 恰 10 件（flow.md §2.5 实测），框架全量收取无丢失可能，其中无 stoken、无 v1 cookie_token
2. web 密码登录**没有续期/兑换接口**：官方 miyoushe 前端 bundle 全扫描，`getCookieToken` 是 App JSBridge 调用（原生容器专属，非 HTTP）；`getTokenBy*` 只命中 Minio 上传匿名 token（无关）；`getCookieAccountInfoByLToken` passport-api 两形态实测 404（端点不存在，UIGF 文档同口径）
3. `POST /account/ma-cn-session/web/verifyCookieToken`（passport-api，纯 cookie 无签名）是 web 端唯一会话**校验**端点（契约要 v1 `account_id`+`cookie_token`）：用本框架 v2 罐实测 -100；在已登录官方页面里原地 fetch 同样 -100——连浏览器 web 会话都不持有 v1 契约凭据（该调用在现网页面被特性开关包裹，实际不执行），失败响应无任何 Set-Cookie
4. stoken 仅 App 扫码登录（createQRLogin/queryQRLoginStatus）下发；v1 cookie_token 仅出自 stoken 或 GameToken（游戏客户端 SDK 登录）——两条路都不在 web 密码登录可达范围
5. v2 族（`ltoken_v2`/`cookie_token_v2`）本身长效，驱动 game_record 全端点正常；过期后官方路径就是重新登录（`mys_login` 已覆盖），无滑动续期

## MCP 工具（register_mys_tools，`backend/mcp/mys_tools.py`）

`MysAccessController`（模块级单例，进程级）：装配 SessionStore/DeviceIdentity/MysClient/ZzzMysClient + AigisVerifier；状态机 `idle`/`awaiting_ticket`；验证循环上限 3（client 单轮，循环在控制器）。并发语义与信封契约与 SR 侧完全一致（详见模块 docstring 与测试）：

| MCP tool | 行为 | 返回（统一信封 `{status, message, data}`） |
|---|---|---|
| `mys_login(username, password)` | 密码登录；验证触发时起本地验证页并返回 URL（后台续跑，循环≤3） | `success` / `already_logged_in` / `verification_required`（含 URL）/ `error`（-3208 密码过多、-3235 账号风险等即停） |
| `mys_logout()` | 清 session.json 与 role.json、留 device.json；幂等；awaiting 期调用取消验证 | `success` |
| `mys_get_characters()` | 过期短路 → 角色发现 → avatar/basic → 冻结字段集映射 | `success` + 角色名册数组（属性/特性/特化变体中文名）／`session_expired`／`error`（1034 → 专属文案） |
| `mys_get_roster_detail()` | 过期短路 → 角色发现 → basic 取 id 序 → 逐角色 avatar/info → 全量明细映射 | `success` + 全角色养成明细（音擎/驱动盘含套装效果/潜能/影画/技能/面板，均中文名）；⚠️ 长耗时约半分钟／`session_expired`／`error` |

- ⚠️ `mys_login` 描述含知情声明：密码会作为工具参数传入大模型上下文，由使用者自行决定
- **会话失效不清任何本机数据**：只写 expired 标记 + 提醒重登；1034 返回专属错误（验证链后续迭代实现）
- 会话目录：`config/<实例>/mys/`（session.json/role.json/device.json，gitignore 内）；**会话备份恢复规程 = 先停 MCP server 再离线恢复文件**（进程内滚动写会覆盖恢复文件，SR 侧实测教训）
- 分层归属：本组能力只服务 MCP 智能体会话，控制器放 MCP 适配层（SR 侧同裁定），不设 HTTP 对称端点

## 与 SR 侧的框架级差异（同步口径）

ZZZ 接入时给公共层 `src/one_dragon/mys/` 补了三个通用能力（SR 尚未带回，同步时对照）：

1. `ds_record(query, body='')`：DS2 支持 POST 形态，b 段 = 实际发送字符串（flow.md §4.1 自洽口径）；GET 形态零改动
2. `MysClient.request(path_or_url, query, body=None)`：body 非 None 走 POST（紧凑 JSON 序列化，DS b 与发送串同源）
3. `_build_query_string`：list/tuple 值展开为同键多值对（JS URLSearchParams append 语义，`id_list[]` 重复参数用）
4. `HOST_WHITELIST` 增 `act-api-takumi.mihoyo.com`（养成计算器域；当前主链路未用，为后续 nap_cultivate_tool 接入预留）

登录态播种：`config/01/mys/session.json` + `device.json` 自 SR 仓 `config/01/mys/` 拷贝（2026-11-26，同账号跨游戏复用；role.json 不拷——游戏不同需重新发现）。会话过期后走 `mys_login` 正常登录即可，不依赖 SR 仓。

## 相关文档

- 通用层：[one_dragon/mys README](../../one_dragon/mys/README.md)
- 协议规格：[miyoushe-api-flow.md](../../one_dragon/mys/miyoushe-api-flow.md)
- 登录验证分支规格：[login-verification-research.md](../../one_dragon/mys/login-verification-research.md)
- 测试：测试仓 `test/one_dragon/mys/`（通用层，SR 基线 + ZZZ 扩展）、`test/zzz_od/mys/`（封装映射）、`test/zzz_od/backend/test_mys_tools.py`（控制器与工具注册）；fixture 快照在 `test/fixtures/mys/nap_*.json`
