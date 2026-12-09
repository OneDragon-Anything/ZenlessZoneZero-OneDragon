from cv2.typing import MatLike

from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult, OperationRoundResultEnum
from one_dragon.utils import str_utils
from one_dragon.utils.i18_utils import gt
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.agent import AgentEnum
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.hollow_exit_by_menu import HollowExitByMenu
from zzz_od.operation.map_transport import MapTransport
from zzz_od.operation.zzz_operation import ZOperation


class BackToNormalWorld(ZOperation):

    def __init__(self, ctx: ZContext, ensure_normal_world: bool = False, allow_battle: bool = False,
                 timeout_seconds: float = -1):
        """
        需要保证在任何情况下调用，都能返回大世界，让后续的应用可执行

        Args:
            ctx (ZContext): 上下文
            ensure_normal_world (bool): 是否回到普通大世界
            allow_battle (bool): 是否允许在战斗状态直接返回成功（锄大地传送后用，让调用方处理战斗）。
                启用时调用方必须处理返回的 status='大世界-战斗'，否则角色将卡在战斗画面。
            timeout_seconds (float): 操作超时时间（秒），默认-1不超时。
                本指令内部有 WAIT 分支不受重试上限约束，作为嵌套指令同步执行时
                会占用调用方的一轮，调用方应设置超时避免被拖住。
        """
        ZOperation.__init__(self, ctx, op_name=gt('返回大世界'), timeout_seconds=timeout_seconds)

        self.ensure_normal_world: bool = ensure_normal_world  # 是否回到普通大世界
        self.allow_battle: bool = allow_battle  # 是否允许战斗状态直接返回
        self.handle_init()

    def handle_init(self) -> None:
        self.last_dialog_idx: int = -1  # 上次选择的对话选项下标
        self.click_exit_battle: bool = False  # 是否点击了退出战斗
        self.prefer_dialog_confirm: bool = False  # 第一次优先取消，后续确认/取消轮流点击
        self.clicked_leave_challenge_result: bool = False  # 是否已点过挑战结果页的「暂离」
        self.leave_confirm_wait_rounds: int = 0  # 点过暂离后等待确认框的轮数

    @node_from(from_name='打开地图', success=False)
    @node_from(from_name='执行传送')
    @node_from(from_name='执行传送', success=False)
    @node_from(from_name='确认脱离卡死', success=False)
    @operation_node(name='画面识别', is_start_node=True, node_max_retry_times=60)
    def check_screen_and_run(self) -> OperationRoundResult:
        """
        识别游戏画面
        :return:
        """
        screen_name_list = ['大世界-普通', '大世界-勘域']
        current_screen = self.check_and_update_current_screen()
        if current_screen in screen_name_list:
            if current_screen == '大世界-勘域':
                already_transport = self.previous_node.name == '执行传送' and self.previous_node.is_success
                if self.ensure_normal_world and not already_transport:
                    return self.round_success('传送到录像店')

            return self.round_success(status=current_screen)

        result = self.round_by_goto_screen(screen=self.last_screenshot, screen_name='大世界-普通', retry_wait=None)
        if result.is_success:
            return self.round_success(result.status)

        if (not result.is_fail  # fail是没有路径可以到达
                and self.ctx.screen_loader.current_screen_name is not None):
            return self.round_wait(result.status, wait=1)

        mini_map = self.ctx.world_patrol_service.cut_mini_map(self.last_screenshot)
        if mini_map.play_mask_found:
            return self.round_success(status='发现地图')

        # 核对完整入口词，避免把“迷宫诡域”的单个“域”当作返回入口。
        area = self.ctx.screen_loader.get_area('画面-通用', '左上角-区域')
        if area is not None:
            labels = {gt(word, 'game') for word in ('街区', '勘域', '区域')}
            matches = self.ctx.ocr_service.get_ocr_result_list(
                image=self.last_screenshot, rect=area.rect,
            )
            for match in matches:
                if str_utils.remove_whitespace(match.data) in labels:
                    if self.ctx.controller.click(match.center, pc_alt=area.pc_alt):
                        return self.round_retry('左上角-区域', wait=1)

        # 战斗菜单-退出战斗（完全通用，包括但不限于危局强袭战！）
        result = self.round_by_find_and_click_area(self.last_screenshot, '战斗-菜单', '按钮-退出战斗')
        if result.is_success:
            self.click_exit_battle = True
            return self.round_retry(result.status, wait=1)
        if self.click_exit_battle:  # 必须置前，因为会被通用的"取消"误判
            result = self.round_by_find_and_click_area(self.last_screenshot, '战斗-菜单', '按钮-退出战斗-确认')
            if result.is_success:
                return self.round_retry(result.status, wait=1)
        self.click_exit_battle = False

        # 战斗菜单-脱离卡死（大世界-勘域不慎进入战斗状态时使用）
        result = self.round_by_find_and_click_area(self.last_screenshot, '战斗-菜单', '按钮-脱离卡死')
        if result.is_success:
            return self.round_success('脱离卡死', wait=1)

        # 挑战结果结算页（迷失之地等）：页面没有通用返回按钮 只能点画面内的按钮
        # 该页按钮分阶段出现 ①奖励展示态无按钮 ②确定态出现「暂离」「确定」 ③完成态出现「完成」
        # 返回大世界要点「暂离」 点「确定」只会进入下一层 所以这里不点确定
        # 点「暂离」后游戏会弹「是否确认暂停空洞探索，返回街区？」确认框 必须再点一次「确认」页面才会动
        # 不处理会落到下面的兜底 反复点左上角空白区域 页面一直退不出去
        # 标题会被暂停遮罩压暗 光靠标题当锚点会漏判 见 _is_challenge_result_page
        is_challenge_result = self._is_challenge_result_page(self.last_screenshot)
        if is_challenge_result:
            if self.clicked_leave_challenge_result:
                # 暂离确认框和普通对话框同一套版式 复用大世界的「对话框确认」
                # 实测该区域在结算页本身是空的 不会误点
                click_result = self.round_by_find_and_click_area(
                    self.last_screenshot, '大世界', '对话框确认', success_wait=1, retry_wait=0.5,
                )
                if click_result.is_success:
                    return self.round_retry('确认暂离', wait=1)

                self.leave_confirm_wait_rounds += 1
                if self.leave_confirm_wait_rounds >= 5:
                    # 等了几轮都没有确认框 说明上一次「暂离」没点中 重置状态重新点
                    self.clicked_leave_challenge_result = False
                    self.leave_confirm_wait_rounds = 0
                # 用 RETRY 而不是 WAIT: WAIT 会把 node_retry_times 清零 确认框一直不出时会无限等
                return self.round_retry('等待暂离确认框', wait=0.3)

            click_result = self.round_by_find_and_click_area(
                self.last_screenshot, '迷失之地-挑战结果', '按钮-暂离',
                success_wait=1, retry_wait=0.5,
            )
            if click_result.is_success:
                # 点完暂离页面不会立刻消失 下一轮先处理弹出的确认框
                self.clicked_leave_challenge_result = True
                self.leave_confirm_wait_rounds = 0
                return self.round_retry(click_result.status, wait=1)

            # 周期奖励已领完时只有「完成」
            # 退出证据要和入口一致: 标题被遮罩压暗时识别不到 只看标题会误判成已退出
            # 所以标题 / 暂离 / 完成 三个锚点全部消失才认为离开了本页
            click_result = self.round_by_find_and_click_area(
                self.last_screenshot, '迷失之地-挑战结果', '按钮-完成',
                until_not_find_all=[
                    ('迷失之地-挑战结果', '标题-挑战结果'),
                    ('迷失之地-挑战结果', '按钮-暂离'),
                    ('迷失之地-挑战结果', '按钮-完成'),
                ],
                success_wait=1, retry_wait=0.5,
            )
            if click_result.is_success:
                return self.round_retry(click_result.status, wait=1)
            if click_result.result == OperationRoundResultEnum.WAIT:
                # 带 until 的点击成功后返回的是等待态 本轮不能再点别的按钮
                # 同样用 RETRY 让它消耗重试预算 避免页面一直不退出时无限循环
                return self.round_retry(click_result.status, wait=0.5)

            # 按钮还没渲染出来时识别不到任何按钮 按「暂离」的位置点一下 让页面能推进
            # 盲点不校验按钮是否存在 一定返回成功 只能放在两个按钮识别之后 否则会挡住它们
            click_result = self.round_by_click_area('迷失之地-挑战结果', '按钮-暂离', success_wait=1)
            if click_result.is_success:
                self.clicked_leave_challenge_result = True
                self.leave_confirm_wait_rounds = 0
                return self.round_retry(click_result.status, wait=1)
        else:
            # 已经离开结算页 重置暂离相关状态 避免影响下一轮
            self.clicked_leave_challenge_result = False
            self.leave_confirm_wait_rounds = 0

        # 通用返回按钮（识别点击型）
        # 需要在"完成"前面，否则在丽都城募app（若购买了大月卡）会误点击“已完成购买” issue #2005
        result = self.round_by_find_and_click_area(self.last_screenshot, '画面-通用', '返回')
        if result.is_success:
            return self.round_retry(result.status, wait=1)

        # 部分画面有关闭按钮
        result = self.round_by_find_and_click_area(self.last_screenshot, '画面-通用', '关闭')
        if result.is_success:
            return self.round_retry(result.status, wait=1)

        # 通用完成按钮
        result = self.round_by_find_and_click_area(self.last_screenshot, '画面-通用', '完成')
        if result.is_success:
            return self.round_retry(result.status, wait=1)

        # 在空洞内
        result = hollow_event_utils.check_in_hollow(self.ctx, self.last_screenshot)
        if result is not None:
            op = HollowExitByMenu(self.ctx)
            op.execute()
            return self.round_retry(result, wait=1)

        # 通用对话框：确认/取消轮流优先点击，避免卡在只点一种按钮
        first_area = '对话框确认' if self.prefer_dialog_confirm else '对话框取消'
        second_area = '对话框取消' if self.prefer_dialog_confirm else '对话框确认'
        result = self.round_by_find_and_click_area(self.last_screenshot, '大世界', first_area)
        if result.is_success:
            self.prefer_dialog_confirm = not self.prefer_dialog_confirm
            return self.round_retry(result.status, wait=1)
        result = self.round_by_find_and_click_area(self.last_screenshot, '大世界', second_area)
        if result.is_success:
            self.prefer_dialog_confirm = not self.prefer_dialog_confirm
            return self.round_retry(result.status, wait=1)

        # 这是领取完活跃度奖励的情况
        result = self.check_compendium(self.last_screenshot)
        if result is not None:
            return self.round_retry(result.status, wait=1)

        # 判断是否有好感度事件
        if self._check_agent_dialog(self.last_screenshot):
            return self._handle_agent_dialog(self.last_screenshot)

        # 判断在战斗画面
        result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击')
        if result.is_success:
            if self.allow_battle:
                # 锄大地传送后落地即进入战斗，直接返回成功让调用方处理战斗
                return self.round_success(status='大世界-战斗')
            self.round_by_click_area('战斗画面', '菜单')
            return self.round_retry(result.status, wait=0.5)

        # 通用返回按钮（兜底点击型）
        # 区域位于左上角的红色返回按钮，不进行识别，相当于点击空白区域，故不能提前使用
        click_back = self.round_by_click_area('画面-通用', '返回')
        if click_back.is_success:
            # 由于上方识别可能耗时较长
            # 这样就可能 当前截图是没加载的 耗时识别后加载好 但点击了返回
            # 那如果使用wait_round_time=1的话 可能导致点击后基本不等待
            # 进入下一轮截图就会识别到在大世界 但因为点击了返回又到了菜单
            # 相关 issue #1357
            return self.round_retry(click_back.status, wait=0.5)
        else:
            return self.round_fail()

    @node_from(from_name='画面识别', status='脱离卡死')
    @operation_node(name='确认脱离卡死')
    def confirm_escape_stuck(self) -> OperationRoundResult:
        """确认脱离卡死"""
        return self.round_by_find_and_click_area(self.last_screenshot, '战斗-菜单', '按钮-脱离卡死-确认', retry_wait=0.5)

    @node_from(from_name='画面识别', status='传送到录像店')
    @node_from(from_name='确认脱离卡死')
    @operation_node(name='打开地图', node_max_retry_times=60)
    def open_map(self) -> OperationRoundResult:
        """脱离卡死后，识别到大世界立即点击地图按钮"""
        return self.round_by_find_and_click_area(self.last_screenshot, '大世界', '地图', retry_wait=0.5)

    @node_from(from_name='打开地图')
    @operation_node(name='执行传送')
    def do_transport(self) -> OperationRoundResult:
        """打开地图后，传送到录像店房间"""
        op = MapTransport(self.ctx, '录像店', '房间')
        return self.round_by_op_result(op.execute())

    def _is_challenge_result_page(self, screen: MatLike) -> bool:
        """
        是否在迷失之地挑战结果页
        标题 / 暂离 是本页独有的锚点 但暂停遮罩会把标题压暗 所以命中任一即可
        「完成」和 画面-通用/完成 是同一个按钮 丽都城募已购大月卡时这里显示「已完成购买」
        lcs_percent 0.5 下也能命中 见 issue #2005 所以还要再排掉两类页面
        """
        if self.round_by_find_area(screen, '迷失之地-挑战结果', '标题-挑战结果').is_success:
            return True
        if self.round_by_find_area(screen, '迷失之地-挑战结果', '按钮-暂离').is_success:
            return True
        if not self.round_by_find_area(screen, '迷失之地-挑战结果', '按钮-完成').is_success:
            return False
        # 有通用返回入口的页面交给下面的通用返回 那份顺序就是 #2005 的修复
        if self.round_by_find_area(screen, '画面-通用', '返回').is_success:
            return False
        # 丽都城募页有独有的页签文字 命中说明不是结算页
        return not self._is_city_fund_page(screen)

    def _is_city_fund_page(self, screen: MatLike) -> bool:
        """是否在丽都城募页 用两个页签文字判定 结算页上不会出现"""
        return (
            self.round_by_find_area(screen, '丽都城募', '成长任务').is_success
            or self.round_by_find_area(screen, '丽都城募', '等级回馈').is_success
        )

    def _check_agent_dialog(self, screen: MatLike) -> bool:
        """
        识别是否有代理人好感度对话
        """
        area = self.ctx.screen_loader.get_area('大世界', '好感度标题')
        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
        )
        ocr_word_list: list[str] = [i.data for i in ocr_result_list]
        agent_name_list = [i.value.agent_name for i in AgentEnum] + ['小黑']
        agent_name_list = [gt(i, 'game') for i in agent_name_list]
        idx1, idx2 = str_utils.find_most_similar(ocr_word_list, agent_name_list)
        return idx1 is not None and idx2 is not None

    def _handle_agent_dialog(self, screen: MatLike) -> OperationRoundResult | None:
        """
        处理代理人好感度对话
        """
        area = self.ctx.screen_loader.get_area('大世界', '好感度选项')
        ocr_result_map = self.ctx.ocr.crop_and_run_ocr(screen, area.rect)
        if len(ocr_result_map) > 0:
            self.last_dialog_idx = 1  # 每次都换一个选项 防止错误识别点击了不是选项的地方
            if self.last_dialog_idx >= len(ocr_result_map):  # 下标过大 从0开始
                self.last_dialog_idx = 0

            current_idx = -1
            for ocr_result, mrl in ocr_result_map.items():
                current_idx += 1
                if current_idx == self.last_dialog_idx:
                    self.ctx.controller.click(mrl.max.center + area.left_top)
                    return self.round_wait(ocr_result, wait=1)
        else:
            self.round_by_click_area('菜单', '返回')
            return self.round_wait('对话无选项', wait=1)

        return None

    def check_compendium(self, screen: MatLike) -> OperationRoundResult | None:
        """
        判断是否在快捷手册
        """
        area = self.ctx.screen_loader.get_area('快捷手册', 'TAB列表')

        tab_list = self.ctx.compendium_service.data.tab_list
        target_word_list = [gt(i.tab_name, 'game') for i in tab_list]
        tab_num: int = 0

        ocr_result_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
        )
        for mr in ocr_result_list:
            idx = str_utils.find_best_match_by_difflib(mr.data, target_word_list)
            if idx is not None and idx >= 0:
                tab_num += 1

        if tab_num >= 2:  # 找到了多个tab
            return self.round_by_click_area('快捷手册', '按钮-退出')

        return None


def _debug() -> None:
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    op = BackToNormalWorld(ctx)
    op.execute()


if __name__ == '__main__':
    _debug()
