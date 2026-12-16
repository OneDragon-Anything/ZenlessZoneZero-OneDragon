from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_utils import FindAreaResultEnum
from one_dragon.utils import cv2_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


# 匹配任务追踪距离标签（如 "35m"、"12.5m"、"8 m"、"105M"）
_DISTANCE_PATTERN = re.compile(r'(?<!\d)(\d+(?:\.\d+)?)\s*[mM]\b')

# 视野内追踪距离标扩展搜索区（1920x1080）：比 battle.yml 更宽以兼顾偏侧追踪标，同时排除左上角任务追踪栏
_TRACKING_SEARCH_RECT = Rect(200, 115, 1740, 860)
_TASK_PANEL_EXCLUDE_RECT = Rect(0, 0, 365, 315)

# YOLO 初始化失败标记（避免每帧重复尝试加载缺失模型）
_yolo_init_failed: bool = False


@dataclass
class TaskTrackInfo:
    """大世界左上角任务追踪栏的解析结果。"""

    is_empty: bool = False
    raw_lines: list[str] = field(default_factory=list)
    summary: str = ''
    matched_area_name: str | None = None
    matched_tp_name: str | None = None

    @property
    def has_transport_target(self) -> bool:
        return self.matched_area_name is not None and self.matched_tp_name is not None


@dataclass
class MiniMapGuidance:
    """右上角小地图识别到的 360° 任务引导方向（支持虚线导航路径与星标）。"""

    view_angle: float
    target_angle: float
    angle_diff_ccw: float  # 逆时针为正（正=目标在左侧需左转，负=目标在右侧需右转）
    star_offset: Point  # 任务星标相对小地图中心的像素偏移，用于判近距与视觉位移卡死
    star_distance_px: float
    color_name: str
    has_path_dots: bool


@dataclass
class TrackingDistanceTarget:
    """画面中识别到的任务追踪目标标（距离文本或 YOLO 距离标框）。"""

    distance: float | None
    center: Point
    rect: Rect
    raw_text: str = ''
    source: str = 'ocr'
    is_quest_colored: bool = False


def parse_distance_text(text: str) -> float | None:
    """从 OCR 文本中提取任务追踪距离数值（米）。

    仅接受尾部或独立出现的合法距离格式（如 `24m`、`12.5m`），避免将普通英文单词中的 `m` 误判为距离。
    """
    cleaned = text.strip()
    if not cleaned:
        return None

    match = _DISTANCE_PATTERN.search(cleaned)
    if match is None:
        return None

    try:
        value = float(match.group(1))
    except ValueError:
        return None

    # 绝区零同图追踪距离通常在 0~2000m 之间，剔除异常 OCR 数字噪声
    if value <= 0 or value > 2000:
        return None
    return value


def extract_transport_target(
    ctx: ZContext,
    raw_lines: list[str],
) -> tuple[str | None, str | None]:
    """从任务追踪文案中提取目标地图区域与传送点。

    采用“完整包含优先、长名称优先”的保守匹配策略，防止普通对话/任务描述误命中短地名。
    """
    if not raw_lines:
        return None, None

    full_text = ' '.join(raw_lines)
    if not full_text.strip():
        return None, None

    # 1. 先匹配主区域名称（长名优先，避免短前缀抢先命中）
    sorted_areas = sorted(
        ctx.map_service.area_list,
        key=lambda area: len(gt(area.area_name, 'game')),
        reverse=True,
    )
    matched_area = None
    for area in sorted_areas:
        area_display = gt(area.area_name, 'game')
        if len(area_display) >= 2 and area_display in full_text:
            matched_area = area
            break

    # 2. 若已命中主区域，再尝试在该区域下找更具体的传送点
    if matched_area is not None:
        sorted_tps = sorted(
            matched_area.tp_list,
            key=lambda tp: len(gt(tp, 'game')),
            reverse=True,
        )
        for tp in sorted_tps:
            tp_display = gt(tp, 'game')
            if len(tp_display) >= 2 and tp_display in full_text:
                return matched_area.area_name, tp
        if matched_area.tp_list:
            return matched_area.area_name, matched_area.tp_list[0]
        return None, None

    # 3. 未直接写出主区域名时，仅当传送点名称在全局唯一且长度 >= 3 时反推主区域（避免如“房间”“咖啡店”在多区重名误传）
    tp_owners: dict[str, list[tuple[str, str]]] = {}
    for area in ctx.map_service.area_list:
        for tp in area.tp_list:
            tp_display = gt(tp, 'game')
            if len(tp_display) < 3:
                continue
            tp_owners.setdefault(tp_display, []).append((area.area_name, tp))

    for tp_display in sorted(tp_owners.keys(), key=len, reverse=True):
        owners = tp_owners[tp_display]
        if len(owners) == 1 and tp_display in full_text:
            return owners[0]

    return None, None


def read_task_track_info(ctx: ZContext, screen: MatLike) -> TaskTrackInfo:
    """读取大世界左上角任务追踪栏状态。

    当命中 `大世界/任务追踪` 默认空文案（“按自己的步调度过这一天”）时，判定当前无追踪任务。
    """
    empty_res = screen_utils.find_area(ctx, screen, '大世界', '任务追踪')
    if empty_res == FindAreaResultEnum.TRUE:
        return TaskTrackInfo(is_empty=True)

    area = ctx.screen_loader.get_area('大世界', '任务追踪')
    if area is None:
        return TaskTrackInfo(is_empty=False)

    ocr_result_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=area.rect,
        crop_first=True,
    )
    sorted_results = sorted(ocr_result_list, key=lambda item: (item.rect.y1, item.rect.x1))
    raw_lines = [item.data.strip() for item in sorted_results if item.data and item.data.strip()]
    summary = ' | '.join(raw_lines)
    matched_area, matched_tp = extract_transport_target(ctx, raw_lines)

    return TaskTrackInfo(
        is_empty=False,
        raw_lines=raw_lines,
        summary=summary,
        matched_area_name=matched_area,
        matched_tp_name=matched_tp,
    )


def detect_minimap_guidance(
    screen: MatLike,
    preferred_color: str | None = None,
) -> MiniMapGuidance | None:
    """利用右上角小地图的视野扇形（MiniMapWrapper）与任务星标/虚线路径计算 360° 精确转向角。

    优势：
    - 目标在身后或被障碍物遮挡时同样可见，彻底避免 3D 屏幕边缘贴边图标导致的原地死转；
    - 优先跟踪游戏自带的导航虚线点（绕开卡车/墙壁等障碍物），无虚线时直接指向任务星标。
    """
    if screen is None or screen.ndim != 3:
        return None
    img_h, img_w = screen.shape[:2]
    if img_w < 1780 or img_h < 450:
        return None

    # 1. 在右上角小地图候选区域动态定位亮橙黄色玩家箭头中心，兼容不同场景的细微位置偏移
    search_x1, search_y1, search_x2, search_y2 = 1520, 175, 1765, 420
    sub = screen[search_y1:search_y2, search_x1:search_x2]
    sub_hsv = cv2.cvtColor(sub, cv2.COLOR_RGB2HSV)
    arrow_mask = cv2.inRange(sub_hsv, (12, 180, 200), (30, 255, 255))
    ys, xs = np.nonzero(arrow_mask)
    if len(xs) < 60:
        return None

    cx = int(round(search_x1 + float(xs.mean())))
    cy = int(round(search_y1 + float(ys.mean())))
    radius = 105
    if cx - radius < 0 or cy - radius < 0 or cx + radius > img_w or cy + radius > img_h:
        return None

    mm_rgb = screen[cy - radius : cy + radius, cx - radius : cx + radius]
    from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper

    mm = MiniMapWrapper(mm_rgb)
    view_angle = mm.view_angle
    if view_angle is None:
        return None

    # 2. 在小地图有效圆环内检测蓝/金/绿三类任务引导色（金色额外扩大内径至 32px，彻底避开中心黄色玩家箭头与视野光晕）
    hsv = mm.hsv
    yy, xx = np.ogrid[: 2 * radius, : 2 * radius]
    dist2 = (xx - radius) ** 2 + (yy - radius) ** 2
    outer_ok = dist2 <= (radius - 6) ** 2

    color_specs = (
        ('blue', (92, 130, 145), (122, 255, 255), 22),
        ('gold', (16, 155, 190), (35, 255, 255), 32),
        ('green', (48, 130, 150), (84, 255, 255), 22),
    )

    families: list[tuple[str, int, int, list[tuple[int, float, float, float]]]] = []
    for color_name, lo, hi, min_r in color_specs:
        ring = ((dist2 >= min_r**2) & outer_ok).astype(np.uint8) * 255
        mask = cv2.inRange(hsv, lo, hi) & ring
        num_labels, _, stats, centroids = cv2.connectedComponentsWithStats(mask)
        comps = []
        for idx in range(1, num_labels):
            area = int(stats[idx, cv2.CC_STAT_AREA])
            if area < 10:
                continue
            dx = float(centroids[idx][0]) - radius
            dy = float(centroids[idx][1]) - radius
            r_px = math.hypot(dx, dy)
            comps.append((area, dx, dy, r_px))
        if not comps:
            continue
        max_area = max(c[0] for c in comps)
        total_area = sum(c[0] for c in comps)
        # 至少存在较明显星标 (>=45px) 或成串虚线导航点 (>=2 个且总面积 >=35px)
        if max_area < 45 and (len(comps) < 2 or total_area < 35):
            continue
        families.append((color_name, max_area, total_area, comps))

    if not families:
        return None

    # 若已锁定任务色系且该色系仍然存在，优先保持同色跟踪避免在蓝/金之间来回抖动
    chosen = None
    if preferred_color is not None:
        for fam in families:
            if fam[0] == preferred_color:
                chosen = fam
                break
    if chosen is None:
        chosen = max(families, key=lambda fam: (fam[1] >= 45, fam[2]))

    color_name, _, _, comps = chosen
    star_comp = max(comps, key=lambda c: c[0])
    _, star_dx, star_dy, star_r = star_comp

    # 优先跟踪中近距离的导航虚线点（r ∈ [24, 78]，面积 10~55），沿游戏自带路网绕障前行
    path_dots = [c for c in comps if 10 <= c[0] <= 55 and 24.0 <= c[3] <= 78.0]
    if path_dots:
        steer_comp = min(path_dots, key=lambda c: abs(c[3] - 48.0))
        steer_dx, steer_dy = steer_comp[1], steer_comp[2]
        has_path_dots = True
    else:
        steer_dx, steer_dy = star_dx, star_dy
        has_path_dots = False

    # 与 MiniMapWrapper.view_angle 保持同一坐标系：正右=0°，逆时针为正
    target_angle = math.degrees(math.atan2(-steer_dy, steer_dx))
    angle_diff_ccw = (target_angle - view_angle + 180.0) % 360.0 - 180.0

    return MiniMapGuidance(
        view_angle=float(view_angle),
        target_angle=float(target_angle),
        angle_diff_ccw=float(angle_diff_ccw),
        star_offset=Point(int(round(star_dx)), int(round(star_dy))),
        star_distance_px=float(star_r),
        color_name=color_name,
        has_path_dots=has_path_dots,
    )


def _is_inside_task_panel(center: Point) -> bool:
    return (
        _TASK_PANEL_EXCLUDE_RECT.x1 <= center.x <= _TASK_PANEL_EXCLUDE_RECT.x2
        and _TASK_PANEL_EXCLUDE_RECT.y1 <= center.y <= _TASK_PANEL_EXCLUDE_RECT.y2
    )


def _is_in_valid_viewport(center: Point) -> bool:
    """排除屏幕四周静态 HUD 边缘区域（如右侧功能键/小地图 x>1740、顶栏、底栏与左上角任务追踪栏）。"""
    if _is_inside_task_panel(center):
        return False
    return (
        _TRACKING_SEARCH_RECT.x1 <= center.x <= _TRACKING_SEARCH_RECT.x2
        and _TRACKING_SEARCH_RECT.y1 <= center.y <= _TRACKING_SEARCH_RECT.y2
    )


def _is_blacklisted(center: Point, ignore_centers: list[Point] | None) -> bool:
    if not ignore_centers:
        return False
    return any(math.hypot(center.x - pt.x, center.y - pt.y) < 70.0 for pt in ignore_centers)


def _has_quest_marker_color(screen: MatLike, rect: Rect) -> bool:
    """判断距离标上方/周边是否带有任务追踪图标的金色/黄色或高亮青色特征。"""
    if screen is None or screen.ndim != 3:
        return False
    img_h, img_w = screen.shape[:2]
    x1 = max(0, int(rect.x1) - 24)
    y1 = max(0, int(rect.y1) - 64)
    x2 = min(img_w, int(rect.x2) + 24)
    y2 = min(img_h, int(rect.y2) + 12)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return False

    patch = screen[y1:y2, x1:x2]
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    # 主线/支线任务追踪图标为高饱和金黄/橙黄色 (OpenCV HSV H∈[14, 42])
    gold_mask = cv2.inRange(hsv, (14, 110, 165), (42, 255, 255))
    gold_pixels = int(np.count_nonzero(gold_mask))
    if gold_pixels >= 25:
        return True

    # 部分支线/委托追踪图标为高亮青蓝色 (H∈[85, 118])
    cyan_mask = cv2.inRange(hsv, (85, 110, 165), (118, 255, 255))
    return int(np.count_nonzero(cyan_mask)) >= 30


def _select_best_target(
    candidates: list[TrackingDistanceTarget],
    last_center: Point | None = None,
    last_distance: float | None = None,
) -> TrackingDistanceTarget | None:
    """综合任务标颜色特征、屏幕位置连续性与距离连续性选出最稳定目标，避免在多个距离标间横跳。"""
    if not candidates:
        return None

    # 优先在具备任务图标高亮色的候选中选择（防止锁定路边普通白字/灰字标点）
    colored = [c for c in candidates if c.is_quest_colored]
    pool = colored if colored else candidates

    if last_center is None and last_distance is None:
        # 初始选择：优先选有距离数值且靠屏幕中央或距离更合理的目标
        return min(
            pool,
            key=lambda c: (
                abs(c.center.x - 960) * 0.25 + (c.distance if c.distance is not None else 50.0)
            ),
        )

    def _score(target: TrackingDistanceTarget) -> float:
        score = 0.0
        if last_center is not None:
            dx = target.center.x - last_center.x
            dy = target.center.y - last_center.y
            score += math.hypot(dx, dy) * 0.6
        if last_distance is not None and target.distance is not None:
            score += abs(target.distance - last_distance) * 18.0
        return score

    return min(pool, key=_score)


def _try_get_lost_void_detector(ctx: ZContext):
    """懒加载迷失之地 YOLO 检测模型（含 `0001-距离` 类别），加载失败时静默降级为 OCR。"""
    global _yolo_init_failed
    if _yolo_init_failed:
        return None
    try:
        if ctx.lost_void.detector is None:
            ctx.lost_void.init_lost_void_det_model()
        return ctx.lost_void.detector
    except Exception:
        _yolo_init_failed = True
        log.warning('任务托管加载 LostVoidDetector 失败，将回退至 OCR 距离标识别', exc_info=True)
        return None


def _ocr_distance_near_rect(ctx: ZContext, screen: MatLike, rect: Rect) -> tuple[float | None, str]:
    """仅对 YOLO 命中的距离标局部小框做 OCR，耗时极低（约数毫秒）。"""
    img_h, img_w = screen.shape[:2]
    pad_rect = Rect(
        max(0, int(rect.x1) - 18),
        max(0, int(rect.y1) - 10),
        min(img_w, int(rect.x2) + 18),
        min(img_h, int(rect.y2) + 28),
    )
    if pad_rect.width < 8 or pad_rect.height < 8:
        return None, ''
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=pad_rect,
        crop_first=True,
    )
    for item in ocr_list:
        dist = parse_distance_text(item.data)
        if dist is not None:
            return dist, item.data.strip()
    return None, ''


def detect_tracking_distance(
    ctx: ZContext,
    screen: MatLike,
    last_distance: float | None = None,
    last_center: Point | None = None,
    ignore_centers: list[Point] | None = None,
) -> TrackingDistanceTarget | None:
    """通过 OCR 识别画面中的任务追踪距离标（XXm）及其屏幕位置。"""
    ocr_result_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=_TRACKING_SEARCH_RECT,
        crop_first=True,
    )
    candidates: list[TrackingDistanceTarget] = []
    for item in ocr_result_list:
        if not _is_in_valid_viewport(item.center):
            continue
        if _is_blacklisted(item.center, ignore_centers):
            continue
        distance = parse_distance_text(item.data)
        if distance is None:
            continue
        candidates.append(
            TrackingDistanceTarget(
                distance=distance,
                center=item.center,
                rect=item.rect,
                raw_text=item.data.strip(),
                source='ocr',
                is_quest_colored=_has_quest_marker_color(screen, item.rect),
            )
        )

    return _select_best_target(candidates, last_center=last_center, last_distance=last_distance)


def detect_tracking_target(
    ctx: ZContext,
    screen: MatLike,
    last_center: Point | None = None,
    last_distance: float | None = None,
    use_yolo: bool = True,
    read_yolo_distance: bool = True,
    require_verified_distance: bool = True,
    ignore_centers: list[Point] | None = None,
) -> TrackingDistanceTarget | None:
    """融合 YOLO（`LostVoidDetector` 距离标类别）+ 任务标颜色优先 + 局部 OCR 的混合追踪目标检测。

    安全约束：
    - 严格裁剪在有效 3D 视口内（排除屏幕右侧/四周静态 HUD 图标误检）；
    - 静止锁定或首次识别时要求 YOLO 框必须通过局部小框 OCR 校验出合法 `XXm` 距离文本，
      过滤空洞模型在城市大世界 HUD 上的误报，未通过校验则自动回退到视野 OCR。
    """
    if use_yolo:
        detector = _try_get_lost_void_detector(ctx)
        if detector is not None:
            try:
                from zzz_od.application.hollow_zero.lost_void.context.lost_void_detector import (
                    LostVoidDetector,
                )

                frame_result = detector.run(screen, conf=0.45)
                yolo_candidates: list[TrackingDistanceTarget] = []
                for det in frame_result.results:
                    if det.detect_class.class_name != LostVoidDetector.CLASS_DISTANCE:
                        continue
                    rect = Rect(det.x1, det.y1, det.x2, det.y2)
                    if not _is_in_valid_viewport(rect.center):
                        continue
                    if _is_blacklisted(rect.center, ignore_centers):
                        continue
                    dist = None
                    raw_text = ''
                    if read_yolo_distance or require_verified_distance:
                        dist, raw_text = _ocr_distance_near_rect(ctx, screen, rect)
                    if dist is None:
                        # 仅当处于连续移动跟踪中、且框紧贴上一帧已验证目标位置时，才允许短暂跳过距离 OCR
                        near_verified = (
                            not require_verified_distance
                            and last_center is not None
                            and math.hypot(rect.center.x - last_center.x, rect.center.y - last_center.y) <= 140.0
                        )
                        if not near_verified:
                            continue
                    yolo_candidates.append(
                        TrackingDistanceTarget(
                            distance=dist,
                            center=rect.center,
                            rect=rect,
                            raw_text=raw_text or det.detect_class.class_name,
                            source='yolo',
                            is_quest_colored=_has_quest_marker_color(screen, rect),
                        )
                    )
                best = _select_best_target(
                    yolo_candidates,
                    last_center=last_center,
                    last_distance=last_distance,
                )
                if best is not None:
                    return best
            except Exception:
                log.debug('任务托管 YOLO 距离标检测异常，回退 OCR', exc_info=True)

    return detect_tracking_distance(
        ctx,
        screen,
        last_distance=last_distance,
        last_center=last_center,
        ignore_centers=ignore_centers,
    )


# 亮起交互态 vs 大世界/空洞常驻灰态图标的中心亮度阈值：
# 实测模板中心 50% 区域亮度分布：
# - battle/btn_interact (亮起可交互): mean=137.0, p90=222.7, lum>=200 占比 16.4%
# - normal_world/interact (大世界灰态): mean=96.9, p90=133.0, lum>=200 占比 0.0%
# - lost_void/btn_interact_disabled (暗灰态): mean=42.1, p90=62.3, lum>=200 占比 0.0%
_INTERACT_ACTIVE_P90_THRESHOLD: float = 180.0
_INTERACT_ACTIVE_BRIGHT_PIXEL: float = 185.0
_INTERACT_ACTIVE_BRIGHT_RATIO: float = 0.05


def is_interact_btn_active(ctx: ZContext, screen: MatLike) -> bool:
    """判断右下角交互按钮是否处于“可交互点亮态”（排除大世界常驻灰色交互图标）。

    `TM_CCOEFF_NORMED` 模板匹配对线性亮度不变，直接匹配 `战斗画面/按键-交互` 会把大世界
    常驻的灰色不可交互图标也判为命中，因此需要叠加中心区域亮度门限过滤。
    """
    if screen_utils.find_area(ctx, screen, '战斗画面', '按键-交互') != FindAreaResultEnum.TRUE:
        return False

    area = ctx.screen_loader.get_area('战斗画面', '按键-交互')
    if area is None:
        return False

    crop = cv2_utils.crop_image_only(screen, area.rect)
    if crop is None or crop.size == 0:
        return False

    h, w = crop.shape[:2]
    if h < 4 or w < 4:
        return False

    center = crop[h // 4 : (3 * h) // 4, w // 4 : (3 * w) // 4]
    lum = center.mean(axis=2) if center.ndim == 3 else center.astype(np.float32)
    p90 = float(np.percentile(lum, 90))
    bright_ratio = float(np.mean(lum >= _INTERACT_ACTIVE_BRIGHT_PIXEL))
    return p90 >= _INTERACT_ACTIVE_P90_THRESHOLD and bright_ratio >= _INTERACT_ACTIVE_BRIGHT_RATIO
