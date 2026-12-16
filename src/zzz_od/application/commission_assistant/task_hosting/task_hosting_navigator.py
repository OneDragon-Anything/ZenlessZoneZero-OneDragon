from __future__ import annotations

import math
import time
from typing import ClassVar

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_base import OperationResult
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.commission_assistant.task_hosting.tracking_utils import (
    MiniMapGuidance,
    TrackingDistanceTarget,
    detect_minimap_guidance,
    detect_tracking_target,
    is_interact_btn_active,
    read_task_track_info,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation


class TaskHostingNavigator(ZOperation):
    """任务托管模式下的连续闭环追踪寻路操作（复用 LostVoidMoveByDet 成熟控制机制）。

    核心改进：
    1. 混合视觉锁定：优先调用 `LostVoidDetector` YOLO 毫秒级检测距离标 + 任务标颜色特征 + 局部 OCR，
       并结合屏幕位置连续性防止在多个距离标间横跳。
    2. 在线自适应转向校准（复用 `LostVoidMoveByDet.turn_to_target` 算法）：
       静止对准时按实际像素位移在线校准转向比例，过冲即折半抑制并插入稳定帧；移动中做保守跟随（max_turn=15）。
    3. 连续前进控制：对准后调用 `start_moving_forward()` 持续按住前进，以 10Hz 高频边走边微调，告别脉冲盲走。
    4. 视觉位移判卡死：仅在持续前进期间且目标画面位置与距离均无进展时才累积脱困计数，转向阶段绝不误判脱困；
       脱困采用 `LostVoidMoveByDet` 渐进后退+交替侧移绕障策略，不胡乱甩偏镜头。
    """

    STATUS_INTERACTED: ClassVar[str] = '已触发交互'
    STATUS_ENTER_BATTLE: ClassVar[str] = '进入战斗'
    STATUS_ENTER_DIALOG: ClassVar[str] = '进入对话或非探索画面'
    STATUS_TARGET_NOT_FOUND: ClassVar[str] = '未找到追踪点'
    STATUS_TASK_COMPLETED: ClassVar[str] = '无任务追踪'
    STATUS_STUCK_LIMIT: ClassVar[str] = '连续脱困超限'

    # 转向与控制参数（与 LostVoidMoveByDet 对齐）
    _X_DEAD_ZONE_PX: ClassVar[int] = 50
    _X_SETTLE_ZONE_PX: ClassVar[int] = 120
    _X_STOP_AND_ALIGN_PX: ClassVar[int] = 260
    _SCAN_TURN_STEP: ClassVar[int] = 200
    _SCAN_MAX_STEPS: ClassVar[int] = 10
    _STATIC_POS_EPSILON_PX: ClassVar[float] = 12.0
    _STATIC_DIST_EPSILON_M: ClassVar[float] = 0.5
    _STUCK_STATIC_FRAMES: ClassVar[int] = 16  # 持续前进中约 2.5s 无视觉/距离进展才触发脱困

    def __init__(
        self,
        ctx: ZContext,
        allow_battle_zone_move: bool = False,
        max_stuck_times: int = 6,
        suppress_initial_interact: bool = False,
        timeout_seconds: float = 120.0,
    ) -> None:
        """
        Args:
            ctx: 游戏运行上下文。
            allow_battle_zone_move: 是否允许在带普攻按键的自由探索战斗区（如剧情副本清怪后跑下一房间）内移动。
            max_stuck_times: 允许连续脱困的最大次数，超限后交由上层重新按 V 定位或传送。
            suppress_initial_interact: 刚从非任务推进的短对话返回时设为 True，避免原地无限重复点同一个路人 NPC。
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
        self.suppress_initial_interact: bool = suppress_initial_interact

        self._screen_center_x: float = ctx.controller.standard_width / 2
        self._is_moving: bool = False
        self._move_started_at: float = 0.0
        self._last_target_center: Point | None = None
        self._last_distance: float | None = None
        self._static_anchor_center: Point | None = None
        self._static_anchor_distance: float | None = None
        self._static_move_frames: int = 0
        self._scan_steps: int = 0
        self._stuck_times: int = 0
        self._prefer_left_escape: bool = True
        self._near_target_rounds: int = 0
        self._lost_target_rounds: int = 0
        self._frame_count: int = 0

        # 在线自适应转向校准状态（复用 LostVoidMoveByDet）
        self._last_align_x: float | None = None
        self._last_actual_turn_dx: int = 0
        self._estimated_turn_ratio: float = 0.2
        self._turn_calibration_count: int = 1
        self._turn_settle_frames: int = 0
        # 静态 HUD 误检黑名单：若连续多次大幅转向后目标 X 坐标纹丝不动，则拉黑该屏幕位置
        self._align_no_move_count: int = 0
        self._ignored_hud_centers: list[Point] = []
        # 丢标后的扫描方向记忆（+1=右转，-1=左转），避免把滑出左边缘的目标又往右转回身后
        self._scan_direction: int = 1
        # 小地图连续导航的星标位移锚点与色系锁定
        self._minimap_anchor_offset: Point | None = None
        self._minimap_static_frames: int = 0
        self._minimap_locked_color: str | None = None

    def handle_init(self) -> None:
        self._is_moving = False
        self._move_started_at = 0.0
        self._last_target_center = None
        self._last_distance = None
        self._static_anchor_center = None
        self._static_anchor_distance = None
        self._static_move_frames = 0
        self._scan_steps = 0
        self._stuck_times = 0
        self._prefer_left_escape = True
        self._near_target_rounds = 0
        self._lost_target_rounds = 0
        self._frame_count = 0
        self._align_no_move_count = 0
        self._ignored_hud_centers = []
        self._scan_direction = 1
        self._minimap_anchor_offset = None
        self._minimap_static_frames = 0
        self._minimap_locked_color = None
        self._reset_turn_calibration()

    def _reset_turn_calibration(self) -> None:
        self._last_align_x = None
        self._last_actual_turn_dx = 0
        self._turn_settle_frames = 0
        self._align_no_move_count = 0

    def _reset_minimap_stuck(self, guidance: MiniMapGuidance | None = None) -> None:
        self._minimap_static_frames = 0
        self._minimap_anchor_offset = guidance.star_offset if guidance is not None else None

    def _reset_stuck_anchor(self, target: TrackingDistanceTarget | None = None) -> None:
        self._static_move_frames = 0
        if target is not None:
            self._static_anchor_center = target.center
            self._static_anchor_distance = target.distance
        else:
            self._static_anchor_center = None
            self._static_anchor_distance = None

    def _can_auto_interact(self) -> bool:
        """若本轮启动时开启了防重复交互保护，需先走动一段距离或极近目标后才允许再次触发交互。"""
        if not self.suppress_initial_interact:
            return True
        if self._move_started_at > 0 and (time.monotonic() - self._move_started_at) >= 1.5:
            self.suppress_initial_interact = False
            return True
        if self._last_distance is not None and self._last_distance <= 3.5:
            self.suppress_initial_interact = False
            return True
        return False

    @operation_node(name='追踪寻路', is_start_node=True)
    def navigate_step(self) -> OperationRoundResult:
        self._frame_count += 1

        # 1. 优先响应“点亮态”交互按键（受防重复交互保护约束）
        if self._can_auto_interact() and is_interact_btn_active(self.ctx, self.last_screenshot):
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
            # 高频移动中每 8 帧检查一次左上角任务追踪栏，避免每帧额外 OCR 拖慢 10Hz 转向闭环
            if self._frame_count == 1 or self._frame_count % 8 == 0:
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

        # 3. 大世界优先使用右上角小地图 360° 导航（直接跟踪游戏自带虚线路径与星标，无惧目标在身后或绕障）
        if world_screen is not None:
            mm_guidance = detect_minimap_guidance(
                self.last_screenshot,
                preferred_color=self._minimap_locked_color,
            )
            if mm_guidance is not None:
                self._minimap_locked_color = mm_guidance.color_name
                self._scan_steps = 0
                self._lost_target_rounds = 0
                return self._steer_by_minimap(mm_guidance)

        # 4. 无小地图或小地图无任务星标时（如室内/空洞/副本），回退至 3D 距离标追踪
        should_read_dist = (not self._is_moving) or (self._frame_count % 3 == 0)
        target = detect_tracking_target(
            self.ctx,
            self.last_screenshot,
            last_center=self._last_target_center,
            last_distance=self._last_distance,
            use_yolo=True,
            read_yolo_distance=should_read_dist,
            require_verified_distance=not self._is_moving,
            ignore_centers=self._ignored_hud_centers,
        )
        if target is None:
            return self._handle_no_target(in_battle_hud=in_battle_hud)

        # 若本帧跳过了局部距离 OCR，沿用上一次有效距离用于近距交互判断
        if target.distance is None and self._last_distance is not None:
            target.distance = self._last_distance

        self._scan_steps = 0
        self._lost_target_rounds = 0
        return self._steer_and_move(target)

    def _steer_by_minimap(self, guidance: MiniMapGuidance) -> OperationRoundResult:
        """基于小地图视野扇形与游戏导航虚线/星标的 360° 闭环寻路。"""
        diff = guidance.angle_diff_ccw
        mode_tag = '虚线' if guidance.has_path_dots else '星标'

        # 1. 极近星标（小地图半径 <= 26px）时，尝试主动交互
        if guidance.star_distance_px <= 26.0 and self._can_auto_interact():
            self._near_target_rounds += 1
            if self._near_target_rounds >= 3:
                self._stop_all_movement()
                self.ctx.controller.interact(press=True, press_time=0.2)
                self._near_target_rounds = 0
                return self.round_wait(status=f'小地图近距尝试交互 (r={guidance.star_distance_px:.0f})', wait=0.6)
        else:
            self._near_target_rounds = 0

        # 2. 角度偏差较大时停步转向：直接按 game_config.turn_dx 换算像素步长，1~2 帧即可对准
        need_stationary_turn = (
            (not self._is_moving and abs(diff) > 22.0)
            or (self._is_moving and abs(diff) > 55.0)
        )
        if need_stationary_turn:
            if self._is_moving:
                self._stop_all_movement()
            self._reset_minimap_stuck(guidance)
            turn_px = int(self.ctx.game_config.turn_dx * diff * 0.85)
            if turn_px == 0:
                turn_px = -15 if diff > 0 else 15
            turn_px = max(-220, min(220, turn_px))
            self.ctx.controller.turn_by_distance(turn_px)
            return self.round_wait(
                status=f'小地图对准 ({guidance.color_name}/{mode_tag} diff={diff:+.1f}° r={guidance.star_distance_px:.0f})',
                wait_round_time=0.18,
            )

        # 3. 持续前进期间按小地图星标相对位移判卡死
        if self._is_moving:
            if self._minimap_anchor_offset is None:
                self._reset_minimap_stuck(guidance)
            else:
                moved_mm = math.hypot(
                    guidance.star_offset.x - self._minimap_anchor_offset.x,
                    guidance.star_offset.y - self._minimap_anchor_offset.y,
                )
                if moved_mm >= 3.0:
                    self._reset_minimap_stuck(guidance)
                    self._stuck_times = 0
                else:
                    self._minimap_static_frames += 1
                    if self._minimap_static_frames >= self._STUCK_STATIC_FRAMES:
                        self._stuck_times += 1
                        log.info(
                            '小地图连续导航受阻 (%s diff=%+.1f° r=%.0f)，执行第 %d/%d 次脱困',
                            guidance.color_name,
                            diff,
                            guidance.star_distance_px,
                            self._stuck_times,
                            self.max_stuck_times,
                        )
                        self._stop_all_movement()
                        self._reset_minimap_stuck()
                        if self._stuck_times > self.max_stuck_times:
                            return self.round_success(status=self.STATUS_STUCK_LIMIT, wait=0.3)
                        self._escape_from_stuck()
                        return self.round_wait(status=f'寻路脱困 {self._stuck_times}', wait=0.25)

        # 4. 边走边微调朝向 + 持续按住前进
        if abs(diff) > 8.0:
            turn_px = int(self.ctx.game_config.turn_dx * diff * 0.45)
            turn_px = max(-45, min(45, turn_px))
            if turn_px != 0:
                self.ctx.controller.turn_by_distance(turn_px)

        if not self._is_moving:
            self._start_moving_forward()
            self._reset_minimap_stuck(guidance)

        return self.round_wait(
            status=f'小地图导航 ({guidance.color_name}/{mode_tag} diff={diff:+.1f}° r={guidance.star_distance_px:.0f})',
            wait_round_time=0.12,
        )

    def _has_battle_hud(self) -> bool:
        """判断是否处于带普攻按钮的战斗/副本自由探索界面。"""
        return (
            self.ctx.auto_battle_context.is_normal_attack_btn_available(self.last_screenshot)
            or self.round_by_find_area(self.last_screenshot, '委托助手', '战斗-菜单').is_success
        )

    def _handle_no_target(self, in_battle_hud: bool) -> OperationRoundResult:
        """当前视野未检测到追踪标：先短暂停步防抖，再 360° 分段转向搜寻。"""
        self._lost_target_rounds += 1
        # 连续移动中偶发 1~2 帧漏检先不急着刹停，等待重检防抖
        if self._lost_target_rounds <= 2 and self._last_target_center is not None:
            if self._lost_target_rounds == 2:
                self._stop_all_movement()
            return self.round_wait(status='短暂丢失追踪标，等待重检', wait_round_time=0.15)

        self._stop_all_movement()
        self._reset_turn_calibration()
        self._reset_stuck_anchor()

        if self._scan_steps < self._SCAN_MAX_STEPS:
            self._scan_steps += 1
            self.ctx.controller.turn_by_distance(self._SCAN_TURN_STEP * self._scan_direction)
            return self.round_wait(
                status=f'旋转视角寻找追踪点 ({self._scan_steps}/{self._SCAN_MAX_STEPS})',
                wait=0.3,
            )

        # 副本战斗区里转完一圈没有追踪标，大概率已刷新敌人需要战斗
        if in_battle_hud:
            return self.round_success(status=self.STATUS_ENTER_BATTLE, wait=0.1)

        return self.round_success(status=self.STATUS_TARGET_NOT_FOUND, wait=0.2)

    def _steer_and_move(self, target: TrackingDistanceTarget) -> OperationRoundResult:
        diff_x = target.center.x - self._screen_center_x
        if abs(diff_x) > self._X_DEAD_ZONE_PX:
            self._scan_direction = 1 if diff_x > 0 else -1
        dist_label = f'{target.distance:.1f}m' if target.distance is not None else '?'

        # 1. 极近距离（<= 3m）且仍未亮起交互键时，停步并尝试触发一次交互
        if target.distance is not None and target.distance <= 3.0 and self._can_auto_interact():
            self._near_target_rounds += 1
            if self._near_target_rounds >= 3:
                self._stop_all_movement()
                self.ctx.controller.interact(press=True, press_time=0.2)
                self._near_target_rounds = 0
                return self.round_wait(status=f'近距尝试交互 ({dist_label})', wait=0.6)
        else:
            self._near_target_rounds = 0

        # 2. 偏离过大或尚未开始移动且未对准时：停步执行自适应精确对准（不计入脱困计时）
        need_stationary_align = (
            (not self._is_moving and abs(diff_x) > self._X_SETTLE_ZONE_PX)
            or (self._is_moving and abs(diff_x) > self._X_STOP_AND_ALIGN_PX)
        )
        if need_stationary_align:
            if self._is_moving:
                self._stop_all_movement()
            self._reset_stuck_anchor(target)
            # 若连续 3 次大幅转向后目标 X 坐标仍几乎不变，说明命中了静态屏幕 HUD 图标而非 3D 任务标
            if (
                self._last_align_x is not None
                and abs(self._last_actual_turn_dx) >= 20
                and abs(target.center.x - self._last_align_x) < 5.0
            ):
                self._align_no_move_count += 1
                if self._align_no_move_count >= 3:
                    log.info(
                        '检测到静态 HUD 误检坐标 %s (转向后位置不变)，已加入本次屏蔽列表',
                        target.center,
                    )
                    self._ignored_hud_centers.append(target.center)
                    self._last_target_center = None
                    self._reset_turn_calibration()
                    return self.round_wait(status='过滤静态HUD误检，重新寻标', wait_round_time=0.15)
            else:
                self._align_no_move_count = 0

            self._turn_to_target(target.center, is_moving=False)
            self._last_target_center = target.center
            if target.distance is not None:
                self._last_distance = target.distance
            return self.round_wait(
                status=f'对准追踪点 ({target.source} {dist_label} dx={int(diff_x)})',
                wait_round_time=0.18,
            )

        # 3. 持续移动期间的视觉位移/距离卡住判定
        if self._is_moving and self._check_stuck_while_moving(target):
            self._stuck_times += 1
            log.info(
                '任务托管连续寻路受阻 (%s %s center=%s)，执行第 %d/%d 次脱困',
                target.source,
                dist_label,
                target.center,
                self._stuck_times,
                self.max_stuck_times,
            )
            self._stop_all_movement()
            self._reset_stuck_anchor()
            self._reset_turn_calibration()
            if self._stuck_times > self.max_stuck_times:
                return self.round_success(status=self.STATUS_STUCK_LIMIT, wait=0.3)
            self._escape_from_stuck()
            return self.round_wait(status=f'寻路脱困 {self._stuck_times}', wait=0.25)

        # 4. 边走边保守微调方向 + 持续按住前进（复用 LostVoidMoveByDet 10Hz 闭环）
        self._turn_to_target(target.center, is_moving=True)
        if not self._is_moving:
            self._start_moving_forward()
            self._reset_stuck_anchor(target)

        self._last_target_center = target.center
        if target.distance is not None:
            self._last_distance = target.distance

        return self.round_wait(
            status=f'连续追踪移动 ({target.source} {dist_label} dx={int(diff_x)})',
            wait_round_time=0.1,
        )

    def _turn_to_target(self, target_center: Point, is_moving: bool) -> bool:
        """复用 LostVoidMoveByDet 的在线自适应转向校准与过冲抑制算法。"""
        if is_moving:
            min_turn = 5
            max_turn = 15
        else:
            min_turn = 5
            max_turn = 200

        diff_x = target_center.x - self._screen_center_x
        if abs(diff_x) <= self._X_DEAD_ZONE_PX:
            return False

        should_update_status = True
        if not is_moving and self._last_align_x is not None and self._last_actual_turn_dx != 0:
            last_diff_x = self._last_align_x - self._screen_center_x
            actual_pixel_moved = last_diff_x - diff_x

            # 过冲穿越中心点：立即折半抑制比例并插入 1 帧稳定期，防止左右横跳
            if last_diff_x * diff_x < 0:
                self._estimated_turn_ratio = max(0.02, self._estimated_turn_ratio * 0.5)
                self._turn_settle_frames = 1
            elif abs(actual_pixel_moved) > 5 and (self._last_actual_turn_dx * actual_pixel_moved > 0):
                # 仅当转向后目标确实朝屏幕中心靠近时才更新校准比例，防止身后贴边图标反向污染比例
                current_ratio = abs(self._last_actual_turn_dx / actual_pixel_moved)
                current_ratio = min(max(current_ratio, 0.02), 0.5)
                if self._turn_calibration_count == 1:
                    self._estimated_turn_ratio = current_ratio
                else:
                    n = self._turn_calibration_count
                    self._estimated_turn_ratio = (
                        self._estimated_turn_ratio * (n - 1) + current_ratio
                    ) / n
                self._turn_calibration_count += 1

        if not is_moving and self._turn_settle_frames > 0 and abs(diff_x) < self._X_SETTLE_ZONE_PX:
            self._turn_settle_frames -= 1
            should_update_status = False
            turn_dx = 0
        elif not is_moving and self._turn_calibration_count == 1:
            # 首次侦察步（小步探明当前鼠标灵敏度，避免首帧暴冲）
            turn_dx = 25 if diff_x > 0 else -25
            self._turn_calibration_count += 1
        else:
            turn_dx = int(diff_x * self._estimated_turn_ratio)

        if 0 < abs(turn_dx) < min_turn:
            if not is_moving and abs(diff_x) < self._X_SETTLE_ZONE_PX:
                turn_dx = 0
            else:
                turn_dx = min_turn if turn_dx > 0 else -min_turn
        elif abs(turn_dx) > max_turn:
            turn_dx = max_turn if turn_dx > 0 else -max_turn

        if turn_dx == 0:
            return False

        if not is_moving and should_update_status:
            self._last_align_x = target_center.x
            self._last_actual_turn_dx = turn_dx

        self.ctx.controller.move_mouse_relative(turn_dx, 0)
        return True

    def _check_stuck_while_moving(self, target: TrackingDistanceTarget) -> bool:
        """仅在持续前进期间检测目标画面位移与距离进展，避免误判脱困。"""
        if self._static_anchor_center is None:
            self._reset_stuck_anchor(target)
            return False

        moved_px = math.hypot(
            target.center.x - self._static_anchor_center.x,
            target.center.y - self._static_anchor_center.y,
        )
        dist_improved = (
            self._static_anchor_distance is not None
            and target.distance is not None
            and (self._static_anchor_distance - target.distance) >= self._STATIC_DIST_EPSILON_M
        )

        if moved_px >= self._STATIC_POS_EPSILON_PX or dist_improved:
            self._reset_stuck_anchor(target)
            if dist_improved:
                self._stuck_times = 0
            return False

        self._static_move_frames += 1
        return self._static_move_frames >= self._STUCK_STATIC_FRAMES

    def _escape_from_stuck(self) -> None:
        """复用 LostVoidMoveByDet 渐进式脱困：按次序递增后退+交替侧移绕障，不大幅甩偏朝向。"""
        escape_phase = (self._stuck_times - 1) % 6
        backward_time = min(0.35 + escape_phase * 0.25, 1.4)
        side_time = min(0.45 + escape_phase * 0.2, 1.5)
        forward_time = min(0.35 + escape_phase * 0.15, 1.0)

        self.ctx.controller.move_s(press=True, press_time=backward_time, release=True)
        if self._prefer_left_escape:
            self.ctx.controller.move_a(press=True, press_time=side_time, release=True)
        else:
            self.ctx.controller.move_d(press=True, press_time=side_time, release=True)
        self._prefer_left_escape = not self._prefer_left_escape
        self.ctx.controller.move_w(press=True, press_time=forward_time, release=True)

    def _start_moving_forward(self) -> None:
        if not self._is_moving:
            self._is_moving = True
            self._move_started_at = time.monotonic()
            self.ctx.controller.start_moving_forward()

    def _stop_all_movement(self) -> None:
        self._is_moving = False
        self.ctx.controller.stop_moving_forward()

    def handle_pause(self) -> None:
        ZOperation.handle_pause(self)
        self._stop_all_movement()

    def after_operation_done(self, result: OperationResult) -> None:
        self._stop_all_movement()
        ZOperation.after_operation_done(self, result)
