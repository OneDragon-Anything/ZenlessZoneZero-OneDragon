import difflib
import re
from typing import ClassVar

import cv2
from cv2.typing import MatLike

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import cv2_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.agent import Agent, AgentEnum
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.event.event_ocr_result_handler import EventOcrResultHandler
from zzz_od.hollow_zero.game_data.hollow_zero_event import HollowZeroSpecialEvent
from zzz_od.operation.zzz_operation import ZOperation


class RejectOption:

    def __init__(self, word: str, lcs_percent: float = 0.5):
        self.word: str = word
        self.lcs_percent: float = lcs_percent


class CallForSupport(ZOperation):

    OPT_LIKE_EVENT_NAME: ClassVar[str] = '支援代理人吧'
    STATUS_ACCEPT: ClassVar[str] = '接应支援代理人'
    STATUS_NO_NEED: ClassVar[str] = '无需支援'
    STATUS_REPLACE: ClassVar[str] = '接替小组成员'

    def __init__(self, ctx: ZContext):
        """
        确定出现事件后调用
        :param ctx:
        """
        event_name = HollowZeroSpecialEvent.CALL_FOR_SUPPORT.value.event_name
        ZOperation.__init__(
            self, ctx,
            op_name=gt(event_name, 'game')
        )

        self._handlers: list[EventOcrResultHandler] = [
            EventOcrResultHandler(CallForSupport.STATUS_ACCEPT, method=self.check_team),
            EventOcrResultHandler(CallForSupport.STATUS_REPLACE, method=self.check_team),
            EventOcrResultHandler(CallForSupport.OPT_LIKE_EVENT_NAME, is_event_mark=True),
            EventOcrResultHandler(event_name, is_event_mark=True)
        ]

    def handle_init(self):
        self.should_call_pos: int | None = None  # 呼叫支援的位置
        self.new_agent: Agent | None = None  # 本次加入的代理人
        self.replace: bool = False  # 当前是否为满员替换（接替小队成员）
        self._accept_rect: Rect | None = None  # 识别到的接应/接替选项位置框

    @operation_node(name='画面识别', is_start_node=True)
    def check_screen(self) -> OperationRoundResult:
        return hollow_event_utils.check_event_text_and_run(self, self.last_screenshot, self._handlers)

    def check_team(self, text: str, rect: Rect) -> OperationRoundResult:
        """
        判断当前配队 决定选择的角色
        """
        self.replace = (text == CallForSupport.STATUS_REPLACE)
        self._accept_rect = rect
        agent_list = self.ctx.withered_domain.check_agent_list(self.last_screenshot)
        self.new_agent = self._get_support_agent(self.last_screenshot)
        if self.new_agent is None:
            log.warning('无法识别当前增援角色')

        if agent_list is None:
            if self.node_retry_times < 1:
                return self.round_retry('无法识别当前角色列表', wait=1)
            # 兜底：当新代理人/皮肤或界面遮挡导致底部头像无法识别时，根据事件选项本身做安全决策，避免死循环
            if not self.replace:
                log.warning('无法识别当前角色列表，但存在空位(%s)，兜底接应并自动选择空位', text)
                self.should_call_pos = None
                return self.round_success(CallForSupport.STATUS_ACCEPT)
            else:
                log.warning('无法识别当前角色列表且小队已满(%s)，兜底选择拒绝增援', text)
                self.should_call_pos = None
                return self.round_success(CallForSupport.STATUS_NO_NEED)

        if self.replace and (agent_list[1] is None or agent_list[2] is None):
            # 游戏提示「接替小组成员」说明当前已满 3 人，仅部分头像未识别时避免误走空位分支
            log.warning('当前小队已满但部分角色头像未识别，保守拒绝替换')
            self.should_call_pos = None
            return self.round_success(CallForSupport.STATUS_NO_NEED)

        self.should_call_pos = self._should_call_backup(agent_list, self.new_agent)

        if self.should_call_pos is not None or not self.replace:
            return self.round_success(CallForSupport.STATUS_ACCEPT)
        else:
            return self.round_success(CallForSupport.STATUS_NO_NEED)

    def _get_support_agent(self, screen: MatLike) -> Agent | None:
        area = self.ctx.screen_loader.get_area('零号空洞-事件', '呼叫增援-角色行')
        part = cv2_utils.crop_image_only(screen, area.rect)
        ocr_result = self.ctx.ocr.run_ocr_single_line(part)

        return self._best_match_agent(ocr_result)

    def _best_match_agent(self, ocr_result: str) -> Agent | None:
        ocr_result = ocr_result.replace('「', '')
        idx1 = ocr_result.find('响')
        idx2 = ocr_result.find('应')
        idx3 = ocr_result.find('了')
        if idx1 != -1 and idx1 > 0:
            to_match = ocr_result[:idx1]
        elif idx2 != -1 and idx2 - 1 > 0:
            to_match = ocr_result[:idx2-1]
        elif idx3 != -1 and idx3 - 2 > 0:
            to_match = ocr_result[:idx3-2]
        else:  # 默认情况只取前面3个字匹配
            to_match = ocr_result[:3]

        agent_list: list[Agent] = [agent.value for agent in AgentEnum]
        target_list: list[str] = [gt(agent.value.agent_name, 'game') for agent in AgentEnum]

        results = difflib.get_close_matches(to_match, target_list, n=1, cutoff=0.1)

        if results is not None and len(results) > 0:
            idx = target_list.index(results[0])
            return agent_list[idx]
        else:
            return None

    def _should_call_backup(self, agent_list: list[Agent], new_agent: Agent) -> int | None:
        """
        是否应该呼叫增援
        """
        targets = self.ctx.withered_domain.challenge_config.target_agents
        start_idx = 0
        for i in range(len(targets)):
            ta = targets[i]
            if ta is None:
                continue
            if self._is_agent_for_target(agent_list[0], ta):
                start_idx = i
                break

        order_targets = targets[start_idx:] + targets[:start_idx]

        if agent_list[1] is None:  # 当前有1个代理人
            if self._is_agent_for_target(new_agent, order_targets[1]):  # 新的应该在2号位
                return 2
            elif self._is_agent_for_target(new_agent, order_targets[2]):  # 新的应该在3号位 需要先插入到1号位
                return 1
            else:  # 新角色不在目标列表 随便放置到2号位
                return 2
        elif agent_list[2] is None:  # 当前有2个代理人
            if self._is_agent_for_target(agent_list[1], order_targets[1]):  # 当前第2位位置正确
                return 3
            elif self._is_agent_for_target(agent_list[1], order_targets[2]):  # 当前第2位应该在第3位
                return 2
            elif self._is_agent_for_target(new_agent, order_targets[1]):  # 当前第2位不在目标列表 新的应该在第2位
                return 2
            elif self._is_agent_for_target(new_agent, order_targets[2]):  # 当前第2位不在目标列表 新的应该在第3位
                return 3
            else:  # 兜底第3位
                return 3
        else:  # 当前有3个代理人
            if new_agent is None:
                return None

            # 新代理人匹配的位置
            new_target_idx = -1
            for i in range(len(order_targets)):
                if self._is_agent_for_target(new_agent, order_targets[i]):
                    new_target_idx = i
                    break

            if new_target_idx == -1:  # 不在目标中
                return None
            else:
                # 如果之前已经有2人符合目标 则这2人一定会在指定位置上
                # 因此第3人只需要直接放到指定位置上即可
                return new_target_idx + 1

    def _is_agent_for_target(self, agent: Agent, target: str) -> bool:
        """
        代理人是否符合目标配队
        :param agent: 代理人
        :param target: 目标配队的名称 = 代理人ID or 类型名称
        :return:
        """
        if agent is None:
            return False
        return agent.agent_id == target or agent.agent_type.value == target

    @node_from(from_name='画面识别', status=STATUS_ACCEPT)
    @operation_node(name=STATUS_ACCEPT)
    def accept_backup(self) -> OperationRoundResult:
        area = hollow_event_utils.get_event_text_area(self.ctx)
        result = self.round_by_ocr_and_click(self.last_screenshot, CallForSupport.STATUS_ACCEPT, area=area, lcs_percent=0.7)
        if result.is_success:
            self.replace = False
            return self.round_success(wait=2)

        for replace_text in ('接替小队成员', CallForSupport.STATUS_REPLACE):
            result = self.round_by_ocr_and_click(self.last_screenshot, replace_text, area=area, lcs_percent=0.7)
            if result.is_success:
                self.replace = True
                return self.round_success(wait=2)

        if self.node_retry_times >= 1 and self._accept_rect is not None:
            self.ctx.controller.click(self._accept_rect.center)
            return self.round_success(wait=2)

        return self.round_retry(wait=1)

    @node_from(from_name=STATUS_ACCEPT)
    @operation_node(name='选择位置')
    def choose_pos(self) -> OperationRoundResult:
        area = hollow_event_utils.get_event_text_area(self.ctx)
        if self.should_call_pos in (1, 2, 3):
            if self.replace:
                cn = f'接替{self.should_call_pos}号队员的位置'
            else:
                cn = f'{self.should_call_pos}号位'
            result = self.round_by_ocr_and_click(self.last_screenshot, cn, area=area, lcs_percent=0.8,
                                                 success_wait=2, retry_wait=1)
            if result.is_success:
                return result

        # 兜底扫描画面中所有可选的槽位选项（解决兜底接应或估算槽位与实际空位不一致的问题）
        ocr_result_map = self._run_event_ocr(self.last_screenshot, area.rect)
        pattern = re.compile(r'接替\s*([123])\s*号') if self.replace else re.compile(r'([123])\s*号位')
        candidates: list[tuple[int, Rect]] = []
        for text, mrl in ocr_result_map.items():
            if mrl.max is None:
                continue
            m = pattern.search(text)
            if m is not None:
                slot = int(m.group(1))
                candidates.append((slot, mrl.max.rect))

        if candidates:
            chosen: tuple[int, Rect] | None = None
            if self.should_call_pos is not None:
                for item in candidates:
                    if item[0] == self.should_call_pos:
                        chosen = item
                        break
            if chosen is None:
                # 默认优先放入编号最大的槽位（如 3号位 > 2号位 > 1号位），避免顶掉 1 号位主力
                chosen = max(candidates, key=lambda x: x[0])
            self.should_call_pos = chosen[0]
            self.ctx.controller.click(chosen[1].center + area.left_top)
            return self.round_success(f'{chosen[0]}号位', wait=2)

        return self.round_retry('未识别到可选位置', wait=1)

    @node_from(from_name='选择位置')
    @operation_node(name='确认')
    def confirm(self) -> OperationRoundResult:
        if self.should_call_pos is not None:
            self.ctx.withered_domain.update_agent_list_after_support(self.new_agent, self.should_call_pos)
        return hollow_event_utils.click_empty(self)

    def _run_event_ocr(self, screen: MatLike, rect: Rect) -> dict:
        """先用高亮度白字掩码 OCR，若结果为空则回退原图 OCR。"""
        part = cv2_utils.crop_image_only(screen, rect)
        white = cv2.inRange(part, (230, 230, 230), (255, 255, 255))
        white = cv2_utils.dilate(white, 5)
        to_ocr = cv2.bitwise_and(part, part, mask=white)
        ocr_map = self.ctx.ocr.run_ocr(to_ocr)
        if not ocr_map:
            ocr_map = self.ctx.ocr.run_ocr(part)
        return ocr_map

    @node_from(from_name='画面识别', status=STATUS_NO_NEED)
    @operation_node(name='拒绝')
    def reject_agent(self) -> OperationRoundResult:
        area = hollow_event_utils.get_event_text_area(self.ctx)
        # 每个角色的不接受选项不一样
        opts = [
            RejectOption('下次再依靠你'),  # 本
            RejectOption('这次没有研究的机会'),  # 格蕾丝
            RejectOption('先不劳烦青衣了'),  # 青衣
            RejectOption('暂不需要援护'),  # 丽娜
            RejectOption('目前不需要支援'),  # 派派, 耀嘉音, 零号·安比, 薇薇安
            RejectOption('下次再雇你'),  # 妮可
            RejectOption('市民更需要你'),  # 朱鸢
            RejectOption('无需增援', lcs_percent=0.6),  # 安比
            RejectOption('无需增援over'),  # 11号
            RejectOption('下次指名你'),  # 莱卡恩
            RejectOption('辛苦了兄弟下次一起'),  # 安东
            RejectOption('谢谢可琳这次不用'),  # 可琳
            RejectOption('星徽骑士再见'),  # 比利
            RejectOption('还不用请出白祇重工'),  # 珂蕾妲
            RejectOption('杀以骸焉用艾莲'),  # 艾莲
            RejectOption('这次不用快回去吃饭吧'),  # 苍角
            RejectOption('谢谢你的好意下次一定'),  # 赛斯
            RejectOption('这点小事不用专家出马'),  # 简
            RejectOption('下一次一起玩'),  # 猫又
            RejectOption('谢谢露西但我能搞定'),  # 露西
            RejectOption('之后有机会再一起玩吧'),  # 柏妮思
            RejectOption('不打扰你工作了'),  # 月城柳
            RejectOption('还不到常胜冠军出马的时候'),  # 莱特
            RejectOption('等遇到大问题再找你帮忙！'),  # 雅
            RejectOption('怎么能让你加班呢'),  # 悠真
            RejectOption('放心去照顾嘉音吧，我没问题的'),  # 伊芙琳
        ]

        target_list = [gt(i.word, 'game') for i in opts]
        ocr_result_map = self._run_event_ocr(self.last_screenshot, area.rect)
        for ocr_result, mrl in ocr_result_map.items():
            results = difflib.get_close_matches(ocr_result, target_list, n=1)
            if results is None or len(results) == 0:
                continue
            opt = opts[target_list.index(results[0])]
            if str_utils.find_by_lcs(results[0], ocr_result, percent=opt.lcs_percent):
                self.ctx.controller.click(mrl.max.center + area.left_top)
                return self.round_success(wait=1)

        # 通用兜底：新版本代理人的专属拒绝台词不在上方旧表内，
        # 拒绝按钮固定位于「接应支援代理人 / 接替小队成员」正下方，选最靠下的非接应选项
        accept_local_y: int | None = None
        if self._accept_rect is not None:
            accept_local_y = self._accept_rect.center.y - area.rect.y1
        for ocr_text, mrl in ocr_result_map.items():
            if mrl.max is None:
                continue
            if (str_utils.find_by_lcs(CallForSupport.STATUS_ACCEPT, ocr_text, percent=0.6)
                    or str_utils.find_by_lcs('接替小队成员', ocr_text, percent=0.6)
                    or str_utils.find_by_lcs(CallForSupport.STATUS_REPLACE, ocr_text, percent=0.6)):
                accept_local_y = mrl.max.center.y
                break

        bottom_candidate = None
        for ocr_text, mrl in ocr_result_map.items():
            if mrl.max is None or len(ocr_text.strip()) <= 1:
                continue
            if (str_utils.find_by_lcs(CallForSupport.STATUS_ACCEPT, ocr_text, percent=0.6)
                    or str_utils.find_by_lcs('接替小队成员', ocr_text, percent=0.6)
                    or str_utils.find_by_lcs(CallForSupport.STATUS_REPLACE, ocr_text, percent=0.6)):
                continue
            local_y = mrl.max.center.y
            if accept_local_y is not None:
                if local_y <= accept_local_y + 20:
                    continue
            elif local_y < 550:
                continue
            if bottom_candidate is None or local_y > bottom_candidate[1].center.y:
                bottom_candidate = (ocr_text, mrl.max)

        if bottom_candidate is not None:
            log.info('呼叫增援拒绝兜底点击最下方选项: [%s]', bottom_candidate[0])
            self.ctx.controller.click(bottom_candidate[1].center + area.left_top)
            return self.round_success(wait=1)

        return self.round_retry('未配置对应的代理人选项', wait=1)


def __debug():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.run_context.start_running()
    ctx.init_ocr()
    op = CallForSupport(ctx)
    op.execute()


def __debug_support_agent():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    op = CallForSupport(ctx)
    from one_dragon.utils import os_utils
    import os
    screen = cv2_utils.read_image(os.path.join(
        os_utils.get_path_under_work_dir('.debug', 'devtools', 'screen', 'hollow_zero_support'),
        'laikaen.png'
    ))
    print(op._get_support_agent(screen).agent_name)


def __debug_current_agent():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    op = CallForSupport(ctx)
    from one_dragon.utils import os_utils
    import os
    screen = cv2_utils.read_image(os.path.join(
        os_utils.get_path_under_work_dir('.debug', 'devtools', 'screen', 'hollow_zero_support'),
        'laikaen.png'
    ))
    from one_dragon.utils import debug_utils
    screen = debug_utils.get_debug_image('1')
    agent_list = ctx.withered_domain.check_agent_list(screen)
    print([i.agent_name for i in agent_list if i is not None])
    print(op._get_support_agent(screen).agent_name)


def __debug_check_screen():
    ctx = ZContext()
    ctx.init_by_config()
    ctx.init_ocr()
    op = CallForSupport(ctx)
    from one_dragon.utils import os_utils
    import os
    screen = cv2_utils.read_image(os.path.join(
        os_utils.get_path_under_work_dir('.debug', 'devtools', 'screen', 'hollow_zero_support'),
        'empty.png'
    ))
    hollow_event_utils.check_event_text_and_run(op, screen, op._handlers)


if __name__ == '__main__':
    # __debug()
    # __debug_support_agent()
    __debug_current_agent()
    # __debug_check_screen()
