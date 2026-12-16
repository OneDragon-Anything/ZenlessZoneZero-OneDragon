from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_utils import FindAreaResultEnum
from one_dragon.utils import cv2_utils
from one_dragon.utils.i18_utils import gt

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


# 匹配任务追踪距离标签（如 "35m"、"12.5m"、"8 m"、"105M"）
_DISTANCE_PATTERN = re.compile(r'(?<!\d)(\d+(?:\.\d+)?)\s*[mM]\b')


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
class TrackingDistanceTarget:
    """画面中识别到的任务追踪距离标（XXm）。"""

    distance: float
    center: Point
    rect: Rect
    raw_text: str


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


def detect_tracking_distance(
    ctx: ZContext,
    screen: MatLike,
    last_distance: float | None = None,
) -> TrackingDistanceTarget | None:
    """识别画面中的任务追踪距离标（XXm）及其屏幕位置。

    复用已建档的 `战斗画面/距离显示区域`，多目标时优先追踪与上次距离最接近的标点，防止镜头在多个追踪点间抖动。
    """
    area = ctx.screen_loader.get_area('战斗画面', '距离显示区域')
    if area is None:
        return None

    ocr_result_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=area.rect,
        crop_first=True,
    )
    candidates: list[TrackingDistanceTarget] = []
    for item in ocr_result_list:
        distance = parse_distance_text(item.data)
        if distance is None:
            continue
        candidates.append(
            TrackingDistanceTarget(
                distance=distance,
                center=item.center,
                rect=item.rect,
                raw_text=item.data.strip(),
            )
        )

    if not candidates:
        return None

    if last_distance is not None:
        return min(candidates, key=lambda target: abs(target.distance - last_distance))
    return min(candidates, key=lambda target: target.distance)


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
