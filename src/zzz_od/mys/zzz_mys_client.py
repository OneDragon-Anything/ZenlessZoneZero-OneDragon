"""绝区零专属米游社封装：角色定位自动发现 + 名册（轻口径）+ 角色养成全量明细。

设计出处：docs/develop/zzz/backend/mys.md「zzz_od/mys（绝区零特有封装）」节
（冻结字段集契约 + 端点语义 + 潜能/影画双轨语义）。组合通用
``one_dragon.mys.mys_client.MysClient``（不继承），在其通用 ``request()`` 之上
固化绝区零专属事实：

1. 角色定位（``role.json`` 缓存）：与 SR 侧同构——game_record 请求需 ``role_id``
   与 ``server``；无缓存经 binding 域角色发现接口自动取得（``game_biz=nap_cn``、
   ``is_chosen`` 优先否则首个、``role_id`` 字符串化）；
2. 名册（轻口径）：``avatar/basic`` 的 ``data.avatar_list`` → ``ZzzCharacter``
   冻结字段集（2026-11-26 实测 43 角色快照固化）；icon 等 URL 大字段不透传；
3. 角色养成全量明细（``get_characters_detail``）：**单 id 逐角色**打
   ``avatar/info?id_list[]=<id>&need_wiki=true``——实测多 id 同请求返回
   -400005「网页异常」（2026-11-26 变体矩阵实证，社区实现同为单 id 循环），
   逐角色间 ``DETAIL_REQUEST_INTERVAL_SECONDS`` 小歇防限频；响应为富结构
   （面板/技能/音擎/驱动盘/潜能/影画 + 四本 wiki 词典 + 官方养成计算器链接），
   映射到 ``ZzzCharacterDetail`` 冻结字段集；词条与面板中文名**响应内联直出**
   （``property_name`` 字段），无需属性词典；
4. 潜能/影画双轨语义（实测定谳）：``rank``/``ranks[]`` = 潜能（2.0 起抽卡
   第 1-6 只给潜能；``ranks[].is_unlocked`` 解锁数恒等 ``rank``）；
   ``skill_awaken.awaken_level`` = 影画层数（2.0 前抽的 dup 或潜能满后的
   后续档）。字段命名随响应原词（rank/potentials/mindscape），不做转译。

会话失效透传：``MysSessionExpired`` 原样上抛给上层（MCP 工具层翻译成
「请重新登录」并打过期标记），本模块不做任何处置。
"""

import time
from dataclasses import asdict, dataclass

from one_dragon.mys.mys_client import MysClient
from one_dragon.mys.mys_const import ROLE_LIST_URL
from one_dragon.mys.mys_session import MysApiError, MysSessionExpired, SessionStore
from zzz_od.mys.zzz_codes import (
    resolve_element_cn,
    resolve_profession_cn,
    resolve_skill_type_cn,
    resolve_sub_element_cn,
)

#: 绝区零国服 game_biz 值（角色发现查询参数与响应过滤共用）
NAP_GAME_BIZ: str = 'nap_cn'

#: 绝区零 game_record 基座（game_record_zzz 命名空间，非统一 game_record/app）
GAME_RECORD_ZZZ_BASE_URL: str = (
    'https://api-takumi-record.mihoyo.com/event/game_record_zzz/api/zzz/'
)

#: 本地过期短路用的失效码（语义同 SR 侧：取「Please login」的 10001 作标记）
LOCAL_EXPIRED_CODE: int = 10001

#: 逐角色明细请求间隔秒（实测 0.4s 连续 43 请求零失败；防限频保守值）
DETAIL_REQUEST_INTERVAL_SECONDS: float = 0.4


@dataclass(frozen=True)
class ZzzCharacter:
    """绝区零角色（轻口径，冻结字段集——字段增删即契约失败）。

    口径：``avatar/basic`` 单请求（2026-11-26 实测 43 角色快照固化）。
    icon/role_square_url 等 URL 大字段不透传。

    Attributes:
        id: 角色数字 id（如 1581）。
        name: 角色名（中文；响应 ``name_mi18n``）。
        level: 角色等级。
        rarity: 稀有度（字母 'A'/'S'，注意与 SR 的 4-5 数字不同）。
        rank: 潜能层数（0-6；语义见模块 docstring「潜能/影画双轨」）。
        element_type: 属性数字码（200-205/300）。
        element_cn: 属性中文名（zzz_codes 查表）。
        sub_element_type: 特化属性变体码（0/1/2/4；0=无）。
        sub_element_cn: 特化变体中文名（无特化为空串）。
        profession: 特性数字码（1-6）。
        profession_cn: 特性中文名（zzz_codes 查表）。
        camp_cn: 阵营中文名（响应 ``camp_name_mi18n``）。
    """

    id: int
    name: str
    level: int
    rarity: str
    rank: int
    element_type: int
    element_cn: str
    sub_element_type: int
    sub_element_cn: str
    profession: int
    profession_cn: str
    camp_cn: str


@dataclass(frozen=True)
class ZzzPropertyEntry:
    """通用数值条目（音擎主/副词条同构，冻结字段集）。

    面板/驱动盘词条因形态不同各设结构（面板有 base/add/final 三段、驱动盘
    有强化次数），不共用本结构。name 由响应 ``property_name`` 内联直出。

    Attributes:
        name_cn: 属性中文名（响应内联，如「攻击力」）。
        value: 数值字符串原样透传（如 ``743`` / ``36%``）。
    """

    name_cn: str
    value: str


@dataclass(frozen=True)
class ZzzWeapon:
    """音擎（冻结字段集）。

    口径：``avatar/info`` 条目 ``weapon`` 字段；未装备音擎为 None。
    被动效果正文（``talent_content``，含富文本标记）不透传，只留被动名。

    Attributes:
        id: 音擎数字 id。
        name: 音擎名。
        level: 音擎等级。
        star: 星级（被动精炼档，实测 1-5）。
        rarity: 稀有度（'B'/'A'/'S'）。
        talent_title: 音擎被动名（响应 ``talent_title``）。
        main: 主词条。
        sub: 副词条（高级属性；未装备出副词条时为 None）。
    """

    id: int
    name: str
    level: int
    star: int
    rarity: str
    talent_title: str
    main: ZzzPropertyEntry
    sub: ZzzPropertyEntry | None


@dataclass(frozen=True)
class ZzzDiscSubProperty:
    """驱动盘副词条（冻结字段集）。

    Attributes:
        name_cn: 词条中文名（响应内联）。
        value: 词条数值字符串原样（如 ``7.2%``）。
        times: 强化次数（响应 ``level``；主词条无强化，不在本结构）。
    """

    name_cn: str
    value: str
    times: int


@dataclass(frozen=True)
class ZzzDisc:
    """驱动盘单件（冻结字段集）。

    口径：``avatar/info`` 条目 ``equip[]``（实测单角色 0-6 件）。
    响应 ``name`` 自带槽位标记（如 ``山大王[1]``）原样透传；套装名与两档
    套装文案经 ``equip_suit`` 直出（同套各件重复携带同一文案，换取映射层
    无状态）。``invalid_property_cnt``/``all_hit``/词条 ``valid``/``add``/
    ``system_id`` 等语义未定谳字段不透传（research 文档留档）。

    Attributes:
        id: 驱动盘数字 id。
        name: 件名（含槽位标记，如 ``山大王[1]``）。
        pos: 部位码（``equipment_type``，1-6）。
        set_name: 套装名（``equip_suit.name``）。
        suit_own: 该角色佩戴此套装的件数（响应 ``equip_suit.own``，1/2/4）。
        suit_desc_2: 套装 2 件效果文案（``equip_suit.desc1``）。
        suit_desc_4: 套装 4 件效果文案（``equip_suit.desc2``）。
        rarity: 稀有度（'A'/'S'）。
        level: 强化等级（实测 0-15）。
        main: 主词条（name/value 二元；无强化次数语义）。
        subs: 副词条列表（最多 4 条）。
    """

    id: int
    name: str
    pos: int
    set_name: str
    suit_own: int
    suit_desc_2: str
    suit_desc_4: str
    rarity: str
    level: int
    main: ZzzPropertyEntry
    subs: list[ZzzDiscSubProperty]


@dataclass(frozen=True)
class ZzzSetEffectEntry:
    """已激活套装效果单档（冻结字段集）。

    Attributes:
        count: 激活档位件数（2 或 4；只列已激活档）。
        desc: 该档效果文案（响应 ``desc1``=2 件档 / ``desc2``=4 件档，富文本
            标记原样透传不清洗）。
    """

    count: int
    desc: str


@dataclass(frozen=True)
class ZzzSetEffect:
    """角色已激活套装效果条目（冻结字段集）。

    由佩戴件按套装分组统计产出（piece_count 取响应 ``equip_suit.own``，
    同套各件实测一致）；own=1（散件）不产出条目。

    Attributes:
        set_name: 套装名。
        piece_count: 该套实际佩戴件数。
        activated: 已激活档列表（own>=2 出 2 件档；own>=4 追加 4 件档）。
    """

    set_name: str
    piece_count: int
    activated: list[ZzzSetEffectEntry]


@dataclass(frozen=True)
class ZzzPotential:
    """潜能单层（冻结字段集）。

    口径：``avatar/info`` 条目 ``ranks[]``（实测恒 6 条）。潜能 = 2.0 起
    抽卡第 1-6 档的养成层（语义见模块 docstring 双轨说明）。

    Attributes:
        pos: 潜能层序（1-6）。
        name: 潜能名。
        desc: 潜能效果文案（富文本标记原样透传）。
        is_unlocked: 是否已解锁（全量透传不过滤）。
    """

    pos: int
    name: str
    desc: str
    is_unlocked: bool


@dataclass(frozen=True)
class ZzzSkill:
    """技能（冻结字段集）。

    口径：``avatar/info`` 条目 ``skills[]``（实测每角色恒 6 条）。技能效果
    正文（``items[].text``，含大量富文本标记与图标占位）不透传，只留各级
    分支名；title 形如 ``普通攻击：蹁跹``（含分支变化名的并列）。

    Attributes:
        type_code: 技能类型数字码（0/1/2/3/5/6）。
        type_cn: 技能类型中文名（zzz_codes 查表）。
        level: 技能等级（实测 1-16）。
        titles: 该技能各分支标题列表（响应 ``items[].title``）。
    """

    type_code: int
    type_cn: str
    level: int
    titles: list[str]


@dataclass(frozen=True)
class ZzzPanelProperty:
    """角色面板属性行（冻结字段集）。

    Attributes:
        name_cn: 属性中文名（响应 ``property_name`` 内联直出）。
        base: 基础值字符串（空串 = 无基础值行）。
        add: 词条加成值字符串（空串 = 无加成）。
        final: 最终面板值字符串（百分比带 %，展示层直接用）。
    """

    name_cn: str
    base: str
    add: str
    final: str


@dataclass(frozen=True)
class ZzzCharacterDetail:
    """角色养成全量明细（冻结字段集——字段增删即契约失败）。

    口径：``avatar/info`` 单 id 富映射（2026-11-26 实测 43 角色全量快照固化）。
    响应另有四本 wiki 词典（avatar/equip/weapon/strategy_wiki）、官方养成
    计算器链接（cultivate_index/cultivate_equip）、``equip_plan_info`` 推荐
    词条、``skin_list`` 皮肤与立绘 URL 等实测在场字段，均不透传（research
    文档留档待后续消费）。

    Attributes:
        id: 角色数字 id。
        name: 角色名（中文）。
        level: 角色等级。
        rarity: 稀有度（'A'/'S'）。
        rank: 潜能层数（0-6）。
        potentials: 潜能六层详情（恒 6 条，解锁状态全量透传）。
        mindscape_level: 影画层数（0-6；响应 ``skill_awaken.awaken_level``）。
        mindscape_titles: 已开影画各层的展示名（2.0 前老卡为空——老卡响应
            不含 ``skill_awaken_items`` 分层文案）。
        element_type / element_cn / sub_element_type / sub_element_cn /
            profession / profession_cn / camp_cn: 同 ``ZzzCharacter``。
        weapon: 音擎；未装备为 None。
        discs: 驱动盘列表（0-6 件）。
        set_effects: 已激活套装效果条目（按佩戴件分组统计；全散件为空列表）。
        skills: 技能列表（恒 6 条）。
        properties: 面板属性行列表（实测 11 行，遍历渲染不按固定行数假设）。
    """

    id: int
    name: str
    level: int
    rarity: str
    rank: int
    potentials: list[ZzzPotential]
    mindscape_level: int
    mindscape_titles: list[str]
    element_type: int
    element_cn: str
    sub_element_type: int
    sub_element_cn: str
    profession: int
    profession_cn: str
    camp_cn: str
    weapon: ZzzWeapon | None
    discs: list[ZzzDisc]
    set_effects: list[ZzzSetEffect]
    skills: list[ZzzSkill]
    properties: list[ZzzPanelProperty]


class ZzzMysClient:
    """绝区零专属米游社客户端：组合通用 client，提供名册与角色养成明细。"""

    def __init__(self, client: MysClient, store: SessionStore) -> None:
        """两参必填：client 提供通用请求管线，store 提供
        角色定位缓存与过期标记读取——同一 store 实例须贯穿装配链（同锁）。"""
        self._client: MysClient = client
        self._store: SessionStore = store

    def get_characters(self) -> list[ZzzCharacter]:
        """获取绝区零角色名册（轻口径：过期短路 → 角色定位 → avatar/basic）。

        Raises:
            MysSessionExpired: 本地过期标记命中，或服务端会话失效码（透传）。
            MysApiError: 角色发现失败 / 响应形态漂移 / 其它业务错误（透传）。
        """
        if self._store.is_expired():
            raise MysSessionExpired(LOCAL_EXPIRED_CODE, '本地会话已标记过期，请重新登录')
        role_id, server = self._resolve_role()
        data = self._client.request(
            GAME_RECORD_ZZZ_BASE_URL + 'avatar/basic',
            {'role_id': role_id, 'server': server},
        )
        avatar_list = data.get('avatar_list')
        if not isinstance(avatar_list, list):
            raise MysApiError(-1, 'avatar/basic 响应缺少 avatar_list 字段')
        return [_map_character(avatar) for avatar in avatar_list]

    def get_characters_detail(self) -> list[ZzzCharacterDetail]:
        """获取绝区零角色养成全量明细（``avatar/info`` 单 id 逐角色）。

        管线：过期短路 → 角色定位 → ``avatar/basic`` 取 id 序 → 逐 id 打
        ``avatar/info?id_list[]=<id>&need_wiki=true``（单 id 硬约束见模块
        docstring；逐角色间小歇防限频）。任一角色失败即整体 ``MysApiError``
        上抛（不静默缺角——养成盘点要的是全量一致快照，缺角名单交给上层
        决定重试或放弃）。

        Raises:
            MysSessionExpired: 本地过期标记命中，或服务端会话失效码（透传）。
            MysApiError: 角色发现失败 / 单角色明细失败 / 响应形态漂移。
        """
        if self._store.is_expired():
            raise MysSessionExpired(LOCAL_EXPIRED_CODE, '本地会话已标记过期，请重新登录')
        role_id, server = self._resolve_role()
        basic = self._client.request(
            GAME_RECORD_ZZZ_BASE_URL + 'avatar/basic',
            {'role_id': role_id, 'server': server},
        )
        basic_list = basic.get('avatar_list')
        if not isinstance(basic_list, list):
            raise MysApiError(-1, 'avatar/basic 响应缺少 avatar_list 字段')
        avatar_ids = [
            avatar.get('id') for avatar in basic_list
            if isinstance(avatar, dict) and isinstance(avatar.get('id'), int)
        ]
        details: list[ZzzCharacterDetail] = []
        for index, avatar_id in enumerate(avatar_ids):
            if index > 0:
                time.sleep(DETAIL_REQUEST_INTERVAL_SECONDS)
            data = self._client.request(
                GAME_RECORD_ZZZ_BASE_URL + 'avatar/info',
                {
                    'id_list[]': [avatar_id],
                    'need_wiki': 'true',
                    'role_id': role_id,
                    'server': server,
                },
            )
            info_list = data.get('avatar_list')
            if not isinstance(info_list, list) or not info_list:
                raise MysApiError(-1, f'avatar/info 响应缺少角色明细（id={avatar_id}）')
            details.append(_map_character_detail(info_list[0]))
        return details

    def _resolve_role(self) -> tuple[str, str]:
        """解析角色定位 (role_id, server)：缓存优先，无缓存自动发现。

        缓存损坏（非 dict / 字段缺失或类型不符）视同无缓存，走重发现——
        旧缓存不可信时硬用只会得到注定失败的请求。
        """
        cached = self._store.load_role()
        if isinstance(cached, dict):
            role_id = cached.get('role_id')
            server = cached.get('server')
            if isinstance(role_id, str) and role_id and isinstance(server, str) and server:
                return role_id, server
        return self._discover_role()

    def _discover_role(self) -> tuple[str, str]:
        """角色自动发现：binding 域 getUserGameRolesByCookie（绝对 URL 形态，
        查询 game_biz=nap_cn）→ 过滤绝区零国服区服 → is_chosen 优先否则首个
        → role_id 字符串化 → 写入 role.json 缓存。

        Raises:
            MysApiError: 响应缺 list / 无绝区零国服角色（定位参数无从取得）。
        """
        data = self._client.request(ROLE_LIST_URL, {'game_biz': NAP_GAME_BIZ})
        roles = data.get('list')
        if not isinstance(roles, list):
            raise MysApiError(-1, '角色发现响应缺少 list 字段')
        nap_roles = [
            role for role in roles
            if isinstance(role, dict) and role.get('game_biz') == NAP_GAME_BIZ
        ]
        if not nap_roles:
            raise MysApiError(-1, '未发现绝区零（国服）绑定角色')
        chosen = next((role for role in nap_roles if role.get('is_chosen') is True), nap_roles[0])
        role_id = str(chosen.get('game_uid'))
        server = chosen.get('region')
        if not isinstance(server, str) or not server:
            raise MysApiError(-1, '角色发现响应缺少 region（区服）字段')
        self._store.save_role({'role_id': role_id, 'server': server})
        return role_id, server


def _map_character(avatar: dict) -> ZzzCharacter:
    """avatar/basic 单条 → ZzzCharacter 冻结字段集（icon 等 URL 大字段不透传）。"""
    sub_element = avatar.get('sub_element_type')
    return ZzzCharacter(
        id=avatar.get('id'),
        name=avatar.get('name_mi18n'),
        level=avatar.get('level'),
        rarity=avatar.get('rarity'),
        rank=avatar.get('rank'),
        element_type=avatar.get('element_type'),
        element_cn=resolve_element_cn(avatar.get('element_type')),
        sub_element_type=sub_element,
        sub_element_cn=resolve_sub_element_cn(sub_element),
        profession=avatar.get('avatar_profession'),
        profession_cn=resolve_profession_cn(avatar.get('avatar_profession')),
        camp_cn=avatar.get('camp_name_mi18n') or '',
    )


def _map_property_entry(item: dict) -> ZzzPropertyEntry:
    """音擎词条单条（main/properties 同构）→ ZzzPropertyEntry（name 内联直出）。"""
    return ZzzPropertyEntry(
        name_cn=item.get('property_name'),
        value=item.get('base'),
    )


def _map_weapon(weapon_raw: object) -> ZzzWeapon | None:
    """weapon 字段 → ZzzWeapon；实测未装备音擎为 null → None。"""
    if not isinstance(weapon_raw, dict):
        return None
    properties = weapon_raw.get('properties')
    sub = _map_property_entry(properties[0]) if isinstance(properties, list) and properties else None
    return ZzzWeapon(
        id=weapon_raw.get('id'),
        name=weapon_raw.get('name'),
        level=weapon_raw.get('level'),
        star=weapon_raw.get('star'),
        rarity=weapon_raw.get('rarity'),
        talent_title=weapon_raw.get('talent_title') or '',
        main=_map_property_entry(
            weapon_raw['main_properties'][0] if isinstance(weapon_raw.get('main_properties'), list)
            and weapon_raw['main_properties'] else {}
        ),
        sub=sub,
    )


def _map_disc_sub_property(item: dict) -> ZzzDiscSubProperty:
    """驱动盘副词条单条 → ZzzDiscSubProperty（响应 level = 强化次数）。"""
    return ZzzDiscSubProperty(
        name_cn=item.get('property_name'),
        value=item.get('base'),
        times=item.get('level'),
    )


def _map_disc(item: dict) -> ZzzDisc:
    """驱动盘单件 → ZzzDisc（suit 元信息直出；语义未定谳字段不透传）。"""
    suit = item.get('equip_suit')
    suit = suit if isinstance(suit, dict) else {}
    main_raw = item.get('main_properties')
    main = _map_property_entry(
        main_raw[0] if isinstance(main_raw, list) and main_raw else {}
    )
    subs_raw = item.get('properties')
    subs = [
        _map_disc_sub_property(sub)
        for sub in (subs_raw if isinstance(subs_raw, list) else [])
        if isinstance(sub, dict)
    ]
    return ZzzDisc(
        id=item.get('id'),
        name=item.get('name'),
        pos=item.get('equipment_type'),
        set_name=suit.get('name') or '',
        suit_own=suit.get('own'),
        suit_desc_2=suit.get('desc1') or '',
        suit_desc_4=suit.get('desc2') or '',
        rarity=item.get('rarity'),
        level=item.get('level'),
        main=main,
        subs=subs,
    )


def _build_set_effects(discs: list[ZzzDisc]) -> list[ZzzSetEffect]:
    """佩戴件按套装分组统计 → 已激活档条目（own=1 散件不产出）。

    piece_count 取响应 ``equip_suit.own``（同套各件实测一致，取首件值）；
    激活档：own>=2 出 2 件档（suit_desc_2）、own>=4 追加 4 件档（suit_desc_4，
    实测各套恒有两档文案）。套装文案由每件盘携带（映射无状态）。
    """
    by_set: dict[str, ZzzDisc] = {}
    for disc in discs:
        if disc.set_name and disc.set_name not in by_set:
            by_set[disc.set_name] = disc
    effects: list[ZzzSetEffect] = []
    for set_name, first_disc in by_set.items():
        piece_count = first_disc.suit_own
        if not isinstance(piece_count, int) or piece_count < 2:
            continue
        activated: list[ZzzSetEffectEntry] = []
        if piece_count >= 2:
            activated.append(ZzzSetEffectEntry(count=2, desc=first_disc.suit_desc_2))
        if piece_count >= 4:
            activated.append(ZzzSetEffectEntry(count=4, desc=first_disc.suit_desc_4))
        effects.append(ZzzSetEffect(
            set_name=set_name, piece_count=piece_count, activated=activated,
        ))
    return effects


def _map_potential(item: dict) -> ZzzPotential:
    """潜能单层 → ZzzPotential（解锁状态全量透传）。"""
    return ZzzPotential(
        pos=item.get('pos'),
        name=item.get('name'),
        desc=item.get('desc'),
        is_unlocked=item.get('is_unlocked'),
    )


def _map_skill(item: dict) -> ZzzSkill:
    """技能单条 → ZzzSkill（效果正文不透传，只留分支标题）。"""
    items_raw = item.get('items')
    titles = [
        branch.get('title')
        for branch in (items_raw if isinstance(items_raw, list) else [])
        if isinstance(branch, dict)
    ]
    return ZzzSkill(
        type_code=item.get('skill_type'),
        type_cn=resolve_skill_type_cn(item.get('skill_type')),
        level=item.get('level'),
        titles=titles,
    )


def _map_panel_property(item: dict) -> ZzzPanelProperty:
    """面板属性行单条 → ZzzPanelProperty（name/base/add/final 内联直出）。"""
    return ZzzPanelProperty(
        name_cn=item.get('property_name'),
        base=item.get('base') or '',
        add=item.get('add') or '',
        final=item.get('final'),
    )


def _map_character_detail(avatar: dict) -> ZzzCharacterDetail:
    """avatar/info 单条 → ZzzCharacterDetail 冻结字段集富映射。

    wiki 词典 / 养成计算器链接 / equip_plan_info / skin_list 等大字段不透传；
    影画层名取 ``skill_awaken.skill_awaken_items[].level_show_name``（老卡
    无分层文案时为空列表）。
    """
    sub_element = avatar.get('sub_element_type')
    discs = [
        _map_disc(disc)
        for disc in (avatar.get('equip') if isinstance(avatar.get('equip'), list) else [])
        if isinstance(disc, dict)
    ]
    awaken_raw = avatar.get('skill_awaken')
    awaken = awaken_raw if isinstance(awaken_raw, dict) else {}
    awaken_items = awaken.get('skill_awaken_items')
    mindscape_titles = [
        str(entry.get('level_show_name'))
        for entry in (awaken_items if isinstance(awaken_items, list) else [])
        if isinstance(entry, dict) and entry.get('level_show_name')
    ]
    potentials_raw = avatar.get('ranks')
    potentials = [
        _map_potential(potential)
        for potential in (potentials_raw if isinstance(potentials_raw, list) else [])
        if isinstance(potential, dict)
    ]
    skills_raw = avatar.get('skills')
    skills = [
        _map_skill(skill)
        for skill in (skills_raw if isinstance(skills_raw, list) else [])
        if isinstance(skill, dict)
    ]
    properties_raw = avatar.get('properties')
    properties = [
        _map_panel_property(prop)
        for prop in (properties_raw if isinstance(properties_raw, list) else [])
        if isinstance(prop, dict)
    ]
    return ZzzCharacterDetail(
        id=avatar.get('id'),
        name=avatar.get('name_mi18n'),
        level=avatar.get('level'),
        rarity=avatar.get('rarity'),
        rank=avatar.get('rank'),
        potentials=potentials,
        mindscape_level=awaken.get('awaken_level'),
        mindscape_titles=mindscape_titles,
        element_type=avatar.get('element_type'),
        element_cn=resolve_element_cn(avatar.get('element_type')),
        sub_element_type=sub_element,
        sub_element_cn=resolve_sub_element_cn(sub_element),
        profession=avatar.get('avatar_profession'),
        profession_cn=resolve_profession_cn(avatar.get('avatar_profession')),
        camp_cn=avatar.get('camp_name_mi18n') or '',
        weapon=_map_weapon(avatar.get('weapon')),
        discs=discs,
        set_effects=_build_set_effects(discs),
        skills=skills,
        properties=properties,
    )


def character_to_dict(character: ZzzCharacter | ZzzCharacterDetail) -> dict:
    """角色/角色明细转 JSON 可序列化 dict（MCP 信封 data 载荷用；嵌套
    ZzzWeapon/ZzzDisc 等冻结结构一并展开）。"""
    return asdict(character)
