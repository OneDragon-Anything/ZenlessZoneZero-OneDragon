from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen import screen_utils
from one_dragon.base.screen.screen_utils import FindAreaResultEnum
from one_dragon.utils import cv2_utils, str_utils
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


# 匹配任务追踪距离标签（如 "35m"、"12.5m"、"8 m"、"105M"）
_DISTANCE_PATTERN = re.compile(r'(?<!\d)(\d+(?:\.\d+)?)\s*[mM]\b')

# 左下角「L 相机」上方的黄色「发现目标」拍照提示胶囊区域（1920x1080 实测位于 [36, 916, 117, 941]）
_PHOTO_TARGET_BADGE_RECT = Rect(15, 898, 185, 958)

# 任务完成横幅检测区域（1920x1080 屏幕中上方弹出「委托完成」「任务完成」「委托达成」）
_TASK_COMPLETE_BANNER_RECT = Rect(560, 120, 1360, 460)
_TASK_COMPLETE_KEYWORDS: tuple[str, ...] = ('委托完成', '任务完成', '委托达成')
_EMPTY_TRACK_KEYWORDS: tuple[str, ...] = ('按自己的步调', '步调度过这一天', '度过这一天')
# 任务追踪文案中的拍照关键词
_PHOTO_QUEST_KEYWORDS: tuple[str, ...] = ('拍下', '拍照', '拍摄', '合影', '留念', '照片', '相机')
_TRACKING_SEARCH_RECT = Rect(200, 115, 1740, 860)
_TASK_PANEL_EXCLUDE_RECT = Rect(0, 0, 365, 315)

# YOLO 初始化失败标记（避免每帧重复尝试加载缺失模型）
_yolo_init_failed: bool = False


# 匹配任务追踪栏中的「等待/切换时间段」提示（如“还不到时候，等到上午吧”“等到次日下午”“休息至夜晚”）
_TIME_WAIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r'(?:等到|等待至|等待|休息至|休息到|切换至|切换到|调整至|调整到|直到)\s*(?:次日|明天|第二天|明日)?\s*(上午|下午|夜晚|凌晨)'),
    re.compile(r'(?:次日|明天|第二天|明日)\s*(上午|下午|夜晚|凌晨)'),
    re.compile(r'还不到时候.*?(上午|下午|夜晚|凌晨)'),
)
_NEXT_DAY_WAIT_PATTERN = re.compile(r'(?:等到|等待|休息至|休息到)\s*(?:次日|明天|第二天|明日)')


@dataclass
class TaskTrackInfo:
    """大世界左上角任务追踪栏的解析结果。"""

    is_empty: bool = False
    raw_lines: list[str] = field(default_factory=list)
    summary: str = ''
    matched_area_name: str | None = None
    matched_tp_name: str | None = None
    target_time_period: str | None = None

    @property
    def has_transport_target(self) -> bool:
        return self.matched_area_name is not None and self.matched_tp_name is not None

    @property
    def needs_time_change(self) -> bool:
        return self.target_time_period is not None

    @property
    def needs_hdd(self) -> bool:
        upper = self.summary.upper()
        return 'HDD' in upper or '空洞深潜' in self.summary

    @property
    def needs_photo(self) -> bool:
        return any(kw in self.summary for kw in _PHOTO_QUEST_KEYWORDS)


@dataclass
class MiniMapGuidance:
    """右上角小地图识别到的 360° 任务轨迹引导方向（支持虚线轨迹链与星标）。"""

    view_angle: float
    target_angle: float
    angle_diff_ccw: float  # 逆时针为正（正=目标在左侧需左转，负=目标在右侧需右转）
    star_offset: Point  # 任务星标相对小地图中心的像素偏移，用于判近距
    star_distance_px: float
    color_name: str
    has_path_dots: bool
    path_dot_count: int = 0
    road_gray: MatLike | None = None  # 屏蔽掉动态光点/箭头后的小地图灰阶地形切片，用于高可靠卡死检测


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


def _is_quest_bar_bg_noise(text: str) -> bool:
    """过滤大世界背景招牌/按键图标渗入任务追踪栏区域的噪声文本（如咖啡店背景的 ONE / OECAF / LAGS 或单字母 J/V）。"""
    clean = ''.join(text.split())
    if not clean:
        return True
    # 包含中文或合法数字距离的文本保留；纯 ASCII 字母/符号（非 HDD）通常是背景招牌或按键提示
    if clean.isascii():
        return 'HDD' not in clean.upper()
    return False


def is_same_task_summary(prev_summary: str, new_summary: str) -> bool:
    """判断两次读取到的任务追踪文案是否属于同一任务阶段（容忍末尾截断或背景 OCR 噪声）。"""
    a = ''.join(prev_summary.split())
    b = ''.join(new_summary.split())
    if not a or not b:
        return False
    if a == b:
        return True
    return str_utils.find_by_lcs(a, b, percent=0.75) and str_utils.find_by_lcs(b, a, percent=0.75)
def extract_target_time_period(raw_lines: list[str]) -> str | None:
    """从任务追踪栏文案中提取需要切换的目标时间段（上午 / 下午 / 夜晚 / 凌晨）。"""
    if not raw_lines:
        return None
    joined = ''.join(''.join(line.split()) for line in raw_lines)
    if not joined:
        return None

    for pattern in _TIME_WAIT_PATTERNS:
        match = pattern.search(joined)
        if match is not None:
            return match.group(1)

    if _NEXT_DAY_WAIT_PATTERN.search(joined) is not None:
        return '上午'

    return None


def read_task_track_info(ctx: ZContext, screen: MatLike) -> TaskTrackInfo:
    """读取大世界左上角任务追踪栏状态。

    优先识别「等待时间段」提示（如“还不到时候，等到上午吧”），即使下方同时出现
    默认空文案“按自己的步调度过这一天”，也不误判为任务完成。
    """
    area = ctx.screen_loader.get_area('大世界', '任务追踪')
    if area is None:
        return TaskTrackInfo(is_empty=False)

    ocr_result_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=area.rect,
        crop_first=True,
    )
    sorted_results = sorted(ocr_result_list, key=lambda item: (item.rect.y1, item.rect.x1))
    raw_lines = [
        item.data.strip()
        for item in sorted_results
        if item.data and item.data.strip() and not _is_quest_bar_bg_noise(item.data)
    ]
    summary = ' | '.join(raw_lines)

    target_time_period = extract_target_time_period(raw_lines)
    if target_time_period is not None:
        return TaskTrackInfo(
            is_empty=False,
            raw_lines=raw_lines,
            summary=summary,
            target_time_period=target_time_period,
        )

    # 仅在没有时间段等待提示、且追踪栏完全空白或仅显示默认空文案（“按自己的步调度过这一天”）时判无追踪任务
    if not raw_lines:
        return TaskTrackInfo(is_empty=True, raw_lines=[], summary='')

    joined_clean = ''.join(''.join(line.split()) for line in raw_lines)
    non_default_lines = [
        line for line in raw_lines
        if (clean := ''.join(line.split()))
        and not (len(clean) <= 1 and clean.isascii())
        and not any(kw in clean for kw in _EMPTY_TRACK_KEYWORDS)
    ]
    if not non_default_lines or (
        screen_utils.find_area(ctx, screen, '大世界', '任务追踪') == FindAreaResultEnum.TRUE
        and any(kw in joined_clean for kw in _EMPTY_TRACK_KEYWORDS)
        and len(raw_lines) <= 1
    ):
        return TaskTrackInfo(is_empty=True, raw_lines=raw_lines, summary=summary)

    matched_area, matched_tp = extract_transport_target(ctx, raw_lines)

    return TaskTrackInfo(
        is_empty=False,
        raw_lines=raw_lines,
        summary=summary,
        matched_area_name=matched_area,
        matched_tp_name=matched_tp,
    )


def _estimate_hsv_cone_angle(mm_hsv: MatLike, radius: int) -> float | None:
    """基于 HSV 扇形暖黄光晕估算视角朝向，作为 MiniMapWrapper.view_angle 的回退兜底。"""
    yy, xx = np.ogrid[: 2 * radius, : 2 * radius]
    dist = np.hypot(xx - radius, yy - radius)
    cone_mask = (
        (dist >= 18)
        & (dist <= 48)
        & (mm_hsv[:, :, 0] >= 16)
        & (mm_hsv[:, :, 0] <= 45)
        & (mm_hsv[:, :, 1] >= 35)
        & (mm_hsv[:, :, 1] <= 170)
        & (mm_hsv[:, :, 2] >= 70)
    )
    cy_c, cx_c = np.nonzero(cone_mask)
    if len(cx_c) < 30:
        return None
    return float(math.degrees(math.atan2(-(float(cy_c.mean()) - radius), float(cx_c.mean()) - radius)))


def _detect_tracked_quest_color(screen: MatLike) -> str | None:
    """读取左上角任务追踪栏 `J ★` 星标颜色，锁死小地图导航色系，彻底免疫橙色 VR/咖啡店与背景绿植干扰。"""
    if screen is None or screen.ndim != 3:
        return None
    img_h, img_w = screen.shape[:2]
    if img_w < 110 or img_h < 280:
        return None
    # 实测 1920x1080 下 J ★ 圆形星标精确固定在两处（黑底外框内）：
    # - 普通/剧情大世界: x=[80..102], y=[139..162]
    # - 勘域/空洞探索态（上方显示代理人血条）: x=[79..101], y=[249..272]
    for y1, y2 in ((135, 166), (245, 276)):
        roi = screen[y1:y2, 76:107]
        hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
        hi = hsv[(hsv[:, :, 1] >= 170) & (hsv[:, :, 2] >= 180)]
        if len(hi) < 40:
            continue
        h = hi[:, 0]
        counts = {
            'red': int(np.count_nonzero((h <= 10) | (h >= 165))),
            'blue': int(np.count_nonzero((h >= 90) & (h <= 125))),
            'gold': int(np.count_nonzero((h >= 15) & (h <= 36))),
            'green': int(np.count_nonzero((h >= 45) & (h <= 85))),
        }
        best_color = max(counts, key=counts.__getitem__)
        if counts[best_color] >= 40:
            return best_color
    return None


def _trace_minimap_trajectory(
    comps: list[tuple[int, float, float, float]],
    extra_dot_comps: list[tuple[int, float, float, float]] | None = None,
) -> tuple[float, float, int]:
    """从任务星标出发沿导航虚线点建图跑 Dijkstra 最短路，定位玩家端真实起点并计算 Pure-Pursuit 前瞻方向。

    设计亮点：
    - 正常相邻虚线点间距为 10~16px；>18px 施加高额跳墙惩罚，彻底避免在 U 形房间/拐角处抄近道穿墙；
    - 玩家附近多个连通点中取到星标「沿虚线测地距离最大」的点作为真实起点，天然忽略一墙之隔、
      紧邻星标的终点侧虚线点，从而在卧室→走廊→客厅等 U 形绕墙路线中准确出门绕行。
    """
    star_comp = max(comps, key=lambda c: c[0])
    sx, sy = star_comp[1], star_comp[2]
    # 脉动星标（尤其是红星外环）有时会被拆成 2 块紧邻大连通域（距星标中心 <=19px 且面积 >=55），避免吞入隔墙轨迹点
    star_cluster = [
        c for c in comps if c is star_comp or (c[0] >= 55 and math.hypot(c[1] - sx, c[2] - sy) <= 19.0)
    ]
    star_ids = {id(c) for c in star_cluster}
    # 过滤星标簇自身与紧邻星标中心 <13px 的光晕碎片，保留虚线轨迹点（并合并受暖黄视野光晕偏色影响的红点候选）
    raw_dots = list(comps)
    if extra_dot_comps:
        for ec in extra_dot_comps:
            if not any(math.hypot(ec[1] - c[1], ec[2] - c[2]) < 6.0 for c in raw_dots):
                raw_dots.append(ec)
    dot_candidates = [
        c
        for c in raw_dots
        if id(c) not in star_ids
        and 6 <= c[0] <= 65
        and 14.0 <= c[3] <= 96.0
        and math.hypot(c[1] - sx, c[2] - sy) >= 16.0
    ]
    if not dot_candidates:
        return sx, sy, 0

    nodes = [*star_cluster, *dot_candidates]
    star_count = len(star_cluster)
    n = len(nodes)

    def _run_dijkstra(allow_star_bridge: bool) -> tuple[list[float], list[int]]:
        dist = [1e9] * n
        parent = [-1] * n
        pq: list[tuple[float, int]] = []
        for i in range(star_count):
            dist[i] = 0.0
            pq.append((0.0, i))
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist[u]:
                continue
            ux, uy = nodes[u][1], nodes[u][2]
            direct_lim = 24.0 if u < star_count else 18.5
            bridge_lim = (44.0 if allow_star_bridge else 24.0) if u < star_count else 30.0
            for v in range(star_count, n):
                if v == u:
                    continue
                step = math.hypot(nodes[v][1] - ux, nodes[v][2] - uy)
                if step <= direct_lim:
                    w = step
                elif step <= bridge_lim:
                    # 跨缺口桥接施加高额惩罚，确保单步穿墙跳远永远贵于完整的绕墙多点实链
                    w = step * 10.0 + 400.0
                else:
                    continue
                nd = d + w
                if nd < dist[v]:
                    dist[v] = nd
                    parent[v] = u
                    heapq.heappush(pq, (nd, v))
        return dist, parent

    def _get_path(idx: int, parent: list[int]) -> list[tuple[int, float, float, float]]:
        p: list[tuple[int, float, float, float]] = []
        cur = idx
        while cur >= star_count and len(p) < 20:
            p.append(nodes[cur])
            cur = parent[cur]
        return p

    # Pass 1：禁止星标端穿墙桥接（防止 U 形房间里星标隔墙短接门口起点），若连通点过少再放宽到 Pass 2
    dist, parent = _run_dijkstra(allow_star_bridge=False)
    connected = [i for i in range(star_count, n) if dist[i] < 1e8 and nodes[i][3] <= 48.0]
    if not connected or max(len(_get_path(i, parent)) for i in connected) < 2:
        dist2, parent2 = _run_dijkstra(allow_star_bridge=True)
        connected2 = [i for i in range(star_count, n) if dist2[i] < 1e8 and nodes[i][3] <= 48.0]
        if not connected2:
            connected2 = [i for i in range(star_count, n) if dist2[i] < 1e8 and nodes[i][3] <= 76.0]
        if connected2 and (
            not connected
            or max(len(_get_path(i, parent2)) for i in connected2)
            > max(len(_get_path(i, parent)) for i in connected)
        ):
            dist, parent, connected = dist2, parent2, connected2
    if not connected:
        connected = [i for i in range(star_count, n) if dist[i] < 1e8 and nodes[i][3] <= 76.0]
    if not connected:
        return sx, sy, 0

    # 取玩家附近跳数最长、沿虚线到星标最远的点作为真实起点（天然排斥隔墙终点侧的近星标点）
    start_idx = max(connected, key=lambda i: (len(_get_path(i, parent)), dist[i], -nodes[i][3]))
    path = _get_path(start_idx, parent)

    # 紧贴门口/拐角时不跳过第 0 点，避免视线切过门框/墙壁撞家具
    lookahead_pts = path[:3]

    # 检测 180° 折返发卡弯（如上下楼梯/双排平行走廊）：
    # 若去程段与 3 步之后的回程段近似反向平行且横向间距 <34px，说明中间仅隔一道扶手/薄墙。
    # 策略「走到最边上再拐弯下楼」：不跨过扶手平均远点，而是锁死第 0 点并向远离回程段（外墙侧）偏移 7px，
    # 让角色先贴外墙彻底绕过楼梯扶手柱再笔直下楼。
    if len(path) >= 5:
        u_dx = path[1][1] - path[0][1]
        u_dy = path[1][2] - path[0][2]
        u_len = math.hypot(u_dx, u_dy)
        if u_len > 1e-3:
            ux, uy = u_dx / u_len, u_dy / u_len
            # 垂直于去程方向的单位法向量
            nx, ny = -uy, ux
            return_side_sum = 0.0
            return_hits = 0
            for k in range(3, len(path) - 1):
                v_dx = path[k + 1][1] - path[k][1]
                v_dy = path[k + 1][2] - path[k][2]
                v_len = math.hypot(v_dx, v_dy)
                if v_len <= 1e-3:
                    continue
                cos_uv = (ux * v_dx + uy * v_dy) / v_len
                if cos_uv < -0.5:
                    # 计算回程点相对去程起点的横向偏移（带符号）
                    lat = (path[k][1] - path[0][1]) * nx + (path[k][2] - path[0][2]) * ny
                    if 5.0 <= abs(lat) <= 34.0:
                        return_side_sum += lat
                        return_hits += 1
            if return_hits >= 1 and abs(return_side_sum) > 1e-3:
                # 远离回程侧（扶手内侧）推向外墙边（+7px），走到最边上再下楼
                out_sign = -1.0 if return_side_sum > 0 else 1.0
                steer_dx = path[0][1] + nx * out_sign * 7.5
                steer_dy = path[0][2] + ny * out_sign * 7.5
                return steer_dx, steer_dy, len(path)

    if len(lookahead_pts) >= 2:
        a_first = math.degrees(math.atan2(-lookahead_pts[0][2], lookahead_pts[0][1]))
        a_last = math.degrees(math.atan2(-lookahead_pts[-1][2], lookahead_pts[-1][1]))
        bend_deg = abs((a_last - a_first + 180.0) % 360.0 - 180.0)
    else:
        bend_deg = 0.0

    if bend_deg > 28.0:
        weights = (0.55, 0.30, 0.15)[: len(lookahead_pts)]
    else:
        weights = (0.35, 0.45, 0.20)[: len(lookahead_pts)]
    w_sum = sum(weights)
    steer_dx = sum(pt[1] * w for pt, w in zip(lookahead_pts, weights, strict=True)) / w_sum
    steer_dy = sum(pt[2] * w for pt, w in zip(lookahead_pts, weights, strict=True)) / w_sum
    return steer_dx, steer_dy, len(path)


_STAIRCASE_TPL_CACHE: dict[str, MatLike | None] = {}


def _load_staircase_template(name: str) -> MatLike | None:
    if name not in _STAIRCASE_TPL_CACHE:
        tpl_path = (
            Path(__file__).resolve().parents[5]
            / 'assets'
            / 'template'
            / 'task_hosting'
            / f'{name}.png'
        )
        if tpl_path.is_file():
            _STAIRCASE_TPL_CACHE[name] = cv2.imread(str(tpl_path), cv2.IMREAD_GRAYSCALE)
        else:
            _STAIRCASE_TPL_CACHE[name] = None
    return _STAIRCASE_TPL_CACHE[name]


def detect_staircase_pattern(road_gray: MatLike | None) -> str | None:
    """识别小地图静态地形是否匹配上下层折返楼梯（如录像店二楼→一楼楼梯间）图形。

    匹配成功时返回 `'random_play_stairs_mid'`（已在楼梯中下段）或 `'random_play_stairs_top'`（在二楼楼梯口平台），
    供寻路器直接按楼梯几何路径下楼，避免被上下楼层重叠的虚线点误导回头。
    """
    if road_gray is None or road_gray.shape != (64, 64):
        return None
    tpl_top = _load_staircase_template('random_play_stairs_top')
    tpl_mid = _load_staircase_template('random_play_stairs_mid')
    if tpl_top is None or tpl_mid is None:
        return None
    s_top = float(cv2.matchTemplate(road_gray, tpl_top, cv2.TM_CCOEFF_NORMED).max())
    s_mid = float(cv2.matchTemplate(road_gray, tpl_mid, cv2.TM_CCOEFF_NORMED).max())
    if s_mid >= 0.72:
        return 'random_play_stairs_mid'
    if s_top >= 0.60 and s_mid >= 0.52:
        return 'random_play_stairs_top'
    return None


def _extract_minimap_road_gray(mm_rgb: MatLike, mm_hsv: MatLike, radius: int) -> MatLike:
    """提取小地图环形地形灰阶图，抹除中心箭头、视野光晕及动态蓝/金/绿导航点，专用于真位移卡死判定。"""
    gray = cv2.cvtColor(mm_rgb, cv2.COLOR_RGB2GRAY)
    yy, xx = np.ogrid[: 2 * radius, : 2 * radius]
    dist2 = (xx - radius) ** 2 + (yy - radius) ** 2
    # 仅保留 r ∈ [26, 86] 的静态道路与建筑轮廓环带（避开中心箭头与外圈边框）
    keep = (dist2 >= 26**2) & (dist2 <= 86**2)
    # 屏蔽高饱和彩色动态元素（导航虚线点、脉动星标、闪烁提示等），只看静态灰白道路/墙壁纹理
    keep &= mm_hsv[:, :, 1] < 85
    out = np.zeros_like(gray)
    out[keep] = gray[keep]
    # 缩小至 64x64 提升比较稳定性与速度
    return cv2.resize(out, (64, 64), interpolation=cv2.INTER_AREA)


# 右上角小地图中心候选点 (cx, cy, half_w, half_h)（1920x1080）：
# - (1643, 294): 普通大世界 (1641, 288) 与 2.8 勘域大世界 (1639, 306)
# - (1720, 290): 剧情沉浸/行动中模式（右上角隐藏预备编队，小地图右移约 +79px）
_MINIMAP_CENTER_CANDIDATES: tuple[tuple[int, int, int, int], ...] = (
    (1643, 294, 25, 30),
    (1720, 290, 25, 30),
)

# 剧情沉浸/行动中大世界识别锚点区域与关键词（1920x1080）
_OVERWORLD_TOP_LEFT_BADGE_RECT: Rect = Rect(170, 25, 420, 115)
_OVERWORLD_BOT_LEFT_HINTS_RECT: Rect = Rect(20, 860, 260, 1065)
_OVERWORLD_TOP_LEFT_KEYWORDS: tuple[str, ...] = ('行动中', 'PAUSE', '星期')
_OVERWORLD_BOT_LEFT_KEYWORDS: tuple[str, ...] = ('快捷轮盘', '相机', '暂离')


def _find_minimap_player_arrow(screen: MatLike) -> tuple[int, int] | None:
    """在固定小地图中心候选窗内精确定位橙黄玩家箭头质心，兼容普通/勘域/剧情沉浸模式。"""
    if screen is None or screen.ndim != 3:
        return None
    img_h, img_w = screen.shape[:2]
    if img_w < 1830 or img_h < 450:
        return None

    for cx0, cy0, hw, hh in _MINIMAP_CENTER_CANDIDATES:
        x1, y1 = cx0 - hw, cy0 - hh
        x2, y2 = cx0 + hw, cy0 + hh
        sub = screen[y1:y2, x1:x2]
        sub_hsv = cv2.cvtColor(sub, cv2.COLOR_RGB2HSV)
        arrow_mask = cv2.inRange(sub_hsv, (12, 180, 200), (30, 255, 255))
        n, _, stats, centroids = cv2.connectedComponentsWithStats(arrow_mask)
        best_area = 0
        best_xy: tuple[int, int] | None = None
        for idx in range(1, n):
            area = int(stats[idx, cv2.CC_STAT_AREA])
            if 70 <= area <= 520 and area > best_area:
                best_area = area
                best_xy = (
                    int(round(x1 + float(centroids[idx][0]))),
                    int(round(y1 + float(centroids[idx][1]))),
                )
        if best_xy is not None:
            return best_xy
    return None


def detect_overworld_screen(ctx: ZContext, screen: MatLike) -> str | None:
    """判断当前是否处于大世界探索态（兼容普通大世界、勘域大世界与主线「行动中 PAUSE」沉浸大世界）。

    说明：主线剧情进入「行动中 PAUSE」状态后，游戏会隐藏右上角「预备编队」与左上角「星期」，
    导致框架原生的 `大世界-普通`（id_mark=功能导览+预备编队）无法命中。
    本函数先走原生 `['大世界-普通', '大世界-勘域']` 快速匹配；未命中时使用双锚点校验兜底，
    确保不会在剧情对话、菜单、地图、拍照、HDD 或战斗界面误触发。
    """
    if screen is None or screen.ndim != 3:
        return None

    matched = screen_utils.get_match_screen_name(
        ctx,
        screen,
        screen_name_list=['大世界-普通', '大世界-勘域'],
    )
    if matched is not None:
        ctx.screen_loader.update_current_screen_name(matched)
        return matched

    # 快速双模板/小地图通道（0 OCR）：
    # （右上角「功能导览」或 左上角「勘域-菜单」）+（「地图」按钮 或 小地图橙色玩家箭头）
    has_world_anchor = (
        screen_utils.find_area(ctx, screen, '大世界-普通', '功能导览') == FindAreaResultEnum.TRUE
        or screen_utils.find_area(ctx, screen, '大世界-勘域', '功能导览') == FindAreaResultEnum.TRUE
        or screen_utils.find_area(ctx, screen, '大世界-勘域', '勘域-菜单') == FindAreaResultEnum.TRUE
    )
    if has_world_anchor:
        if (
            screen_utils.find_area(ctx, screen, '大世界', '地图') == FindAreaResultEnum.TRUE
            or _find_minimap_player_arrow(screen) is not None
        ):
            return '大世界-剧情'

    # 室内剧情沉浸兜底（无小地图/隐藏右上角图标时）：要求左上角「行动中/PAUSE/星期」与左下角「快捷轮盘/相机/暂离」同时命中，且非剧情对话叠加层
    tl_ocr = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=_OVERWORLD_TOP_LEFT_BADGE_RECT,
        crop_first=True,
    )
    tl_text = ''.join((item.data or '').strip() for item in tl_ocr)
    if not any(kw in tl_text for kw in _OVERWORLD_TOP_LEFT_KEYWORDS):
        return None

    bl_ocr = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=_OVERWORLD_BOT_LEFT_HINTS_RECT,
        crop_first=True,
    )
    bl_text = ''.join((item.data or '').strip() for item in bl_ocr)
    if not any(kw in bl_text for kw in _OVERWORLD_BOT_LEFT_KEYWORDS):
        return None

    # 排除极少数剧情对话叠加左上角状态栏的场景（右上角出现跳过/自动播放按钮）
    story_top_area = ctx.screen_loader.get_area('委托助手', '文本-剧情右上角')
    if story_top_area is not None:
        story_ocr = ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=story_top_area.rect,
            crop_first=True,
        )
        story_text = ''.join((item.data or '').strip() for item in story_ocr)
        if any(kw in story_text for kw in ('跳过', '自动')):
            return None

    return '大世界-剧情'


def detect_minimap_guidance(
    screen: MatLike,
    preferred_color: str | None = None,
) -> MiniMapGuidance | None:
    """利用右上角小地图的视野扇形与游戏自带导航虚线轨迹计算 360° 平滑转向角。

    核心设计：
    - 仅在固定小地图中心候选窗（普通/勘域 `(1643, 294)` 与剧情沉浸 `(1720, 290)`）精确定位玩家箭头，
      彻底免疫城市场景中咖啡店 / 录像店 / 拉面店等橙色店铺图标把中心拉偏的问题；
    - 沿玩家出发的导航虚线逐点串链并计算 Pure-Pursuit 前瞻方向，顺着游戏自带路网丝滑过弯绕障。
    """
    if screen is None or screen.ndim != 3:
        return None
    img_h, img_w = screen.shape[:2]
    if img_w < 1830 or img_h < 450:
        return None

    # 1. 在固定小地图中心候选窗精确定位橙黄玩家箭头，兼容普通大世界与剧情沉浸大世界
    arrow_xy = _find_minimap_player_arrow(screen)
    if arrow_xy is None:
        return None

    cx, cy = arrow_xy
    radius = 105
    if cx - radius < 0 or cy - radius < 0 or cx + radius > img_w or cy + radius > img_h:
        return None

    mm_rgb = screen[cy - radius : cy + radius, cx - radius : cx + radius]
    mm_hsv = cv2.cvtColor(mm_rgb, cv2.COLOR_RGB2HSV)
    # 优先使用暖黄视野扇形 HSV 质心角（严格限定 H∈[16,45], S∈[35,170]，免疫红星脉动/红墙导致的 MiniMapWrapper ±80° 跳变）
    view_angle = _estimate_hsv_cone_angle(mm_hsv, radius)
    if view_angle is None:
        from zzz_od.application.world_patrol.mini_map_wrapper import MiniMapWrapper

        mm = MiniMapWrapper(mm_rgb)
        view_angle = mm.view_angle
    if view_angle is None:
        return None

    # 2. 优先读取左上角任务追踪栏 `J ★` 紧框高饱和星标色系（主线红/支线蓝/特殊金/信赖绿），
    #    仅在星标瞬时不可见时回退到上次锁定的任务色系，彻底免疫无关店铺/VR 图标与绿植背景干扰
    tl_quest_color = _detect_tracked_quest_color(screen)
    if tl_quest_color is not None:
        allowed_colors: tuple[str, ...] = (tl_quest_color,)
    elif preferred_color is not None:
        allowed_colors = (preferred_color,)
    else:
        allowed_colors = ('red', 'blue', 'gold', 'green')

    hsv = mm_hsv
    yy, xx = np.ogrid[: 2 * radius, : 2 * radius]
    dist2 = (xx - radius) ** 2 + (yy - radius) ** 2
    outer_ok = dist2 <= (radius - 9) ** 2

    families: list[tuple[str, int, int, list[tuple[int, float, float, float]], list[tuple[int, float, float, float]]]] = []
    for color_name in allowed_colors:
        extra_dot_comps: list[tuple[int, float, float, float]] = []
        if color_name == 'red':
            # 纯正高饱和高亮主线红（H<=5 或 H>=172, S>=215, V>=215），彻底滤除半透明底下的红墙/红书脊/暗红室内装饰(V<=210)与橙色VR图标
            # 内圈半径放宽至 10px（玩家箭头为橙黄 H∈[12,30]，不会误入红通道），防止目标距离 2~3m（r=12~17px）时星标被裁半掉帧
            ring = (dist2 >= 10**2) & outer_ok
            mask = (
                ((hsv[:, :, 0] <= 5) | (hsv[:, :, 0] >= 172))
                & (hsv[:, :, 1] >= 215)
                & (hsv[:, :, 2] >= 215)
                & ring
            ).astype(np.uint8) * 255
            # 玩家面朝红点方向时，暖黄视野光晕会把 r<=56 内的红点偏色至 H∈[6,16]、S/V 略降，仅作轨迹点候选不作星标
            cone_mask = (
                (hsv[:, :, 0] <= 16)
                & (hsv[:, :, 1] >= 165)
                & (hsv[:, :, 2] >= 175)
                & (dist2 >= 14**2)
                & (dist2 <= 56**2)
            ).astype(np.uint8) * 255
            cn, _, cstats, ccents = cv2.connectedComponentsWithStats(cone_mask)
            for idx in range(1, cn):
                area = int(cstats[idx, cv2.CC_STAT_AREA])
                if 6 <= area <= 55:
                    dx = float(ccents[idx][0]) - radius
                    dy = float(ccents[idx][1]) - radius
                    extra_dot_comps.append((area, dx, dy, math.hypot(dx, dy)))
        elif color_name == 'blue':
            ring = ((dist2 >= 10**2) & outer_ok).astype(np.uint8) * 255
            mask = cv2.inRange(hsv, (92, 130, 145), (122, 255, 255)) & ring
        elif color_name == 'gold':
            ring = ((dist2 >= 32**2) & outer_ok).astype(np.uint8) * 255
            mask = cv2.inRange(hsv, (16, 155, 190), (35, 255, 255)) & ring
        elif color_name == 'green':
            ring = ((dist2 >= 10**2) & outer_ok).astype(np.uint8) * 255
            mask = cv2.inRange(hsv, (48, 175, 190), (84, 255, 255)) & ring
        else:
            continue

        num_labels, _, stats, centroids = cv2.connectedComponentsWithStats(mask)
        comps = []
        for idx in range(1, num_labels):
            area = int(stats[idx, cv2.CC_STAT_AREA])
            if area < 6:
                continue
            dx = float(centroids[idx][0]) - radius
            dy = float(centroids[idx][1]) - radius
            r_px = math.hypot(dx, dy)
            comps.append((area, dx, dy, r_px))
        if not comps:
            continue
        max_area = max(c[0] for c in comps)
        total_area = sum(c[0] for c in comps)
        # 至少存在较明显星标 (>=45px) 或成串虚线导航点 (>=2 个且总面积 >=30px)
        if max_area < 45 and (len(comps) < 2 or total_area < 30):
            continue
        families.append((color_name, max_area, total_area, comps, extra_dot_comps))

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

    color_name, _, _, comps, extra_dot_comps = chosen
    star_comp = max(comps, key=lambda c: c[0])
    _, star_dx, star_dy, star_r = star_comp

    # 沿游戏自带虚线轨迹串链并计算 Pure-Pursuit 平滑前瞻方向
    steer_dx, steer_dy, chained_count = _trace_minimap_trajectory(comps, extra_dot_comps=extra_dot_comps)
    has_path_dots = chained_count > 0

    # 与 MiniMapWrapper.view_angle 保持同一坐标系：正右=0°，逆时针为正
    target_angle = math.degrees(math.atan2(-steer_dy, steer_dx))
    angle_diff_ccw = (target_angle - view_angle + 180.0) % 360.0 - 180.0

    road_gray = _extract_minimap_road_gray(mm_rgb, hsv, radius)

    return MiniMapGuidance(
        view_angle=float(view_angle),
        target_angle=float(target_angle),
        angle_diff_ccw=float(angle_diff_ccw),
        star_offset=Point(int(round(star_dx)), int(round(star_dy))),
        star_distance_px=float(star_r),
        color_name=color_name,
        has_path_dots=has_path_dots,
        path_dot_count=chained_count,
        road_gray=road_gray,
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


def is_task_complete_banner(ctx: ZContext, screen: MatLike) -> bool:
    """检测画面中上方是否弹出「委托完成 / 任务完成 / 委托达成」横幅。"""
    if screen is None or screen.ndim != 3:
        return False
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=_TASK_COMPLETE_BANNER_RECT,
        crop_first=True,
    )
    for item in ocr_list:
        text = ''.join((item.data or '').split())
        if any(kw in text for kw in _TASK_COMPLETE_KEYWORDS):
            return True
    return False


def is_photo_target_detected(ctx: ZContext, screen: MatLike) -> bool:
    """判断左下角「L 相机」上方是否出现黄色「发现目标」拍照提示胶囊。"""
    if screen is None or screen.ndim != 3:
        return False

    # 快速颜色预筛：黄色胶囊（HSV H∈[16, 38], S>=120, V>=170）像素不足时直接跳过 OCR，避免高频寻路开销
    img_h, img_w = screen.shape[:2]
    x1 = max(0, _PHOTO_TARGET_BADGE_RECT.x1)
    y1 = max(0, _PHOTO_TARGET_BADGE_RECT.y1)
    x2 = min(img_w, _PHOTO_TARGET_BADGE_RECT.x2)
    y2 = min(img_h, _PHOTO_TARGET_BADGE_RECT.y2)
    if x2 - x1 < 20 or y2 - y1 < 12:
        return False

    patch = screen[y1:y2, x1:x2]
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    yellow_mask = cv2.inRange(hsv, (16, 120, 170), (38, 255, 255))
    if int(np.count_nonzero(yellow_mask)) < 200:
        return False

    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=_PHOTO_TARGET_BADGE_RECT,
        crop_first=True,
    )
    for item in ocr_list:
        text = (item.data or '').strip()
        if '发现目标' in text or ('发现' in text and '目标' in text):
            return True
    return False


_HDD_TERMINAL_PROMPT_RECT: Rect = Rect(680, 180, 1240, 420)
# 玩法引导 / 战斗引导弹窗右上角红色关闭 X 按钮检测区与默认翻页坐标（1920x1080 实测红 X 中心 (1560, 242)）
_TUTORIAL_CLOSE_BTN_RECT: Rect = Rect(1500, 200, 1620, 290)
_TUTORIAL_NEXT_PAGE_POINT: Point = Point(1126, 830)


def is_grayscale_replay_screen(ctx: ZContext, screen: MatLike) -> bool:
    """判断当前是否处于潜行/特殊玩法失败后的全屏黑白 REPLAY 重试画面（极低饱和度 + 底部居中「继续」按钮）。"""
    if screen is None or screen.ndim != 3:
        return False
    # 快速色度预筛：REPLAY 画面全屏近乎纯黑白（实测平均饱和度 ~0.14），正常彩色画面直接跳过 OCR
    small = screen[::8, ::8]
    hsv_s = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)[:, :, 1]
    if float(hsv_s.mean()) >= 12.0:
        return False
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=Rect(780, 825, 1140, 935),
        crop_first=True,
    )
    return any((item.data or '').strip() == '继续' for item in ocr_list)


def find_tutorial_action_point(screen: MatLike) -> tuple[Point, str]:
    """在「玩法引导 / 战斗引导」弹窗中定位关闭红叉按钮；若尚未出现红叉（多页引导）则点击「下一页」。"""
    if screen is not None and screen.ndim == 3 and screen.shape[1] >= 1620 and screen.shape[0] >= 290:
        roi = screen[
            _TUTORIAL_CLOSE_BTN_RECT.y1 : _TUTORIAL_CLOSE_BTN_RECT.y2,
            _TUTORIAL_CLOSE_BTN_RECT.x1 : _TUTORIAL_CLOSE_BTN_RECT.x2,
        ]
        hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
        red_mask = ((hsv[:, :, 0] <= 12) | (hsv[:, :, 0] >= 168)) & (hsv[:, :, 1] >= 160) & (hsv[:, :, 2] >= 160)
        ys, xs = np.nonzero(red_mask)
        if len(xs) >= 500:
            return (
                Point(
                    int(round(_TUTORIAL_CLOSE_BTN_RECT.x1 + float(xs.mean()))),
                    int(round(_TUTORIAL_CLOSE_BTN_RECT.y1 + float(ys.mean()))),
                ),
                '关闭玩法引导',
            )
    return _TUTORIAL_NEXT_PAGE_POINT, '翻页玩法引导'


def is_hdd_terminal_prompt(ctx: ZContext, screen: MatLike) -> bool:
    """判断角色正前方交互提示是否为「空洞深潜系统 / H.D.D.」终端，防止非 HDD 任务经过录像店电脑桌时误按交互键。"""
    if screen is None or screen.ndim != 3:
        return False
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=_HDD_TERMINAL_PROMPT_RECT,
        crop_first=True,
    )
    for item in ocr_list:
        text = (item.data or '').strip().upper()
        if any(kw in text for kw in ('空洞深潜', '深潜系统', 'H.D.D', 'HDD')):
            return True
    return False


def is_closed_door_prompt(ctx: ZContext, screen: MatLike) -> bool:
    """判断是否正对录像店二楼楼梯口旁的「紧闭的房门」(201)，用于识别偏离楼梯扶手内侧并主动靠外墙绕行下楼。"""
    if screen is None or screen.ndim != 3:
        return False
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=Rect(580, 220, 1240, 560),
        crop_first=True,
    )
    return any('紧闭' in (item.data or '') or '房门' in (item.data or '') for item in ocr_list)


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
