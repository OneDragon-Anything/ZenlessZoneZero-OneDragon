from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from one_dragon.base.screen.screen_match import ScreenMatch


@dataclass
class OcrText:
    """OCR 识别的单条文本。

    Attributes:
        text: 识别出的文本内容。
        x: 文本框左上角横坐标（像素）。
        y: 文本框左上角纵坐标（像素）。
        width: 文本框宽度（像素）。
        height: 文本框高度（像素）。
    """

    text: str
    x: int
    y: int
    width: int
    height: int


@dataclass
class AnalyzeScreenResult:
    """分析游戏画面结果(纯识别数据;失败经异常通道上报,不占返回结构)。

    Attributes:
        ocr_texts: 全图原始 OCR 文本列表(含未归类到任何 area 的散落文本)。
        screens: 画面匹配结果(精准命中=[1 个 is_precise=True];否则 top_n 个
            is_precise=False 候选)。决策优先看 screens;需看散落文本再看 ocr_texts。
        screenshot_path: 本次 analyze 新存的截图绝对路径;实时+save_image=True 时有值,
            其余 None。**有值 ⟺ 这次实时模式新存了张图**(离线模式不存)。
        vision_hint: 能力边界提示(成功返回恒带):提醒本结果仅含 OCR 文字 +
            模板匹配命中项,是画面的部分识别,不等同完整视觉理解;需要全面判断画面时配合
            视觉工具 / 多模态再看。
    """

    ocr_texts: list[OcrText]
    screens: list[ScreenMatch] = field(default_factory=list)
    screenshot_path: str | None = None
    vision_hint: str | None = None


@dataclass
class WindowStatus:
    """游戏窗口状态。

    Attributes:
        win_title: controller 的首选候选标题，不一定是实际绑定标题；游戏未启动时
            仍可能为该预期常量、非 None。判窗口是否存在/游戏是否在跑请看 is_win_valid,
            勿据 win_title 是否非空判断。
        is_win_valid: 窗口句柄是否有效。
        is_win_active: 窗口当前是否处于激活状态。
        is_win_scale: 窗口缩放比例是否符合基准（1.0）。
        x: 窗口左上角横坐标；不可用时为 None。
        y: 窗口左上角纵坐标；不可用时为 None。
        width: 窗口客户区宽度；不可用时为 None。
        height: 窗口客户区高度；不可用时为 None。
    """

    win_title: str | None
    is_win_valid: bool
    is_win_active: bool
    is_win_scale: bool
    x: int | None = None
    y: int | None = None
    width: int | None = None
    height: int | None = None


@dataclass
class RunStatusResult:
    """运行状态查询结果(MCP/HTTP 共享,传输无关)。

    Attributes:
        state: idle/running/success/failed/stopped。
        source: 触发方 "mcp"/"http";终态后保留,反映最近一次来源。
        app: operation 类名(如 "OpenAndEnterGame");终态后保留。
        started_at: ISO 时间戳,可作 tail 日志锚点;不可用时 None。
        duration_seconds: 截至查询时的耗时;不可用时 None。
        current_node: 运行中当前节点名;终态 None。
        retry_count: 运行中当前节点重试次数;终态 None。
        last_status: OperationResult.status(失败原因 / "人工结束" / 成功描述);运行中 None。
        failed_node: 仅 failed:失败停在哪一步;否则 None。
    """
    state: str
    source: str | None = None
    app: str | None = None
    started_at: str | None = None
    duration_seconds: float | None = None
    current_node: str | None = None
    retry_count: int | None = None
    last_status: str | None = None
    failed_node: str | None = None


@dataclass
class ApplicationInfo:
    """可通过 backend 触发运行的应用信息。

    字段同时描述「一条龙组里是否启用」和「独立应用列表里是否出现」，
    这样 MCP/HTTP 客户端能区分完整一条龙运行与单个应用运行。

    Attributes:
        description: 应用描述(由 backend ``app_registry._app_description`` 扫 factory
            所属模块的 ``Application`` 子类 class docstring 得出);未知 app_id、未扫到
            App 类或扫到多个歧义时为空串。
    """

    app_id: str
    app_name: str
    description: str = ''
    enabled_in_one_dragon: bool = False
    in_standalone_list: bool = False
    is_active_standalone: bool = False


@dataclass
class ApplicationListResult:
    """应用运行配置概览。

    用于 ``list_applications`` / ``GET /game/applications`` 返回当前实例下
    可运行应用、GUI 当前选中的独立应用，以及各应用在不同运行模式中的状态。

    Attributes:
        current_instance_idx: 当前激活实例的 idx(账号下标)。**idx N → config/0N 目录**
            (idx 1 → config/01 账号01,idx 2 → config/02 账号02),**不是** config/0<idx+1>。
            激活实例看 ``config/one_dragon.yml`` 的 ``instance_list`` 里 ``active: true`` 项;
            改某实例配置前据此定位目录,别把 idx 当目录号做偏移。
        active_standalone_app_id: GUI「独立应用运行」当前选中的 app_id;无则 None。
        applications: 可运行应用列表及各运行模式状态。
    """

    current_instance_idx: int
    active_standalone_app_id: str | None
    applications: list[ApplicationInfo]


@dataclass
class PredefinedTeamItem:
    """预备编队单项(``get_predefined_teams`` / ``GET /game/predefined-teams`` 返回)。

    选配队依据:``idx`` 喂给 ``run_operation(ChoosePredefinedTeam, target_team_idx_list=[idx])``;
    ``name`` 供按名称匹配;``auto_battle`` 是该队对应的自动战斗脚本名;
    ``agent_name_list`` 是角色中文名(对应 ``agent_id_list``,便于和攻略/资料匹配);
    ``weakness_list`` 是该队弱点(中文,防卫战配置优先,没配取角色伤害属性)。
    """

    idx: int
    name: str
    auto_battle: str
    agent_id_list: list[str]
    agent_name_list: list[str] = field(default_factory=list)
    weakness_list: list[str] = field(default_factory=list)


@dataclass
class PredefinedTeamListResult:
    """预备编队列表(当前实例的真实配队,已过滤 ``TeamConfig`` 补的占位)。"""

    current_instance_idx: int
    teams: list[PredefinedTeamItem]


@dataclass
class OperationParam:
    """自定义 operation 的单个参数(纯反射得到,不实例化类)。

    Attributes:
        name: 参数名(已剔除 self/ctx)。
        annotation: 类型注解的可读字符串(如 ``str``、``ChargePlanItem``、``int``)。
        required: 是否必填(无默认值)。
        default: 默认值的字符串表示;必填参数为 None。
        json_serializable: 该参数类型是否可经 JSON 标量/列表/字典传入
            (str/int/float/bool/list/dict/Optional → True;自定义数据类 → False)。
        coercible: 该参数虽非 JSON 原生类型,但可从 dict 反序列化构造
            (``@dataclass`` + 有 ``from_dict``,如 ``ChargePlanItem``)。``run_operation``
            对这类参数接受 dict 值,实例化前用 ``from_dict`` 转成实例。
    """

    name: str
    annotation: str
    required: bool
    default: str | None = None
    json_serializable: bool = True
    coercible: bool = False


@dataclass
class OperationInfo:
    """单个 operation 的反射信息。

    Attributes:
        op_id: 定位标识,``<dotted module path>.<ClassName>``。
        class_name: 类名。
        module: 定义模块的 dotted path。
        params: ``__init__`` 参数 schema(已剔除 self/ctx)。
    """

    op_id: str
    class_name: str
    module: str
    params: list[OperationParam] = field(default_factory=list)


@dataclass
class OperationListResult:
    """operation 扫描结果。

    Attributes:
        operations: 通过三重过滤的可运行 operation 信息列表。
        failures: 单模块 import 失败记录(``{module}: {error}`` 格式),扫描不中断。
    """

    operations: list[OperationInfo] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


@dataclass
class OperationListQueryResult:
    """operation 清单按关键字过滤后的结果(list_operations 与 ``GET /game/operations`` 的返回体)。

    Attributes:
        total: 过滤前的全量可运行 op 数;不带过滤关键字时等于 ``operations`` 条数。
        operations: 命中条目,保持扫描结果的原序。
        failures: 单模块 import 失败记录(``{module}: {error}`` 格式),不参与过滤。
    """

    total: int
    operations: list[OperationInfo] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


@dataclass
class FlowNode:
    """节点流转图里的单个节点条目(静态提取)。

    Attributes:
        cn: 节点名(``@operation_node`` 的 name);边的 from_node / to_node 指它。
        method: 承载该节点的方法名;同名节点靠它区分。
        is_start_node: 是否显式声明的起点(``@operation_node`` 的 is_start_node=True)。
        timeout_seconds: 节点超时秒数;None = 未单独设置。
        node_max_retry_times: 节点最大重试次数。
        reachable: 从起点是否可达;False = 没有任何边通到它(漏写 node_from 的典型症状)。
    """

    cn: str
    method: str
    is_start_node: bool
    timeout_seconds: float | None
    node_max_retry_times: int
    reachable: bool


@dataclass
class FlowEdge:
    """节点流转图里的单条边(静态提取)。

    Attributes:
        from_node: 来源节点名;None = 断名边(node_from 的 from_name 写错,匹配不到任何节点)。
        to_node: 去向节点名(恒存在:取边注解所在方法自己的节点)。
        success: True = 节点返回成功时走这条边,False = 返回失败时走。
        status: 仅当节点返回这个 status 时才走这条边;None = 不按 status 匹配。
        ignore_status: 是否兜底边(该方向上其余 status 都没匹配上时的落点);带 status 的边恒为 False。
    """

    from_node: str | None
    to_node: str
    success: bool
    status: str | None
    ignore_status: bool


@dataclass
class FlowDiagnostic:
    """节点流转图的一条静态诊断。

    Attributes:
        level: error = 运行时必报错或图不成立(建图时抛异常);warn = 结构可疑但能跑。
        code: 诊断码(missing_node / duplicate_node_name / multiple_start / no_start /
            unreachable_node / duplicate_fallback_edge / edge_on_non_node)。
        message: 人读说明(带具体节点名 / 方法名)。
    """

    level: Literal['error', 'warn']
    code: str
    message: str


@dataclass
class FlowResult:
    """单个 operation 的节点流转图(extract_operation_flow 的返回)。

    Attributes:
        op_id: 定位标识,``<module>.<ClassName>``(完整形态,可直接再查)。
        class_name: 类名。
        module: 定义模块的导入路径。
        start_node: 入口节点名;无起点(诊断 error)时 None。
        node_count: 节点总数。
        edge_count: 边总数。
        flow: 文本流转图(主形态,线性、不需渲染):按节点分组,节点按从起点出发的执行序排。
        mermaid: mermaid flowchart 源码;未要求渲染时 None。
        nodes: 节点明细,顺序同文本图(同名节点各出一条)。
        edges: 边明细,顺序与文本图里列边的顺序一致;断名边统一排在最后。
        diagnostics: 静态诊断,按产出顺序;出现 error 级时 flow 仍尽力渲染。
        notes: 固定说明(每行一条,随返回带)。
    """

    op_id: str
    class_name: str
    module: str
    start_node: str | None
    node_count: int
    edge_count: int
    flow: str
    mermaid: str | None
    nodes: list[FlowNode]
    edges: list[FlowEdge]
    diagnostics: list[FlowDiagnostic]
    notes: list[str]


@dataclass
class FlowAmbiguousResult:
    """类名短名命中多个同名类时的候选列表(describe_operation_flow 的多命中返回)。

    Attributes:
        ambiguous: 恒 True;短名命中多个同名类,用完整 op_id 精确指定后重查。
        count: 候选数量。
        candidates: 候选 op_id 列表(排序)。
    """

    ambiguous: bool
    count: int
    candidates: list[str]


# —— 传输无关 dataclass（backend 方法返回;MCP 层经对应 *Out.from_backend 转换）——


@dataclass
class AreaMutationResult:
    """画面 area 变更结果(传输无关)。

    Attributes:
        screen_name: 目标画面名(中文,建档匹配键)。
        area_name: 本次变更的 area 名(同画面内唯一)。
        action: 实际发生的动作 inserted(新增)/updated(整体更新)/deleted(删除)。
        area_count: 变更后该画面的 area 总数。
    """

    screen_name: str
    area_name: str
    action: str
    area_count: int


@dataclass
class InputTextResult:
    """文本输入结果(传输无关)。

    Attributes:
        method: 实际输入方式 'clipboard'(剪贴板粘贴)/'keyboard'(逐键);
            use_clipboard=None 时由 game_config.type_input_way 决定。
        masked_text: 实际输入文本的脱敏回显;密码类已打码。
    """

    method: str
    masked_text: str


@dataclass
class RunStartResult:
    """运行受理结果(block=False 立即返回,传输无关)。

    Attributes:
        app: 本次运行的展示名(应用/op 中文名)。
        started_at: 受理时间 ISO 时间戳(可作 tail 日志锚点)。
    """

    app: str | None = None
    started_at: str | None = None


@dataclass
class RunFinishResult:
    """运行终态摘要(block=True 阻塞到结束返回,传输无关)。

    Attributes:
        success: 运行是否成功。
        status: 终态描述(成功描述 / 失败原因 / 人工结束)。
        data: op 结果数据(OperationResult.data 为 Any,节点编排内部传值
            偶随顶层 op 透出;非读数接口);无数据为 None。
    """

    success: bool
    status: str
    data: Any = None


@dataclass
class RunStopResult:
    """停止信号结果(传输无关)。

    Attributes:
        stopped: 是否发出了停止信号;False=当前无运行(幂等正常结果,目标态已成立)。
        source: 被停运行的触发方;无运行时 None。
    """

    stopped: bool
    source: str | None = None


@dataclass
class GotoScreenResult:
    """画面导航结果(传输无关;arrived=False 是带现场的正常结果,非错误)。

    Attributes:
        arrived: 是否已到达目标画面;False 为正常中断结果。
        current_screen: 最终确认所在画面名;画面无法识别时 None。
        steps: 实际执行的跳转步骤(「画面 --区域--> 画面」);中断时含已完成部分。
        reason: 中断原因;arrived=True 时 None。

    ``arrived`` / ``current_screen`` / ``steps`` 不给默认值:中断结果必带现场,
    给了默认值则不带现场的构造也能通过,「中断必带现场」在构造处就锁不住。
    """

    arrived: bool
    current_screen: str | None
    steps: list[str]
    reason: str | None = None


@dataclass
class ScreenCreateResult:
    """新建画面结果(传输无关)。

    Attributes:
        screen_id: 画面 ID(英文 snake_case,yml 文件名)。
        screen_name: 画面名(中文,建档匹配键)。
    """

    screen_id: str
    screen_name: str


@dataclass
class ScreenDeleteResult:
    """删除画面结果(传输无关)。

    Attributes:
        screen_id: 被删除画面的 ID(英文 snake_case,yml 文件名)。
        screen_name: 被删除画面的画面名(中文,建档匹配键)。
        removed_area_count: 随画面一并删除的 area 数。
    """

    screen_id: str
    screen_name: str
    removed_area_count: int


@dataclass
class ScreenAreaDetail:
    """画面单个区域的全量建档字段(``ScreenDetailResult.areas`` 的元素;传输无关)。

    Attributes:
        area_name: 区域名(同画面内唯一,建档匹配键)。
        area_type: 区域类型 'text'(文本匹配)/'template'(模板匹配)/'none'(纯定位,无识别特征)。
        id_mark: 是否画面身份标识;画面识别要求存在可匹配的 id_mark 且全部命中。
        pc_rect: 区域矩形 ``[x1, y1, x2, y2]``,1080p 游戏坐标。
        text: 文本区域的固定目标文本;空串 = 动态 OCR 范围(只识别不比对)。
        lcs_percent: 文本匹配的相似度阈值。
        template_id: 模板区域的模板 ID。
        template_sub_dir: 模板区域的模板子目录;空串 = 不在子目录下。
        template_match_threshold: 模板匹配阈值。
        color_range: 文本识别前的颜色过滤范围 ``[[下限 r,g,b],[上限 r,g,b]]``;None = 不过滤。
        goto_list: 交互该区域后可能跳转到的画面名(路由图的边,一跳直达);空列表 = 无跳转边。
        gamepad_key: 手柄动作名(后台模式下由操作层点击该区域时使用);None = 无。
    """

    area_name: str
    area_type: str
    id_mark: bool
    pc_rect: list[int]
    text: str
    lcs_percent: float
    template_id: str
    template_sub_dir: str
    template_match_threshold: float
    color_range: list[list[int]] | None
    goto_list: list[str]
    gamepad_key: str | None


@dataclass
class ScreenDetailResult:
    """单个画面档全集(``get_screen_detail`` 返回;传输无关)。

    Attributes:
        screen_name: 画面名(中文,建档匹配键)。
        screen_id: 画面 ID(英文 snake_case,分档 yml 文件名)。
        app_id: 画面归属的应用 id;空串 = 全局画面,非空 = 局部画面(建后不可改)。
        pc_alt: 本画面 PC 端点击是否需按住 Alt 解锁光标。
        area_count: 区域总数(等于 areas 的长度)。
        areas: 全部区域,按建档顺序。
        goto_neighbors: 路由图上从本画面可达的画面名(排序,含多跳);一跳直达的目标看各区域的 goto_list。
    """

    screen_name: str
    screen_id: str
    app_id: str
    pc_alt: bool
    area_count: int
    areas: list[ScreenAreaDetail]
    goto_neighbors: list[str]


# —— MCP 输出模型（字段描述经 outputSchema 随工具列表对模型可见;字段名与框架
#    dataclass 同构,转换用 from_backend 一步完成。字段集与 SR 同件已分叉的件
#    （analyze 家族嵌套件、OperationListOut、PredefinedTeam 系）按本仓字段集自建;
#    其余同件字段描述对照 SR 终态蓝本,SR 专属行为 / 独有工具名的句子按本仓实际改写）——


class _OutBase(BaseModel):
    """``*Out`` 输出模型公共基类：``extra='forbid'`` 锁 dataclass ↔ Out 字段集漂移。

    from_backend / model_validate 的载荷键与 Out 字段集必须精确一致——pydantic
    默认忽略多余入参，backend dataclass 增了字段而 Out 没跟时会**静默丢弃**
    （冒烟测试锁不住这个方向）；forbid 让漂移在转换处立即报错。
    """

    model_config = ConfigDict(extra='forbid')


class OcrTextOut(_OutBase):
    """散落 OCR 文字（未确认的裸文字，不带建档语义）。"""

    text: str = Field(description='识别出的文本内容')
    x: int = Field(description='文本框左上角横坐标（像素）')
    y: int = Field(description='文本框左上角纵坐标（像素）')
    width: int = Field(description='文本框宽度（像素）')
    height: int = Field(description='文本框高度（像素）')


class AreaMatchOut(_OutBase):
    """单个区域的命中详情（实测结果）。"""

    area_name: str = Field(description='区域名，确认过的游戏语义，见名知义')
    area_type: str = Field(description="区域类型：'text'(文本匹配)/'template'(模板匹配)")
    x: int = Field(
        description='命中框左上角横坐标，1080p 游戏空间'
                    '（唯一例外：离线传入非 1080p 图片时是该图像素空间）')
    y: int = Field(description='命中框左上角纵坐标（坐标系同 x）')
    width: int = Field(description='命中框宽度（像素）')
    height: int = Field(description='命中框高度（像素）')
    text: str | None = Field(
        default=None, description='文本区域实际识别到的文字；模板区域为 null')
    confidence: float | None = Field(
        default=None, description='匹配置信度（文本=OCR 得分，模板=匹配度）')


class ScreenMatchOut(_OutBase):
    """单个画面的匹配结果。"""

    screen_name: str = Field(
        description='画面名，可作为 goto_screen / get_screen_detail / upsert_screen_area 的定位入参')
    is_precise: bool = Field(
        description='画面身份是否已确认；False 表示仅候选，画面未确认，应读图确认所在画面')
    areas: list[AreaMatchOut] = Field(
        default_factory=list, description='本次命中的区域详情')


class AnalyzeScreenOut(_OutBase):
    """analyze_screen 的返回结构（纯识别数据；失败经错误通道上报，不占本结构）。"""

    screens: list[ScreenMatchOut] = Field(
        default_factory=list,
        description='画面匹配结果；精准命中时为 1 个 is_precise=True，否则为若干候选')
    ocr_texts: list[OcrTextOut] = Field(
        default_factory=list, description='未确认的裸文字（未归类到任何 area 的 OCR 文本）')
    screenshot_path: str | None = Field(
        default=None, description='本次识别落盘的截图路径（save_image=True 时有值），供读图复用')
    vision_hint: str | None = Field(
        default=None,
        description='能力边界提示：本结果仅含 OCR 文字与模板匹配命中项，是画面的部分识别，'
                    '不等同于完整视觉理解；需要全面判断画面时配合视觉工具 / 多模态再看')

    @classmethod
    def from_backend(cls, result: AnalyzeScreenResult) -> 'AnalyzeScreenOut':
        """框架识别结果 dataclass → MCP 输出模型。

        dataclass 字段与 Out 模型同构同名，asdict 展开后由 pydantic 递归校验
        完成嵌套转换；字段集漂移（增删未同步）由 ``extra='forbid'`` 在转换处报错拦截。
        """
        return cls(**asdict(result))


class WindowStatusOut(_OutBase):
    """游戏窗口状态。"""

    win_title: str | None = Field(
        default=None,
        description='controller 的首选候选标题，不一定是实际绑定标题；游戏未启动时也可能非 None；'
                    '勿据本字段判断窗口是否存在')
    is_win_valid: bool = Field(
        description='窗口句柄是否有效；判断游戏是否在跑/窗口是否存在看本字段')
    is_win_active: bool = Field(description='窗口当前是否处于激活状态')
    is_win_scale: bool = Field(
        description='窗口是否处于非标准尺寸(客户区 ≠ 1920×1080)；截图仍会归一到标准分辨率')
    x: int | None = Field(default=None, description='窗口左上角横坐标；不可用时为 null')
    y: int | None = Field(default=None, description='窗口左上角纵坐标；不可用时为 null')
    width: int | None = Field(default=None, description='窗口客户区宽度；不可用时为 null')
    height: int | None = Field(default=None, description='窗口客户区高度；不可用时为 null')

    @classmethod
    def from_backend(cls, result: WindowStatus) -> 'WindowStatusOut':
        """框架窗口状态 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class RunStatusOut(_OutBase):
    """运行状态查询结果(get_run_status 返回)。"""

    state: str = Field(
        description='idle(无运行)/running(运行中,含 stop 后退出中的间隙)/'
                    'success/failed/stopped(终态,固化)')
    source: str | None = Field(
        default=None, description='触发方 "mcp"/"http"；终态后保留,反映最近一次来源')
    app: str | None = Field(
        default=None, description='operation 类名；终态后保留(上次跑的什么)')
    started_at: str | None = Field(
        default=None, description='ISO 时间戳,可作 tail 日志锚点；不可用时为 null')
    duration_seconds: float | None = Field(
        default=None, description='截至查询时的耗时(秒)；不可用时为 null')
    current_node: str | None = Field(
        default=None, description='运行中当前节点名；终态为 null')
    retry_count: int | None = Field(
        default=None, description='运行中当前节点重试次数；终态为 null')
    last_status: str | None = Field(
        default=None, description='仅终态有值:成功描述 / 失败原因 / 人工结束（手动停止）；运行中为 null')
    failed_node: str | None = Field(
        default=None, description='仅 failed:失败停在哪一步(排障锚点)；否则为 null')

    @classmethod
    def from_backend(cls, result: RunStatusResult) -> 'RunStatusOut':
        """框架运行状态 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class AreaMutationOut(_OutBase):
    """画面区域变更结果(upsert/delete_screen_area 返回)。"""

    screen_name: str = Field(description='目标画面名')
    area_name: str = Field(description='本次变更的 area 名(同画面内唯一,作匹配键)')
    action: str = Field(
        description="实际发生的动作:'inserted'(新增)/'updated'(整体更新,已存在时全字段覆盖)/'deleted'(删除)")
    area_count: int = Field(description='变更后该画面的 area 总数')

    @classmethod
    def from_backend(cls, result: AreaMutationResult) -> 'AreaMutationOut':
        """框架 area 变更结果 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class GotoScreenOut(_OutBase):
    """画面导航结果(goto_screen 返回;arrived=False 是带现场的正常结果,非错误)。"""

    arrived: bool = Field(
        description='是否已到达目标画面；False 为正常中断结果(非错误)，据 reason 判断如何继续')
    current_screen: str | None = Field(
        description='最终确认所在的画面名(可直接作 goto_screen 目标或 analyze_screen 核对)；'
                    '画面无法识别(过渡帧/未建档/没有可匹配的 id_mark/有可匹配的 id_mark 但本帧未命中)时为 null')
    steps: list[str] = Field(
        description='实际执行的跳转步骤，每步『画面 --区域--> 画面』；中断时含已完成部分')
    reason: str | None = Field(
        description='arrived=False 时的中断原因(无路径/area 未命中/点击失败等，文案带下一步提示)；'
                    'arrived=True 时为 null')

    @classmethod
    def from_backend(cls, result: GotoScreenResult) -> 'GotoScreenOut':
        """框架导航结果 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class ScreenNamesOut(_OutBase):
    """画面名清单(list_screen_names 返回)。"""

    screen_names: list[str] = Field(
        description='画面名全集(排序后)；screen_name 是画面建档的匹配键(中文，须完全一致)，'
                    '作 goto_screen / get_screen_detail / upsert_screen_area 的定位入参；'
                    '全集含还没有 id_mark 的画面，这类画面作 goto_screen 目标会被拒绝并指引先补 id_mark')


class ScreenCreateOut(_OutBase):
    """新建画面结果(create_screen 返回)。"""

    screen_id: str = Field(description='画面 ID(英文 snake_case,作 yml 文件名)')
    screen_name: str = Field(description='画面名(中文,作 analyze_screen / goto_screen 的匹配键)')

    @classmethod
    def from_backend(cls, result: ScreenCreateResult) -> 'ScreenCreateOut':
        """框架新建画面结果 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class ScreenDeleteOut(_OutBase):
    """删除画面结果(delete_screen 返回)。"""

    screen_id: str = Field(description='被删除画面的 ID(英文 snake_case,分档 yml 文件名)')
    screen_name: str = Field(description='被删除画面的画面名(建档匹配键)')
    removed_area_count: int = Field(description='随画面一并删除的 area 数')

    @classmethod
    def from_backend(cls, result: ScreenDeleteResult) -> 'ScreenDeleteOut':
        """框架删除画面结果 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class ScreenAreaDetailOut(_OutBase):
    """画面单个区域的全量建档字段(get_screen_detail 返回的 areas 元素)。"""

    area_name: str = Field(description='区域名(同画面内唯一,作匹配键)')
    area_type: str = Field(
        description="区域类型:'text'(文本匹配)/'template'(模板匹配)/'none'(纯定位,无识别特征)")
    id_mark: bool = Field(
        description='是否画面身份标识;画面识别要求存在可匹配的 id_mark 区域且全部命中'
                    '(analyze_screen 的 is_precise 靠它)')
    pc_rect: list[int] = Field(
        description='区域矩形 [x1,y1,x2,y2],1080p 游戏坐标;可原样作 upsert_screen_area 的 pc_rect,'
                    '中心点可作 click_game 的坐标')
    text: str = Field(description='文本区域的固定目标文本;空串 = 动态 OCR 范围(只识别不比对)')
    lcs_percent: float = Field(description='文本匹配的相似度阈值')
    template_id: str = Field(description='模板区域的模板 ID')
    template_sub_dir: str = Field(description='模板区域的模板子目录;空串 = 不在子目录下')
    template_match_threshold: float = Field(description='模板匹配阈值')
    color_range: list[list[int]] | None = Field(
        description='文本识别前的颜色过滤范围 [[下限 r,g,b],[上限 r,g,b]];null = 不过滤')
    goto_list: list[str] = Field(
        description='交互该区域后可能跳转到的画面名(路由图的边,一跳直达);空列表 = 无跳转边')
    gamepad_key: str | None = Field(
        description='手柄动作名(后台模式下由操作层点击该区域时使用);null = 无')


class ScreenDetailOut(_OutBase):
    """画面档全集(get_screen_detail 返回)。"""

    screen_name: str = Field(
        description='画面名(建档匹配键);可作 goto_screen 的目标(需有可匹配的 id_mark 区域,看 areas 的 id_mark)、'
                    'get_screen_detail / upsert_screen_area / delete_screen 的定位入参')
    screen_id: str = Field(description='画面 ID(英文 snake_case,分档 yml 文件名)')
    app_id: str = Field(
        description='画面归属的应用 id;空串 = 全局画面,任何运行期都参与画面匹配;'
                    '非空 = 局部画面,在自带局部画面的应用运行时只在该应用下参与匹配'
                    '(没有应用运行 / 运行中的应用自己没有局部画面 / 没有任何全局画面时照常参与);'
                    '建后不可改,填错只能 delete_screen 后用 create_screen 重建')
    pc_alt: bool = Field(
        description='本画面 PC 端点击是否需按住 Alt 解锁光标;为 True 时 click_game 要带 pc_alt=True')
    area_count: int = Field(description='区域总数(等于 areas 的长度)')
    areas: list[ScreenAreaDetailOut] = Field(
        description='全部区域,按建档顺序;area_name 作 upsert_screen_area / delete_screen_area 的定位入参')
    goto_neighbors: list[str] = Field(
        description='路由图上从本画面可达的画面名(排序,含多跳);可直接作 goto_screen 的目标;'
                    '一跳直达的目标看各区域的 goto_list')

    @classmethod
    def from_backend(cls, result: ScreenDetailResult) -> 'ScreenDetailOut':
        """框架画面档全集 dataclass → MCP 输出模型。

        dataclass 字段与 Out 模型同构同名，asdict 展开后由 pydantic 递归校验
        完成嵌套转换；字段集漂移（增删未同步）由 ``extra='forbid'`` 在转换处报错拦截。
        """
        return cls(**asdict(result))


class InputTextOut(_OutBase):
    """文本输入结果(input_text 返回)。"""

    method: str = Field(
        description="实际输入方式:'clipboard'(剪贴板粘贴,支持中文/特殊字符)/"
                    "'keyboard'(逐键);use_clipboard=None 时跟随 game_config.type_input_way")
    masked_text: str = Field(
        description='实际输入文本的脱敏回显(密码类已打码)')

    @classmethod
    def from_backend(cls, result: InputTextResult) -> 'InputTextOut':
        """框架输入结果 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class RunStartOut(_OutBase):
    """运行受理结果(run_* 工具 block=False 立即返回;进度用 get_run_status 轮询)。"""

    app: str | None = Field(
        default=None, description='本次运行的展示名(应用/op 中文名);受理瞬间后台线程可能尚未回填,为 null')
    started_at: str | None = Field(
        default=None, description='受理时间 ISO 时间戳;可作 tail 日志锚点')

    @classmethod
    def from_backend(cls, result: RunStartResult) -> 'RunStartOut':
        """框架受理结果 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class RunFinishOut(_OutBase):
    """运行终态摘要(run_* 工具 block=True 阻塞返回)。"""

    success: bool = Field(description='运行是否成功')
    status: str = Field(
        description='终态描述:成功描述 / 失败原因 / 人工结束（手动停止）')
    data: Any = Field(
        default=None,
        description='op 结果数据(JSON 形态:dict/list/标量,随 op 而定;节点编排内部传值'
                    '偶随顶层 op 透出,非读数接口;无数据为 null)')

    @classmethod
    def from_backend(cls, result: RunFinishResult) -> 'RunFinishOut':
        """框架终态摘要 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class RunStopOut(_OutBase):
    """停止信号结果(stop_run 返回)。"""

    stopped: bool = Field(
        description='是否发出了停止信号;False=当前无运行(幂等结果,目标态已成立)')
    source: str | None = Field(
        default=None, description='被停运行的触发方(mcp/http);无运行时 null')

    @classmethod
    def from_backend(cls, result: RunStopResult) -> 'RunStopOut':
        """框架停止结果 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class ParamOut(_OutBase):
    """operation 构造参数的反射描述。"""

    name: str = Field(description='参数名(已剔除 self/ctx)')
    annotation: str = Field(description='类型注解的可读字符串(如 str / ChargePlanItem / int)')
    required: bool = Field(description='是否必填(无默认值)')
    default: str | None = Field(default=None, description='默认值的字符串表示;必填参数为 null')
    json_serializable: bool = Field(
        description='能否直接传 JSON 值(str/int/float/bool/list/dict/Optional)')
    coercible: bool = Field(
        description='可传 dict 由 run_operation 自动 from_dict 反序列化(@dataclass+from_dict 参数)')


class OperationInfoOut(_OutBase):
    """单个可运行 operation 的反射信息(list_operations 返回项)。"""

    op_id: str = Field(
        description='定位标识 <module>.<ClassName>,describe_operation / run_operation 的入参')
    class_name: str = Field(description='类名')
    module: str = Field(description='定义模块的 dotted path')
    params: list[ParamOut] = Field(
        default_factory=list, description='构造参数 schema(已剔除 self/ctx)')


class OperationListOut(_OutBase):
    """可运行 operation 清单(list_operations 返回)。"""

    total: int = Field(
        description='全量可运行 op 数(过滤前);不带 query 或 query 为空时等于 operations 条数')
    operations: list[OperationInfoOut] = Field(
        default_factory=list,
        description='通过三重过滤的可运行 operation 信息列表;带 query 时只含 op_id 命中子串的条目')
    failures: list[str] = Field(
        default_factory=list,
        description='单模块 import 失败记录({module}: {error} 格式);不影响其余结果')

    @classmethod
    def from_backend(cls, result: OperationListQueryResult) -> 'OperationListOut':
        """operation 清单过滤结果 dataclass → MCP 输出模型(嵌套 dict 由 pydantic 递归校验转换)。"""
        return cls(**asdict(result))


class OperationDescOut(_OutBase):
    """单个 operation 的反射描述(describe_operation 单命中)。"""

    op_id: str = Field(
        description='定位标识 <module>.<ClassName>(完整形态;传入类名短名时回填为完整 op_id),'
                    'run_operation 的入参')
    class_name: str = Field(description='类名')
    module: str = Field(description='定义模块的 dotted path')
    description: str | None = Field(
        default=None,
        description='本类用途摘要(op 语义——做什么/起终点画面/副作用/参数含义——的唯一来源;'
                    '优先 class docstring,回退 __init__ docstring,已去 Sphinx 标记);未写为 null')
    params: list[ParamOut] = Field(
        default_factory=list, description='构造参数 schema(已剔除 self/ctx)')
    debuggable: bool = Field(
        description='所有必填参数均可经 run_operation 直接构造(JSON 可序列化或可 from_dict)')


class AmbiguousMatchesOut(_OutBase):
    """类名短名多命中时的候选形态(describe_operation 返回)。"""

    ambiguous: bool = Field(
        description='恒 True:短名命中多个同名类,用完整 op_id 精确指定后重查')
    count: int = Field(description='候选数量')
    matches: list[OperationDescOut] = Field(
        description='各候选的完整描述(op_id 为完整形态;逐条读 description 选目标)')


class FlowNodeOut(_OutBase):
    """节点流转图里的单个节点(describe_operation_flow 返回的 nodes 项)。"""

    cn: str = Field(description='节点名(@operation_node 的 name);边的 from_node / to_node 指它')
    method: str = Field(description='承载该节点的方法名;同名节点靠它区分')
    is_start_node: bool = Field(description='是否显式声明的起点(is_start_node=True)')
    timeout_seconds: float | None = Field(
        default=None, description='节点超时秒数;null = 未单独设置')
    node_max_retry_times: int = Field(description='节点最大重试次数')
    reachable: bool = Field(
        description='从起点是否可达;False = 没有任何边通到它(漏写 node_from 的典型症状)')


class FlowEdgeOut(_OutBase):
    """节点流转图里的单条边(describe_operation_flow 返回的 edges 项)。"""

    from_node: str | None = Field(
        default=None,
        description='边的来源节点名;null = 断名边(node_from 的 from_name 写错,匹配不到任何节点,运行到建图时必报错)')
    to_node: str = Field(description='边的去向节点名(恒存在:取边注解所在方法自己的节点)')
    success: bool = Field(
        description='按节点返回结果分流:True = 节点返回成功时走这条边,False = 返回失败时走')
    status: str | None = Field(
        default=None, description='仅当节点返回这个 status 时才走这条边;null = 不按 status 匹配')
    ignore_status: bool = Field(
        description='是否兜底边:该方向上其余 status 都没匹配上时的落点(带 status 的边恒为 False)')


class FlowDiagnosticOut(_OutBase):
    """节点流转图的一条静态诊断(describe_operation_flow 返回的 diagnostics 项)。"""

    level: Literal['error', 'warn'] = Field(
        description='error = 运行时必报错或图不成立(建图时抛异常);warn = 结构可疑但能跑(节点不可达 / 同方向多条兜底边 / 边挂在非节点方法上)')
    code: str = Field(
        description='诊断码:missing_node 断名边 / duplicate_node_name 节点重名 / multiple_start 多起点 / no_start 无起点 / unreachable_node 节点不可达 / duplicate_fallback_edge 同方向多条兜底边 / edge_on_non_node 边挂在非节点方法上')
    message: str = Field(description='人读说明(带具体节点名 / 方法名)')


class FlowOut(_OutBase):
    """单个 operation 的节点流转图(describe_operation_flow 的单命中返回)。"""

    op_id: str = Field(description='定位标识 <module>.<ClassName>(完整形态,可直接再查)')
    class_name: str = Field(description='类名')
    module: str = Field(description='定义模块的导入路径,如 zzz_od.operation.map_transport')
    start_node: str | None = Field(
        default=None, description='入口节点名;无起点(诊断 error)时 null')
    node_count: int = Field(description='节点总数')
    edge_count: int = Field(description='边总数')
    flow: str = Field(
        description='文本流转图(主形态,线性、不需渲染):按节点分组,节点按从起点出发的执行序排;'
                    '每个节点一行头([起点] / [终点] / [不可达] / 入边两条以上列 ←入: 来源),'
                    '下面缩进列出边 (成功|失败·status=xxx | 兜底·成功|失败)→ 目标;'
                    '断名边挂在去向节点侧,标 ←✗不存在的来源')
    mermaid: str | None = Field(
        default=None, description='mermaid=true 时的 flowchart 源码(渲染交给客户端);默认 null')
    nodes: list[FlowNodeOut] = Field(
        default_factory=list, description='节点明细,顺序同文本图')
    edges: list[FlowEdgeOut] = Field(
        default_factory=list,
        description='边明细,顺序与文本图里列边的顺序一致;断名边(来源为 null)统一排在最后')
    diagnostics: list[FlowDiagnosticOut] = Field(
        default_factory=list, description='静态诊断;出现 error 级时 flow 仍尽力渲染')
    notes: list[str] = Field(
        default_factory=list, description='固定说明(每行一条,随返回带)')

    @classmethod
    def from_backend(cls, result: FlowResult) -> 'FlowOut':
        """operation 节点流转图 dataclass → MCP 输出模型(嵌套 dict 由 pydantic 递归校验转换)。"""
        return cls(**asdict(result))


class AmbiguousCandidatesOut(_OutBase):
    """类名短名多命中时的候选列表(describe_operation_flow 的多命中返回)。"""

    ambiguous: bool = Field(
        description='恒 True:短名命中多个同名类,用完整 op_id 精确指定后重查')
    count: int = Field(description='候选数量')
    candidates: list[str] = Field(
        default_factory=list, description='候选 op_id 列表(排序)')

    @classmethod
    def from_backend(cls, result: FlowAmbiguousResult) -> 'AmbiguousCandidatesOut':
        """短名多命中候选 dataclass → MCP 输出模型(同构 asdict 转换)。"""
        return cls(**asdict(result))


class ApplicationInfoOut(_OutBase):
    """单个可运行应用的信息。"""

    app_id: str = Field(description='应用 ID,运行/配置类工具的定位入参')
    app_name: str = Field(description='应用显示名')
    description: str = Field(
        description='应用描述(扫应用工厂所属模块的 Application 类 docstring 得出);'
                    '未知 app_id、未扫到 App 类或扫到多个歧义时为空串')
    enabled_in_one_dragon: bool = Field(description='是否已在一条龙组启用')
    in_standalone_list: bool = Field(description='是否出现在独立应用列表')
    is_active_standalone: bool = Field(
        description='是否为 GUI「独立应用运行」当前选中项')


class ApplicationListResultOut(_OutBase):
    """应用运行配置概览(list_applications 返回)。"""

    current_instance_idx: int = Field(
        description='当前激活实例的下标(账号下标)：idx N → config/0N 目录'
                    '(idx 1 → config/01 账号01)，不是 config/0<idx+1>；'
                    '改某实例配置前先据此定位目录')
    active_standalone_app_id: str | None = Field(
        default=None, description='GUI「独立应用运行」当前选中的 app_id；无则 null')
    applications: list[ApplicationInfoOut] = Field(
        default_factory=list, description='可运行应用列表及各运行模式状态')

    @classmethod
    def from_backend(cls, result: ApplicationListResult) -> 'ApplicationListResultOut':
        """框架应用列表 dataclass → MCP 输出模型(嵌套 dict 由 pydantic 递归校验转换)。"""
        return cls(**asdict(result))


class PredefinedTeamItemOut(_OutBase):
    """预备编队单项。"""

    idx: int = Field(
        description='配队下标,可作 run_operation(ChoosePredefinedTeam) 的 target_team_idx_list 元素')
    name: str = Field(description='配队名')
    auto_battle: str = Field(description='该队对应的自动战斗脚本名')
    agent_id_list: list[str] = Field(description='队伍角色的 agent_id 列表')
    agent_name_list: list[str] = Field(
        default_factory=list,
        description='队伍角色中文名(与 agent_id_list 一一对应,便于和攻略/资料匹配)')
    weakness_list: list[str] = Field(
        default_factory=list, description='该队弱点(中文;防卫战配置优先,没配取角色伤害属性)')


class PredefinedTeamListResultOut(_OutBase):
    """预备编队列表(get_predefined_teams 返回)。"""

    current_instance_idx: int = Field(
        description='当前激活实例的下标(账号下标)：idx N → config/0N 目录'
                    '(idx 1 → config/01 账号01)，不是 config/0<idx+1>；'
                    '改某实例配置前先据此定位目录')
    teams: list[PredefinedTeamItemOut] = Field(
        default_factory=list, description='当前实例的真实配队(已过滤 TeamConfig 补的占位)')

    @classmethod
    def from_backend(cls, result: PredefinedTeamListResult) -> 'PredefinedTeamListResultOut':
        """框架预备编队列表 dataclass → MCP 输出模型(嵌套 dict 由 pydantic 递归校验转换)。"""
        return cls(**asdict(result))


class ConfigReadOut(_OutBase):
    """配置读取结果(get_config 返回)。"""

    value: object = Field(
        default=None, description='key 查询时为该字段的当前值(key 传 None 时为 null)')
    data: dict | None = Field(
        default=None, description='key=None 时为该 config 全量字段值 dict;key 查询时为 null')


class ConfigSchemaOut(_OutBase):
    """配置结构描述(describe_config 返回;set/add 调用的字段结构依据)。"""

    description: str = Field(description='该 config 的一句话用途说明')
    set_fields: list[dict] = Field(
        description='可改字段清单:每项含 name/type/描述/约束;'
                    'enum 类字段的 options 元素 value 是 set/add 时要传的字符串(非 label)')
    ro_fields: list[str] = Field(
        description='只读字段名(运行态/身份,set 会被拒);与 set_fields 互斥')
    list_fields: list[dict] = Field(
        description='列表字段结构(item 结构 + add 示例);add_config_item/update_config_item 的 '
                    'item_dict 照此构造,其中 enum 展开的 options 同样传 value 非 label')


class ConfigListOut(_OutBase):
    """可改配置清单(list_app_configs 返回)。"""

    configs: list[dict] = Field(
        description='每项含 app_id/description/supported_ops/item_kind/id_kind;'
                    'id_kind 说明 add/delete/update 的项标识字段名;字段级结构再进 describe_config')
