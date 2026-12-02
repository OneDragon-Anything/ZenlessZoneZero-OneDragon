"""MCP 配置修改工具:通用入口 + app_id 路由到领域方法(写穿 ctx + 校验前置)。

详见 `docs/superpowers/specs/2026-07-24-mcp-config-design.md`(v5) +
`docs/superpowers/specs/2026-07-25-mcp-config-describe-design.md`(v5)。

返回体口径:校验/引用失败走 ConfigError 异常通道(文案带可用值/提示,沿用原拒绝分支文案);
成功返回体只含增量信息(新增项 id / 变更后结构)或确认文案——入参回显(app_id/
list_field/key)与用法引导句(note → outputSchema 字段描述)不进返回体。
"""
from collections.abc import Callable
from typing import Annotated, Any

from pydantic import Field

from zzz_od.backend.backend_context import ZzzBackendContext
from zzz_od.backend.config_router import (
    _build_list_fields,
    _build_set_fields,
    _ro_item_fields_for,
    all_entries,
    get_entry,
)
from zzz_od.backend.schemas import ConfigListOut, ConfigReadOut, ConfigSchemaOut


class ConfigError(Exception):
    """配置读写校验失败(app_id 不支持 / 字段非法 / 只读字段 / 项不存在等)。

    文案带可用值或下一步提示;失败走异常通道,不占成功返回结构。
    """

    pass


def make_add_config_item(backend: ZzzBackendContext) -> Callable:
    """构造 ``add_config_item`` tool。"""
    async def add_config_item(
        app_id: Annotated[str, Field(description="app 配置 id,如 charge_plan")],
        list_field: Annotated[str, Field(description="列表字段名(plan_list/app_list)")],
        item_dict: Annotated[dict, Field(description="列表项 dict(经 from_dict 反序列化)")],
        idx: Annotated[int | None, Field(description="插入下标(0 基):插到现有第 idx 项之前;None=尾部追加。体力计划 / 恶名狩猎按列表顺序执行,用 idx 控制执行顺位;超出列表长度时计划列表报错、独立应用列表落到尾部")] = None,
        instance_idx: Annotated[int | None, Field(description="实例 idx(idx N→config/0N:idx 1→config/01 账号01;None=当前实例)")] = None,
        group_id: Annotated[str | None, Field(description="组 id;None=默认组")] = None,
    ) -> str:
        """加一个数据类列表项(如 charge_plan plan / standalone_app app),返回确认文案(含新增项标识)。
        操作类(会改配置文件)。

        通用入口,按 ``app_id`` 路由到该 config 的领域方法。写入前校验(副本合法性 + 次数范围),
        不合法拒绝。``idx`` 控制有序列表的插入位置(缺省尾部追加)。
        仅按用户要求修改配置,勿擅自改动;改配置前建议先调 ``describe_config`` 查字段结构
        (列表项结构在 list_fields)、合法值与只读项,当前配置值用 ``get_config`` 读。
        """
        ctx = backend.ctx
        entry = get_entry(app_id)
        if entry is None:
            raise ConfigError(f'不支持的 app_id: {app_id}')
        expected_list = 'plan_list' if entry.item_kind == 'dataclass' else 'app_list'
        if list_field != expected_list:
            raise ConfigError(f'list_field 应为 {expected_list},实际 {list_field}')
        if idx is not None and idx < 0:
            raise ConfigError(f'idx 应为非负下标(0 基),实际 {idx}')
        config = entry.get_config(ctx, instance_idx, group_id)
        item = entry.item_from_dict(item_dict)
        err = entry.validate_item(ctx, item)
        if err:
            raise ConfigError(err)
        entry.add(config, item, idx)
        new_id: str | None = None
        if hasattr(config, 'plan_list') and config.plan_list:
            # 指定 idx 时新项落在 idx 处(越界已由路由回调拒绝),不在队尾
            new_id = config.plan_list[idx if idx is not None else -1].plan_id
        elif entry.id_kind == 'app_id' and isinstance(item, str):
            new_id = item
        return f'已新增 {app_id}/{list_field} 项,标识 id={new_id}(delete_config_item 用该 id 定位)'
    return add_config_item


def make_delete_config_item(backend: ZzzBackendContext) -> Callable:
    """构造 ``delete_config_item`` tool。"""
    async def delete_config_item(
        app_id: Annotated[str, Field(description="app 配置 id,如 charge_plan")],
        list_field: Annotated[str, Field(description="列表字段名")],
        item_id: Annotated[str, Field(description="项标识:charge_plan/notorious_hunt 用 plan_id;standalone_app/_group 用 app_id(见 list_app_configs 的 id_kind)")],
        instance_idx: Annotated[int | None, Field(description="实例 idx(idx N→config/0N:idx 1→config/01 账号01;None=当前实例)")] = None,
        group_id: Annotated[str | None, Field(description="组 id;None=默认组")] = None,
    ) -> str:
        """删一个数据类列表项,返回确认文案。操作类(会改配置文件),可逆性低(删前确认项标识)。

        仅按用户要求修改配置,勿擅自改动;删前先用 ``get_config`` 读出现有项核对项标识,
        字段结构用 ``describe_config`` 查。
        """
        ctx = backend.ctx
        entry = get_entry(app_id)
        if entry is None:
            raise ConfigError(f'不支持的 app_id: {app_id}')
        expected_list = 'plan_list' if entry.item_kind == 'dataclass' else 'app_list'
        if list_field != expected_list:
            raise ConfigError(f'list_field 应为 {expected_list},实际 {list_field}')
        config = entry.get_config(ctx, instance_idx, group_id)
        deleted = entry.delete(config, item_id)
        if not deleted:
            raise ConfigError(f'未找到 id={item_id}')
        return f'已删除 {app_id}/{list_field} 项 id={item_id}'
    return delete_config_item


def make_update_config_item(backend: ZzzBackendContext) -> Callable:
    """构造 ``update_config_item`` tool(按 item_id 原位替换列表项)。"""
    async def update_config_item(
        app_id: Annotated[str, Field(description="app 配置 id,如 charge_plan")],
        list_field: Annotated[str, Field(description="列表字段名(plan_list)")],
        item_id: Annotated[str, Field(description="项标识:charge_plan/notorious_hunt 用 plan_id(get_config 读 plan_list 取;见 list_app_configs 的 id_kind)")],
        item_dict: Annotated[dict, Field(description="替换后的列表项完整 dict,整条覆盖:未传字段取默认值(如 run_times 回 0)。plan_id 是只读标识,可不传(自动沿用原值);传了须与 item_id 一致")],
        instance_idx: Annotated[int | None, Field(description="实例 idx(idx N→config/0N:idx 1→config/01 账号01;None=当前实例)")] = None,
        group_id: Annotated[str | None, Field(description="组 id;None=默认组")] = None,
    ) -> str:
        """按项标识原位更新一个数据类列表项(整条替换,位置不变),返回确认文案。操作类(会改配置文件)。

        体力计划 / 恶名狩猎的计划按列表顺序执行:改已有计划项用本工具,顺序不变;
        ``delete_config_item`` 删了再 ``add_config_item`` 默认追加到队尾(要回原位置得给 add 传 ``idx``)。
        改前先 ``get_config`` 读出现有条目(项标识也在这里取),不动的字段原样带回;
        字段结构用 ``describe_config`` 查。写入前校验(副本合法性 + 次数范围),不合法拒绝。
        仅按用户要求修改配置,勿擅自改动;支持 update 的配置见 ``list_app_configs`` 的 supported_ops。
        """
        ctx = backend.ctx
        entry = get_entry(app_id)
        if entry is None:
            raise ConfigError(f'不支持的 app_id: {app_id}')
        if 'update' not in entry.supported_ops or entry.update is None:
            raise ConfigError(f'{app_id} 不支持 update')
        expected_list = 'plan_list' if entry.item_kind == 'dataclass' else 'app_list'
        if list_field != expected_list:
            raise ConfigError(f'list_field 应为 {expected_list},实际 {list_field}')
        # item_dict 显式带了项标识却与 item_id 不一致:调用方手里的条目内容可能来自另一项,
        # 放行会拿它覆盖掉目标项。省略不拦:项标识按 id_kind 约定是只读身份字段,
        # 缺省时由路由回调补回被替换项的原值
        passed_id = item_dict.get(entry.id_kind)
        if passed_id is not None and passed_id != item_id:
            raise ConfigError(
                f'item_dict 的 {entry.id_kind}={passed_id} 与 item_id={item_id} 不一致'
                f'({entry.id_kind} 只读,不传或与 item_id 一致)'
            )
        config = entry.get_config(ctx, instance_idx, group_id)
        item = entry.item_from_dict(item_dict)
        err = entry.validate_item(ctx, item)
        if err:
            raise ConfigError(err)
        if not entry.update(config, item_id, item):
            raise ConfigError(f'未找到 id={item_id}')
        return f'已更新 {app_id}/{list_field} 项 id={item_id}'
    return update_config_item


def make_get_config(backend: ZzzBackendContext) -> Callable:
    """构造 ``get_config`` tool(读配置字段/全 data)。"""
    async def get_config(
        app_id: Annotated[str, Field(description="app 配置 id,如 charge_plan")],
        key: Annotated[str | None, Field(description="字段名;None=返全 data")] = None,
        instance_idx: Annotated[int | None, Field(description="实例 idx(idx N→config/0N:idx 1→config/01 账号01;None=当前)")] = None,
        group_id: Annotated[str | None, Field(description="组 id;None=默认")] = None,
    ) -> ConfigReadOut:
        """读配置字段或全部 data。观察类(只读,不改任何状态)。

        字段结构与合法值用 ``describe_config`` 查;可用配置清单用 ``list_app_configs``。
        """
        ctx = backend.ctx
        entry = get_entry(app_id)
        if entry is None:
            raise ConfigError(f'不支持的 app_id: {app_id}')
        config = entry.get_config(ctx, instance_idx, group_id)
        if key:
            return ConfigReadOut(value=config.data.get(key))
        return ConfigReadOut(data=dict(config.data))
    return get_config


def make_set_config(backend: ZzzBackendContext) -> Callable:
    """构造 ``set_config`` tool(写简单/enum 字段 + 校验只读)。"""
    async def set_config(
        app_id: Annotated[str, Field(description="app 配置 id,如 charge_plan")],
        key: Annotated[str, Field(description="字段名(如 loop/restore_charge)")],
        value: Annotated[str | int | bool, Field(description="字段值。bool 型字段传 true/false,或字符串 'true'/'false'(忽略大小写与首尾空白,写入前矫正成真布尔);其余字符串报错")],
        instance_idx: Annotated[int | None, Field(description="实例 idx(idx N→config/0N:idx 1→config/01 账号01;None=当前)")] = None,
        group_id: Annotated[str | None, Field(description="组 id;None=默认")] = None,
    ) -> str:
        """写配置的简单字段(开关/下拉/输入),返回确认文案。操作类(会改配置文件)。

        只读字段(运行态/身份)拒绝;key 须在 ``describe_config`` 返回的 set_fields 内。
        写穿 ctx 缓存实例并落盘,enum 字段值不合法时报错附可用值列表。列表项的增/删/改用
        ``add_config_item`` / ``delete_config_item`` / ``update_config_item``。
        仅按用户要求修改配置,勿擅自改动;改配置前建议先调 ``describe_config`` 查字段结构、
        合法值与只读项。
        """
        ctx = backend.ctx
        entry = get_entry(app_id)
        if entry is None:
            raise ConfigError(f'不支持的 app_id: {app_id}')
        if 'set' not in entry.supported_ops:
            raise ConfigError(f'{app_id} 不支持 set')
        config = entry.get_config(ctx, instance_idx, group_id)
        if hasattr(config, '_RO_FIELDS') and key in config._RO_FIELDS:
            raise ConfigError(f'{key} 是只读字段(运行态/身份),不可 set')
        if entry.field_schema and key not in entry.field_schema:
            raise ConfigError(f'{key} 不在 {app_id} 的可改字段中(可用: {list(entry.field_schema.keys())})')
        if entry.field_schema and key in entry.field_schema:
            field_meta = entry.field_schema[key]
            if field_meta.get('type') == 'enum' and 'enum_cls' in field_meta:
                valid_values = [m.value.value for m in field_meta['enum_cls']]
                if value not in valid_values:
                    raise ConfigError(f'{key} 值 {value} 不合法(可用: {valid_values})')
            # 布尔矫正:MCP 客户端可能把 JSON 布尔序列化成字符串落进 yaml
            # (实测 'false' 字符串在 Python 侧为真值,开关语义反转),按字段
            # 类型 coerce 回真布尔
            if field_meta.get('type') == 'bool' and isinstance(value, str):
                lowered = value.strip().lower()
                if lowered not in ('true', 'false'):
                    raise ConfigError(f'{key} 值 {value!r} 不是合法布尔(true/false)')
                value = lowered == 'true'
        if app_id == 'standalone_app' and key == 'active_app_id':
            if not isinstance(value, str):
                raise ConfigError('active_app_id 必须为字符串')
            if value and value not in config.app_list:
                raise ConfigError(f'active_app_id {value} 不在 app_list 中')
            if value and not ctx.run_context.is_app_standalone_available(value):
                raise ConfigError(f'应用 {value} 只能通过固定入口运行')
        config.update(key, value)
        config.save()
        return f'已设置 {app_id}.{key}={value}'
    return set_config


def make_describe_config(backend: ZzzBackendContext) -> Callable:
    """构造 ``describe_config`` tool(返回结构化 schema,智能体一看就懂)。"""
    async def describe_config(
        app_id: Annotated[str, Field(description="app 配置 id,如 charge_plan")],
        category: Annotated[str | None, Field(description="可选:查特定 category 的 mission_type 合法值(仅 charge_plan / notorious_hunt 有 category 路由,其余 app_id 忽略)")] = None,
        instance_idx: Annotated[int | None, Field(description="实例 idx(idx N→config/0N:idx 1→config/01 账号01;None=当前)")] = None,
        group_id: Annotated[str | None, Field(description="组 id;None=默认")] = None,
    ) -> ConfigSchemaOut:
        """描述配置结构(可改字段 / 只读字段 / 列表项结构 / 加项示例)。观察类(只读)。

        返回 set_fields(可改 + enum options) + ro_fields(只读) + list_fields(item 结构 +
        add_example)——据此可直接生成正确的 set/add 调用。当前配置值用 ``get_config`` 读;
        不知道有哪些 app_id 时先 ``list_app_configs``。
        """
        ctx = backend.ctx
        entry = get_entry(app_id)
        if entry is None:
            raise ConfigError(f'不支持的 app_id: {app_id}')
        config = entry.get_config(ctx, instance_idx, group_id)
        ro_fields: set[str] = set(getattr(config, '_RO_FIELDS', set()))

        # set_fields
        set_fields = _build_set_fields(config, entry.field_schema, ro_fields)

        # list_fields
        ro_item = _ro_item_fields_for(app_id)
        list_fields = _build_list_fields(entry, ro_item)

        # category 参数:查 mission_type 合法值
        if category and list_fields:
            _inject_category_options(ctx, app_id, category, list_fields[0])

        return ConfigSchemaOut(
            description=entry.description,
            set_fields=set_fields,
            ro_fields=sorted(ro_fields),
            list_fields=list_fields,
        )
    return describe_config


def _inject_category_options(
    ctx: Any, app_id: str, category: str, list_field: dict,
) -> None:
    """对 list_fields[0].item_fields 里 mission_type_name 注入 category 的合法值。"""
    if app_id == 'charge_plan':
        mission_types = [
            m.value for m in ctx.compendium_service.get_charge_plan_mission_type_list(category)
        ]
    elif app_id == 'notorious_hunt':
        mission_types = [
            m.value for m in ctx.compendium_service.get_notorious_hunt_plan_mission_type_list(category)
        ]
    else:
        return

    for f in list_field.get('item_fields', []):
        if f.get('name') == 'mission_type_name':
            f['options'] = mission_types
            f.pop('note', None)
            break


def make_list_app_configs(backend: ZzzBackendContext) -> Callable:
    """构造 ``list_app_configs`` tool(列出可改配置,首次发现入口)。"""
    async def list_app_configs(
        instance_idx: Annotated[int | None, Field(description="实例 idx(idx N→config/0N:idx 1→config/01 账号01;None=当前)")] = None,
    ) -> ConfigListOut:
        """列出可改配置的 app_id 清单(配置路由的首次发现入口)。观察类(只读)。

        返回每个 config 的 app_id + description + supported_ops + item_kind + id_kind:
        ``item_kind`` 说明列表项类型(dataclass/str/dict),``id_kind`` 说明项标识字段名,
        照此生成正确的 add/delete/update 调用;字段级结构再进 ``describe_config``。
        """
        configs: list[dict] = []
        for app_id, entry in all_entries().items():
            configs.append({
                'app_id': app_id,
                'description': entry.description,
                'supported_ops': list(entry.supported_ops),
                'item_kind': entry.item_kind,
                'id_kind': entry.id_kind,
            })
        return ConfigListOut(configs=configs)
    return list_app_configs
