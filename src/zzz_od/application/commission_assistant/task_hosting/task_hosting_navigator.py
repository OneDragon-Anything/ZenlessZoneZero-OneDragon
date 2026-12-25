from __future__ import annotations

import math
import time
from typing import ClassVar

import cv2
import numpy as np
from cv2.typing import MatLike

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
    detect_overworld_screen,
    detect_staircase_pattern,
    detect_tracking_target,
    is_closed_door_prompt,
    is_hdd_terminal_prompt,
    is_interact_btn_active,
    is_photo_target_detected,
    is_task_complete_banner,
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
    STATUS_PHOTO_TARGET: ClassVar[str] = '发现拍照目标'
    STATUS_ENTER_BATTLE: ClassVar[str] = '进入战斗'
    STATUS_ENTER_DIALOG: ClassVar[str] = '进入对话或非探索画面'
    STATUS_TARGET_NOT_FOUND: ClassVar[str] = '未找到追踪点'
    STATUS_TASK_COMPLETED: ClassVar[str] = '无任务追踪'
    STATUS_COMPLETE_BANNER: ClassVar[str] = '检测到任务完成横幅'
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
        pause_in_background: bool = False,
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
        self._pause_in_background: bool = pause_in_background
        self._bg_paused_at: float | None = None

        self._screen_center_x: float = ctx.controller.standard_width / 2
        self._is_moving: bool = False
        self._is_sprinting: bool = False
        self._sprint_allowed: bool = True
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
        # 小地图连续导航的地形快照卡死检测、色系锁定、在线转向校准与单帧毛刺过滤
        self._mm_road_anchor: MatLike | None = None
        self._mm_road_anchor_time: float = 0.0
        self._mm_free_move_windows: int = 0
        self._mm_macro_road_anchor: MatLike | None = None
        self._mm_macro_anchor_time: float = 0.0
        self._mm_macro_star_dist: float | None = None
        self._mm_stationary_turn_streak: int = 0
        self._minimap_locked_color: str | None = None
        self._last_minimap_star_dist: float | None = None
        self._mm_last_view_angle: float | None = None
        self._mm_last_turn_px: int = 0
        self._mm_last_stationary_diff: float | None = None
        self._mm_turn_commit_dir: int = 0
        self._mm_last_long_path_time: float = 0.0
        self._mm_last_long_path_dots: int = 0
        self._mm_last_traj_target_angle: float | None = None
        self._staircase_cooldown_until: float = 0.0
        # 保守初始转向灵敏度（优先欠冲再 1~2 帧自适应锁准，杜绝高 DPI 鼠标 >2x 过冲横跳）
        cached_px = getattr(TaskHostingNavigator, '_CACHED_MM_TURN_PX_PER_DEG', None)
        if cached_px is not None:
            self._mm_turn_px_per_deg: float = float(cached_px)
            self._mm_turn_calibrated: bool = True
        else:
            self._mm_turn_px_per_deg = max(-2.2, min(-0.8, float(ctx.game_config.turn_dx)))
            self._mm_turn_calibrated = False
        self._mm_glitch_skipped: int = 0

    def handle_init(self) -> None:
        self._is_moving = False
        self._is_sprinting = False
        self._sprint_allowed = True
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
        self._mm_road_anchor = None
        self._mm_road_anchor_time = 0.0
        self._minimap_locked_color = None
        self._last_minimap_star_dist = None
        self._mm_last_view_angle = None
        self._mm_last_turn_px = 0
        self._mm_turn_px_per_deg = float(self.ctx.game_config.turn_dx)
        self._mm_glitch_skipped = 0
        self._reset_turn_calibration()

    def _reset_turn_calibration(self) -> None:
        self._last_align_x = None
        self._last_actual_turn_dx = 0
        self._turn_settle_frames = 0
        self._align_no_move_count = 0

    def _reset_minimap_stuck(self, guidance: MiniMapGuidance | None = None) -> None:
        self._mm_road_anchor = (
            guidance.road_gray.copy()
            if guidance is not None and guidance.road_gray is not None
            else None
        )
        self._mm_road_anchor_time = time.monotonic()

    def _check_minimap_road_stuck(self, guidance: MiniMapGuidance) -> tuple[bool, float]:
        """对比小地图静态地形环带像素变化（MAD），完全免疫脉动星标/虚线动画干扰。"""
        if guidance.road_gray is None:
            return False, 99.0
        now = time.monotonic()
        if self._mm_road_anchor is None:
            self._reset_minimap_stuck(guidance)
            return False, 99.0
        if now - self._mm_road_anchor_time < 1.6:
            return False, 99.0

        valid = (guidance.road_gray > 0) | (self._mm_road_anchor > 0)
        if not np.any(valid):
            self._reset_minimap_stuck(guidance)
            return False, 99.0

        diff = cv2.absdiff(guidance.road_gray, self._mm_road_anchor)
        mad = float(diff[valid].mean())
        self._reset_minimap_stuck(guidance)
        # 正常行走 1.6s 地形纹理会明显平移（MAD 通常 > 8），贴墙/卡拐角原地踏步时 MAD < 3.5
        if mad < 3.5:
            self._mm_free_move_windows = 0
            return True, mad
        # 需连续 3 个窗口（>=4.8s）持续自由移动才清零脱困计数，防止“脱困退 1m → 走回原墙角 1.6s”导致永远停在脱困 1 无法升级
        self._mm_free_move_windows += 1
        if self._mm_free_move_windows >= 3:
            self._stuck_times = 0
        return False, mad

    def _check_minimap_macro_stuck(self, guidance: MiniMapGuidance, now: float) -> bool:
        """长周期（12s）宏观位移看门狗：抓出原地打转、脱困后又走回原墙角等短期 MAD 漏检的疑似卡死。"""
        if guidance.road_gray is None:
            return False
        if self._mm_macro_road_anchor is None:
            self._mm_macro_road_anchor = guidance.road_gray.copy()
            self._mm_macro_anchor_time = now
            self._mm_macro_star_dist = guidance.star_distance_px
            return False
        if now - self._mm_macro_anchor_time < 12.0:
            return False

        valid = (guidance.road_gray > 0) | (self._mm_macro_road_anchor > 0)
        mad = float(cv2.absdiff(guidance.road_gray, self._mm_macro_road_anchor)[valid].mean()) if np.any(valid) else 99.0
        dist_improved = (
            self._mm_macro_star_dist is not None
            and (self._mm_macro_star_dist - guidance.star_distance_px) >= 10.0
        )
        self._mm_macro_road_anchor = guidance.road_gray.copy()
        self._mm_macro_anchor_time = now
        self._mm_macro_star_dist = guidance.star_distance_px
        if mad < 4.5 and not dist_improved:
            log.info(
                '小地图 12s 宏观无进展 (mad=%.2f r=%.0f)，疑似卡死交由上层暂停处理',
                mad,
                guidance.star_distance_px,
            )
            return True
        return False

    def _reset_stuck_anchor(self, target: TrackingDistanceTarget | None = None) -> None:
        self._static_move_frames = 0
        if target is not None:
            self._static_anchor_center = target.center
            self._static_anchor_distance = target.distance
        else:
            self._static_anchor_center = None
            self._static_anchor_distance = None

    def _can_auto_interact(self, mm_guidance: MiniMapGuidance | None = None) -> bool:
        """交互保护：当追踪目标仍在远处或隔墙存在多点绕行轨迹时禁止误交互（避免误点路边店铺/卧室家具）。"""
        # 仍存在 >=3 个虚线轨迹点说明目标尚在走廊/房间外（即便隔墙直线距离很近），禁止半路误点交互
        if mm_guidance is not None and mm_guidance.path_dot_count >= 3:
            return False
        star_dist = mm_guidance.star_distance_px if mm_guidance is not None else self._last_minimap_star_dist
        # 小地图星标明显还在远处（> 34px）时，亮起的交互键必定是路边商店/路人 NPC，禁止误交互
        if star_dist is not None and star_dist > 34.0:
            return False
        # 3D 距离标明显还在远处（> 5.5m）时，同样不与路过物件交互
        if self._last_distance is not None and self._last_distance > 5.5:
            return False

        if not self.suppress_initial_interact:
            return True
        if self._move_started_at > 0 and (time.monotonic() - self._move_started_at) >= 1.5:
            self.suppress_initial_interact = False
            return True
        if star_dist is not None and star_dist <= 28.0:
            self.suppress_initial_interact = False
            return True
        if self._last_distance is not None and self._last_distance <= 3.5:
            self.suppress_initial_interact = False
            return True
        return False

    @operation_node(name='追踪寻路', is_start_node=True)
    def navigate_step(self) -> OperationRoundResult:
        self._frame_count += 1

        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            self._stop_all_movement()
            if self._bg_paused_at is None:
                self._bg_paused_at = time.time()
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)

        if self._bg_paused_at is not None:
            # 扣除后台等待时长并重建位移基线，避免超时误触发或长周期卡死误报
            self.pause_total_time += max(0.0, time.time() - self._bg_paused_at)
            self._bg_paused_at = None
            self._reset_minimap_stuck()
            self._mm_macro_road_anchor = None
            self._mm_macro_anchor_time = 0.0
            self._mm_macro_star_dist = None
            self._reset_stuck_anchor()

        # 0. 寻路途中一旦左下角出现黄色「发现目标」拍照提示，立刻停步交由上层按 L 拍照
        if is_photo_target_detected(self.ctx, self.last_screenshot):
            self._stop_all_movement()
            return self.round_success(status=self.STATUS_PHOTO_TARGET, wait=0.2)

        # 先检查大世界与小地图星标距离，供交互保护判断（避免传送落地站在咖啡店前误开店铺）
        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        mm_guidance: MiniMapGuidance | None = None
        if world_screen is not None:
            mm_guidance = detect_minimap_guidance(
                self.last_screenshot,
                preferred_color=self._minimap_locked_color,
            )
            if mm_guidance is not None:
                self._minimap_locked_color = mm_guidance.color_name
                self._last_minimap_star_dist = mm_guidance.star_distance_px
                # 切换到小地图导航源时清除旧 3D 距离，避免过期 3D 远距阻止近距交互
                self._last_distance = None
            else:
                # 小地图指引消失时清除旧小地图距离，避免过期星标远距阻止 3D 近距交互
                self._last_minimap_star_dist = None
        else:
            self._last_minimap_star_dist = None

        # 0.5 录像店二楼楼梯口「紧闭的房门」专项脱困：走到最右侧窗边外墙再直行下楼，彻底避开中间栏杆死角
        if world_screen is not None and self._frame_count % 4 == 1 and is_closed_door_prompt(self.ctx, self.last_screenshot):
            log.info('检测到录像店二楼「紧闭的房门」，执行靠最边外墙绕栏杆下楼策略')
            self._stop_all_movement()
            self._mm_last_turn_px = 0
            self._reset_minimap_stuck()
            self._interruptible_move_seq([('s', 0.65), ('d', 1.35), ('w', 1.6)])
            return self.round_wait(status='楼梯口靠边下楼', wait=0.25)

        # 1. 仅在任务目标已在近处（非路过商店/跨楼层/HDD电脑桌）且交互按键点亮时触发交互
        if self._can_auto_interact(mm_guidance) and is_interact_btn_active(self.ctx, self.last_screenshot):
            # 交互前复核 3D 距离标与 HDD 终端提示：若屏幕可见 >5.0m 远距标（如目标在楼下）或正对空洞深潜系统则禁止误交互
            allow_interact = True
            if world_screen is not None:
                if is_hdd_terminal_prompt(self.ctx, self.last_screenshot):
                    log.info('当前正对「空洞深潜系统」终端，跳过误交互继续寻路')
                    allow_interact = False
                else:
                    dist_check = detect_tracking_target(
                        self.ctx,
                        self.last_screenshot,
                        use_yolo=False,
                    )
                    if dist_check is not None and dist_check.distance is not None and dist_check.distance > 5.0:
                        log.info('3D 任务距离仍为 %.1fm (>5m，可能跨楼层)，跳过误交互继续寻路', dist_check.distance)
                        allow_interact = False
            if allow_interact:
                self._stop_all_movement()
                self.ctx.controller.interact(press=True, press_time=0.2)
                return self.round_success(status=self.STATUS_INTERACTED, wait=0.8)

        # 2. 确认弹窗或非探索画面（剧情/对话/菜单）出现时立刻交还主循环
        if self.round_by_find_area(self.last_screenshot, '委托助手', '对话框确认').is_success:
            self._stop_all_movement()
            return self.round_success(status=self.STATUS_ENTER_DIALOG, wait=0.2)

        in_battle_hud = self._has_battle_hud()

        if world_screen is not None:
            # 勘域/主线空洞中一旦遭遇战斗（普攻键亮起）且已到达战区或未启用战区赶路，立刻停步交由自动战斗接管
            if in_battle_hud and (
                not self.allow_battle_zone_move
                or mm_guidance is None
                or (not mm_guidance.has_path_dots and mm_guidance.star_distance_px <= 28.0)
            ):
                self._stop_all_movement()
                return self.round_success(status=self.STATUS_ENTER_BATTLE, wait=0.1)
            # 高频移动中每 8 帧检查一次左上角任务追踪栏与完成横幅，避免每帧额外 OCR 拖慢 10Hz 转向闭环
            if self._frame_count == 1 or self._frame_count % 8 == 0:
                if is_task_complete_banner(self.ctx, self.last_screenshot):
                    log.info('寻路期间检测到「委托/任务完成」横幅提示，立即停步交由上层暂停')
                    self._stop_all_movement()
                    return self.round_success(status=self.STATUS_COMPLETE_BANNER, wait=0.2)
                track_info = read_task_track_info(self.ctx, self.last_screenshot)
                if track_info.is_empty:
                    self._stop_all_movement()
                    return self.round_success(status=self.STATUS_TASK_COMPLETED, wait=0.3)
                # 潜行/潜入任务中 Shift/闪避键会切换潜行状态，禁用自动疾跑
                self._sprint_allowed = not any(kw in track_info.summary for kw in ('潜行', '潜入'))
                if not self._sprint_allowed:
                    self._set_sprinting(False)
        elif in_battle_hud:
            if not self.allow_battle_zone_move:
                self._stop_all_movement()
                return self.round_success(status=self.STATUS_ENTER_BATTLE, wait=0.1)
        else:
            # 既不在大世界也没有战斗 HUD，说明已切入剧情/对话/加载/子界面
            self._stop_all_movement()
            return self.round_success(status=self.STATUS_ENTER_DIALOG, wait=0.2)

        # 3. 大世界优先使用右上角小地图 360° 导航（直接跟踪游戏自带虚线路径与星标，无惧目标在身后或绕障）
        #    例外：当小地图星标已极近（r<=24px 且无绕墙虚线）时，优先交由 3D 距离标（<=6m）精确贴近交互点，
        #    避免星标与玩家箭头重叠导致的近距角度抖动把视角带偏
        if world_screen is not None and mm_guidance is not None:
            if mm_guidance.star_distance_px <= 24.0 and not mm_guidance.has_path_dots:
                close_3d = detect_tracking_target(
                    self.ctx,
                    self.last_screenshot,
                    last_center=self._last_target_center,
                    last_distance=self._last_distance,
                    use_yolo=False,
                    ignore_centers=self._ignored_hud_centers,
                )
                if close_3d is not None and close_3d.distance is not None and close_3d.distance <= 6.0:
                    self._scan_steps = 0
                    self._lost_target_rounds = 0
                    return self._steer_and_move(close_3d)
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
        """基于小地图虚线轨迹链的 Pure-Pursuit 连续平滑导航（在线转向校准 + 单帧毛刺过滤）。"""
        now = time.monotonic()
        view_angle = guidance.view_angle
        diff = guidance.angle_diff_ccw
        mode_tag = f'轨迹({guidance.path_dot_count}点)' if guidance.has_path_dots else '星标'

        # 记录多点绕墙/上下楼轨迹方向：
        # 在 180° 折返楼梯口（楼上入口 6~8 点 vs 护栏另一侧楼下段 2~3 点）若单帧因视野光晕漏检导致跳数骤降 >=2 且航向突跳 >75°，
        # 拒绝切去护栏另一侧的短链，保持当前完整轨迹航向直到顺楼梯走过拐角。
        hold_prev_traj = False
        if (
            self._mm_last_traj_target_angle is not None
            and (now - self._mm_last_long_path_time) < 1.3
            and self._mm_last_long_path_dots >= 4
            and guidance.path_dot_count <= self._mm_last_long_path_dots - 2
        ):
            tgt_jump = abs((guidance.target_angle - self._mm_last_traj_target_angle + 180.0) % 360.0 - 180.0)
            if not guidance.has_path_dots or tgt_jump > 75.0:
                hold_prev_traj = True
                diff = (self._mm_last_traj_target_angle - view_angle + 180.0) % 360.0 - 180.0
                mode_tag = '轨迹保持'

        if not hold_prev_traj and guidance.path_dot_count >= 3:
            self._mm_last_long_path_time = now
            self._mm_last_long_path_dots = guidance.path_dot_count
            self._mm_last_traj_target_angle = guidance.target_angle

        # 0.2 长周期宏观无进展检测（12s 内地形与目标距离均无实质推进 → 立刻上报卡死，由上层自动暂停交给玩家）
        if self._check_minimap_macro_stuck(guidance, now):
            self._stop_all_movement()
            self._mm_last_turn_px = 0
            return self.round_success(status=self.STATUS_STUCK_LIMIT, wait=0.2)

        # 0.25 识别到已知上下层楼梯间小地图图形（如录像店二楼→一楼折返楼梯）且目标在北侧一楼时，
        #      直接脱离小地图虚线，按楼梯真实几何朝向与边墙走法一口气下到一楼，彻底杜绝半途回头上楼
        if now >= self._staircase_cooldown_until and guidance.star_offset.y < -10:
            stair_pattern = detect_staircase_pattern(guidance.road_gray)
            if stair_pattern is not None:
                return self._execute_random_play_staircase_descent(stair_pattern)

        # 0. 单帧视角毛刺过滤 & 在线灵敏度自适应校准
        if self._mm_last_view_angle is not None:
            actual_d_deg = (view_angle - self._mm_last_view_angle + 180.0) % 360.0 - 180.0
            # 上一帧几乎未发大转向（<60px）但视角突然跳变 >95°，判定为图标瞬时遮挡毛刺，丢弃该帧
            if abs(self._mm_last_turn_px) < 60 and abs(actual_d_deg) > 95.0 and self._mm_glitch_skipped < 2:
                self._mm_glitch_skipped += 1
                self._mm_last_turn_px = 0
                return self.round_wait(status='小地图视角防抖过滤', wait_round_time=0.08)
            self._mm_glitch_skipped = 0

            # 当发送了明确转向且视角确实按预期方向转动时，快速自适应校准每度像素系数（兼容高/低 DPI 鼠标）
            if abs(self._mm_last_turn_px) >= 15 and abs(actual_d_deg) >= 5.0:
                if (self._mm_last_turn_px * actual_d_deg) < 0:  # 负 turn_px 对应正 actual_d_deg（左转）
                    measured = self._mm_last_turn_px / actual_d_deg
                    measured = max(-12.0, min(-0.35, measured))
                    if not self._mm_turn_calibrated:
                        self._mm_turn_px_per_deg = self._mm_turn_px_per_deg * 0.25 + measured * 0.75
                        self._mm_turn_calibrated = True
                    else:
                        self._mm_turn_px_per_deg = self._mm_turn_px_per_deg * 0.60 + measured * 0.40
                    TaskHostingNavigator._CACHED_MM_TURN_PX_PER_DEG = self._mm_turn_px_per_deg

        self._mm_last_view_angle = view_angle

        # 1. 极近星标（小地图半径 <= 26px、无绕墙轨迹、且近期 2 秒未处于长绕行轨迹中）时，复核非跨楼层/非 HDD 才尝试主动交互
        if (
            guidance.star_distance_px <= 26.0
            and guidance.path_dot_count <= 1
            and (now - self._mm_last_long_path_time) >= 2.0
            and self._can_auto_interact(guidance)
        ):
            self._near_target_rounds += 1
            if self._near_target_rounds >= 3:
                if is_hdd_terminal_prompt(self.ctx, self.last_screenshot):
                    self._near_target_rounds = 0
                else:
                    dist_check = detect_tracking_target(self.ctx, self.last_screenshot, use_yolo=False)
                    if dist_check is not None and dist_check.distance is not None and dist_check.distance > 5.0:
                        self._near_target_rounds = 0
                    else:
                        self._stop_all_movement()
                        self._mm_last_turn_px = 0
                        self.ctx.controller.interact(press=True, press_time=0.2)
                        self._near_target_rounds = 0
                        return self.round_wait(status=f'小地图近距尝试交互 (r={guidance.star_distance_px:.0f})', wait=0.6)
        else:
            self._near_target_rounds = 0

        # 2. 仅在大角度折返（移动中 >75° 或起步前 >35°）时原地转向，常规弯道不停步丝滑过弯
        need_stationary_turn = (
            (not self._is_moving and abs(diff) > 35.0)
            or (self._is_moving and abs(diff) > 75.0)
        )
        if need_stationary_turn:
            if self._is_moving:
                self._stop_all_movement()
            self._reset_minimap_stuck(guidance)
            self._mm_stationary_turn_streak += 1
            if self._mm_stationary_turn_streak >= 22:
                log.info('小地图连续原地转向 %d 帧无前进，疑似原地打转卡死，交由上层暂停处理', self._mm_stationary_turn_streak)
                self._mm_stationary_turn_streak = 0
                self._mm_last_turn_px = 0
                return self.round_success(status=self.STATUS_STUCK_LIMIT, wait=0.2)
            # 1) 过冲衰减仅在跨越 0° 零点时生效（严禁在 ±180° 折返线处误判为过冲导致增益塌缩到 -0.35）
            if (
                self._mm_last_stationary_diff is not None
                and (self._mm_last_stationary_diff * diff) < 0
                and 35.0 < abs(diff) < 110.0
                and abs(self._mm_last_stationary_diff) < 110.0
            ):
                self._mm_turn_px_per_deg = min(-0.5, self._mm_turn_px_per_deg * 0.65)
                TaskHostingNavigator._CACHED_MM_TURN_PX_PER_DEG = self._mm_turn_px_per_deg
            self._mm_last_stationary_diff = diff

            # 2) 当目标几乎在正后方（|diff| > 135°，如 180° 折返楼梯口）时锁定单向旋转方向直到 |diff| < 100°，
            #    彻底消除 +175° ↔ -175° 跨 ±180° 符号翻转导致的原地左右抽搐打圈
            effective_diff = diff
            if abs(diff) > 135.0:
                if self._mm_turn_commit_dir == 0:
                    self._mm_turn_commit_dir = 1 if diff > 0 else -1
                effective_diff = abs(diff) * self._mm_turn_commit_dir
            elif abs(diff) < 100.0:
                self._mm_turn_commit_dir = 0
            elif self._mm_turn_commit_dir != 0:
                effective_diff = abs(diff) * self._mm_turn_commit_dir

            cap = 160 if self._mm_turn_calibrated else 110
            turn_px = int(self._mm_turn_px_per_deg * effective_diff * 0.72)
            if turn_px == 0:
                turn_px = -15 if effective_diff > 0 else 15
            turn_px = max(-cap, min(cap, turn_px))
            self._mm_last_turn_px = turn_px
            self.ctx.controller.turn_by_distance(turn_px)
            return self.round_wait(
                status=f'小地图转向 ({guidance.color_name}/{mode_tag} diff={diff:+.1f}° r={guidance.star_distance_px:.0f})',
                wait_round_time=0.14,
            )
        self._mm_last_stationary_diff = None
        self._mm_turn_commit_dir = 0
        self._mm_stationary_turn_streak = 0

        # 3. 持续前进期间基于小地图静态地形环带快照（MAD）判卡死，免疫星标/虚线脉动动画
        if self._is_moving:
            is_stuck, road_mad = self._check_minimap_road_stuck(guidance)
            if is_stuck:
                self._stuck_times += 1
                log.info(
                    '小地图地形卡死受阻 (%s diff=%+.1f° r=%.0f mad=%.2f)，执行第 %d/%d 次绕障脱困',
                    guidance.color_name,
                    diff,
                    guidance.star_distance_px,
                    road_mad,
                    self._stuck_times,
                    self.max_stuck_times,
                )
                self._stop_all_movement()
                self._mm_last_turn_px = 0
                self._reset_minimap_stuck()
                if self._stuck_times > self.max_stuck_times:
                    return self.round_success(status=self.STATUS_STUCK_LIMIT, wait=0.3)
                self._escape_from_stuck()
                return self.round_wait(status=f'寻路脱困 {self._stuck_times}', wait=0.25)

        # 4. Pure-Pursuit 连续行驶：边走边按偏差比例平滑压弯，死区 ±6° 内保持直线不抖镜头
        turn_px = 0
        if abs(diff) > 6.0:
            turn_px = int(self._mm_turn_px_per_deg * diff * 0.50)
            turn_px = max(-70, min(70, turn_px))
            if turn_px != 0:
                self.ctx.controller.turn_by_distance(turn_px)
        self._mm_last_turn_px = turn_px

        if not self._is_moving:
            self._start_moving_forward()
            self._reset_minimap_stuck(guidance)

        # 中远距离（r > 32px）且航向基本对准（|diff| <= 28°）时按住 Shift(dodge) 疾跑；近距或大拐弯切回慢跑防冲过头
        should_sprint = guidance.star_distance_px > 32.0 and abs(diff) <= 28.0
        self._set_sprinting(should_sprint)
        move_label = '沿轨迹疾跑' if self._is_sprinting else '沿轨迹前进'

        return self.round_wait(
            status=f'{move_label} ({guidance.color_name}/{mode_tag} diff={diff:+.1f}° r={guidance.star_distance_px:.0f})',
            wait_round_time=0.08,
        )

    def _turn_to_compass_angle(self, target_deg: float, max_steps: int = 10) -> None:
        """闭环转向至小地图固定北朝上罗盘方位角（CCW，右=0°/上=+90°/下=-90°），完全免疫鼠标 DPI 差异。"""
        for _ in range(max_steps):
            _, screen = self.ctx.controller.screenshot()
            g = detect_minimap_guidance(screen, preferred_color=self._minimap_locked_color)
            if g is None:
                break
            diff = (target_deg - g.view_angle + 180.0) % 360.0 - 180.0
            if abs(diff) <= 10.0:
                break
            turn_px = int(self._mm_turn_px_per_deg * diff * 0.72)
            if turn_px == 0:
                turn_px = -15 if diff > 0 else 15
            turn_px = max(-150, min(150, turn_px))
            self.ctx.controller.turn_by_distance(turn_px)
            time.sleep(0.14)

    def _execute_random_play_staircase_descent(self, pattern: str) -> OperationRoundResult:
        """按录像店上下层折返楼梯真实几何图形执行确定性下楼（-79°直下 → +11°过底层平台 → +103°入一楼走廊）。"""
        log.info('识别到录像店上下层楼梯图形 (%s)，脱离小地图虚线直接按楼梯几何路径下楼', pattern)
        self._stop_all_movement()
        self._mm_last_turn_px = 0
        self._mm_last_stationary_diff = None
        self._mm_turn_commit_dir = 0
        self._mm_stationary_turn_streak = 0
        self._reset_minimap_stuck()

        if pattern == 'random_play_stairs_top':
            # 二楼楼梯平台：先靠最外侧窗边绕过扶手柱，再笔直下楼
            if not self._can_send_input():
                return self.round_wait(status='楼梯移动被暂停或失焦中断', wait=0.5)
            self._turn_to_compass_angle(-145.0)
            if not self._interruptible_move_seq([('w', 0.85)]):
                return self.round_wait(status='楼梯移动被暂停或失焦中断', wait=0.5)
            self._turn_to_compass_angle(-79.0)
            if not self._interruptible_move_seq([('w', 2.6)]):
                return self.round_wait(status='楼梯移动被暂停或失焦中断', wait=0.5)
        else:
            # 已在楼梯台阶中下段：直接沿 -79° 笔直走到底部平台（不看上下层重叠红点）
            if not self._can_send_input():
                return self.round_wait(status='楼梯移动被暂停或失焦中断', wait=0.5)
            self._turn_to_compass_angle(-79.0)
            if not self._interruptible_move_seq([('w', 2.2)]):
                return self.round_wait(status='楼梯移动被暂停或失焦中断', wait=0.5)

        # 抵达一楼楼梯底部平台：左转 90° (+11°) 穿过拐角 → 再左转 90° (+103°) 进入一楼走廊
        if not self._can_send_input():
            return self.round_wait(status='楼梯移动被暂停或失焦中断', wait=0.5)
        self._turn_to_compass_angle(11.0)
        if not self._interruptible_move_seq([('w', 1.1)]):
            return self.round_wait(status='楼梯移动被暂停或失焦中断', wait=0.5)
        self._turn_to_compass_angle(103.0)
        self._interruptible_move_seq([('w', 1.35)])

        self._staircase_cooldown_until = time.monotonic() + 8.0
        self._mm_last_view_angle = None
        self._mm_last_long_path_time = 0.0
        self._mm_last_traj_target_angle = None
        return self.round_wait(status='按楼梯图形完成下楼', wait=0.25)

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

        # 3D 距离标 > 6m 且基本居中时按住 Shift(dodge) 疾跑，近距切回普通走动便于精准触发交互
        should_sprint = (target.distance is None or target.distance > 6.0) and abs(diff_x) <= 220
        self._set_sprinting(should_sprint)
        move_label = '连续疾跑追踪' if self._is_sprinting else '连续追踪移动'

        self._last_target_center = target.center
        if target.distance is not None:
            self._last_distance = target.distance

        return self.round_wait(
            status=f'{move_label} ({target.source} {dist_label} dx={int(diff_x)})',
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

    def _can_send_input(self) -> bool:
        if not self.ctx.run_context.is_context_running:
            return False
        return not (self._pause_in_background and not self.ctx.controller.game_win.is_win_active)

    def _interruptible_move_seq(self, steps: list[tuple[str, float]]) -> bool:
        """可中断的多段移动：按短切片执行，每片检查暂停与前台焦点，中断时立即释放方向键。"""
        move_fn_map = {
            'w': self.ctx.controller.move_w,
            's': self.ctx.controller.move_s,
            'a': self.ctx.controller.move_a,
            'd': self.ctx.controller.move_d,
        }
        for direction, duration in steps:
            fn = move_fn_map[direction]
            remaining = duration
            while remaining > 0:
                if not self._can_send_input():
                    fn(release=True)
                    self._stop_all_movement()
                    return False
                chunk = min(0.15, remaining)
                fn(press=True, press_time=chunk, release=True)
                remaining -= chunk
        return True

    def _escape_from_stuck(self) -> None:
        """渐进式绕障脱困：充分后退脱离家具/拐角碰撞体 + 交替大步侧移绕出门口/集装箱 + 持续前进通过障碍。"""
        escape_phase = (self._stuck_times - 1) % 6
        backward_time = min(0.60 + escape_phase * 0.25, 1.5)
        side_time = min(0.85 + escape_phase * 0.30, 1.9)
        forward_time = min(0.65 + escape_phase * 0.25, 1.4)

        side_dir = 'a' if self._prefer_left_escape else 'd'
        self._prefer_left_escape = not self._prefer_left_escape
        self._interruptible_move_seq([('s', backward_time), (side_dir, side_time), ('w', forward_time)])

    def _set_sprinting(self, active: bool) -> None:
        """按条件启停疾跑（Shift / 闪避键）：必须在按住 W 至少 80ms 后触发，确保进入向前疾跑而非原地后撤闪避。"""
        if active:
            if (
                not self._is_sprinting
                and self._is_moving
                and self._sprint_allowed
                and (time.monotonic() - self._move_started_at) >= 0.08
            ):
                self._is_sprinting = True
                self.ctx.controller.dodge(press=True)
        elif self._is_sprinting:
            self._is_sprinting = False
            self.ctx.controller.dodge(release=True)

    def _start_moving_forward(self) -> None:
        if not self._is_moving:
            self._is_moving = True
            self._move_started_at = time.monotonic()
            self.ctx.controller.start_moving_forward()

    def _stop_all_movement(self) -> None:
        self._set_sprinting(False)
        self._is_moving = False
        self.ctx.controller.stop_moving_forward()

    def handle_pause(self) -> None:
        ZOperation.handle_pause(self)
        self._stop_all_movement()

    def after_operation_done(self, result: OperationResult) -> None:
        self._stop_all_movement()
        ZOperation.after_operation_done(self, result)
