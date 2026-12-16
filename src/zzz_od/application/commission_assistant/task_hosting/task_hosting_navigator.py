from __future__ import annotations

import time
from typing import ClassVar

from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.commission_assistant.task_hosting.tracking_utils import (
    TrackingDistanceTarget,
    detect_tracking_distance,
    read_task_track_info,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class TaskHostingNavigator(ZOperation):
    """任务托管模式下的追踪寻路与交互操作。

    核心闭环：
    1. 优先感知高优先级状态（进入战斗 / 切入对话剧情 / 出现交互按键 / 任务追踪清空），即时停步让权。
    2. 识别画面中的任务追踪距离标（XXm），水平转向对准屏幕中心并按距离动态控制步长前进。
    3. 视野内找不到距离标时，做 360° 分段扫描；扫完一圈仍找不到则返回 `未找到追踪点`，交由上层触发传送。
    4. 距离长时间无明显缩短时触发多方向脱困（左右平移 + 后退 + 转向绕行 + 闪避越障）。
    """

    STATUS_INTERACTED: ClassVar[str] = '已触发交互'
    STATUS_ENTER_BATTLE: ClassVar[str] = '进入战斗'
    STATUS_ENTER_DIALOG: ClassVar[str] = '进入对话或非探索画面'
    STATUS_TARGET_NOT_FOUND: ClassVar[str] = '未找到追踪点'
    STATUS_TASK_COMPLETED: ClassVar[str] = '无任务追踪'
    STATUS_STUCK_LIMIT: ClassVar[str] = '连续脱困超限'

    # 转向与前进参数（基于 1920x1080 屏幕中心 x=960，复用 BattleOpBase/LostVoidMoveByDet 标定经验）
    _X_DEAD_ZONE_PX: ClassVar[int] = 65
    _MAX_TURN_STEP: ClassVar[int] = 220
    _MIN_TURN_STEP: ClassVar[int] = 15
    _SCAN_TURN_STEP: ClassVar[int] = 220
    _SCAN_MAX_STEPS: ClassVar[int] = 9
    _MOVE_SPEED_M_PER_SEC: ClassVar[float] = 7.2
    _STUCK_CHECK_SECONDS: ClassVar[float] = 3.5
    _STUCK_PROGRESS_EPSILON_M: ClassVar[float] = 1.0

    def __init__(
        self,
        ctx: ZContext,
        allow_battle_zone_move: bool = False,
        max_stuck_times: int = 6,
        timeout_seconds: float = 120.0,
    ) -> None:
        """
        Args:
            ctx: 游戏运行上下文。
            allow_battle_zone_move: 是否允许在带普攻按键的自由探索战斗区（如剧情副本清怪后跑下一房间）内移动。
            max_stuck_times: 允许连续脱困的最大次数，超限后交由上层重新传送或重试。
            timeout_seconds: 单次寻路最长时长（秒），防止极端地形无限空转。
        """
        ZOperation.__init__(
            self,
            ctx,
            op_name=gt('任务托管-追踪寻路'),
            timeout_seconds=timeout_seconds,
            need_check_game_win=False,
        )
        self.allow_battle_zone_move: bool = allow_battle_zone_move
        self.max_stuck_times: int = max_stuck_times

        self._screen_center_x: float = ctx.controller.standard_width / 2
        self._last_distance: float | None = None
        self._progress_anchor_distance: float | None = None
        self._progress_anchor_time: float = 0.0
        self._scan_steps: int = 0
        self._stuck_times: int = 0
        self._near_target_rounds: int = 0
        self._lost_target_rounds: int = 0

    def handle_init(self) -> None:
        self._last_distance = None
        self._progress_anchor_distance = None
        self._progress_anchor_time = 0.0
        self._scan_steps = 0
        self._stuck_times = 0
        self._near_target_rounds = 0
        self._lost_target_rounds = 0

    @operation_node(name='追踪寻路', is_start_node=True)
    def navigate_step(self) -> OperationRoundResult:
        # 1. 优先响应交互按键（到达 NPC、门、机关或调查点）
        interact_res = self.round_by_find_area(self.last_screenshot, '战斗画面', '按键-交互')
        if interact_res.is_success:
            self._stop_all_movement()
            self.ctx.controller.interact(press=True, press_time=0.2)
            return self.round_success(status=self.STATUS_INTERACTED, wait=0.8)

        # 2. 确认弹窗或非探索画面（剧情/对话/菜单）出现时立刻交还主循环
        if self.round_by_find_area(self.last_screenshot, '委托助手', '对话框确认').is_success:
            self._stop_all_movement()
            return self.round_success(status=self.STATUS_ENTER_DIALOG, wait=0.2)

        world_screen = self.check_and_update_current_screen(
            self.last_screenshot,
            screen_name_list=['大世界-普通', '大世界-勘域'],
        )
        in_battle_hud = self._has_battle_hud()

        if world_screen is not None:
            # 在大世界下若任务追踪栏已清空，直接返回任务完成信号
            track_info = read_task_track_info(self.ctx, self.last_screenshot)
            if track_info.is_empty:
                self._stop_all_movement()
                return self.round_success(status=self.STATUS_TASK_COMPLETED, wait=0.3)
        elif in_battle_hud:
            if not self.allow_battle_zone_move:
                self._stop_all_movement()
                return self.round_success(status=self.STATUS_ENTER_BATTLE, wait=0.1)
        else:
            # 既不在大世界也没有战斗 HUD，说明已切入剧情/对话/加载/子界面
            self._stop_all_movement()
            return self.round_success(status=self.STATUS_ENTER_DIALOG, wait=0.2)

        # 3. 识别画面中的任务追踪距离标（XXm）
        target = detect_tracking_distance(self.ctx, self.last_screenshot, last_distance=self._last_distance)
        if target is None:
            return self._handle_no_target(in_battle_hud=in_battle_hud)

        self._scan_steps = 0
        self._lost_target_rounds = 0
        return self._move_towards_target(target)

    def _has_battle_hud(self) -> bool:
        """判断是否处于带普攻按钮的战斗/副本自由探索界面。"""
        return (
            self.ctx.auto_battle_context.is_normal_attack_btn_available(self.last_screenshot)
            or self.round_by_find_area(self.last_screenshot, '委托助手', '战斗-菜单').is_success
        )

    def _handle_no_target(self, in_battle_hud: bool) -> OperationRoundResult:
        """当前视野未检测到追踪标：先短暂停步防抖，再 360° 分段转向搜寻。"""
        self._stop_all_movement()
        self._lost_target_rounds += 1

        # 第一帧丢失先等一帧防 OCR 漏检
        if self._lost_target_rounds == 1 and self._last_distance is not None:
            return self.round_wait(status='短暂丢失追踪标，等待重检', wait=0.25)

        if self._scan_steps < self._SCAN_MAX_STEPS:
            self._scan_steps += 1
            self.ctx.controller.turn_by_distance(self._SCAN_TURN_STEP)
            return self.round_wait(
                status=f'旋转视角寻找追踪点 ({self._scan_steps}/{self._SCAN_MAX_STEPS})',
                wait=0.35,
            )

        # 副本战斗区里转完一圈没有追踪标，大概率已刷新敌人需要战斗
        if in_battle_hud:
            return self.round_success(status=self.STATUS_ENTER_BATTLE, wait=0.1)

        return self.round_success(status=self.STATUS_TARGET_NOT_FOUND, wait=0.2)

    def _move_towards_target(self, target: TrackingDistanceTarget) -> OperationRoundResult:
        now = time.monotonic()

        # 初始化或更新卡住进度锚点
        if self._progress_anchor_distance is None:
            self._progress_anchor_distance = target.distance
            self._progress_anchor_time = now
        elif self._progress_anchor_distance - target.distance >= self._STUCK_PROGRESS_EPSILON_M:
            self._progress_anchor_distance = target.distance
            self._progress_anchor_time = now
            self._stuck_times = 0

        self._last_distance = target.distance

        # 检测距离长时间无明显缩短 → 执行绕障脱困
        if (
            target.distance > 3.5
            and now - self._progress_anchor_time >= self._STUCK_CHECK_SECONDS
        ):
            self._stuck_times += 1
            log.info(
                '任务托管寻路疑似受阻 (距离 %.1fm)，执行第 %d/%d 次脱困',
                target.distance,
                self._stuck_times,
                self.max_stuck_times,
            )
            self._progress_anchor_time = now
            self._progress_anchor_distance = target.distance
            if self._stuck_times > self.max_stuck_times:
                self._stop_all_movement()
                return self.round_success(status=self.STATUS_STUCK_LIMIT, wait=0.3)
            self._escape_from_stuck()
            return self.round_wait(status=f'寻路脱困 {self._stuck_times}', wait=0.3)

        # 极近距离（<= 3m）且仍未识别出交互图标时，试探性触发一次交互并微调位置
        if target.distance <= 3.0:
            self._near_target_rounds += 1
            if self._near_target_rounds >= 2:
                self._stop_all_movement()
                self.ctx.controller.interact(press=True, press_time=0.2)
                self._near_target_rounds = 0
                return self.round_wait(status=f'近距尝试交互 ({target.distance:.1f}m)', wait=0.6)
        else:
            self._near_target_rounds = 0

        # 水平对准追踪标
        diff_x = target.center.x - self._screen_center_x
        if abs(diff_x) > self._X_DEAD_ZONE_PX:
            # 偏离较大时先停步转向，避免贴墙打转
            if abs(diff_x) > 220:
                self._stop_all_movement()
            turn_px = int(diff_x * 0.25)
            if abs(turn_px) < self._MIN_TURN_STEP:
                turn_px = self._MIN_TURN_STEP if diff_x > 0 else -self._MIN_TURN_STEP
            elif abs(turn_px) > self._MAX_TURN_STEP:
                turn_px = self._MAX_TURN_STEP if diff_x > 0 else -self._MAX_TURN_STEP
            self.ctx.controller.turn_by_distance(turn_px)
            if abs(diff_x) > 220:
                return self.round_wait(status=f'转向对准追踪点 ({target.distance:.1f}m)', wait=0.25)

        # 按距离计算受控步长前进：远距加快，近距放缓防冲过交互点
        if target.distance <= 6.0:
            step_seconds = min(max(target.distance / self._MOVE_SPEED_M_PER_SEC, 0.2), 0.55)
        elif target.distance <= 20.0:
            step_seconds = min(target.distance / self._MOVE_SPEED_M_PER_SEC, 1.2)
        else:
            step_seconds = min(target.distance / self._MOVE_SPEED_M_PER_SEC, 1.8)

        self.ctx.controller.move_w(press=True, press_time=step_seconds, release=True)
        return self.round_wait(
            status=f'朝追踪点移动 {target.distance:.1f}m',
            wait=0.15,
        )

    def _escape_from_stuck(self) -> None:
        """多策略脱困：交替向左右侧移 + 后退 + 转向绕过障碍物。"""
        self._stop_all_movement()
        # 先轻微后退脱离碰撞体
        self.ctx.controller.move_s(press=True, press_time=0.45, release=True)
        # 奇数次向右绕行，偶数次向左绕行，避免在同一角落反复撞墙
        if self._stuck_times % 2 == 1:
            self.ctx.controller.move_d(press=True, press_time=0.7, release=True)
            self.ctx.controller.turn_by_distance(120)
        else:
            self.ctx.controller.move_a(press=True, press_time=0.7, release=True)
            self.ctx.controller.turn_by_distance(-120)
        self.ctx.controller.move_w(press=True, press_time=0.7, release=True)

    def _stop_all_movement(self) -> None:
        self.ctx.controller.stop_moving_forward()

    def handle_pause(self) -> None:
        ZOperation.handle_pause(self)
        self._stop_all_movement()

    def after_operation_done(self, result: OperationResult) -> None:
        self._stop_all_movement()
        ZOperation.after_operation_done(self, result)
