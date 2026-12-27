"""已登录云客户端的入场分支。复用 EnterGame 的截图、重试计数和停止处理。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from one_dragon.base.config.game_account_config import (
    ClientTypeEnum,
    GameAccountConfig,
    GameRegionEnum,
)
from one_dragon.base.config.one_dragon_config import InstanceRun
from one_dragon.base.screen import screen_utils
from zzz_od.hollow_zero.event.hollow_event_utils import check_in_hollow
from zzz_od.operation.compendium.close_compendium import try_close_compendium

if TYPE_CHECKING:
    from one_dragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.operation.back_to_normal_world import BackToNormalWorld
    from zzz_od.operation.enter_game.enter_game import EnterGame

HOME = '云绝区零-首页'
IDLE = '云绝区零-闲置断开'
DAILY_GIFT = '云绝区零-每日登录赠送'
MONTHLY = '打开游戏-月卡到账'
ENTRY_ACTIONS = {
    HOME: '开始游戏',
    IDLE: '退出游戏',
    DAILY_GIFT: '关闭赠送提示',
    MONTHLY: '今日到账',
}
ENTRY_CLICK_INTERVAL = 6  # 给云端转场留出时间，单位为秒
ENTRY_CLICK_LIMIT = 3
WORLD = ('大世界-普通', '大世界-勘域')
IN_GAME_PANELS = (
    '云绝区零-代理人加入队伍',
    '云绝区零-式舆挑战结果',
    '云绝区零-式舆防线准备',
)
ENTRY_SCREENS = [*ENTRY_ACTIONS, *WORLD, '菜单', *IN_GAME_PANELS]
LOGIN_REQUIRED = '请先在云·绝区零客户端完成登录，再重新运行任务'
QUEUE = '云客户端正在排队'


def _entry_screen(ctx, image):
    """大厅按钮可能仍在登录或排队弹窗后面，判断就绪和实际入场使用相同的证据。"""
    page = screen_utils.get_match_screen_name(
        ctx, image, screen_name_list=ENTRY_SCREENS
    )
    if page is not None and page != HOME:
        return page
    matches = ctx.ocr_service.get_ocr_result_list(image=image)
    words = [''.join(m.data.split()) for m in matches]
    text = ''.join(words)
    # “登录成功”、“每日登录赠送”和“登录游戏服务器中”都是正常入场流程。
    if (
        any(s in text for s in ('请先登录', '登录已失效', '登录状态已过期'))
        or ('输入手机号' in text and ('验证码' in text or '输入密码' in text))
        or ('保留登录记录' in text and '请确保设备可信' in text)
        or ('扫码成功' in text and '确认登录' in text)
        or ('登录其他账号' in text and 'miHoYo' in text)
    ):
        return LOGIN_REQUIRED
    if any(s in text for s in ('正在排队', '排队中', '前方排队人数')):
        return QUEUE
    if page == HOME and '登录' in words:
        # 单个按钮不足以断定登录失效，也不点击其背后的大厅入口。
        return None
    if page is None and len(ctx.map_service.area_name_map.keys() & set(words)) >= 3:
        # 地图本身无 id_mark，只有同时看到多个不同区域名称和返回图标才允许返回。
        if screen_utils.find_area(ctx, image, '地图', '左上角返回') == screen_utils.FindAreaResultEnum.TRUE:
            return '地图'
    return page


def _game_screen(ctx, image):
    if (
        screen_utils.find_area(ctx, image, '战斗画面', '按键-普通攻击')
        == screen_utils.FindAreaResultEnum.TRUE
    ):
        return '战斗画面'
    if check_in_hollow(ctx, image):
        return '零号空洞-事件'
    return screen_utils.get_match_screen_name(ctx, image)


def session_screen(ctx, image):
    return _entry_screen(ctx, image) or _game_screen(ctx, image)


def cloud_rotation_error(ctx: ZContext, *, current_is_cloud: bool) -> str | None:
    """按本轮实际计划判断是否涉及切换云账号，覆盖从本地账号开始的混合计划。"""
    cfg = ctx.one_dragon_config
    if cfg.instance_run != InstanceRun.ALL.value.value:
        return None
    active = cfg.current_active_instance
    for instance in cfg.instance_list_in_od:
        if active is not None and instance.idx == active.idx:
            continue
        if current_is_cloud or GameAccountConfig(instance.idx).client_type == ClientTypeEnum.CLOUD.value.value:
            return '云客户端仅支持当前已登录账号，请关闭多账号轮换'
    return None


class CloudClientWindow(Protocol):
    """由云客户端驱动实现。截图、游戏键鼠沿用项目已有控制器。"""

    def open(self) -> None:
        """打开已配置的云客户端。"""
        ...

    def recover_entry_focus(self) -> bool:
        """无画面时尝试找回已打开的游戏窗口，确实恢复焦点才返回 True。"""
        ...


class CloudGameSession:
    """国服云客户端的拉起、单账号约束、入场和返回操作。"""

    account_switch_error = '云客户端仅支持当前已登录账号'

    def __init__(self, ctx: ZContext, window: CloudClientWindow):
        self.ctx = ctx
        self.window = window
        self._ready_app: str | None = None
        self._entry_clicks = 0
        self._next_entry_click = 0.0

    @property
    def _app(self) -> str:
        # 独立操作没有 app_id。进入下一个应用时重新识别，同一应用的嵌套节点共用确认结果。
        return self.ctx.run_context.current_app_id or ''

    def prepare_run(self) -> None:
        """每轮任务先核对当前实例，再从新画面确认入场。"""
        self._ready_app = None
        self.validate_account()

    def is_ready(self) -> bool:
        """调用方已确认窗口存在；大厅和未知遮挡仍须经过入场操作。"""
        if self._ready_app == self._app:
            return True
        self._ready_app = None
        frame = self.ctx.controller.get_screenshot()
        if frame is None:
            return False
        page = session_screen(self.ctx, frame)
        if not page or page in ENTRY_ACTIONS or page in ('打开游戏', LOGIN_REQUIRED, QUEUE):
            return False
        self._ready_app = self._app
        return True

    def open(self) -> None:
        self._ready_app = None
        self.window.open()

    def validate_account(self) -> None:
        if self.ctx.game_account_config.game_region != GameRegionEnum.CN.value.value:
            raise RuntimeError('云客户端仅支持国服，请在账户管理中选择国服')
        if self.ctx.one_dragon_config.current_instance_force_login:
            raise RuntimeError('云客户端使用当前登录账号，请关闭强制重新登录')
        error = cloud_rotation_error(self.ctx, current_is_cloud=True)
        if error:
            raise RuntimeError(error)

    def recover_to_world(self, op: BackToNormalWorld, screen: str | None) -> OperationRoundResult | None:
        if screen != '迷失之地-战斗失败':
            return None
        result = op.round_by_find_and_click_area(op.last_screenshot, screen, '按钮-撤退')
        return op.round_retry(result.status, wait=1)

    def enter(self, op: EnterGame) -> OperationRoundResult:
        """点击已识别的会话入口，进入后由大世界标志确认完成。"""
        self._ready_app = None
        if op.force_login:
            return op.round_fail('请使用云客户端当前已登录账号')
        if op.operation_usage_time > 300:
            return op.round_fail('云游戏入场超时，请检查排队、网络或登录提示')
        if op.last_screenshot is None:
            if self.window.recover_entry_focus():
                return op.round_retry('切回云客户端，等待窗口画面', wait=1)
            return op.round_retry('云游戏窗口不可见或没有有效画面', wait=1)
        previous = op.ctx.screen_loader.current_screen_name
        current = _entry_screen(op.ctx, op.last_screenshot)
        if current == LOGIN_REQUIRED:
            return op.round_fail(LOGIN_REQUIRED)
        if current == QUEUE:
            return op.round_wait(QUEUE, wait=2)
        if current != previous:
            # 入场的多个画面共用一个节点，只有当前画面的成功点击才能阻止重复操作。
            op.node_clicked = False
        op.ctx.screen_loader.update_current_screen_name(current)
        if current in WORLD or current in IN_GAME_PANELS:
            self._ready_app = self._app
            return op.round_success(current)
        if current in ENTRY_ACTIONS:
            # 系统接收点击不代表云端已响应。相同画面限次补点，仍未切换则交给节点重试上限。
            if not op.node_clicked:
                self._entry_clicks = 0
            elif self._entry_clicks >= ENTRY_CLICK_LIMIT or op.operation_usage_time < self._next_entry_click:
                return op.round_retry('等待云客户端切换画面', wait=1)
            result = op.round_by_find_and_click_area(
                screen_name=current, area_name=ENTRY_ACTIONS[current]
            )
            if not result.is_success:
                return result
            self._entry_clicks += 1
            self._next_entry_click = op.operation_usage_time + ENTRY_CLICK_INTERVAL
            # 去向以新的截图为准。保留刚操作的来源画面，防止转场期间二次点击。
            op.ctx.screen_loader.update_current_screen_name(current)
            if current in (HOME, IDLE):
                op.after_first_enter_click = current == HOME
            return op.round_wait(ENTRY_ACTIONS[current], wait=2)

        # 复用标题页的状态识别，不走本地客户端的登出、换号和凭据输入节点。
        status, matches = op.check_enter_click_status_text(
            op.last_screenshot, include_enter_click=True
        )
        if status == '点击进入游戏':
            # 本地登录表单的“进入游戏”也会命中标题的模糊匹配，云端只点击完整的标题提示。
            if not any(status in ''.join(m.data.split()) for m in matches):
                return op.round_retry('等待确认云游戏标题画面', wait=2)
            result = op.round_by_find_and_click_area(
                screen_name='打开游戏', area_name=status
            )
            if not result.is_success:
                return result
            op.after_first_enter_click = True
            return op.round_wait('等待进入大世界', wait=3)
        if status:
            return op.round_wait(status, wait=2)
        # 已经在游戏内时，先识别手册的多个标签或当前页面的返回按钮。
        if current == '菜单' or not op.after_first_enter_click:
            page = current or _game_screen(op.ctx, op.last_screenshot)
            if page in ('战斗画面', '零号空洞-事件'):
                self._ready_app = self._app
                return op.round_success(page)
            if page and page != '打开游戏' and page not in ENTRY_ACTIONS:
                for name in ('按钮-返回', '返回', '左上角返回'):
                    area = op.ctx.screen_loader.get_area(page, name)
                    if area and area.can_match:
                        result = op.round_by_find_and_click_area(
                            screen_name=page, area_name=name
                        )
                        return (
                            op.round_wait('等待返回大世界', wait=1)
                            if result.is_success
                            else result
                        )
                result = op.round_by_find_and_click_area(
                    screen_name='画面-通用', area_name='返回'
                )
                if result.is_success:
                    return op.round_wait('等待返回大世界', wait=1)
            result = try_close_compendium(op, op.last_screenshot)
            if result is not None:
                return (
                    op.round_wait('关闭快捷手册', wait=1) if result.is_success else result
                )
        return op.round_retry('等待云游戏画面，遇到登录、付费或确认提示请手动处理', wait=2)
