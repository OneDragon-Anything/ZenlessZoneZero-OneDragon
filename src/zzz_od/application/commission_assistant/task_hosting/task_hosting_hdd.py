from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import os_utils, str_utils
from one_dragon.utils.log_utils import log
from zzz_od.operation.zzz_operation import ZOperation

# HDD 主界面常见委托分类卡片关键词
_HDD_CATEGORY_KEYWORDS: tuple[str, ...] = (
    '探索委托',
    '剧情委托',
    '战斗委托',
    '都市委托',
    '代理人秘闻',
)

# 追踪定位图钉模板缓存（HSV V 亮度通道，色相无关：同时兼容蓝/金/红/绿各类追踪图钉）
_PIN_TEMPLATE_V: MatLike | None = None
_PIN_TEMPLATE_LOAD_TRIED: bool = False
_PIN_MATCH_THRESHOLD: float = 0.65

# 委托列表右侧图钉出现区域（图钉位于委托胶囊右上角 x≈1821，超出 hdd.yml 的 副本区域 x2=1478）
_HDD_LIST_PIN_RECT: Rect = Rect(1730, 130, 1890, 920)
# 街区主界面委托分类图钉搜索区
_HDD_CATEGORY_PIN_RECT: Rect = Rect(200, 130, 1780, 920)


@dataclass
class HddHandleResult:
    """单帧 HDD / 副本出战界面处理结果。"""

    handled: bool = False
    round_result: OperationRoundResult | None = None
    mission_selected: bool = False
    reset_mission_selected: bool = False


def _get_pin_template_v() -> MatLike | None:
    """懒加载 HDD 追踪图钉（📍）的 V 通道模板。"""
    global _PIN_TEMPLATE_V, _PIN_TEMPLATE_LOAD_TRIED
    if _PIN_TEMPLATE_LOAD_TRIED:
        return _PIN_TEMPLATE_V
    _PIN_TEMPLATE_LOAD_TRIED = True

    tpl_path = os_utils.get_path_under_work_dir(
        'assets', 'template', 'hdd', 'tracking_pin', 'raw.png'
    )
    tpl_bgr = cv2.imread(tpl_path)
    if tpl_bgr is None:
        log.warning('未找到 HDD 追踪图钉模板: %s', tpl_path)
        return None
    _PIN_TEMPLATE_V = cv2.cvtColor(tpl_bgr, cv2.COLOR_BGR2HSV)[:, :, 2]
    return _PIN_TEMPLATE_V


def find_hdd_tracking_pin(
    screen: MatLike,
    search_rect: Rect,
    threshold: float = _PIN_MATCH_THRESHOLD,
) -> tuple[Point | None, float]:
    """在指定区域内用色相无关（HSV V 通道）模板匹配定位 HDD 任务追踪图钉（📍）。

    同时校验图钉主体区域存在彩色饱和像素（S>=90 占比 >= 18%），彻底排除黑白灰 UI 误检。
    """
    tpl_v = _get_pin_template_v()
    if tpl_v is None or screen is None or screen.ndim != 3:
        return None, 0.0

    img_h, img_w = screen.shape[:2]
    x1 = max(0, int(search_rect.x1))
    y1 = max(0, int(search_rect.y1))
    x2 = min(img_w, int(search_rect.x2))
    y2 = min(img_h, int(search_rect.y2))
    tpl_h, tpl_w = tpl_v.shape[:2]
    if x2 - x1 < tpl_w or y2 - y1 < tpl_h:
        return None, 0.0

    crop_rgb = screen[y1:y2, x1:x2]
    crop_hsv = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2HSV)
    crop_v = crop_hsv[:, :, 2]

    res = cv2.matchTemplate(crop_v, tpl_v, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    score = float(max_val)
    if score < threshold:
        return None, score

    # 饱和度复核：真实任务追踪图钉（蓝/金/绿/红）具有高饱和彩色机身
    mx, my = max_loc
    sat_patch = crop_hsv[my : my + tpl_h, mx : mx + tpl_w, 1]
    sat_ratio = float(np.mean(sat_patch >= 90))
    if sat_ratio < 0.18:
        return None, score

    pin_center = Point(x1 + mx + tpl_w // 2, y1 + my + tpl_h // 2)
    return pin_center, score


def _text_matches_track_lines(candidate_text: str, track_lines: list[str]) -> bool:
    """判断 HDD 中的委托标题是否与大世界任务追踪文案匹配。"""
    cleaned = ''.join(candidate_text.split())
    if len(cleaned) < 2:
        return False

    for line in track_lines:
        line_clean = ''.join(line.split())
        if len(line_clean) < 2:
            continue
        if line_clean in ('前往任务目标', '前往HDD', '通过HDD完成委托', '完成委托'):
            continue
        if cleaned in line_clean or line_clean in cleaned:
            return True
        if str_utils.find_by_lcs(line_clean, cleaned, percent=0.55):
            return True
    return False


def _find_best_mission_in_list(
    op: ZOperation,
    screen: MatLike,
    track_lines: list[str],
) -> tuple[Point | None, str]:
    """在 HDD 委托列表页定位正在追踪的空洞委托。

    优先级：
    1. 右侧胶囊右上角命中任务追踪图钉（📍）→ 直接换算该行委托胶囊中心坐标 `(1350, pin.y + 38)`；
    2. `HDD/副本区域` OCR 精确匹配大世界缓存的追踪任务标题；
    3. 明确包含「追踪」字样的行。
    绝不盲选已完成（`全搜集`）或无标识的旧副本。
    """
    # 1. 优先通过追踪图钉（📍）直接定位目标委托行（最精准，不依赖任务标题与副本名完全一致）
    pin_pos, pin_score = find_hdd_tracking_pin(screen, _HDD_LIST_PIN_RECT)
    if pin_pos is not None:
        click_pos = Point(1350, min(900, pin_pos.y + 38))
        return click_pos, f'追踪图钉委托 (pin={pin_pos}, score={pin_score:.2f})'

    # 2. 次优通过 OCR 匹配大世界任务追踪栏记录的委托标题
    area = op.ctx.screen_loader.get_area('HDD', '副本区域')
    if area is None:
        return None, ''

    ocr_list = op.ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=area.rect,
        crop_first=True,
    )
    if not ocr_list:
        return None, ''

    for item in ocr_list:
        text = (item.data or '').strip()
        if text and _text_matches_track_lines(text, track_lines):
            return item.center, text

    for item in ocr_list:
        text = (item.data or '').strip()
        if text and '追踪' in text:
            return item.center, text

    return None, ''


def _find_best_category_in_hdd(
    op: ZOperation,
    screen: MatLike,
    track_lines: list[str],
) -> tuple[Point | None, str]:
    """在 HDD 街区主画面定位包含当前追踪任务的委托分类入口（如带 📍 的探索/战斗/剧情委托）。"""
    # 1. 优先定位委托卡片右上角的追踪图钉（📍）
    pin_pos, pin_score = find_hdd_tracking_pin(screen, _HDD_CATEGORY_PIN_RECT)
    if pin_pos is not None:
        # 优先找到图钉左下侧最近的分类名称文本点击，确保点在卡片有效区域中心
        area = op.ctx.screen_loader.get_area('HDD', '委托区域')
        if area is not None:
            ocr_list = op.ctx.ocr_service.get_ocr_result_list(
                image=screen,
                rect=area.rect,
                crop_first=True,
            )
            best_cat = None
            best_dist = 320.0
            for item in ocr_list:
                text = (item.data or '').strip()
                if not text:
                    continue
                if any(kw in text or str_utils.find_by_lcs(kw, text, percent=0.6) for kw in _HDD_CATEGORY_KEYWORDS):
                    dist = math.hypot(item.center.x - pin_pos.x, item.center.y - pin_pos.y)
                    if dist < best_dist:
                        best_dist = dist
                        best_cat = (item.center, f'{text} (pin score={pin_score:.2f})')
            if best_cat is not None:
                return best_cat
        # 若 OCR 未识别出文字，直接点击图钉左下方卡片中心
        return Point(max(220, pin_pos.x - 90), min(880, pin_pos.y + 65)), f'追踪图钉入口 (score={pin_score:.2f})'

    # 2. 兜底检查委托区域是否有直接匹配追踪文案的文字（不再盲点「剧情委托」）
    area = op.ctx.screen_loader.get_area('HDD', '委托区域')
    if area is None:
        return None, ''
    ocr_list = op.ctx.ocr_service.get_ocr_result_list(
        image=screen,
        rect=area.rect,
        crop_first=True,
    )
    for item in ocr_list:
        text = (item.data or '').strip()
        if text and ('追踪' in text or _text_matches_track_lines(text, track_lines)):
            return item.center, text

    return None, ''


def is_in_hdd_screen(op: ZOperation, screen: MatLike) -> bool:
    """判断当前是否处于 HDD 街区 / 委托列表 / 出战编队或确认界面。"""
    # 3D 地图左上角区域名常含「街/区」（如六分街、维尔乌姆城区），会触发 hdd.yml 中「街区」lcs=0.5 误匹配，先显式排除
    if op.round_by_find_area(screen, '3D地图', '按钮-快捷导航').is_success:
        return False

    for screen_name, area_name in (
        ('HDD', '下一步'),
        ('HDD', '出战'),
        ('HDD', '确定并出战'),
    ):
        if op.round_by_find_area(screen, screen_name, area_name).is_success:
            return True

    # 对「HDD/街区」强制校验精确包含「街区」二字，避免「六分街」「XX城区」单字 lcs=0.5 误判
    district_area = op.ctx.screen_loader.get_area('HDD', '街区')
    if district_area is not None:
        ocr_list = op.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=district_area.rect,
            crop_first=True,
        )
        if any('街区' in (item.data or '') for item in ocr_list):
            return True
    return False


def handle_hdd_screen(
    op: ZOperation,
    screen: MatLike,
    track_lines: list[str],
    mission_selected: bool,
) -> HddHandleResult:
    """识别并推进 HDD 空洞委托选择与出战编队全流程。

    覆盖界面：
    1. 出战二次确认弹窗（`确定并出战` / `队员数量少-确认`）
    2. 编队出战页（`HDD/出战` / `通用-出战/按钮-出战`）
    3. 委托列表页（`HDD/下一步` / `通用-出战/按钮-下一步`，按 📍 追踪图钉或追踪标题选中目标委托再点下一步）
    4. HDD 街区主画面（`HDD/街区`，按 📍 追踪图钉进入对应分类，绝不盲点剧情委托）
    """
    # 1. 出战二次确认弹窗（等级低/队员不足）
    for screen_name, area_name in (
        ('HDD', '确定并出战'),
        ('通用-出战', '按钮-等级低-确定并出战'),
        ('通用-出战', '按钮-队员数量少-确认'),
    ):
        res = op.round_by_find_and_click_area(
            screen,
            screen_name,
            area_name,
            pre_delay=0.1,
            success_wait=1.5,
            retry_wait=0.0,
        )
        if res.is_success:
            log.info('任务托管在 HDD 出战弹窗点击 %s/%s', screen_name, area_name)
            return HddHandleResult(
                handled=True,
                round_result=op.round_wait(status=f'HDD 点击 {area_name}', wait=1.5),
                reset_mission_selected=True,
            )

    # 2. 编队出战按钮
    for screen_name, area_name in (
        ('HDD', '出战'),
        ('通用-出战', '按钮-出战'),
    ):
        res = op.round_by_find_and_click_area(
            screen,
            screen_name,
            area_name,
            pre_delay=0.1,
            success_wait=1.5,
            retry_wait=0.0,
        )
        if res.is_success:
            log.info('任务托管在 HDD 编队页点击「出战」')
            return HddHandleResult(
                handled=True,
                round_result=op.round_wait(status='HDD 点击出战', wait=1.5),
                reset_mission_selected=True,
            )

    # 3. 委托列表页（可见「下一步」按钮）
    has_next_hdd = op.round_by_find_area(screen, 'HDD', '下一步').is_success
    has_next_common = (
        not has_next_hdd
        and op.round_by_find_area(screen, '通用-出战', '按钮-下一步').is_success
    )
    if has_next_hdd or has_next_common:
        if not mission_selected:
            mission_pos, mission_text = _find_best_mission_in_list(op, screen, track_lines)
            if mission_pos is not None:
                log.info('任务托管在 HDD 列表命中追踪目标委托: %s (%s)', mission_text, mission_pos)
                op.ctx.controller.click(mission_pos)
                return HddHandleResult(
                    handled=True,
                    round_result=op.round_wait(status=f'HDD 选中委托 {mission_text}', wait=0.7),
                    mission_selected=True,
                )
            # 未命中追踪图钉或追踪标题时，向下滑动列表查找，绝不盲点已完成旧副本
            area = op.ctx.screen_loader.get_area('HDD', '副本区域')
            if area is not None:
                log.info('HDD 列表当前页未检测到追踪图钉或目标标题 %s，下滑继续查找', track_lines)
                drag_from = area.center
                drag_to = drag_from + Point(0, -240)
                op.ctx.controller.drag_to(start=drag_from, end=drag_to)
                return HddHandleResult(
                    handled=True,
                    round_result=op.round_wait(status='HDD 列表下滑查找追踪委托', wait=0.8),
                )
            return HddHandleResult(
                handled=True,
                round_result=op.round_wait(status='HDD 未定位到追踪目标，等待确认', wait=1.0),
            )

        next_screen, next_area = ('HDD', '下一步') if has_next_hdd else ('通用-出战', '按钮-下一步')
        res = op.round_by_find_and_click_area(
            screen,
            next_screen,
            next_area,
            pre_delay=0.1,
            success_wait=1.2,
            retry_wait=0.0,
        )
        if res.is_success:
            log.info('任务托管在 HDD 委托列表点击「下一步」')
            return HddHandleResult(
                handled=True,
                round_result=op.round_wait(status='HDD 点击下一步', wait=1.2),
                mission_selected=True,
            )

    # 4. HDD 街区主画面（委托分类入口：按 📍 图钉进入对应委托类别）
    if op.round_by_find_area(screen, 'HDD', '街区').is_success:
        cat_pos, cat_text = _find_best_category_in_hdd(op, screen, track_lines)
        if cat_pos is not None:
            log.info('任务托管在 HDD 街区界面点击追踪入口: %s (%s)', cat_text, cat_pos)
            op.ctx.controller.click(cat_pos)
            return HddHandleResult(
                handled=True,
                round_result=op.round_wait(status=f'HDD 进入 {cat_text}', wait=1.2),
                reset_mission_selected=True,
            )

        # 若当前章节下拉菜单中存在追踪图钉，优先切到带图钉的章节
        chapter_list_area = op.ctx.screen_loader.get_area('HDD', '章节列表')
        if chapter_list_area is not None:
            chap_pin, chap_score = find_hdd_tracking_pin(screen, chapter_list_area.rect)
            if chap_pin is not None:
                log.info('任务托管在 HDD 章节列表命中追踪图钉 (%s, score=%.2f)', chap_pin, chap_score)
                op.ctx.controller.click(Point(max(chapter_list_area.rect.x1 + 80, chap_pin.x - 100), chap_pin.y))
                return HddHandleResult(
                    handled=True,
                    round_result=op.round_wait(status='HDD 切换至追踪章节', wait=1.0),
                    reset_mission_selected=True,
                )

        # 当前章节无图钉，点击右上角章节切换下拉框查看其他章节
        log.info('HDD 当前章节未发现追踪图钉，尝试展开章节列表查找')
        op.round_by_click_area('HDD', '章节显示')
        return HddHandleResult(
            handled=True,
            round_result=op.round_wait(status='HDD 展开章节列表查找追踪任务', wait=1.0),
            reset_mission_selected=True,
        )

    return HddHandleResult(handled=False)
