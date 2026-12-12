from enum import StrEnum

from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import (
    OperationRoundResult,
    OperationRoundResultEnum,
)
from one_dragon.utils import cv2_utils
from one_dragon.utils.log_utils import log
from zzz_od.application.intel_board import intel_board_const
from zzz_od.application.intel_board.intel_board_config import IntelBoardConfig
from zzz_od.application.intel_board.intel_board_run_record import IntelBoardRunRecord
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.choose_predefined_team import ChoosePredefinedTeam
from zzz_od.operation.compendium.notorious_hunt_move import NotoriousHuntMove
from zzz_od.operation.transport import Transport


class CommissionType(StrEnum):

    EXPERT_CHALLENGE = '专业挑战室'
    NOTORIOUS_HUNT = '恶名狩猎'


class IntelBoardApp(ZApplication):

    """情报板:刷新/筛选动态情报板的代行委托(恶名狩猎/专业挑战室),代行出战清理板面。代行他人委托不耗自身电量(获贡献点;这些玩法自行挑战消耗电量)。"""
    def __init__(self, ctx: ZContext):
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=intel_board_const.APP_ID,
            op_name=intel_board_const.APP_NAME,
        )
        self.config: IntelBoardConfig = self.ctx.run_context.get_config(
            app_id=intel_board_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.run_record: IntelBoardRunRecord = self.run_record
        self.scroll_times: int = 0
        self.current_commission_type: CommissionType | None = None
        self.has_filtered: bool = False

    @operation_node(name='初始化加载', is_start_node=True)
    def init_for_intel_board(self) -> OperationRoundResult:
        try:
            self.ctx.lost_void.init_lost_void_det_model()
        except Exception:
            return self.round_fail('初始化失败')
        return self.round_success()

    @node_from(from_name='初始化加载')
    @operation_node(name='返回录像店')
    def back_to_world(self) -> OperationRoundResult:
        op = Transport(self.ctx, '录像店', '房间')
        return self.round_by_op_result(op.execute())

    @node_from(from_name='返回录像店')
    @operation_node(name='打开情报板')
    def open_board(self) -> OperationRoundResult:
        if self.config.exp_grind_mode:
            if self.run_record.exp_complete:
                return self.round_success('本周期已完成')
        elif self.run_record.progress_complete:
            return self.round_success('本周期已完成')

        # 1. 识别并点击大世界-功能导览按钮
        return self.round_by_find_and_click_area(
            screen_name='大世界-普通',
            area_name='功能导览',
            success_wait=1,
            retry_wait=1
        )

    @node_from(from_name='打开情报板')
    @operation_node(name='点击情报板')
    def click_board(self) -> OperationRoundResult:
        # 2. OCR 点击情报板
        return self.round_by_ocr_and_click(self.last_screenshot, '情报板', success_wait=1, retry_wait=1)

    @node_from(from_name='检查进度', success=False)
    @node_from(from_name='接取委托', success=False)
    @operation_node(name='刷新委托')
    def refresh_commission(self) -> OperationRoundResult:
        self.scroll_times = 0
        if self.has_filtered:
            return self.round_by_find_and_click_area(
                screen_name='情报板', area_name='刷新按钮',
                success_wait=1, retry_wait=1
            )

        return self.round_success('未筛选')

    @node_from(from_name='刷新委托', status='未筛选')
    @operation_node(name='打开筛选', node_max_retry_times=60)
    def open_filter(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '情报板', '点数兑换')
        if result.is_success:
            return self.round_by_click_area(
                screen_name='情报板', area_name='筛选按钮',
                success_wait=0.5, retry_wait=0.5
            )

        return self.round_retry('未找到筛选按钮', wait=1)

    @node_from(from_name='打开筛选')
    @operation_node(name='重置筛选')
    def reset_filter(self) -> OperationRoundResult:
        area = self.ctx.screen_loader.get_area('情报板', '重置按钮')
        return self.round_by_ocr_and_click(self.last_screenshot, '重置', area, success_wait=0.5, retry_wait=0.5)

    @node_from(from_name='重置筛选')
    @operation_node(name='选择恶名狩猎')
    def select_notorious_hunt(self) -> OperationRoundResult:
        search_area = self.ctx.screen_loader.get_area('情报板', '搜索区域')
        return self.round_by_ocr_and_click(self.last_screenshot, '恶名狩猎', area=search_area,
                                           success_wait=0.5, retry_wait=0.5)

    @node_from(from_name='选择恶名狩猎')
    @operation_node(name='选择专业挑战室')
    def select_expert_challenge(self) -> OperationRoundResult:
        search_area = self.ctx.screen_loader.get_area('情报板', '搜索区域')
        return self.round_by_ocr_and_click(self.last_screenshot, '专业挑战室', area=search_area,
                                           success_wait=0.5, retry_wait=0.5)

    @node_from(from_name='选择专业挑战室')
    @operation_node(name='关闭筛选')
    def close_filter(self) -> OperationRoundResult:
        self.has_filtered = True
        return self.round_by_click_area('情报板', '关闭筛选', success_wait=1)

    @node_from(from_name='刷新委托')
    @node_from(from_name='关闭筛选')
    @node_from(from_name='寻找委托', status='翻页')
    @node_from(from_name='接取失败')
    @operation_node(name='寻找委托')
    def find_commission(self) -> OperationRoundResult:
        # OCR 识别委托类型 按 y 坐标排序
        commission_values = {e.value for e in CommissionType}
        ocr_results = self.ctx.ocr.ocr(self.last_screenshot)
        all_commissions = [(result.data, result.rect) for result in ocr_results
                          if result.data in commission_values]
        all_commissions.sort(key=lambda x: x[1].y1)

        # 模板匹配 star 标记（我的帖子）
        stars_template = self.ctx.tm.match_template(
            source=self.last_screenshot,
            template_sub_dir='intel_board',
            template_id='Star',
            threshold=0.8,
            only_best=False,
        )
        stars_list = [match_result.rect for match_result in stars_template]

        # 过滤与 star 在 x 轴重叠的委托 避免点击自己发布的帖子
        expand_pixel = 30
        valid_commissions = [
            (text, rect) for text, rect in all_commissions
            if not any(
                rect.x1 < star_rect.x1 + star_rect.width + expand_pixel
                and star_rect.x1 < rect.x1 + rect.width
                for star_rect in stars_list
            )
        ]

        # 点击第一个有效委托
        if valid_commissions:
            selected_text, selected_rect = valid_commissions[0]
            self.ctx.controller.click(selected_rect.center)
            self.current_commission_type = CommissionType(selected_text)
            return self.round_success()

        # 翻页
        if self.scroll_times >= 5:
            return self.round_success(status='无委托')

        self.scroll_times += 1
        self.scroll_area('情报板', '搜索区域')
        return self.round_wait(status='翻页', wait=1)

    @node_from(from_name='寻找委托')
    @operation_node(name='接取委托')
    def accept_commission(self) -> OperationRoundResult:

        return self.round_by_ocr_and_click_with_action(
            target_action_list=[
                ('接取委托', OperationRoundResultEnum.WAIT),
                ('前往', OperationRoundResultEnum.WAIT),
                ('委托代行中', OperationRoundResultEnum.SUCCESS),
            ],
            success_wait=0.5,
            wait_wait=0.5,
            retry_wait=0.5,
        )

    @node_from(from_name='接取委托')
    @operation_node(name='下一步')
    def next_step(self) -> OperationRoundResult:
        # 7. 持续点击下一步直到出现预备编队页面 需要先选编队再出战
        result = self.round_by_ocr(self.last_screenshot, '预备编队')
        if result.is_success:
            return self.round_success()

        result = self.round_by_ocr(self.last_screenshot, '接取失败', lcs_percent=0.75)
        if result.is_success:
            return self.round_success('接取失败')

        return self.round_by_ocr_and_click_with_action(
            target_action_list=[
                ('下一步', OperationRoundResultEnum.WAIT),
                ('无报酬模式', OperationRoundResultEnum.WAIT),
            ],
            wait_wait=1,
            retry_wait=1
        )

    @node_from(from_name='下一步', status='接取失败')
    @operation_node(name='接取失败')
    def accept_failed(self) -> OperationRoundResult:
        return self.round_by_ocr_and_click(self.last_screenshot, '确认')

    @node_from(from_name='下一步')
    @operation_node(name='选择预备编队')
    def choose_predefined_team(self) -> OperationRoundResult:
        # 8. 选择预备编队 无需选择时直接跳过
        if self.config.predefined_team_idx == -1:
            return self.round_success('无需选择预备编队')
        op = ChoosePredefinedTeam(self.ctx, [self.config.predefined_team_idx])
        return self.round_by_op_result(op.execute())

    @node_from(from_name='选择预备编队')
    @node_from(from_name='选择任意预备编队')
    @operation_node(name='点击出战')
    def click_deploy(self) -> OperationRoundResult:
        # 9. 编队选择完成后点击出战进入战斗
        return self.round_by_ocr_and_click(self.last_screenshot, '出战', success_wait=1, retry_wait=1)

    @node_from(from_name='点击出战')
    @operation_node(name='委托代行中弹窗')
    def click_commission_agent(self) -> OperationRoundResult:
        # 点击委托代行中弹窗的确定按钮（如果有的话）
        result = self.round_by_ocr(self.last_screenshot, '至少选择1位代理人出战')
        if result.is_success:
            result = self.round_by_ocr_and_click(self.last_screenshot, '确认')
            if result.is_success:
                return self.round_success('未选择代理人', wait=1)
            return result

        result = self.round_by_ocr(self.last_screenshot, '委托代行中')
        if result.is_success:
            return self.round_by_ocr_and_click(self.last_screenshot, '确认')
        return self.round_success('无弹窗')

    @node_from(from_name='委托代行中弹窗', status='未选择代理人')
    @operation_node(name='选择任意预备编队')
    def choose_any_predefined_team(self) -> OperationRoundResult:
        fallback_team = self.ctx.team_config.team_list[0]
        log.warning(f'因未选择预备编队，当前副本没有代理人出战，使用预备编队 {fallback_team.name} 重新出战')
        op = ChoosePredefinedTeam(self.ctx, [fallback_team.idx])
        return self.round_by_op_result(op.execute())

    @node_from(from_name='委托代行中弹窗')
    @operation_node(name='加载自动战斗指令')
    def init_auto_battle(self) -> OperationRoundResult:
        # 10. 加载自动战斗指令 根据编队配置或默认配置
        if self.config.predefined_team_idx == -1:
            auto_battle = self.config.auto_battle_config
        else:
            team_list = self.ctx.team_config.team_list
            auto_battle = team_list[self.config.predefined_team_idx].auto_battle
        self.ctx.auto_battle_context.init_auto_op(op_name=auto_battle)
        return self.round_success()

    @node_from(from_name='加载自动战斗指令')
    @operation_node(name='等待战斗画面加载', node_max_retry_times=60)
    def wait_battle_screen(self) -> OperationRoundResult:
        # 11. 等待战斗画面加载完成
        result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-普通攻击')
        if result.is_success:
            return self.round_success()

        result = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')
        if result.is_success:
            return self.round_success()

        return self.round_retry(result.status, wait=1)

    @node_from(from_name='等待战斗画面加载')
    @operation_node(name='战斗前移动')
    def pre_battle_move(self) -> OperationRoundResult:
        # 12. 根据委托类型选择移动方式
        if self.current_commission_type == CommissionType.NOTORIOUS_HUNT:
            op = NotoriousHuntMove(self.ctx, 3)
            return self.round_by_op_result(op.execute())
        else:
            # expert_challenge: 向前走一段距离 确保能开怪
            self.ctx.controller.move_w(press=True, press_time=1.5, release=True)
            return self.round_success()

    @node_from(from_name='战斗前移动')
    @operation_node(name='开始自动战斗')
    def start_auto_battle(self) -> OperationRoundResult:
        # 13. 启动自动战斗
        self.ctx.auto_battle_context.start_auto_battle()
        return self.round_success()

    @node_from(from_name='开始自动战斗')
    @operation_node(name='战斗中', mute=True, timeout_seconds=600)
    def auto_battle(self) -> OperationRoundResult:
        if self.ctx.auto_battle_context.last_check_end_result is not None:
            self.ctx.auto_battle_context.stop_auto_battle()
            return self.round_success(status=self.ctx.auto_battle_context.last_check_end_result)

        self.ctx.auto_battle_context.check_battle_state(
            self.last_screenshot, self.last_screenshot_time,
            check_battle_end_normal_result=True,
        )

        return self.round_wait(wait=self.ctx.battle_assistant_config.screenshot_interval)

    @node_from(from_name='战斗中', status='普通战斗-撤退')
    @operation_node(name='战败撤退', node_max_retry_times=15, timeout_seconds=20)
    def retreat_after_defeat(self) -> OperationRoundResult:
        return self.round_by_find_and_click_area(
            screen_name='战斗画面',
            area_name='战斗结果-撤退',
            until_not_find_all=[('战斗画面', '战斗结果-撤退')],
            success_wait=1,
            retry_wait=1,
        )

    @node_from(from_name='战败撤退')
    @operation_node(name='战败退出副本', node_max_retry_times=30, timeout_seconds=40)
    def exit_after_defeat(self) -> OperationRoundResult:
        if self.check_and_update_current_screen(screen_name_list=['大世界-普通', '大世界-勘域']):
            return self.round_fail('委托战斗失败')

        if self.round_by_find_area(self.last_screenshot, '情报板', '点数兑换').is_success:
            result = BackToNormalWorld(self.ctx, timeout_seconds=20).execute()
            if not result.success:
                return self.round_fail(f'委托战斗失败，返回大世界失败 ({result.status})')
            return self.round_fail('委托战斗失败')

        result = self.round_by_find_and_click_area(
            screen_name='战斗画面',
            area_name='战斗结果-退出',
            success_wait=1,
            retry_wait=1,
        )
        if result.is_success:
            return self.round_wait(result.status)
        return result

    @node_from(from_name='战斗中', status='普通战斗-完成')
    @node_from(from_name='点击结算按钮')
    @operation_node(name='检查回到委托列表')
    def check_back_to_list(self) -> OperationRoundResult:
        result = self.round_by_ocr(self.last_screenshot, '周期内可获取')
        if result.is_success:
            if self.current_commission_type == CommissionType.EXPERT_CHALLENGE:
                self.run_record.expert_challenge_count += 1
            elif self.current_commission_type == CommissionType.NOTORIOUS_HUNT:
                self.run_record.notorious_hunt_count += 1
            self.current_commission_type = None
            return self.round_success('结算完成')
        return self.round_fail('未回到列表')

    @node_from(from_name='检查回到委托列表', success=False)
    @operation_node(name='点击结算按钮', node_max_retry_times=60)
    def click_settlement_button(self) -> OperationRoundResult:
        result = self.round_by_ocr_and_click_with_action(
            target_action_list=[
                ('完成', OperationRoundResultEnum.WAIT),
                ('下一步', OperationRoundResultEnum.WAIT),
                ('确认', OperationRoundResultEnum.WAIT),
            ],
            wait_wait=1,
            retry_wait=1,
        )
        if result.result != OperationRoundResultEnum.RETRY:
            return self.round_success(result.status, wait=1)
        return result

    @node_from(from_name='检查回到委托列表')
    @node_from(from_name='点击情报板')
    @operation_node(name='检查进度')
    def check_progress(self) -> OperationRoundResult:
        # 刷经验模式：先检查已有经验是否够了
        if self.config.exp_grind_mode and self.run_record.exp_complete:
            return self.round_success('完成')

        # OCR 读取进度代币值
        rect = self.ctx.screen_loader.get_area('情报板', '进度文本').rect
        screen = self.last_screenshot
        part = cv2_utils.crop_image_only(screen, rect)
        ocr_result = self.ctx.ocr.run_ocr_single_line(part)

        current = 0
        try:
            normalized = ocr_result.replace('／', '/')
            clean_text = ''.join([c for c in normalized if c.isdigit() or c == '/'])
            if '/' in clean_text:
                current = int(clean_text.split('/')[0])

                if not self.config.exp_grind_mode:
                    # 普通模式：代币值满即完成
                    if current >= 1000:
                        self.run_record.progress_complete = True
                        return self.round_success('完成')
        except (ValueError, IndexError) as e:
            return self.round_fail(f'解析进度文本失败: {ocr_result}, 错误: {e}')

        # 刷经验模式：计数都为0时，根据代币值估算最低经验
        if self.config.exp_grind_mode:
            if (self.run_record.notorious_hunt_count == 0
                    and self.run_record.expert_challenge_count == 0
                    and self.run_record.base_exp == 0
                    and current > 0):
                # 专业挑战一次70代币=250经验，按此比例估算最低经验
                self.run_record.base_exp = ((current + 69) // 70) * 250
                if self.run_record.exp_complete:
                    return self.round_success('完成')

        return self.round_fail('继续')

    @node_from(from_name='打开情报板', status='本周期已完成')
    @node_from(from_name='检查进度')
    @node_from(from_name='寻找委托', status='无委托')
    @node_notify(when=NotifyTiming.CURRENT_DONE, detail=True)
    @operation_node(name='结束处理')
    def finish_processing(self) -> OperationRoundResult:
        status = (f'完成 恶名狩猎: {self.run_record.notorious_hunt_count}, '
                 f'专业挑战室: {self.run_record.expert_challenge_count}, '
                 f'累计经验: {self.run_record.total_exp}')

        return self.round_success(status)

    @node_from(from_name='结束处理')
    @operation_node(name='完成后返回大世界')
    def back_afterwards(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())

    def handle_pause(self, e=None):
        self.ctx.auto_battle_context.stop_auto_battle()

    def handle_resume(self, e=None):
        if self.current_node.node is not None and self.current_node.node.cn == '战斗中':
            self.ctx.auto_battle_context.resume_auto_battle()


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    app = IntelBoardApp(ctx)
    app.execute()

if __name__ == '__main__':
    __debug()
