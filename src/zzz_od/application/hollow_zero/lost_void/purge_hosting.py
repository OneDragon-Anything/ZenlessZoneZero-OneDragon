from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


PURGE_DIFFICULTY_OPTIONS: tuple[str, ...] = (
    '难度一',
    '难度二',
    '难度三',
    '难度四',
    '难度五',
    '难度六',
)

ETHER_HOSTING_MISSIONS: tuple[str, ...] = (
    '战线肃清',
    '特遣调查',
)

PURGE_HOSTING_MAX_ETHER: int = 9

# 1920x1080 基准下「迷失之地-战线肃清 / 特遣调查」界面坐标（实机截图校准）
RECT_DIFF_BTN = Rect(1578, 22, 1818, 82)
RECT_DIFF_LIST = Rect(1566, 94, 1818, 434)
RECT_TITLE = Rect(986, 208, 1694, 262)
RECT_BUFF_HEADER = Rect(990, 335, 1360, 400)
RECT_ETHER_BAR = Rect(990, 818, 1420, 885)
POS_ETHER_TOGGLE = Point(1785, 857)
RECT_ETHER_MOD_LIST = Rect(980, 350, 1820, 795)
RECT_ETHER_CIRCLE_STRIP = Rect(1756, 350, 1816, 795)
PERIODIC_BUFF_CHECK_CENTERS: tuple[Point, ...] = (
    Point(1769, 452),
    Point(1769, 596),
    Point(1769, 740),
)

POS_REWARD_ENTRY = Point(104, 1028)
RECT_REWARD_MODAL_TITLE = Rect(440, 195, 650, 265)
POS_REWARD_MODAL_CLOSE = Point(1441, 216)
RECT_REWARD_MODAL_LIST = Rect(465, 330, 1455, 860)

_DIGIT_TO_CN: dict[str, str] = {
    '1': '一',
    '2': '二',
    '3': '三',
    '4': '四',
    '5': '五',
    '6': '六',
}
_DIFF_RE = re.compile(r'难度\s*([一二三四五六1-6])')
_ETHER_RATIO_RE = re.compile(r'(\d+)\s*/\s*(\d+)')
_ETHER_REWARD_RE = re.compile(r'以太活性\s*(\d+)')


@dataclass
class ModifierToggle:
    """以太活性词条右侧的开关按钮（仅识别已解锁词条，LOCK 锁定词条无绿圈）。"""

    center: Point
    enabled: bool
    core_green: int
    text_green: int


def normalize_difficulty_name(text: str) -> str | None:
    """从 OCR 文本中提取标准难度名（如 '难度五'）。"""
    m = _DIFF_RE.search(text or '')
    if m is None:
        return None
    token = m.group(1)
    token = _DIGIT_TO_CN.get(token, token)
    return f'难度{token}'


def parse_current_difficulty(ctx: ZContext, screen_rgb: MatLike) -> str | None:
    """识别战线肃清页面当前选中的难度名（优先右上角难度下拉框，其次标题行）。"""
    for rect in (RECT_DIFF_BTN, RECT_TITLE):
        ocr_list = ctx.ocr_service.get_ocr_result_list(
            image=screen_rgb,
            rect=rect,
            crop_first=True,
        )
        combined = ' '.join(item.data or '' for item in ocr_list)
        diff = normalize_difficulty_name(combined)
        if diff is not None:
            return diff
    return None


def is_ether_panel_expanded(ctx: ZContext, screen_rgb: MatLike) -> bool:
    """
    判断右侧卡片当前是否已展开为「以太活性」词条面板。
    折叠态顶部在战线肃清显示「选择周期增益」，在特遣调查显示「本周特遣UP代理人」；
    展开态上述标题消失并显示词条列表。
    """
    header_ocr = ctx.ocr_service.get_ocr_result_list(
        image=screen_rgb,
        rect=RECT_BUFF_HEADER,
        crop_first=True,
    )
    header_text = ''.join(item.data or '' for item in header_ocr)
    collapsed_markers = ('周期增益', '选择周期', '特遣', '代理人')
    return not any(marker in header_text for marker in collapsed_markers)


def parse_ether_activity_bar(ctx: ZContext, screen_rgb: MatLike) -> tuple[int, int] | None:
    """
    读取战线肃清右下栏「以太活性：低烈度 2 / 9」，返回 (当前活性, 最大活性)。
    若该难度不存在以太活性栏，返回 None。
    """
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen_rgb,
        rect=RECT_ETHER_BAR,
        crop_first=True,
    )
    combined = ' '.join(item.data or '' for item in ocr_list)
    m = _ETHER_RATIO_RE.search(combined)
    if m is None:
        return None
    return int(m.group(1)), int(m.group(2))


def detect_ether_modifier_toggles(screen_rgb: MatLike) -> list[ModifierToggle]:
    """
    在已展开的「以太活性」词条列表中检测所有**已解锁**词条的勾选开关（从上到下排序）。

    视觉特征（1920x1080 实测）：
    - 已勾选（+500 ✓）：绿圈完整（~631px），圆心有绿色对勾（~156-167px），左侧 +500 为亮绿（~716px）
    - 已解锁未勾选（500 ○）：绿圈完整（~475px），圆心暗底（~20-25px），左侧 500 为灰字（0px）
    - 未解锁（LOCK 🔒）：整行无亮绿像素（0px），自然被过滤掉
    """
    h, w = screen_rgb.shape[:2]
    x1 = max(0, RECT_ETHER_CIRCLE_STRIP.x1)
    x2 = min(w, RECT_ETHER_CIRCLE_STRIP.x2)
    y1 = max(0, RECT_ETHER_CIRCLE_STRIP.y1)
    y2 = min(h, RECT_ETHER_CIRCLE_STRIP.y2)

    strip_rgb = screen_rgb[y1:y2, x1:x2]
    strip_hsv = cv2.cvtColor(strip_rgb, cv2.COLOR_RGB2HSV)
    green_mask = (
        (strip_hsv[:, :, 0] >= 25)
        & (strip_hsv[:, :, 0] <= 75)
        & (strip_hsv[:, :, 1] >= 100)
        & (strip_hsv[:, :, 2] >= 100)
    )

    n_labels, _, stats, centroids = cv2.connectedComponentsWithStats(green_mask.astype(np.uint8))
    raw_circles: list[tuple[int, int]] = []
    for i in range(1, n_labels):
        area = int(stats[i, cv2.CC_STAT_AREA])
        cw = int(stats[i, cv2.CC_STAT_WIDTH])
        ch = int(stats[i, cv2.CC_STAT_HEIGHT])
        if 250 <= area <= 1400 and 24 <= cw <= 56 and 24 <= ch <= 56:
            cx = int(round(float(centroids[i][0]))) + x1
            cy = int(round(float(centroids[i][1]))) + y1
            raw_circles.append((cx, cy))

    raw_circles.sort(key=lambda p: p[1])
    # 合并 y 距离 < 40px 的碎片，防止同一圆环分裂
    merged: list[tuple[int, int]] = []
    for pt in raw_circles:
        if merged and abs(pt[1] - merged[-1][1]) < 40:
            continue
        merged.append(pt)

    full_hsv = cv2.cvtColor(screen_rgb, cv2.COLOR_RGB2HSV)
    toggles: list[ModifierToggle] = []
    for cx, cy in merged:
        core = full_hsv[max(0, cy - 10):min(h, cy + 10), max(0, cx - 10):min(w, cx + 10)]
        txt = full_hsv[max(0, cy - 18):min(h, cy + 18), max(0, cx - 105):max(0, cx - 24)]
        core_green = int(
            (
                (core[:, :, 0] >= 25)
                & (core[:, :, 0] <= 75)
                & (core[:, :, 1] >= 100)
                & (core[:, :, 2] >= 100)
            ).sum()
        )
        text_green = int(
            (
                (txt[:, :, 0] >= 25)
                & (txt[:, :, 0] <= 75)
                & (txt[:, :, 1] >= 100)
                & (txt[:, :, 2] >= 100)
            ).sum()
        )
        enabled = (core_green >= 80) or (text_green >= 150)
        toggles.append(
            ModifierToggle(
                center=Point(cx, cy),
                enabled=enabled,
                core_green=core_green,
                text_green=text_green,
            )
        )

    return toggles


def has_selected_periodic_buff(screen_rgb: MatLike) -> bool:
    """
    判断「迷失之地-战线肃清」周期增益列表中是否已有默认选中的增益项。

    1920x1080 实测：右侧 3 个圆圈中心分别为 (1769, 452/596/740)，
    未勾选圆心绿像素 ~4px，已勾选带对勾圆心绿像素 ~156-192px。
    """
    h, w = screen_rgb.shape[:2]
    for pt in PERIODIC_BUFF_CHECK_CENTERS:
        y1, y2 = max(0, pt.y - 11), min(h, pt.y + 11)
        x1, x2 = max(0, pt.x - 11), min(w, pt.x + 11)
        core_hsv = cv2.cvtColor(screen_rgb[y1:y2, x1:x2], cv2.COLOR_RGB2HSV)
        core_green = int(
            (
                (core_hsv[:, :, 0] >= 25)
                & (core_hsv[:, :, 0] <= 75)
                & (core_hsv[:, :, 1] >= 100)
                & (core_hsv[:, :, 2] >= 100)
            ).sum()
        )
        if core_green >= 80:
            return True
    return False


def is_reward_modal_open(ctx: ZContext, screen_rgb: MatLike) -> bool:
    """判断「挑战奖励」弹窗是否已打开。"""
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen_rgb,
        rect=RECT_REWARD_MODAL_TITLE,
        crop_first=True,
    )
    return any('挑战奖励' in (item.data or '') for item in ocr_list)


def has_reward_modal_top_marker(ctx: ZContext, screen_rgb: MatLike) -> bool:
    """判断「挑战奖励」列表当前是否已在最顶部（可见「常规奖励」标题）。"""
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen_rgb,
        rect=Rect(465, 330, 760, 420),
        crop_first=True,
    )
    return any('常规奖励' in (item.data or '') for item in ocr_list)


def parse_reward_modal_frame(ctx: ZContext, screen_rgb: MatLike) -> dict[int, bool]:
    """
    解析「挑战奖励」弹窗当前帧中完整可见的各档位首通奖励领取状态。

    - 首次通关奖励（不含「以太活性」字样）映射为等级 0
    - 「[以太活性 k] 首通奖励」映射为等级 k
    - 同行右侧存在「已领取」则为 True，否则为 False
    """
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen_rgb,
        rect=RECT_REWARD_MODAL_LIST,
        crop_first=True,
    )

    claimed_ys: list[int] = []
    headers: list[tuple[int, int]] = []  # (level, center_y)

    for item in ocr_list:
        text = (item.data or '').strip()
        if not text:
            continue
        cx = item.center.x
        cy = item.center.y
        if '已领取' in text and cx >= 1200:
            claimed_ys.append(cy)
            continue

        # 仅保留位于安全中段（避免边缘半截标题漏掉同行「已领取」）的左侧标题
        if cx > 900 or cy < 355 or cy > 820:
            continue

        m = _ETHER_REWARD_RE.search(text)
        if m is not None:
            headers.append((int(m.group(1)), cy))
        elif ('首次通关' in text or '首通奖励' in text) and '以太活性' not in text:
            headers.append((0, cy))

    result: dict[int, bool] = {}
    for level, cy in headers:
        is_claimed = any(abs(y_c - cy) <= 24 for y_c in claimed_ys)
        # 若同帧意外重复，优先 True（已领取）
        if level not in result or is_claimed:
            result[level] = is_claimed

    return result


def choose_next_ether_activity(
    claimed_map: dict[int, bool],
    max_target: int = PURGE_HOSTING_MAX_ETHER,
    skipped_levels: set[int] | None = None,
) -> int | None:
    """
    从已扫描的挑战奖励领取表中选出下一个待通关的最低以太活性等级（0 ~ max_target）。
    若 0 ~ max_target 内观测到的全部档位均已领取（或已跳过），返回 None。
    """
    skipped = skipped_levels or set()
    for lvl in sorted(claimed_map.keys()):
        if lvl < 0 or lvl > max_target:
            continue
        if lvl in skipped:
            continue
        if not claimed_map[lvl]:
            return lvl
    return None
