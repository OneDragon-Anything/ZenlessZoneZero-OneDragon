"""米游社 game_record（绝区零）码表快照与查表助手。

设计出处：docs/develop/zzz/backend/mys.md「zzz_od/mys（绝区零特有封装）」节
（码表快照 + miss 兜底不抛异常；与 SR 仓 sr_codes 同构纪律）。

映射内容的权威口径：2026-11-26 实机快照（43 角色全量）取值域 + 仓库内
``zzz_od.game_data.agent`` 枚举 + 公开资料三方印证（来源见 zzz/backend/mys.md
「码表与语义」节）。未来新码一律走兜底文案而非进表——新码等实测快照后按
「重取快照 → 补表」流程维护。

模块纪律：零外部 IO、零状态——纯常量 + 纯函数。

与 SR 侧 sr_codes 的差异：ZZZ 明细响应的词条/面板名是**响应内联中文**
（``property_name`` 字段直出），无需属性词典三层查表；本模块只服务
element/sub_element/profession/skill_type 四个数字码域。
"""

from one_dragon.utils.log_utils import log

# ---- 表 1：element_type → 属性中文 ----
# 2026-11-26 实测取值域 200/201/202/203/204/205/300。205=以太（薇薇安/耀嘉音/
# 卢西娅均为以太，实证）；204=风（维琳娜 3.0 首位风属性，公开资料）；300=流明
# （蕾米埃尔技能文「流明属性伤害」+ 仓库 DmgTypeEnum.LUMIFLUX='流明属性' 双印证）。
ELEMENT_TYPE_CN: dict[int, str] = {
    200: '物理',
    201: '火',
    202: '冰',
    203: '电',
    204: '风',
    205: '以太',
    300: '流明',
}

# ---- 表 2：sub_element_type → 特化属性变体中文 ----
# 2026-11-26 实测非零取值域 {1, 2, 4}；0/缺失 = 无特化。语义：基础属性家族下的
# 特化变体（雅=冰 sub=1 烈霜；仪玄=以太 sub=2 玄墨；叶瞬光=物理 sub=4 凛刃，
# 三者公开资料印证）。注意 sub 码与 element 码是**两套独立编号**（仪玄 el=205
# 而 sub=2），禁混查 ELEMENT_TYPE_CN。
SUB_ELEMENT_TYPE_CN: dict[int, str] = {
    1: '烈霜',
    2: '玄墨',
    4: '凛刃',
}

# ---- 表 3：avatar_profession → 特性中文 ----
# 2026-11-26 实测取值域 1-6，角色归属实证：1=强攻（朱鸢）2=击破（青衣/莱特）
# 3=异常（简/格莉丝）4=支援（丽娜/耀嘉音）5=防护（凯撒/本）6=命破（仪玄/真斗）。
# 仓库 AgentTypeEnum 另有 '锋御'（更新、快照未见，码未知）——新码走兜底勿猜码。
PROFESSION_CN: dict[int, str] = {
    1: '强攻',
    2: '击破',
    3: '异常',
    4: '支援',
    5: '防护',
    6: '命破',
}

# ---- 表 4：skill_type → 技能类型中文 ----
# 2026-11-26 实测取值域 {0,1,2,3,5,6}，title 首词实证
# （普通攻击/特殊技/闪避/连携技/核心被动/快速支援）；4 未观测（语义未知勿猜）。
# 等级域实测 1-16（0/1/2/3/6 型满 16、5 型核心被动满 7，如实透传不假设上限）。
SKILL_TYPE_CN: dict[int, str] = {
    0: '普通攻击',
    1: '特殊技',
    2: '闪避',
    3: '连携技',
    5: '核心被动',
    6: '快速支援',
}


def resolve_element_cn(el: int | None) -> str:
    """element_type 数字码 → 属性中文名（miss 兜底不抛异常）。"""
    if not isinstance(el, int) or isinstance(el, bool):
        return f'未知元素({el})'
    name = ELEMENT_TYPE_CN.get(el)
    if name is not None:
        return name
    log.warning(f'zzz_codes: element_type={el} 查表 miss，按未知元素兜底')
    return f'未知元素(el={el})'


def resolve_sub_element_cn(sub: int | None) -> str:
    """sub_element_type → 特化属性变体中文名；0/None/缺失返回空串（无特化）。

    非 0 但查表 miss 时落「未知变体(sub=N)」并 warning（新变体码等快照后补表）。
    """
    if not isinstance(sub, int) or isinstance(sub, bool) or sub == 0:
        return ''
    name = SUB_ELEMENT_TYPE_CN.get(sub)
    if name is not None:
        return name
    log.warning(f'zzz_codes: sub_element_type={sub} 查表 miss，按未知变体兜底')
    return f'未知变体(sub={sub})'


def resolve_profession_cn(profession: int | None) -> str:
    """avatar_profession 数字码 → 特性中文名（miss 兜底不抛异常）。"""
    if not isinstance(profession, int) or isinstance(profession, bool):
        return f'未知特性(prof={profession})'
    name = PROFESSION_CN.get(profession)
    if name is not None:
        return name
    log.warning(f'zzz_codes: avatar_profession={profession} 查表 miss，按未知特性兜底')
    return f'未知特性(prof={profession})'


def resolve_skill_type_cn(skill_type: int | None) -> str:
    """skill_type 数字码 → 技能类型中文名（miss 兜底不抛异常）。"""
    if not isinstance(skill_type, int) or isinstance(skill_type, bool):
        return f'未知技能(type={skill_type})'
    name = SKILL_TYPE_CN.get(skill_type)
    if name is not None:
        return name
    log.warning(f'zzz_codes: skill_type={skill_type} 查表 miss，按未知技能兜底')
    return f'未知技能(type={skill_type})'
