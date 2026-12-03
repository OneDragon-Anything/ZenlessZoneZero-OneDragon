"""自定义 operation 运行入口的底层能力:扫描 / op_id 解析 / args 校验。

本模块仅做纯反射(扫描 + ``inspect.signature``),不实例化任何 operation
(``ZOperation.__init__`` 会构造 ``OpenAndEnterGame`` 等有副作用的依赖)。
供 ``list_operations`` / ``describe_operation`` / ``run_operation`` / ``describe_operation_flow`` 复用。

设计说明见 ``docs/develop/zzz/backend/architecture.md`` 的「自定义 operation 运行入口」节。
"""
import difflib
import importlib
import inspect
import json
import types
import typing
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from one_dragon.utils import os_utils
from zzz_od.backend._doc_utils import _doc_summary
from zzz_od.backend.schemas import (
    OperationInfo,
    OperationListQueryResult,
    OperationListResult,
    OperationParam,
)

if TYPE_CHECKING:
    from typing import Any

    from zzz_od.context.zzz_context import ZContext


# 扫描根(枚举 operation 承载包)。
# - ``zzz_od.operation`` / ``zzz_od.hollow_zero``:通用 operation。
# - ``zzz_od.application``:各 app 包内的工具型 operation(裸 Operation 子类)。
#   app 本身的 Application 子类与基类被 _is_runnable_op 过滤,不纳入;
#   新增 app 包内的裸 op 自动被发现,无需改这里。
_SCAN_ROOTS: list[str] = ['zzz_od.operation', 'zzz_od.hollow_zero', 'zzz_od.application']
# 显式排除的抽象/中间基类(HollowRunner 是具体可运行 op,不排除)
_ABSTRACT_BASES: set[str] = {
    'Operation', 'Application', 'ZOperation', 'ZApplication',
    'OneDragonApp', 'GroupApplication', 'DropResoniumBase',
}
# JSON 可序列化的标量/容器类型
_JSON_SCALAR_TYPES: tuple[type, ...] = (str, int, float, bool, list, dict, tuple)

# 扫描结果缓存(refresh=True 强制重扫)
_CACHE: OperationListResult | None = None


def _is_runnable_op(module_name: str, cls: object) -> bool:
    """三重过滤:issubclass(Operation) + 排除 Application/基类 + __module__ 守卫 + *Base 兜底。

    Args:
        module_name: 当前扫描的模块名(用于 ``__module__`` 守卫,排除 import 进来的类)。
        cls: 待判定的对象。

    Returns:
        是否为可运行的裸 operation(非 Application 子类、非抽象基类)。
    """
    from one_dragon.base.operation.application_base import Application
    from one_dragon.base.operation.operation import Operation

    if not inspect.isclass(cls) or not issubclass(cls, Operation):
        return False
    # __module__ 守卫:排除 from ... import SomeOp re-export 与基类
    if getattr(cls, '__module__', None) != module_name:
        return False
    # 口径是 issubclass(Operation),必须显式排除 Application 子类
    if issubclass(cls, Application):
        return False
    if cls.__name__ in _ABSTRACT_BASES:
        return False
    return not cls.__name__.endswith('Base')


def _iter_py_modules(pkg: str) -> Iterator[str]:
    """遍历扫描根包下所有 .py(跳过 ``__init__.py``),产出 dotted module path。

    Args:
        pkg: 扫描根包名(如 ``zzz_od.operation``)。
    """
    src_root = Path(os_utils.get_work_dir()) / 'src'
    pkg_dir = src_root.joinpath(*pkg.split('.'))
    if not pkg_dir.is_dir():
        return
    for f in pkg_dir.rglob('*.py'):
        if f.name == '__init__.py':
            continue
        rel = f.relative_to(pkg_dir).with_suffix('')
        module = f'{pkg}.{".".join(rel.parts)}'
        yield module


def _annotation_display(annotation: 'Any') -> str:
    """把类型注解转成可读字符串(``str`` → ``'str'``、``ChargePlanItem`` → ``'ChargePlanItem'``)。"""
    if annotation is inspect.Parameter.empty:
        return 'Any'
    if isinstance(annotation, type):
        return annotation.__name__
    return str(annotation)


def _annotation_json_serializable(annotation: 'Any') -> bool:
    """判断类型注解是否 JSON 可序列化(标量/list/dict/Optional/Union;自定义类 → False)。

    无注解按可序列化处理(调用方经 JSON 传值,运行时再校验)。
    """
    if annotation is inspect.Parameter.empty:
        return True
    if isinstance(annotation, str):
        # 字符串形式注解:仅匹配已知标量/容器名
        return annotation.strip() in ('str', 'int', 'float', 'bool', 'list', 'dict', 'tuple')
    origin = typing.get_origin(annotation)
    if origin is None:
        # 简单类型:标量/容器 → True;其它自定义类(ChargePlanItem 等) → False
        if isinstance(annotation, type):
            return issubclass(annotation, _JSON_SCALAR_TYPES) or annotation is type(None)
        return False
    # 泛型:list[int]、dict[str, str]、tuple[...] → True
    if origin in (list, dict, tuple, set):
        return True
    # Optional/Union(PEP 604 ``X | Y`` 或 typing.Union):任一非 None 分支可序列化即可
    if origin is types.UnionType or origin is typing.Union:
        return any(_annotation_json_serializable(a) for a in typing.get_args(annotation))
    return False


def _annotation_coercible(annotation: 'Any') -> bool:
    """判断类型注解是否可从 dict 反序列化(``@dataclass`` + 有可调用 ``from_dict``)。

    这类参数 ``run_operation`` 接受 dict 值,实例化前用 ``from_dict`` 转成实例
    (如 ``ChargePlanItem``)。非 dataclass / 无 ``from_dict`` → False(仍需走 application)。
    """
    if not isinstance(annotation, type):
        return False
    if not hasattr(annotation, '__dataclass_fields__'):
        return False
    return callable(getattr(annotation, 'from_dict', None))


def coerce_dataclass_params(cls: type, args: dict) -> dict:
    """实例化前,把 ``@dataclass + from_dict`` 参数的 dict 值反序列化为实例。

    仅处理「注解是 dataclass 且有 ``from_dict``」且当前值为 dict 的参数;
    其余参数原样保留。返回新 dict(不就地改调用方传入的 args)。
    """
    try:
        sig = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        return args
    coerced = dict(args)
    for p in sig.parameters.values():
        if p.name in ('self', 'ctx'):
            continue
        if p.name not in coerced:
            continue
        if _annotation_coercible(p.annotation) and isinstance(coerced[p.name], dict):
            coerced[p.name] = p.annotation.from_dict(coerced[p.name])
    return coerced


def _reflect_params(cls: type) -> list[OperationParam]:
    """纯反射 ``cls.__init__`` 参数 schema(不实例化),剔除 self/ctx 与 *args/**kwargs。"""
    try:
        sig = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        return []
    params: list[OperationParam] = []
    for p in sig.parameters.values():
        if p.name in ('self', 'ctx'):
            continue
        if p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue  # 跳过 *args / **kwargs
        required = p.default is inspect.Parameter.empty
        params.append(OperationParam(
            name=p.name,
            annotation=_annotation_display(p.annotation),
            required=required,
            default=None if required else repr(p.default),
            json_serializable=_annotation_json_serializable(p.annotation),
            coercible=_annotation_coercible(p.annotation),
        ))
    return params


def scan_operations(ctx: 'ZContext', refresh: bool = False) -> OperationListResult:
    """扫描 operation 承载包,返回可运行 operation 的反射信息。

    三重过滤(``__module__`` 守卫 + 显式抽象基类集 + ``*Base`` 兜底 + 排除 Application 子类);
    纯反射 ``__init__`` 参数(不实例化);单模块 import 失败容错(记 failures 不中断)。
    结果缓存,``refresh=True`` 强制重扫。

    Args:
        ctx: ZContext(扫描纯反射,占位;保持与其它 backend 接口一致)。
        refresh: 是否强制重新扫描(忽略缓存)。

    Returns:
        扫描结果(operations + failures)。
    """
    global _CACHE
    if _CACHE is not None and not refresh:
        return _CACHE

    operations: list[OperationInfo] = []
    failures: list[str] = []
    seen: set[str] = set()

    for pkg in _SCAN_ROOTS:
        for module in _iter_py_modules(pkg):
            try:
                mod = importlib.import_module(module)
            except Exception as e:  # noqa: BLE001 单模块失败不中断
                failures.append(f'{module}: {e}')
                continue
            for _name, attr in vars(mod).items():
                if not _is_runnable_op(module, attr):
                    continue
                cls: type = attr  # type: ignore[assignment]
                op_id = f'{module}.{cls.__name__}'
                if op_id in seen:
                    continue
                seen.add(op_id)
                operations.append(OperationInfo(
                    op_id=op_id,
                    class_name=cls.__name__,
                    module=module,
                    params=_reflect_params(cls),
                ))

    operations.sort(key=lambda o: o.op_id)
    result = OperationListResult(operations=operations, failures=failures)
    _CACHE = result
    return result


def filter_operation_list(result: OperationListResult, query: str = '') -> OperationListQueryResult:
    """按 ``query`` 子串过滤扫描结果,MCP ``list_operations`` 与 HTTP ``GET /game/operations`` 共用。

    两个适配器共用此函数,单源保证两侧契约一致。条目保留完整信息(含参数 schema):
    参数详情是否随清单带出由本函数一处决定,适配器不再加工。

    Args:
        result: ``scan_operations`` 的扫描结果。
        query: 子串过滤(大小写不敏感,首尾空白忽略),按完整 op_id 匹配——类名
            是其后缀,模块路径中的词也可作过滤关键字;空 = 全量。

    Returns:
        过滤结果:``total`` = 过滤前的全量 op 数,``operations`` = 命中条目
        (原 op_id 序),``failures`` = 单模块 import 失败记录(不过滤,原样带出)。
    """
    needle = query.strip().lower()
    operations = [
        o for o in result.operations
        if not needle or needle in o.op_id.lower()
    ]
    return OperationListQueryResult(
        total=len(result.operations),
        operations=operations,
        failures=list(result.failures),
    )


def resolve_op_class(op_id: str) -> type:
    """按 ``<dotted module path>.<ClassName>`` 解析出 operation 类。

    拆分(最后一个 ``.``)→ ``import_module`` + ``getattr`` → ``__module__`` 守卫
    (防 re-export)→ ``issubclass(cls, Operation)``。

    Args:
        op_id: 定位标识,如 ``zzz_od.operation.map_transport.MapTransport``。

    Returns:
        解析出的 Operation 子类。

    Raises:
        ValueError: op_id 格式非法 / 模块无该类 / ``__module__`` 不匹配(re-export) /
            非 Operation 子类。
    """
    from one_dragon.base.operation.operation import Operation

    idx = op_id.rfind('.')
    if idx < 0:
        raise ValueError(f'op_id 格式非法(应含 module.ClassName): {op_id}')
    module_name = op_id[:idx]
    class_name = op_id[idx + 1:]

    try:
        mod = importlib.import_module(module_name)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f'无法导入模块 {module_name}: {e}') from e

    cls = getattr(mod, class_name, None)
    if cls is None:
        raise ValueError(f'模块 {module_name} 无属性 {class_name}')
    if not inspect.isclass(cls):
        raise ValueError(f'{op_id} 不是类')
    if getattr(cls, '__module__', None) != module_name:
        raise ValueError(
            f'{op_id} 不指向定义模块(定义于 {getattr(cls, "__module__", "?")}),疑似 re-export'
        )
    if not issubclass(cls, Operation):
        raise ValueError(f'{op_id} 不是 Operation 子类')
    return cls


def match_short_name(name: str) -> list[OperationInfo] | None:
    """类名短名匹配:返回类名精确命中的扫描条目(0/1/N 个)。

    仅当 ``name`` 不含 ``.`` 时生效(短名形态);含 ``.`` 返回 None,调用方走
    完整 op_id 实时解析路径(``resolve_op_class``)。完整 op_id 不经扫描缓存是
    刻意的:缓存只在进程内、无刷新入口,新写的 op 类用完整 op_id 仍可实时命中,
    短名(依赖缓存)不改变该语义,只做纯增量。

    Args:
        name: 类名短名(大小写敏感,精确匹配)。

    Returns:
        命中的扫描条目列表;短名形态无命中为空列表;非短名形态(含 ``.``)为 None。
    """
    if '.' in name:
        return None
    result = scan_operations(None)
    return [o for o in result.operations if o.class_name == name]


def _short_name_not_found_error(name: str) -> ValueError:
    """短名未找到的报错(附 difflib 相似类名建议,降低传错名的试错轮次)。"""
    candidates = sorted({o.class_name for o in scan_operations(None).operations})
    near = difflib.get_close_matches(name, candidates, n=3, cutoff=0.4)
    hint = f',最接近的类名: {", ".join(near)}' if near else ''
    return ValueError(f'未找到类名 {name} 对应的 operation{hint};完整清单用 list_operations 查')


def resolve_unique_op(identifier: str) -> type:
    """run 入口的唯一解析:完整 op_id 或类名短名,短名多命中拒绝。

    Args:
        identifier: 完整 op_id(``<module>.<ClassName>``,实时解析)或类名短名
            (扫描缓存精确匹配;应用类与基类不在缓存里,短名查不到,只能用完整 op_id)。

    Returns:
        唯一命中的 operation 类。

    Raises:
        ValueError: 短名多命中(歧义,报错列候选 op_id)/ 短名未找到(附相似类名) /
            op_id 形态解析失败(同 ``resolve_op_class``)。
    """
    shorts = match_short_name(identifier)
    if shorts is None:
        return resolve_op_class(identifier)
    if not shorts:
        raise _short_name_not_found_error(identifier)
    if len(shorts) > 1:
        ids = sorted(i.op_id for i in shorts)
        raise ValueError(
            f'类名 {identifier} 命中 {len(ids)} 个 operation,为避免误运行请用完整 op_id 指定: '
            + '; '.join(ids))
    return resolve_op_class(shorts[0].op_id)


def validate_args(cls: type, args: dict) -> str | None:
    """校验 ``cls(ctx, **args)`` 的参数:必填齐全 + 无复杂数据类参数 + 值可 JSON 序列化。

    Args:
        cls: 已解析的 operation 类。
        args: 调用方传入的参数字典(不含 ctx)。

    Returns:
        错误描述(校验失败)或 None(通过)。
    """
    try:
        sig = inspect.signature(cls.__init__)
    except (TypeError, ValueError) as e:
        return f'无法反射 __init__ 签名: {e}'

    for p in sig.parameters.values():
        if p.name in ('self', 'ctx'):
            continue
        if p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        required = p.default is inspect.Parameter.empty
        if required and p.name not in args:
            return f'缺少必填参数: {p.name}'
        # coercible 参数(@dataclass+from_dict)只接受 dict 值(实例化前用 from_dict 反序列化);
        # 传标量/列表/None 会绕过 coerce,错误类型进 op 构造 → 在此明确拒绝。
        if (
            p.name in args
            and _annotation_coercible(p.annotation)
            and not isinstance(args[p.name], dict)
        ):
            return f'参数 {p.name} 必须为 dict'
        if p.name in args and not _annotation_json_serializable(p.annotation) and not _annotation_coercible(p.annotation):
            return f'参数 {p.name} 为不支持的数据类型({_annotation_display(p.annotation)}),请走 application'

    # 校验提供的值本身可 JSON 序列化(防御:调用方传入非 JSON 原生对象)
    for name, value in args.items():
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            return f'参数 {name} 的值不可 JSON 序列化'

    return None


def _describe_single(cls: type) -> dict:
    """单个 operation 类的参数 schema 反射描述(describe_operation 的单条主体)。"""
    params = _reflect_params(cls)
    # 所有必填参数 json_serializable 或 coercible(可从 dict 反序列化) → debuggable=True
    debuggable = all(
        p.json_serializable or p.coercible for p in params if p.required
    )
    return {
        'op_id': f'{cls.__module__}.{cls.__name__}',
        'class_name': cls.__name__,
        'module': cls.__module__,
        'description': _doc_summary(cls),
        'params': [
            {
                'name': p.name,
                'annotation': p.annotation,
                'required': p.required,
                'default': p.default,
                'json_serializable': p.json_serializable,
                'coercible': p.coercible,
            }
            for p in params
        ],
        'debuggable': debuggable,
    }


def describe_operation(ctx: 'ZContext', op_id: str) -> dict:
    """描述单个 operation 的反射参数 schema(纯反射,不实例化)。

    ``op_id`` 支持两种形态:完整 ``<module>.<ClassName>``(实时解析)或类名短名
    (扫描缓存精确匹配;应用类与基类不在缓存里,短名查不到)。短名命中多个同名类时
    返回 ``ambiguous`` 形态的全部候选(正常结果,不是错误);命中唯一时返回单条描述,
    两种形态靠 ``ambiguous`` 键区分。

    Args:
        ctx: ZContext(占位)。
        op_id: 完整 op_id 或类名短名。

    Returns:
        单命中: ``{op_id, class_name, module, description, params[], debuggable}``;
        ``op_id`` 回填完整形态(短名传入时也是);``description`` = 用途摘要(优先 class
        docstring 回退 ``__init__`` docstring,已去 ``:param``/``:return`` 等 Sphinx 标记);
        ``params[]`` 元素含 name/annotation/required/default/json_serializable/coercible。
        多命中: ``{ambiguous: True, count, matches[](每条同单命中结构)}``。

    Raises:
        ValueError: 短名未找到(附相似类名建议)/ 完整 op_id 形态解析失败
            (格式非法 / 模块无该类 / 非 Operation 子类等)。
    """
    shorts = match_short_name(op_id)
    if shorts is None:
        return _describe_single(resolve_op_class(op_id))
    if not shorts:
        raise _short_name_not_found_error(op_id)
    if len(shorts) > 1:
        return {
            'ambiguous': True,
            'count': len(shorts),
            'matches': [_describe_single(resolve_op_class(i.op_id)) for i in shorts],
        }
    return _describe_single(resolve_op_class(shorts[0].op_id))
