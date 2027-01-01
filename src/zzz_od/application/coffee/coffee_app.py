import difflib
import time
from typing import ClassVar

import cv2
import numpy as np

from one_dragon.base.config.config_item import get_config_item_from_enum
from one_dragon.base.geometry.point import Point
from one_dragon.base.matcher.match_result import MatchResultList
from one_dragon.base.matcher.ocr import ocr_utils
from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_notify import NotifyTiming, node_notify
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import cv2_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.charge_plan import charge_plan_const
from zzz_od.application.coffee import coffee_app_const
from zzz_od.application.coffee.coffee_config import (
    CoffeeChoice,
    CoffeeConfig,
    CoffeeTransportPoint,
)
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.compendium import Coffee
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.transport import Transport
from zzz_od.operation.turning.turn_compensation import AngleTurnCompensator
from zzz_od.operation.turning.turn_to_angle import turn_to_angle
from zzz_od.operation.wait_normal_world import WaitNormalWorld


class CoffeeApp(ZApplication):

    """咖啡店:每日免费点单 1 杯咖啡,恢复电量(体力)并获增益 buff。每日 1 次、04:00 重置。"""

    STATUS_EXTRA_COFFEE: ClassVar[str] = '不占用上限的咖啡'
    STATUS_WITHOUT_BENEFIT: ClassVar[str] = '没有增益的咖啡'

    def __init__(self, ctx: ZContext):
        """
        喝咖啡
        """
        ZApplication.__init__(
            self,
            ctx=ctx,
            app_id=coffee_app_const.APP_ID,
            op_name=coffee_app_const.APP_NAME,
        )

        self.config: CoffeeConfig = self.ctx.run_context.get_config(
            app_id=coffee_app_const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.chosen_coffee: Coffee | None = None  # 选择的咖啡
        self.had_coffee_list: set[str] = set()  # 已经喝过的咖啡
        self.turn_compensator: AngleTurnCompensator = AngleTurnCompensator(self.ctx.controller)

    def handle_init(self) -> None:
        """
        执行前的初始化 由子类实现
        注意初始化要全面 方便一个指令重复使用
        """
        self.turn_compensator.reset()
        self.chosen_coffee = None
        self.had_coffee_list.clear()
        self.retried_transport: bool = False

    @node_from(from_name='等待咖啡店加载', success=False)
    @operation_node(name='传送', is_start_node=True)
    def transport(self) -> OperationRoundResult:
        if self.previous_node.name == '等待咖啡店加载':
            if self.retried_transport:
                return self.round_fail(status='等待咖啡店加载失败，重传送超限')
            self.retried_transport = True

        self.turn_compensator.clear_pending_sample()
        item = get_config_item_from_enum(CoffeeTransportPoint, self.config.transport_point)
        op = Transport(self.ctx, item.area_name, item.tp_name, wait_at_last=False)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='传送')
    @operation_node(name='等待大世界加载', node_max_retry_times=60)
    def wait_world(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '咖啡店', '点单')
        if result.is_success:
            return self.round_success(result.status)

        op = WaitNormalWorld(self.ctx, check_once=True)
        result = self.round_by_op_result(op.execute())
        if result.is_success:
            return self.round_success(result.status)

        return self.round_retry(status=result.status, wait=1)

    @node_from(from_name='等待大世界加载')
    @operation_node(name='移动交互', node_max_retry_times=10)
    def move_and_interact(self) -> OperationRoundResult:
        """
        六分街-咖啡店：转向正西后前移再交互
        澄辉坪-汀曼咖啡 / 布亚斯特城区-片刻闲：传送落点已正对入口，直接交互
        :return:
        """
        if self.config.transport_point == CoffeeTransportPoint.POINT_1.value.value:
            result = turn_to_angle(self, target_angle=180, turn_status='转向正西')
            if not result.is_success:
                return result
            self.ctx.controller.move_w(press=True, press_time=1, release=True)

        time.sleep(1) # 防止交互无效 issue #2405 #2395 #2328
        self.ctx.controller.interact(press=True, press_time=0.2, release=True)
        return self.round_success()

    @node_from(from_name='移动交互')
    @operation_node(name='等待咖啡店加载', node_max_retry_times=10)
    def wait_coffee_shop(self) -> OperationRoundResult:
        # 画面加载的时候，是滑动出现的，点单出现的时候，还未必能点击选中咖啡，因此要success_wait
        if self.config.transport_point == CoffeeTransportPoint.POINT_1.value.value:  #六分街-咖啡店
            return self.round_by_find_area(self.last_screenshot, '咖啡店', '点单',
                                           success_wait=1, retry_wait=1)

        result = self.round_by_find_area(self.last_screenshot, '咖啡店', '对话框标题-汀曼大师')
        if result.is_success:
            return self.round_success(status='对话点单', wait=3)  # 新版咖啡店
        return self.round_retry(status='等待对话框加载', wait=1)  # issue #2301

    @node_from(from_name='等待咖啡店加载', status='对话点单')
    @operation_node(name='对话选咖啡', node_max_retry_times=10)
    def dialog_choose_coffee(self) -> OperationRoundResult:
        """推进对话点单分支，直到出现咖啡选项或回到大世界"""
        # 标题会持续到对话结束，消失后按已喝过收尾
        result = self.round_by_find_area(self.last_screenshot, '咖啡店', '对话框标题-汀曼大师')
        if not result.is_success:
            return self.round_success(status='已喝过', wait=1)

        area = self.ctx.screen_loader.get_area('咖啡店', '右侧选项区域')
        options = self.ctx.ocr_service.get_ocr_result_map(
            image=self.last_screenshot, rect=area.rect, color_range=area.color_range,
        )
        order = self._match_dialog_order(options)
        if order is not None:
            chosen, text = order
            result = self.round_by_ocr_and_click(self.last_screenshot, text, area=area, lcs_percent=1)
            if not result.is_success:
                log.debug('咖啡店 | 饮品=%s 选项=%r 点击未成功，等待重试', chosen, text)
                return result
            log.info('咖啡店 | 已点击饮品=%s 选项=%r', chosen, text)
            self.chosen_coffee = self.ctx.compendium_service.name_2_coffee[chosen]
            self.had_coffee_list.add(chosen)
            if self.config.transport_point == CoffeeTransportPoint.POINT_3.value.value:
                return self.round_success(status='点单后跳过', wait=1)
            return self.round_success(status='已点单', wait=1)

        # 选项未加载或名称未识别时只推进标题，受节点重试上限约束。
        result = self.round_by_find_and_click_area(self.last_screenshot, '咖啡店', '对话框标题-汀曼大师')
        if result.is_success:
            return self.round_retry(status='继续对话', wait=1)
        return result

    def _match_dialog_order(self, options: dict[str, MatchResultList]) -> tuple[str, str] | None:
        """返回登记的饮品名和对应选项原文，不能按序号盲点每日饮品。"""
        candidates = self._get_coffee_to_choose()
        regular = self.config.regular_coffee

        def reject(reason: str) -> None:
            log.debug(
                '咖啡店 | 暂不点单 目标=%s 候选=%s 选项及位置数=%s 原因=%s',
                regular, candidates, {text: len(items) for text, items in options.items()}, reason,
            )

        if not options:
            reject('未识别到选项')
            return None

        # 保留额外咖啡和默认汀曼特调原有的容错。备选饮品需完整命中。
        fuzzy = candidates if regular == CoffeeChoice.TIN_MASTER.value.label else [
            name for name in candidates if name != regular
        ]
        name, matches = ocr_utils.match_word_list_by_priority(options, fuzzy)
        if name is not None:
            if len(matches) != 1:
                reject(f'{name} 匹配位置不唯一')
                return None
            if name != regular:
                if self._contains_other_drink(matches.max.data, name):
                    reject(f'{name} 选项混入其他饮品')
                    return None
                return name, matches.max.data

        if regular not in candidates:
            reject('目标已点过' if regular in self.had_coffee_list else '目标未登记')
            return None
        # 片刻闲的背景招牌会并入点单文字。完整名称可补足相似度匹配，仍需唯一定位一行。
        target = str_utils.remove_whitespace(gt(regular, 'game'))
        rows = [text for text in options if target in str_utils.remove_whitespace(text)
                or (name == regular and text == matches.max.data)]
        if not rows:
            reject('未命中目标')
            return None
        if len(rows) != 1 or len(options[rows[0]]) != 1:
            reject('目标位置不唯一')
            return None
        if self._contains_other_drink(rows[0], regular):
            reject('目标选项混入其他饮品')
            return None
        return regular, rows[0]

    def _contains_other_drink(self, text: str, selected: str) -> bool:
        """多个饮品合成一个识别框时，框中心不一定落在所选饮品上。"""
        def normalize(label: str) -> str:
            return str_utils.remove_whitespace(label).replace('(', '（').replace(')', '）')

        row = normalize(text)
        target = normalize(gt(selected, 'game'))
        # 「沙罗特调」也是「沙罗特调（淡）」的前缀，只在目标名称之外查找这个短名。
        remainder = row.replace(target, '', 1)
        for name in self.ctx.compendium_service.name_2_coffee:
            if name == selected:
                continue
            other = normalize(gt(name, 'game'))
            if other and other in (remainder if other in target else row):
                return True
        return False

    @node_from(from_name='等待大世界加载', status='点单')
    @node_from(from_name='等待咖啡店加载')
    @node_from(from_name='电量确认', status=STATUS_EXTRA_COFFEE)
    @operation_node(name='选择咖啡')
    def choose_coffee(self) -> OperationRoundResult:
        to_choose_list = self._get_coffee_to_choose()

        # from one_dragon.utils import debug_utils
        # screen = debug_utils.get_debug_image('424905412-5c9df2d3-186d-4be5-a610-865553fd6adb')
        area = self.ctx.screen_loader.get_area('咖啡店', '咖啡列表')
        part = cv2_utils.crop_image_only(self.last_screenshot, area.rect)
        mask = cv2.inRange(part,
                           np.array([220, 220, 220], dtype=np.uint8),
                           np.array([255, 255, 255], dtype=np.uint8))
        to_ocr = cv2.bitwise_and(part, part, mask=cv2_utils.dilate(mask, 5))

        ocr_result_map = self.ctx.ocr.run_ocr(to_ocr)
        ocr_result_list: list[str] = []
        mrl_list: list[MatchResultList] = []
        for ocr_result, mrl in ocr_result_map.items():
            ocr_result_list.append(ocr_result)
            mrl_list.append(mrl)

        for lcs_percent in [0.8, 0.6, 0.4]:
            for coffee_name in to_choose_list:
                results = difflib.get_close_matches(gt(coffee_name, 'game'), ocr_result_list, n=1)
                if results is None or len(results) == 0:
                    continue

                if not str_utils.find_by_lcs(gt(coffee_name, 'game'), results[0], percent=lcs_percent):
                    continue
                if self._contains_other_drink(results[0], coffee_name):
                    log.debug('咖啡店 | 跳过饮品=%s 选项=%r 混入其他饮品', coffee_name, results[0])
                    continue
                if coffee_name == CoffeeChoice.ALTERNATIVE.value.label and gt(coffee_name, 'game') not in results[0]:
                    continue

                # 对于浓淡二字特殊判断
                if coffee_name.find('浓') > -1 and results[0].find('浓') == -1:
                    continue
                if results[0].find('浓') > -1 and coffee_name.find('浓') == -1:
                    continue

                if coffee_name.find('淡') > -1 and results[0].find('淡') == -1:
                    continue
                if results[0].find('淡') > -1 and coffee_name.find('淡') == -1:
                    continue

                mrl = mrl_list[ocr_result_list.index(results[0])]
                time.sleep(0.5)  # 暂停半秒以防点不到咖啡
                if not self.ctx.controller.click(mrl.max.center + area.left_top + Point(0, -50)):
                    return self.round_retry(status='选择咖啡失败', wait=1)
                log.info('咖啡店 | 已点击饮品=%s 选项=%r', coffee_name, results[0])
                self.chosen_coffee = self.ctx.compendium_service.name_2_coffee[coffee_name]
                return self.round_success(self.chosen_coffee.coffee_name, wait=0.5)

        return self.round_retry(status='没找到目标咖啡', wait=1)

    def _get_coffee_to_choose(self) -> list[str]:
        """只点已登记且未喝过的饮品。正式饮品识别失败时不消耗次数改点另一杯。"""
        service = self.ctx.compendium_service
        names = [coffee.coffee_name for coffee in service.get_extra_coffee_list()]
        names.append(self.config.regular_coffee)
        return [name for name in names if name in service.name_2_coffee and name not in self.had_coffee_list]

    @node_from(from_name='选择咖啡')
    @operation_node(name='点单')
    def order_coffee(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(self.last_screenshot, '咖啡店', '点单')
        if result.is_success:
            self.had_coffee_list.add(self.chosen_coffee.coffee_name)
            if self.chosen_coffee.extra:
                return self.round_success(status=CoffeeApp.STATUS_EXTRA_COFFEE, wait=0.5)
            elif self.chosen_coffee.without_benefit:
                return self.round_success(status=CoffeeApp.STATUS_WITHOUT_BENEFIT, wait=0.5)
            else:
                return self.round_success(wait=3)
        return self.round_retry(wait=1)

    @node_from(from_name='点单', status=STATUS_EXTRA_COFFEE)
    @operation_node(name='不占用点单确认')
    def extra_order_confirm(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(self.last_screenshot, '咖啡店', '对话框确认')
        if result.is_success:
            return self.round_success(result.status, wait=1)

        result = self.round_by_find_and_click_area(self.last_screenshot, '咖啡店', '不可贪杯确认')
        if result.is_success:
            return self.round_success(result.status, wait=1)

        return self.round_retry(wait=1)

    @node_from(from_name='点单')
    @node_from(from_name='不占用点单确认')
    @node_from(from_name='对话选咖啡', status='点单后跳过')  # 片刻闲首次点单后的动画可在此跳过
    @operation_node(name='点单后跳过')
    def skip_after_order(self) -> OperationRoundResult:
        result = self.round_by_find_area(self.last_screenshot, '咖啡店', '电量确认')
        if result.is_success:
            return self.round_success(result.status)

        # 这个点击很怪 需要多点几次
        # 原因是绝区零逆天按钮, 需要先拖鼠标, 让鼠标显形才能点击
        result = self.round_by_find_area(self.last_screenshot, '咖啡店', '点单后跳过')
        if result.is_success:
            area = self.ctx.screen_loader.get_area('咖啡店', '点单后跳过')
            self.ctx.controller.drag_to(start=area.left_top, end=area.center, duration=0.2)
            self.ctx.controller.click()
            return self.round_success(result.status, wait=1)

        result = self.round_by_find_and_click_area(self.last_screenshot, '咖啡店', '不可贪杯确认')
        if result.is_success:
            return self.round_success(result.status, wait=1)

        return self.round_retry(result.status, wait=1)

    @node_from(from_name='点单后跳过')
    @node_from(from_name='对话选咖啡', status='已点单')
    @node_notify(when=NotifyTiming.CURRENT_SUCCESS)
    @operation_node(name='电量确认')
    def charge_confirm(self) -> OperationRoundResult:
        result = self.round_by_find_and_click_area(self.last_screenshot, '咖啡店', '电量确认')

        if result.is_success:
            if self.chosen_coffee.extra:
                return self.round_success(CoffeeApp.STATUS_EXTRA_COFFEE, wait=1)
            else:
                return self.round_success(wait=1)

        return self.round_retry(wait=1)

    @node_from(from_name='不占用点单确认', status='不可贪杯确认')  # 已经喝过了
    @node_from(from_name='点单后跳过', status='不可贪杯确认')  # 已经喝过了
    @node_from(from_name='对话选咖啡', status='已喝过')  # 已经喝过了
    @node_from(from_name='电量确认')
    @operation_node(name='返回大世界')
    def back_to_world(self) -> OperationRoundResult:
        op = BackToNormalWorld(self.ctx)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='返回大世界')
    @operation_node(name='结束后运行体力计划')
    def charge_plan_afterwards(self) -> OperationRoundResult:
        if self.config.run_charge_plan_afterwards:
            op = self.ctx.run_context.get_application(
                app_id=charge_plan_const.APP_ID,
                instance_idx=self.ctx.current_instance_idx,
                group_id=application_const.DEFAULT_GROUP_ID,
            )
            return self.round_by_op_result(op.execute())
        return self.round_success('无需运行')


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.run_context.start_running()
    app = CoffeeApp(ctx)
    app.chosen_coffee = ctx.compendium_service.name_2_coffee['汀曼特调']
    # app.had_coffee_list.add('沙罗特调（浓）')
    # app.choose_coffee()
    app.execute()


if __name__ == '__main__':
    __debug()
