from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.utils import str_utils
from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


@dataclass
class ZoneProgress:
    """单个枯萎之都副本大区（如旧都列车、施工废墟、巨厦遗骸）的初次通关进度。"""

    zone_name: str
    label_rect: Rect
    mission_names: list[str]
    dot_states: list[bool] = field(default_factory=list)
    uncleared_missions: list[str] = field(default_factory=list)

    @property
    def cleared_count(self) -> int:
        return sum(1 for cleared in self.dot_states if cleared)

    @property
    def total_dots(self) -> int:
        return len(self.dot_states)


@dataclass
class HostingScanResult:
    """枯萎之都入口页面的托管扫描结果。"""

    screen_ready: bool
    zones: list[ZoneProgress] = field(default_factory=list)
    next_zone_name: str | None = None
    next_mission_name: str | None = None
    next_zone_rect: Rect | None = None

    def format_summary(self) -> str:
        parts: list[str] = []
        for z in self.zones:
            if z.total_dots == 0:
                parts.append(f'{z.zone_name}(未检测到进度点)')
            elif len(z.uncleared_missions) == 0:
                parts.append(f'{z.zone_name}({z.cleared_count}/{z.total_dots} 已全通)')
            else:
                parts.append(
                    f'{z.zone_name}({z.cleared_count}/{z.total_dots} 未通:{",".join(z.uncleared_missions)})'
                )
        return '; '.join(parts)


def get_hosting_zone_missions(ctx: ZContext) -> list[tuple[str, list[str]]]:
    """
    从快捷手册配置中获取枯萎之都支持托管的副本大区及各难度列表（按从低到高顺序）。
    例如：
    - 旧都列车: [旧都列车-外围, 旧都列车-前线, 旧都列车-内部, 旧都列车-腹地, 旧都列车-核心]
    - 施工废墟: [施工废墟-前线, 施工废墟-内部, 施工废墟-腹地, 施工废墟-核心]
    - 巨厦遗骸: [巨厦遗骸-内部, 巨厦遗骸-腹地, 巨厦遗骸-核心]
    """
    mission_type_list = ctx.compendium_service.get_mission_type_list_data('作战', '零号空洞')
    result: list[tuple[str, list[str]]] = []
    for mission_type in mission_type_list:
        if mission_type.mission_type_name == '迷失之地':
            continue
        if not mission_type.mission_list:
            continue
        missions = [m.mission_name for m in mission_type.mission_list]
        result.append((mission_type.mission_type_name, missions))
    return result


def detect_zone_clear_dots(screen_rgb: MatLike, label_rect: Rect) -> list[bool]:
    """
    检测枯萎之都入口画面中某个副本名称下方进度条的圆点状态。

    1920x1080 基准下，每个大区标签下方约 y2+10 ~ y2+46 存在深色胶囊条，
    内部从左到右排列与该大区难度数量一一对应的圆点：
    - 亮绿圆点 (True): 该难度已完成初次通关（内圈亮绿面积 ~165-175 px，外环暗灰面积 ~95-100 px）
    - 暗灰实心圆点 (False): 该难度尚未初次通关（实心暗灰圆面积 ~280-290 px，无亮绿）

    :param screen_rgb: RGB 格式的游戏截图
    :param label_rect: 副本大区名称的 OCR 矩形框
    :return: 从左到右各难度的初次通关布尔列表（True=已初通，False=未初通）
    """
    h, w = screen_rgb.shape[:2]
    cx = (label_rect.x1 + label_rect.x2) // 2
    x1 = max(0, cx - 105)
    x2 = min(w, cx + 105)
    y1 = max(0, label_rect.y2 + 10)
    y2 = min(h, label_rect.y2 + 46)
    if x2 - x1 < 40 or y2 - y1 < 20:
        return []

    crop_rgb = screen_rgb[y1:y2, x1:x2]
    hsv = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY)

    # 1. 识别亮绿色圆点（已初次通关）
    # OpenCV HSV 中绿色 H 约在 35~65，放宽到 25~75 以兼容轻微色调偏移
    green_mask = (
        (hsv[:, :, 0] >= 25)
        & (hsv[:, :, 0] <= 75)
        & (hsv[:, :, 1] >= 120)
        & (hsv[:, :, 2] >= 120)
    )
    green_mask[:3, :] = False
    green_mask[-3:, :] = False
    green_mask[:, :8] = False
    green_mask[:, -8:] = False

    n_g, _, stats_g, cent_g = cv2.connectedComponentsWithStats(green_mask.astype(np.uint8))
    dots: list[tuple[float, float, bool]] = []
    green_centers: list[tuple[float, float]] = []
    for i in range(1, n_g):
        area = int(stats_g[i, cv2.CC_STAT_AREA])
        cw = int(stats_g[i, cv2.CC_STAT_WIDTH])
        ch = int(stats_g[i, cv2.CC_STAT_HEIGHT])
        if 70 <= area <= 350 and 8 <= cw <= 24 and 8 <= ch <= 24:
            ratio = cw / max(ch, 1)
            if 0.6 <= ratio <= 1.6:
                gx, gy = float(cent_g[i][0]), float(cent_g[i][1])
                dots.append((gx, gy, True))
                green_centers.append((gx, gy))

    # 2. 识别暗灰色实心圆点（未初次通关）
    # 排除绿点像素及胶囊外框边缘；已通绿点外围残留的薄灰环面积仅 ~95-100px，
    # 而未通实心灰点面积为 ~280-290px，用 area >= 160 + 中心距离去重双重隔离
    gray_mask = (
        (~green_mask)
        & (hsv[:, :, 1] < 45)
        & (gray >= 35)
        & (gray <= 115)
    )
    gray_mask[:4, :] = False
    gray_mask[-4:, :] = False
    gray_mask[:, :10] = False
    gray_mask[:, -10:] = False

    n_u, _, stats_u, cent_u = cv2.connectedComponentsWithStats(gray_mask.astype(np.uint8))
    for i in range(1, n_u):
        area = int(stats_u[i, cv2.CC_STAT_AREA])
        cw = int(stats_u[i, cv2.CC_STAT_WIDTH])
        ch = int(stats_u[i, cv2.CC_STAT_HEIGHT])
        if 160 <= area <= 420 and 12 <= cw <= 24 and 12 <= ch <= 24:
            ratio = cw / max(ch, 1)
            if 0.65 <= ratio <= 1.55:
                ux, uy = float(cent_u[i][0]), float(cent_u[i][1])
                if any(abs(ux - gx) <= 14 and abs(uy - gy) <= 14 for gx, gy in green_centers):
                    continue
                dots.append((ux, uy, False))

    if not dots:
        return []

    # 3. 过滤不在同一水平中轴线的噪点，并按 x 从左到右排序
    median_y = float(np.median([d[1] for d in dots]))
    aligned = [d for d in dots if abs(d[1] - median_y) <= 8.0]
    aligned.sort(key=lambda d: d[0])

    # 相邻圆点间距至少 18px（实测约 33.5px），防止同一圆点分裂产生重复项
    deduped: list[tuple[float, float, bool]] = []
    for dot in aligned:
        if deduped and abs(dot[0] - deduped[-1][0]) < 18.0:
            # 若同一位置既有绿点又有灰点，优先视为绿点
            if dot[2] and not deduped[-1][2]:
                deduped[-1] = dot
            continue
        deduped.append(dot)

    return [d[2] for d in deduped]


def _find_zone_label_rect(ocr_result_map: dict, zone_name: str) -> Rect | None:
    """在全屏 OCR 结果中查找副本大区名称的位置框。"""
    best_rect: Rect | None = None
    best_score: float = 0.0
    for text, mrl in ocr_result_map.items():
        if mrl.max is None:
            continue
        if zone_name in text:
            return mrl.max.rect
        if str_utils.find_by_lcs(zone_name, text, percent=0.75):
            score = len(zone_name) / max(len(text), 1)
            if score > best_score:
                best_score = score
                best_rect = mrl.max.rect
    return best_rect


def scan_entry_screen_progress(
    ctx: ZContext,
    screen_rgb: MatLike,
    zone_missions: list[tuple[str, list[str]]],
    skipped_missions: set[str] | None = None,
) -> HostingScanResult:
    """
    扫描枯萎之都入口主界面，识别各大区未初次通关的副本难度，并选出下一个待攻克目标。

    :param ctx: ZContext（用于调用 OcrService）
    :param screen_rgb: RGB 格式的入口画面截图
    :param zone_missions: [(大区名, [难度全名列表]), ...]
    :param skipped_missions: 本轮托管已跳过（如未解锁或多次失败）的难度全名集合
    :return: HostingScanResult
    """
    skipped = skipped_missions or set()
    ocr_map = ctx.ocr.run_ocr(screen_rgb)

    zones: list[ZoneProgress] = []
    next_zone_name: str | None = None
    next_mission_name: str | None = None
    next_zone_rect: Rect | None = None

    for zone_name, mission_names in zone_missions:
        label_rect = _find_zone_label_rect(ocr_map, zone_name)
        if label_rect is None:
            continue

        dot_states = detect_zone_clear_dots(screen_rgb, label_rect)
        uncleared: list[str] = []
        if dot_states:
            if len(dot_states) == len(mission_names):
                uncleared = [
                    mission_names[i]
                    for i, cleared in enumerate(dot_states)
                    if not cleared
                ]
            else:
                log.warning(
                    '托管扫描: 大区 [%s] 进度点数量(%d)与配置难度数(%d)不一致，按序号保守映射',
                    zone_name, len(dot_states), len(mission_names),
                )
                for i, cleared in enumerate(dot_states):
                    if not cleared and i < len(mission_names):
                        uncleared.append(mission_names[i])

        zp = ZoneProgress(
            zone_name=zone_name,
            label_rect=label_rect,
            mission_names=mission_names,
            dot_states=dot_states,
            uncleared_missions=uncleared,
        )
        zones.append(zp)

        if next_mission_name is None:
            for m in uncleared:
                if m not in skipped:
                    next_zone_name = zone_name
                    next_mission_name = m
                    next_zone_rect = label_rect
                    break

    # 至少识别到 2 个已知大区（或全部配置大区）才认为入口主界面已完整加载
    min_expected_zones = min(2, len(zone_missions))
    screen_ready = len(zones) >= min_expected_zones and any(z.total_dots > 0 for z in zones)

    return HostingScanResult(
        screen_ready=screen_ready,
        zones=zones,
        next_zone_name=next_zone_name,
        next_mission_name=next_mission_name,
        next_zone_rect=next_zone_rect,
    )
