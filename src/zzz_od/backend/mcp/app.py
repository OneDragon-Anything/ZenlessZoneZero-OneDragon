"""MCP 适配器：把 ``ZzzBackendContext`` 以 MCP tool 的形式对外暴露。

本模块在后端 game 切片（``ZzzBackendContext``）之上架设一层传输适配：
- ``create_mcp_server`` 创建一个 ``MCPServer`` 实例，并通过闭包将 backend 注入到
  工具函数中，使工具调用最终落到 backend 的 game 切片方法上。
- 工具返回值尽量保持「可直接读」的字符串或传输无关结构，便于上层（CLI/Agent）消费。

注意：
    - 同步工具（check/capture/analyze）直接调用 backend 的同步方法；
    - ``open_game`` 为异步长耗时操作，基于 ``backend.start_run`` 适配，
      ``block=True`` 阻塞到完成、``block=False`` 立刻返回。
    - 运行类 tool 工厂（``make_open_game`` 等）为模块级函数，
      只调 backend 公开方法，不戳 run_slot 私有，便于独立测试。

tool 写法（annotations / Field / 返回 / docstring）遵循
od-dev-write-backend skill（公共仓 OneDragon-Skills）。
"""

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from one_dragon.utils.log_utils import log
from zzz_od.backend.backend_context import ZzzBackendContext, _save_screenshot
from zzz_od.backend.mcp.config_app import (
    make_add_config_item,
    make_delete_config_item,
    make_describe_config,
    make_get_config,
    make_list_app_configs,
    make_set_config,
    make_update_config_item,
)
from zzz_od.backend.mcp.mys_tools import register_mys_tools
from zzz_od.backend.mcp.prompts import (
    register_prompt_tools,
    register_prompts,
    render_instructions,
)
from zzz_od.backend.mcp.service_app import (
    make_describe_operation,
    make_describe_operation_flow,
    make_get_predefined_teams,
    make_list_applications,
    make_list_operations,
    make_run_one_dragon,
    make_run_operation,
    make_run_standalone_app,
)
from zzz_od.backend.schemas import (
    AnalyzeScreenOut,
    AreaMutationOut,
    GotoScreenOut,
    InputTextOut,
    RunFinishOut,
    RunFinishResult,
    RunStartOut,
    RunStartResult,
    RunStatusOut,
    RunStopOut,
    ScreenCreateOut,
    ScreenDeleteOut,
    ScreenDetailOut,
    ScreenNamesOut,
    WindowStatusOut,
)

if TYPE_CHECKING:
    from one_dragon.base.operation.operation_base import OperationResult


def make_open_game(backend: ZzzBackendContext) -> Callable:
    """构造 ``open_game`` tool(模块级,便于独立测试)。

    enter=True(默认)跑 ``OpenAndEnterGame``(打开+自动登录,到大世界);
    enter=False 跑 ``OpenGame``(打开+等窗口就绪,停在打开游戏 ready 态,不登录)。
    """
    async def open_game(
        enter: Annotated[bool, Field(description="True=打开+自动登录到大世界;False=只打开停在 ready 态不登录")] = True,
        block: Annotated[bool, Field(description="True=阻塞到完成;False=立刻返回,用 get_run_status 查进度")] = True,
    ) -> RunStartOut | RunFinishOut:
        """打开游戏(可选自动登录)。长耗时,需交互式桌面。操作类(会启动游戏进程,可能登录)。

        enter=False 只打开 + 等窗口就绪,停在「打开游戏」ready 态(不登录),
        供调用方分步驱动登录流程。
        单跑道:已有运行时受理被拒(RunStartRefusedError,可先 stop_run 再重试)。
        """
        from zzz_od.operation.enter_game.open_and_enter_game import OpenAndEnterGame
        from zzz_od.operation.enter_game.open_game import OpenGame
        op_factory = (lambda ctx: OpenGame(ctx)) if not enter else (lambda ctx: OpenAndEnterGame(ctx))
        ok, future = backend.start_run('mcp', op_factory)
        if not ok:
            raise backend.run_refusal_error('先 get_run_status 查状态,或 stop_run 停止')
        if not block:
            st = backend.query_status()
            return RunStartOut.from_backend(RunStartResult(app=st.app, started_at=st.started_at))
        result: OperationResult = await asyncio.wrap_future(future)  # 中断 cancel 的是 await,底层 _run 继续
        if enter:
            status = '成功打开并进入绝区零游戏' if result.success else f'打开游戏失败: {result.status}'
        else:
            status = '成功打开游戏(未登录)' if result.success else f'打开游戏失败: {result.status}'
        return RunFinishOut.from_backend(RunFinishResult(success=result.success, status=status))
    return open_game


def make_get_run_status(backend: ZzzBackendContext) -> Callable[[], RunStatusOut]:
    """构造 ``get_run_status`` tool(模块级,便于独立测试)。"""
    def get_run_status() -> RunStatusOut:
        """查当前/最近一次运行状态(运行中返当前 app/节点/耗时/重试,终态返结果/失败定位)。
        观察类(只读,无副作用)。停止运行用 ``stop_run``。
        """
        return RunStatusOut.from_backend(backend.query_status())
    return get_run_status


def make_stop_run(backend: ZzzBackendContext) -> Callable[[], RunStopOut]:
    """构造 ``stop_run`` tool(模块级,便于独立测试)。"""
    def stop_run() -> RunStopOut:
        """发出停止信号,operation 在当前节点完成后退出(非强杀)。操作类。

        返回只表「信号已发」非已结束——过渡期 get_run_status 仍显示 running,
        以其离开 running 为准。stopped=False = 当前无运行(幂等结果,非错误)。
        """
        return RunStopOut.from_backend(backend.stop())
    return stop_run


def create_mcp_server(backend: ZzzBackendContext, name: str = "zzz_od") -> MCPServer:
    """创建 MCP 服务器并注册 game 工具与 prompt。

    通过闭包将 ``backend`` 注入到各工具函数中，使工具调用最终落到 backend 的
    game 切片方法（``check_window``/``capture``/``analyze``）；运行类操作
    （``open_game``/``get_run_status``/``stop_run``）经模块级工厂
    构造后用 ``mcp.tool()(...)`` 注册。

    Args:
        backend: 已就绪的 ``ZzzBackendContext``，提供 game 切片能力。
        name: MCP 服务器名称，默认 ``zzz_od``。

    Returns:
        注册好工具的 ``MCPServer`` 实例。
    """
    mcp = MCPServer(name, instructions=render_instructions())

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="检查游戏窗口"))
    def check_game_window() -> WindowStatusOut:
        """检查绝区零游戏窗口状态。观察类(只读,不改任何状态)。

        判断游戏是否在跑/窗口是否存在,看 is_win_valid——勿据 win_title 判断。
        """
        return WindowStatusOut.from_backend(backend.check_window())

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="捕获游戏截图"))
    def capture_game_screen() -> str:
        """捕获游戏画面并保存截图，返回截图绝对路径。观察类(只读,不改游戏状态)，需游戏窗口就绪。

        只截图不分析用本 tool;需 OCR / 画面匹配用 ``analyze_screen``。
        """
        image = backend.capture()
        path = _save_screenshot(image)
        log.info(f"截图已保存到: {path}")
        return path

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="分析游戏画面"))
    def analyze_screen(
        screenshot: Annotated[str | None, Field(description="截图来源:None=实时截当前画面(需游戏在线);传路径=读该图(无需游戏在线);纯名字=读 .debug/images/<名字>.png")] = None,
        save_image: Annotated[bool, Field(description="仅实时模式:把本次已截的画面落盘并回传 screenshot_path 供视觉模型读图(省掉另调 capture_game_screen);离线模式忽略")] = False,
    ) -> AnalyzeScreenOut:
        """基于已建档的画面信息(screen_info),通过 OCR 和图像算法识别游戏画面的内容。观察类(只读,不改游戏状态)。

        - 建档区域(areas)的命中内容是确认过的游戏语义,可作操作依据,相信其语义说明;
        - ocr_texts 是未归类的裸文字,只提供坐标不提供结论;
        - 未建档、或传统算法不便识别的内容不在返回内,因此识别内容不代表画面的全部,
          完整理解画面仍需视觉模型读图(实时模式开 save_image 才回传 ``screenshot_path``);
        - 返回坐标是精准坐标,相信本方法坐标而不是视觉模型读图的目测坐标。

        省略 screenshot = 实时截当前画面(需游戏在线);传截图 = 离线解析该图,无需游戏
        在线,用于离线校验 / 反哺 screen_info。只需截图不分析用 ``capture_game_screen``。
        """
        return AnalyzeScreenOut.from_backend(backend.analyze(screenshot, save_image))

    @mcp.tool(annotations=ToolAnnotations(title="增改画面区域"))  # 操作类:改 screen_info(写 yml + reload)
    def upsert_screen_area(
        screen_name: str,
        area_name: str,
        pc_rect: Annotated[list[int], Field(description="area 矩形 [x1,y1,x2,y2],1080p 游戏坐标;模板 bbox 建议每边 +10px")],
        area_type: Annotated[
            Literal['none', 'text', 'template'] | None,
            Field(description="区域类型；None 表示按本次传入的文本与模板推断(有文本 = text,有模板 = template,都没有 = none),不沿用该区域既有的类型;显式值优先于推断,与 text / template_id 矛盾时报错"),
        ] = None,
        text: str = '',
        lcs_percent: float = 0.5,
        color_range: list[list[int]] | None = None,
        template_sub_dir: str = '',
        template_id: str = '',
        template_match_threshold: float = 0.7,
        goto_list: list[str] | None = None,
        id_mark: bool = False,
        gamepad_key: str | None = None,
    ) -> AreaMutationOut:
        """按 area_name 在指定 screen 插入或更新一个 area(写 yml + reload,下次 analyze_screen 即生效)。
        操作类(改画面建档,不碰游戏运行时),无需游戏在线。

        area_name 已存在则整体更新,不存在则追加。整体更新不读旧区域的任何字段:本次没传的字段回到缺省值
        (文本 / 模板 / goto_list 清空、id_mark 变 False、颜色过滤 / 手柄键变 None、区域类型重新推断等),
        不会沿用旧值;改既有区域前先用 get_screen_detail 读回它的全部字段,不动的字段原样带回。
        area_type 支持 none、text、template；
        text 可不填写固定目标，用作动态 OCR 范围，color_range 仅用于文本识别前的颜色过滤。
        pc_alt 是画面级属性(create_screen 设置),area 不单设。
        校验:screen 存在、area_name 非空、pc_rect 合法、
        area_type 与 text / template_id 矛盾时报错(如 none 带 text——字段按类型落盘,矛盾组合的字段会丢)、
        模板引用存在(template_id 非空时)、
        id_mark 只能用于可自行匹配的文本或模板区域、goto_list 目标画面存在。
        """
        return AreaMutationOut.from_backend(backend.upsert_screen_area(
            screen_name=screen_name,
            area_name=area_name,
            pc_rect=pc_rect,
            text=text,
            lcs_percent=lcs_percent,
            template_sub_dir=template_sub_dir,
            template_id=template_id,
            template_match_threshold=template_match_threshold,
            color_range=color_range,
            goto_list=goto_list,
            id_mark=id_mark,
            gamepad_key=gamepad_key,
            area_type=area_type,
        ))

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True, title="删除画面区域"))  # 操作类+不可逆:删 screen_info area
    def delete_screen_area(screen_name: str, area_name: str) -> AreaMutationOut:
        """按 area_name 删除指定 screen 的一个 area(写 yml + reload)。操作类,不可逆。

        screen_name + area_name 定位;area 不存在则报错(ScreenInfoError)。
        写回 yml 并 reload,下次 analyze_screen 即生效。
        """
        return AreaMutationOut.from_backend(backend.delete_screen_area(screen_name, area_name))

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True, title="删除画面"))  # 操作类+不可逆:删整个 screen_info
    def delete_screen(
        screen_name: Annotated[str, Field(description="要删除的画面名,与画面建档的 screen_name 完全一致(中文);全量名单用 list_screen_names 查")],
    ) -> ScreenDeleteOut:
        """删除整个画面(含全部 area;删分档 yml + 重写合并缓存 + reload)。操作类(改画面建档),不可逆,无需游戏在线。

        被其他画面的跳转边(goto_list)指向时会拒绝并列出引用方(画面名.区域名):留着坏边,那些画面往后做
        画面识别会直接报错。处置:先用 get_screen_detail 读回这些 area 的全部字段,再用 upsert_screen_area
        整体改写它们的 goto_list,改完再来删除;
        删之前可用 get_screen_detail 看清将删除的全部区域。
        只删画面档本身:不动区域引用的模板图片,也不检查代码里对该画面名的引用,需要时自行清理。
        拿不准 server 内存里的画面表与磁盘是否一致时(例如刚在 GUI 画面管理页改过档),先重启 server 再删
        (本工具按 server 内存里的画面表判断引用方、重写合并缓存)。
        只想删画面里的一个区域用 ``delete_screen_area``。
        """
        return ScreenDeleteOut.from_backend(backend.delete_screen(screen_name))

    @mcp.tool(annotations=ToolAnnotations(title="新建画面"))  # 操作类:建新 screen_info(写 yml + reload)
    def create_screen(
        screen_id: Annotated[str, Field(description="画面 ID,英文 snake_case(只允许英文、数字、下划线,且以英文或数字开头),作 yml 文件名")],
        screen_name: Annotated[str, Field(description="画面名(中文),作 analyze_screen / goto_screen 的匹配键,须唯一")],
        app_id: Annotated[str | None, Field(description="所属应用 id(与画面所属应用的 APP_ID 一致,如 lost_void);留空 = 全局画面,任何运行期都参与画面匹配,导航骨架类画面留空;填应用 id = 局部画面,在自带局部画面的应用运行时只在该应用下参与匹配(没有应用运行 / 运行中的应用自己没有局部画面 / 没有任何全局画面时照常参与),只属于单一玩法的画面填;建后不可改,填错只能用 delete_screen 删除后重建")] = None,
        pc_alt: Annotated[bool, Field(description="本画面 PC 端点击是否需按住 Alt 解锁光标；锁光标的画面(如大世界类画面)填 True，其余填 False")] = False,
    ) -> ScreenCreateOut:
        """创建一个新画面(空 area_list;写 yml + reload)。操作类(改画面建档),无需游戏在线。

        创建后用 ``upsert_screen_area`` 加 area。MCP 侧没有修改画面级属性的工具。
        """
        return ScreenCreateOut.from_backend(backend.create_screen(screen_id, screen_name, app_id, pc_alt))

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="列出画面名"))
    def list_screen_names() -> ScreenNamesOut:
        """列出全部画面名(排序全量)。观察类(只读,不改任何状态),无需游戏在线。

        供 ``goto_screen`` 选导航目标与填 goto_list 时查全量。
        """
        return ScreenNamesOut(screen_names=backend.list_screen_names())

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="读取画面档全集"))
    def get_screen_detail(
        screen_name: Annotated[str, Field(description="画面名,与画面建档的 screen_name 完全一致(中文);全量名单用 list_screen_names 查")],
    ) -> ScreenDetailOut:
        """读取单个画面档全集:画面级属性 + 全部 area(含 goto_list)+ 路由图可达画面。观察类(只读,不改任何状态),无需游戏在线。

        analyze_screen 只回当前帧命中的区域;本工具回建档全集——核对画面建档、查「从这里能 goto 到哪」、
        看候选画面的 id_mark 配置用。
        """
        return ScreenDetailOut.from_backend(backend.get_screen_detail(screen_name))

    @mcp.tool(annotations=ToolAnnotations(title="按路由导航画面"))  # 操作类:实际点击游戏
    def goto_screen(
        target_screen_name: Annotated[str, Field(description="目标画面名，与画面建档的 screen_name 完全一致(中文)；全量名单用 list_screen_names 查")],
        max_steps: Annotated[int, Field(description="最多点击次数(防路由环 / 坏边打转)", ge=1, le=30)] = 10,
    ) -> GotoScreenOut:
        """沿画面建档的路由边自动导航到目标画面。操作类(会实际点击游戏),需游戏窗口就绪。

        路由取决于画面档 goto_list 的建档完整度:报「无路径」= 两画面间的跳转边未建档,
        补 area 的 goto_list 而非硬试坐标。目标画面没有可匹配的 id_mark 时不做点击,
        直接报错并指引先补 id_mark。每步点击后等转场再识别下一画面。
        跳转边如实记录(含不可逆 / 消耗类出口),本工具不做安全过滤,路径安全由调用方负责。
        一条龙 / 应用运行中勿调用:本工具不走运行槽、连点可达 max_steps 次,会与运行互相
        抢点击 / 截图(与 ``click_game`` 手动族同口径)。导航进行中不要调用写档工具
        (``create_screen`` / ``upsert_screen_area`` / ``delete_screen_area`` / ``delete_screen``):写档后的画面
        重载会重建路由表,导航循环可能读到重载中的数据、误报「无路径」。

        多跳导航用本 tool;单步点击用 ``click_game``。
        """
        return GotoScreenOut.from_backend(backend.goto_screen(target_screen_name, max_steps))

    @mcp.tool(annotations=ToolAnnotations(destructive_hint=True, title="关闭游戏"))  # 操作类+破坏性:关游戏
    def close_game() -> str:
        """关闭游戏窗口(发关闭信号,秒级)。操作类,破坏性(游戏会被关闭)。

        返回只表「信号已发」非已关闭——用 check_game_window 验证是否真关。
        """
        return backend.close_game()

    @mcp.tool(annotations=ToolAnnotations(title="点击游戏坐标"))  # 操作类:操作游戏点击(非破坏)
    def click_game(
        x: float, y: float,
        press_time: Annotated[float, Field(description="按住时长(秒);默认 0.1(游戏识别下限,0=极短按可能无效)")] = 0.1,
        pc_alt: Annotated[bool, Field(description="点击前是否按住 Alt 解锁光标;大世界等 pc_alt=true 画面必需,其余 False")] = False,
    ) -> bool:
        """点击游戏窗口内坐标(1080p 游戏空间;点建档区域取其 pc_rect 中心)。操作类(会控制游戏),需游戏窗口就绪。

        鼠标点击用本 tool;键盘按键用 ``key_tap``;鼠标拖拽用 ``drag``。

        坐标经控制器缩放到真实屏幕;不在窗口内则不点击(返回 False,正常结果非错误)。

        pc_alt=True 时点击前先按住 Alt 解锁光标 —— 大世界等 pc_alt=true 画面必需
        (绝区零锁光标,不按 Alt 点击落空)。判断依据:目标画面对应 screen_info
        的 ``pc_alt`` 字段;框架内部点击(跑 application)会自动带,经 MCP 手动点击
        pc_alt 画面时需显式传 True。其余画面保持 False。

        ⚠️ 操作后建议 sleep:底层 click 无内置等待,点 UI 常触发画面切换(菜单/弹窗/
        进画面),连续操作或 ``capture_game_screen`` 前建议 sleep ~1s 等动画(否则截过渡帧)。
        """
        return backend.click_game(x, y, press_time, pc_alt)

    @mcp.tool(annotations=ToolAnnotations(title="键盘按键"))  # 操作类:键盘输入(非破坏)
    def key_tap(
        key: Annotated[str, Field(description="框架键名:w/a/s/d 移动、f 交互、esc、space 等(沿用框架 btn_controller 约定)")],
        press_time: Annotated[float, Field(description="按住时长(秒);0=短按 tap,>0=长按(如移动长按 1-2s)")] = 0.0,
    ) -> str:
        """向游戏发送键盘按键(短按/长按),返回确认文案。操作类(会控制游戏),需游戏窗口就绪。

        键盘按键用本 tool;鼠标点击用 ``click_game``;拖拽用 ``drag``。

        ⚠️ 底层无内置等待,操作后按需 sleep:移动 wasd ~1s 等角色到位(否则随后的交互
        ``f`` 可能失效)、交互 ``f`` ~1-2s 进场景/对话、``esc`` ~0.5s 开关菜单。
        """
        return backend.key_tap(key, press_time)

    @mcp.tool(annotations=ToolAnnotations(title="鼠标拖拽"))  # 操作类:鼠标拖拽(非破坏)
    def drag(
        x1: float, y1: float, x2: float, y2: float,
        duration: Annotated[float, Field(description="拖拽耗时(秒),默认 1.0")] = 1.0,
    ) -> str:
        """鼠标按住拖拽((x1,y1)→(x2,y2),1080p 游戏空间,坐标系同 screen_info 的 pc_rect),返回确认文案。
        操作类(会控制游戏),需游戏窗口就绪。

        鼠标拖拽用本 tool;点击用 ``click_game``;按键用 ``key_tap``。列表滚动/翻页用
        拖拽实现,手指移动方向决定滚动方向(触摸语义:手指上滑=列表向深处翻页)。

        覆盖刮刮卡刮开、八卦收集来回拖、咖啡拖动等。

        ⚠️ 底层无内置等待:拖后画面变化(刮/滚),连续操作或截图前建议 sleep ~0.5s。
        """
        return backend.drag(x1, y1, x2, y2, duration)

    @mcp.tool(annotations=ToolAnnotations(title="输入文本"))  # 操作类:文本输入(非破坏)
    def input_text(
        text: Annotated[str, Field(description="要输入的文本(账号/密码/兑换码等)")],
        use_clipboard: Annotated[bool | None, Field(description="None=跟随 game_config.type_input_way;True=强制剪贴板;False=强制逐键")] = None,
    ) -> InputTextOut:
        """向当前焦点输入框输入文本(账号/密码等)。操作类(会控制游戏),需游戏窗口就绪。

        需先用 click_game 点击输入框聚焦。
        """
        return InputTextOut.from_backend(backend.input_text(text, use_clipboard))

    # 运行类 / 查询类工厂 tool:annotations(含 title)在注册时传(函数定义在 service_app.py)
    mcp.tool(annotations=ToolAnnotations(title="打开游戏"))(make_open_game(backend))
    mcp.tool(annotations=ToolAnnotations(title="运行一条龙"))(make_run_one_dragon(backend))
    mcp.tool(annotations=ToolAnnotations(title="运行独立应用"))(make_run_standalone_app(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="列出可运行应用"))(make_list_applications(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="读取预备编队列表"))(make_get_predefined_teams(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="查询运行状态"))(make_get_run_status(backend))
    mcp.tool(annotations=ToolAnnotations(title="停止运行"))(make_stop_run(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="列出可运行 operation"))(make_list_operations(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="查看 operation 参数"))(make_describe_operation(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="查看 operation 节点流转"))(make_describe_operation_flow(backend))
    mcp.tool(annotations=ToolAnnotations(title="运行 operation"))(make_run_operation(backend))
    mcp.tool(annotations=ToolAnnotations(title="增改配置列表项"))(make_add_config_item(backend))
    mcp.tool(annotations=ToolAnnotations(destructive_hint=True, title="删除配置列表项"))(make_delete_config_item(backend))
    mcp.tool(annotations=ToolAnnotations(title="原位更新配置列表项"))(make_update_config_item(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="读取配置"))(make_get_config(backend))
    mcp.tool(annotations=ToolAnnotations(title="修改配置字段"))(make_set_config(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="描述配置结构"))(make_describe_config(backend))
    mcp.tool(annotations=ToolAnnotations(read_only_hint=True, title="列出可改配置"))(make_list_app_configs(backend))
    register_mys_tools(mcp, backend)
    register_prompts(mcp)
    register_prompt_tools(mcp)

    return mcp
