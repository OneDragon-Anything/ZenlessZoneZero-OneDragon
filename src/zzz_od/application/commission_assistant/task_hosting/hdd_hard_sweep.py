"""HDD 剧情委托（困难模式）扫荡辅助模块。

基于 1920x1080 实机截图（_1797784842885.png / _1797784847863.png / _1797408127441.png）标定：
1. HDD 章节主画面：
   - 左上角「街区」[230, 20, 395, 80]
   - 右上角章节选择器 [1495, 22, 1845, 86]（如「序章·第一章」「第二章」「第二章间章」「第三章」「第四章」）
   - 下拉列表 [1495, 95, 1845, 560]；右侧切换箭头 > (1810, 515)
   - 画面中央球形入口含「剧情委托 / STORY」
2. HDD 剧情委托列表页：
   - 右上角「简单」[1505, 22, 1670, 76] 与「困难」[1680, 22, 1850, 76] 切换胶囊（困难激活时橙红占比 ~0.55）
   - 右侧 6 行委托胶囊（y ≈ 230, 353, 476, 599, 723, 846）：
     - 标题区 x=[960, 1595]
     - 右侧 LED 通关时间盒 x=[1600, 1825]：未通关显示 `00:00:00`，已通关显示非零最佳用时
     - 选中行背景呈亮红色（orange_red ~0.80 vs 未选中 ~0.03）
   - 右下角「下一步」[1560, 990, 1840, 1065]
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


# 单条困难委托最大尝试次数（防止极高难度卡关死循环）
HDD_SWEEP_MAX_ATTEMPTS: int = 2

# 关键 UI 区域（1920x1080 基准）
RECT_TOP_LEFT_DISTRICT = Rect(230, 20, 395, 80)
POS_TOP_LEFT_BACK = Point(116, 52)

RECT_CHAPTER_BAR = Rect(1495, 22, 1845, 86)
POS_CHAPTER_BAR = Point(1670, 54)
RECT_CHAPTER_DROPDOWN = Rect(1495, 95, 1845, 560)
POS_CHAPTER_RIGHT_ARROW = Point(1810, 515)
RECT_CHAPTER_RIGHT_ARROW = Rect(1775, 475, 1845, 555)
RECT_HUB_SPHERES = Rect(180, 110, 1750, 920)

RECT_MODE_BAR = Rect(1490, 15, 1855, 85)
RECT_SIMPLE_PILL = Rect(1505, 22, 1670, 76)
RECT_HARD_PILL = Rect(1680, 22, 1850, 76)
POS_HARD_PILL = Point(1765, 49)

RECT_MISSION_TITLES = Rect(955, 185, 1598, 895)
RECT_NEXT_BTN = Rect(1300, 985, 1880, 1075)
POS_NEXT_BTN_FALLBACK = Point(1705, 1028)
RECT_DEPLOY_BTN = Rect(1560, 980, 1845, 1065)

_ROW_CLUSTER_DY = 32
_TIMER_X1 = 1600
_TIMER_X2 = 1825
_TIMER_HALF_H = 26

_CHAPTER_KEYWORDS: tuple[str, ...] = ('章', '序章', '间章', '尾声')


@dataclass
class HddHardMissionRow:
    """HDD 剧情委托（困难模式）列表中的单行委托信息。"""

    name: str
    center_y: int
    click_pos: Point
    timer_text: str
    is_uncompleted: bool | None
    is_selected: bool


def _rect_orange_red_ratio(screen_rgb: MatLike, rect: Rect) -> float:
    """计算指定区域内橙红色高亮像素占比（用于识别「困难」胶囊激活态与选中委托行）。"""
    h, w = screen_rgb.shape[:2]
    x1 = max(0, min(w - 1, rect.x1))
    y1 = max(0, min(h - 1, rect.y1))
    x2 = max(x1 + 1, min(w, rect.x2))
    y2 = max(y1 + 1, min(h, rect.y2))
    patch = screen_rgb[y1:y2, x1:x2]
    if patch.size == 0:
        return 0.0
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    mask = (
        ((hsv[:, :, 0] <= 25) | (hsv[:, :, 0] >= 165))
        & (hsv[:, :, 1] >= 100)
        & (hsv[:, :, 2] >= 120)
    )
    return float(mask.mean())


def _has_district_label(ctx: ZContext, screen: MatLike) -> bool:
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_TOP_LEFT_DISTRICT,
        crop_first=True,
    )
    return any('街区' in (mr.data or '') for mr in ocr_list)


def _has_next_button(ctx: ZContext, screen: MatLike) -> bool:
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_NEXT_BTN,
        crop_first=True,
    )
    combined = ''.join((mr.data or '').replace(' ', '') for mr in ocr_list)
    # 兼容斜纹胶囊上「下一步」偶尔漏字，同时结合同栏「委托详情」作为强锚点
    return (
        '下一步' in combined
        or ('下' in combined and '步' in combined)
        or '委托详情' in combined
    )


def is_hdd_deploy_screen(ctx: ZContext, screen: MatLike) -> bool:
    """判断当前是否处于 HDD 委托出战编队页（右下角「出战」按钮）。"""
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_DEPLOY_BTN,
        crop_first=True,
    )
    combined = ''.join((mr.data or '').replace(' ', '') for mr in ocr_list)
    return '出战' in combined or ('出' in combined and '战' in combined)


def is_hdd_story_list_screen(ctx: ZContext, screen: MatLike) -> bool:
    """判断当前是否处于 HDD 剧情委托列表页（含「下一步」及右上角「简单 / 困难」切换栏）。"""
    if not _has_next_button(ctx, screen):
        return False
    mode_ocr = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_MODE_BAR,
        crop_first=True,
    )
    combined = ''.join((mr.data or '').replace(' ', '') for mr in mode_ocr)
    return ('简单' in combined) or ('困难' in combined)


def is_hdd_non_story_list_screen(ctx: ZContext, screen: MatLike) -> bool:
    """判断当前是否处于 HDD 其他分类委托列表页（如探索委托/战斗委托：有「街区」「下一步」但无「简单/困难」）。"""
    return (
        _has_district_label(ctx, screen)
        and _has_next_button(ctx, screen)
        and not is_hdd_story_list_screen(ctx, screen)
    )


def normalize_chapter_name(raw_text: str) -> str:
    """规范化 HDD 章节标题（去除空白并统一间隔符）。"""
    text = ''.join(raw_text.split())
    text = text.replace('•', '·').replace('.', '·').replace('・', '·')
    return text


def is_first_chapter_name(chapter_name: str) -> bool:
    """判断章节名是否为起始章（「序章·第一章」或含「第一章」）。"""
    norm = normalize_chapter_name(chapter_name)
    return '第一章' in norm or norm.startswith('序章')


def parse_hdd_current_chapter(ctx: ZContext, screen: MatLike) -> str | None:
    """读取 HDD 章节主画面右上角当前选中的章节名称。"""
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_CHAPTER_BAR,
        crop_first=True,
    )
    for mr in ocr_list:
        txt = normalize_chapter_name(mr.data or '')
        if txt and any(kw in txt for kw in _CHAPTER_KEYWORDS):
            return txt
    return None


def is_hdd_chapter_hub(ctx: ZContext, screen: MatLike) -> bool:
    """判断当前是否处于 HDD 章节选择主画面（左上角「街区」+ 右上角章节名，无「下一步/出战」）。"""
    if not _has_district_label(ctx, screen):
        return False
    if _has_next_button(ctx, screen) or is_hdd_deploy_screen(ctx, screen):
        return False
    return parse_hdd_current_chapter(ctx, screen) is not None


def parse_hdd_chapter_dropdown(ctx: ZContext, screen: MatLike) -> list[tuple[str, Point]]:
    """读取已展开的 HDD 右上角章节下拉列表项，按从上到下排序返回 [(章节名, 点击坐标), ...]。"""
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_CHAPTER_DROPDOWN,
        crop_first=True,
    )
    items: list[tuple[str, Point]] = []
    for mr in ocr_list:
        txt = normalize_chapter_name(mr.data or '')
        if not txt or not any(kw in txt for kw in _CHAPTER_KEYWORDS):
            continue
        # 过滤右侧探索球文字（探索委托/剧情委托/战斗委托）
        if '委托' in txt:
            continue
        items.append((txt, mr.center))
    items.sort(key=lambda item: item[1].y)
    return items


def is_chapter_right_arrow_active(screen: MatLike) -> bool:
    """判断 HDD 主画面右侧切换章节箭头 `>` 是否亮起（暗灰表示已到达最后一章）。"""
    h, w = screen.shape[:2]
    x1 = max(0, min(w - 1, RECT_CHAPTER_RIGHT_ARROW.x1))
    y1 = max(0, min(h - 1, RECT_CHAPTER_RIGHT_ARROW.y1))
    x2 = max(x1 + 1, min(w, RECT_CHAPTER_RIGHT_ARROW.x2))
    y2 = max(y1 + 1, min(h, RECT_CHAPTER_RIGHT_ARROW.y2))
    patch = screen[y1:y2, x1:x2]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    # 亮白箭头包含较多 V>=220 的白色像素，暗灰禁用箭头峰值亮度远低于 200
    bright_ratio = float((hsv[:, :, 2] >= 220).mean())
    return bright_ratio >= 0.03


def find_hdd_story_entry(ctx: ZContext, screen: MatLike) -> Point | None:
    """在 HDD 章节主画面定位「剧情委托 / STORY」入口点击坐标。"""
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_HUB_SPHERES,
        crop_first=True,
    )
    story_fallback: Point | None = None
    for mr in ocr_list:
        txt = (mr.data or '').replace(' ', '')
        if '剧情委托' in txt or ('剧情' in txt and '委托' in txt):
            return mr.center
        if 'STORY' in txt.upper() and story_fallback is None:
            story_fallback = mr.center
    return story_fallback


def is_hdd_hard_mode_active(screen: MatLike) -> bool:
    """判断 HDD 剧情委托列表右上角「困难」模式是否已激活（实测激活态橙红占比 ~0.55，未激活 ~0.00）。"""
    return _rect_orange_red_ratio(screen, RECT_HARD_PILL) >= 0.25


def is_zero_clear_time(timer_text: str) -> bool | None:
    """
    判断困难模式委托右侧 LED 通关计时是否为 `00:00:00`（未通关）。
    返回值：
    - True: 未通关（00:00:00，含冒号偶发误识为 1 的形式）
    - False: 已通关（识别到明确且格式完整的非零计时）
    - None: 计时文本为空、残缺或无法识别，调用方不得当作已通关跳过
    """
    cleaned = ''.join(timer_text.split()).replace('：', ':').replace('O', '0').replace('o', '0')
    digits = re.sub(r'[^0-9]', '', cleaned)
    if not cleaned or len(digits) < 6:
        return None
    if cleaned == '00:00:00':
        return True

    # 按冒号切分：后两段分别对应 2 位分、2 位秒（绝区零关卡用时不会精确为 01:00:00）
    if ':' in cleaned:
        parts = [p for p in cleaned.split(':') if p]
        if len(parts) >= 3:
            hh, mm, ss = parts[-3], parts[-2], parts[-1]
            if not (hh.isdigit() and mm.isdigit() and ss.isdigit() and len(hh) in (2, 3) and len(mm) == 2 and len(ss) == 2):
                return None
            return mm == '00' and ss == '00' and all(ch in '01' for ch in hh)
        if len(parts) == 2:
            p0, p1 = parts[0], parts[1]
            if not (p0.isdigit() and p1.isdigit()):
                return None
            # 处理单冒号被误识为 1 的情况（如 00:00100 或 00100:00）
            if (p1 == '00100' and p0 in ('00', '001')) or (p1 == '00' and p0 in ('00', '00100')):
                return True
            if (len(p0) == 2 and len(p1) == 5 and p1[2] == '1') or (len(p0) == 5 and p0[2] == '1' and len(p1) == 2):
                return False
            return None
        return None

    # 无冒号时，仅接受已知零计时形式或完整 6 位 / 8 位(含双冒号误识为1)非零计时
    if digits in ('000000', '0010000', '0000100', '00100100'):
        return True
    if len(digits) == 6 or (len(digits) == 8 and digits[2] == '1' and digits[5] == '1'):
        return False
    return None


def _read_row_timer_text(ctx: ZContext, screen: MatLike, row_y: int) -> str:
    h, w = screen.shape[:2]
    rect = Rect(
        _TIMER_X1,
        max(0, row_y - _TIMER_HALF_H),
        min(w, _TIMER_X2),
        min(h, row_y + _TIMER_HALF_H),
    )
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=rect,
        crop_first=True,
    )
    return ''.join((mr.data or '').strip() for mr in ocr_list if mr.data).strip()


def _is_row_selected(screen: MatLike, row_y: int) -> bool:
    """判断指定 Y 行的委托胶囊是否处于选中高亮红底态（实测选中 ~0.80 vs 未选 ~0.03）。"""
    h, w = screen.shape[:2]
    rect = Rect(
        960,
        max(0, row_y - 34),
        min(w, 1580),
        min(h, row_y + 34),
    )
    return _rect_orange_red_ratio(screen, rect) >= 0.35


def scan_hdd_hard_missions(ctx: ZContext, screen: MatLike) -> list[HddHardMissionRow]:
    """扫描 HDD 剧情委托（困难模式）当前视口内所有可见委托行，按从上到下排序返回。"""
    ocr_list = ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=RECT_MISSION_TITLES,
        crop_first=True,
    )
    if not ocr_list:
        return []

    # 按 Y 坐标聚类（同一行可能被拆成 `[恶战]` 和 `逃生早鸟票` 两个框）
    valid_items: list[MatchResult] = []
    for mr in ocr_list:
        txt = (mr.data or '').strip()
        if not txt or txt.upper() == 'EMPTY':
            continue
        valid_items.append(mr)

    valid_items.sort(key=lambda m: (m.center.y, m.center.x))
    clusters: list[list[MatchResult]] = []
    for mr in valid_items:
        if clusters and abs(mr.center.y - clusters[-1][0].center.y) <= _ROW_CLUSTER_DY:
            clusters[-1].append(mr)
        else:
            clusters.append([mr])

    rows: list[HddHardMissionRow] = []
    for cluster in clusters:
        cluster.sort(key=lambda m: m.center.x)
        name = ''.join((m.data or '').strip() for m in cluster).strip()
        if not name or name.upper() == 'EMPTY':
            continue
        row_y = sum(m.center.y for m in cluster) // len(cluster)
        timer_text = _read_row_timer_text(ctx, screen, row_y)
        rows.append(
            HddHardMissionRow(
                name=name,
                center_y=row_y,
                click_pos=Point(1280, row_y),
                timer_text=timer_text,
                is_uncompleted=is_zero_clear_time(timer_text),
                is_selected=_is_row_selected(screen, row_y),
            )
        )

    return rows
