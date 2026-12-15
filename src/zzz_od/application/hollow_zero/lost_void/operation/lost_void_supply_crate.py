from typing import ClassVar

from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log
from zzz_od.application.hollow_zero.lost_void.context.lost_void_supply_crate_detector import (
    LostVoidSupplyCrateTarget,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class LostVoidSupplyCrate(ZOperation):
    """迷失之地挑战结束后寻找并击破场景里的物资箱。

    挑战区战斗结束后，除感叹号/白点/入口外还会留下带青色「X」标记的物资箱。
    旧流程只识别 YOLO 的三类入口标记就离开当前区域，物资箱不会被处理。
    这里在挑战区战斗结束后、回到常规层间识别前执行：搜索物资箱、转向靠近并用普通攻击击破，
    全部处理完后返回；超过搜索/超时上限也返回，避免奖励收集拖死主流程。
    """

    STATUS_FOUND: ClassVar[str] = '发现物资箱'
    STATUS_NONE: ClassVar[str] = '未发现物资箱'
    STATUS_APPROACH_DONE: ClassVar[str] = '进入攻击距离'
    STATUS_APPROACH_LOST: ClassVar[str] = '丢失物资箱'
    STATUS_ATTACKED: ClassVar[str] = '物资箱已击破'
    STATUS_LEFT_WORLD: ClassVar[str] = '离开大世界'

    SEARCH_TURN_TIMES: int = 12
    SEARCH_TURN_DISTANCE: float = -200
    SEARCH_TURN_WAIT: float = 0.2
    APPROACH_MOVE_TIME: float = 0.25
    APPROACH_WAIT: float = 0.15
    ATTACK_WIDTH: int = 150
    TURN_TOLERANCE: int = 80
    TURN_RATIO: float = 0.17
    MAX_TURN_DISTANCE: float = 200
    ATTACK_PRESS_TIME: float = 0.1
    ATTACK_WAIT: float = 0.4

    def __init__(self, ctx: ZContext) -> None:
        ZOperation.__init__(self, ctx, op_name='迷失之地-物资箱', timeout_seconds=60)
        self.detector = ctx.lost_void.supply_crate_detector
        self.search_turn_times: int = 0
        self.approach_steps: int = 0
        self.attack_times: int = 0
        self.miss_times: int = 0

    def _pick_target(
        self,
        target_list: list[LostVoidSupplyCrateTarget],
    ) -> LostVoidSupplyCrateTarget | None:
        """优先处理离屏幕中心最近的物资箱，减少转向耗时。"""
        if len(target_list) == 0:
            return None
        screen_center_x = self.ctx.controller.standard_width / 2
        return min(target_list, key=lambda target: abs(target.rect.center.x - screen_center_x))

    def _turn_to_target(self, target: LostVoidSupplyCrateTarget) -> bool:
        """把物资箱转到画面中央；返回本轮是否执行了转向。"""
        screen_center_x = self.ctx.controller.standard_width / 2
        diff_x = target.rect.center.x - screen_center_x
        if abs(diff_x) <= self.TURN_TOLERANCE:
            return False

        turn_distance = diff_x * self.TURN_RATIO
        if turn_distance > self.MAX_TURN_DISTANCE:
            turn_distance = self.MAX_TURN_DISTANCE
        elif turn_distance < -self.MAX_TURN_DISTANCE:
            turn_distance = -self.MAX_TURN_DISTANCE
        self.ctx.controller.turn_by_distance(turn_distance)
        return True

    @node_from(from_name='击破物资箱', status=STATUS_ATTACKED)
    @node_from(from_name='接近物资箱', status=STATUS_APPROACH_LOST)
    @operation_node(name='寻找物资箱', is_start_node=True, timeout_seconds=20)
    def search_crate(self) -> OperationRoundResult:
        if not self.ctx.lost_void.in_normal_world(self.last_screenshot):
            return self.round_success(self.STATUS_LEFT_WORLD)

        target = self._pick_target(self.detector.detect(self.last_screenshot))
        if target is not None:
            self.approach_steps = 0
            self.attack_times = 0
            self.miss_times = 0
            log.info(
                '识别到物资箱 center=(%s,%s) width=%s confidence=%.2f',
                target.rect.center.x,
                target.rect.center.y,
                target.rect.width,
                target.confidence,
            )
            return self.round_success(self.STATUS_FOUND)

        if self.search_turn_times >= self.SEARCH_TURN_TIMES:
            log.info('物资箱搜索结束：已转动 %s 次，未再发现物资箱', self.search_turn_times)
            return self.round_success(self.STATUS_NONE)

        self.search_turn_times += 1
        self.ctx.controller.turn_by_distance(self.SEARCH_TURN_DISTANCE)
        return self.round_wait('转动寻找物资箱', wait=self.SEARCH_TURN_WAIT)

    @node_from(from_name='寻找物资箱', status=STATUS_FOUND)
    @operation_node(name='接近物资箱', timeout_seconds=25)
    def approach_crate(self) -> OperationRoundResult:
        if not self.ctx.lost_void.in_normal_world(self.last_screenshot):
            return self.round_success(self.STATUS_LEFT_WORLD)

        target = self._pick_target(self.detector.detect(self.last_screenshot))
        if target is None:
            if self.approach_steps > 0:
                # 已走近后标记消失，通常是贴得太近导致 X 标记超出画面，直接进入攻击确认
                return self.round_success(self.STATUS_APPROACH_DONE)
            return self.round_success(self.STATUS_APPROACH_LOST)

        if target.rect.width >= self.ATTACK_WIDTH:
            return self.round_success(self.STATUS_APPROACH_DONE)

        if self._turn_to_target(target):
            return self.round_wait('转向物资箱', wait=0.2)

        self.ctx.controller.move_w(
            press=True,
            press_time=self.APPROACH_MOVE_TIME,
            release=True,
        )
        self.approach_steps += 1
        return self.round_wait('接近物资箱', wait=self.APPROACH_WAIT)

    @node_from(from_name='接近物资箱', status=STATUS_APPROACH_DONE)
    @operation_node(name='击破物资箱', timeout_seconds=15)
    def attack_crate(self) -> OperationRoundResult:
        if not self.ctx.lost_void.in_normal_world(self.last_screenshot):
            return self.round_success(self.STATUS_LEFT_WORLD)

        target = self._pick_target(self.detector.detect(self.last_screenshot))
        if target is None:
            self.miss_times += 1
            if self.miss_times >= 2:
                log.info('物资箱标记连续消失，判定物资箱已击破')
                return self.round_success(self.STATUS_ATTACKED)
            # 太近时 X 标记可能已出画，补一次攻击确认
            self.ctx.controller.normal_attack(
                press=True,
                press_time=self.ATTACK_PRESS_TIME,
                release=True,
            )
            return self.round_wait('确认物资箱状态', wait=self.ATTACK_WAIT)

        self.miss_times = 0
        if self._turn_to_target(target):
            return self.round_wait('调整攻击朝向', wait=0.2)

        # 前几刀仍不够近时先补半步，避免普通攻击打空
        if target.rect.width < self.ATTACK_WIDTH and self.attack_times >= 3:
            self.ctx.controller.move_w(
                press=True,
                press_time=self.APPROACH_MOVE_TIME,
                release=True,
            )
            return self.round_wait('补近物资箱', wait=self.APPROACH_WAIT)

        self.ctx.controller.normal_attack(
            press=True,
            press_time=self.ATTACK_PRESS_TIME,
            release=True,
        )
        self.attack_times += 1
        return self.round_wait('普通攻击物资箱', wait=self.ATTACK_WAIT)
