import re
import unicodedata
from dataclasses import dataclass

import cv2
from cv2.typing import MatLike

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult, MatchResultList

Resources = tuple[int, int, int]
RESOURCE_CENTERS = (173, 348, 485)


def _plain(text: str) -> str:
    return ''.join(unicodedata.normalize('NFKC', text).split())


def has_payment_or_exchange(labels: set[str], *, main_popup: bool = False) -> bool:
    """主弹窗有未选中的菲林选项。购买、支付和合成提示在任一弹窗都不能确认。"""
    restore = main_popup or bool(labels & {'恢复电量', '快捷使用', '兑换数量', '获得'})
    for raw in labels:
        text = _plain(raw)
        if main_popup and text == '菲林':
            continue
        if text == '兑换数量' or re.fullmatch(r'消耗储蓄电量,可获得等额数量的电量[。.]?', text):
            continue
        # OCR 可能只保留金额或“是否消耗”，不能依赖识别到具体货币名。
        if re.search(r'消耗\d|\d兑换|扣[取减除]|支出|加价|补差|差价|追加|还需|另需', text):
            return True
        if restore and re.search(r'消耗|消费|额外|兑换|是否|花销|需花|扣掉', text):
            return True
        if re.search(r'菲林|底片|丁尼|水晶|晶体|钻石|结晶|晶石|付|(?<!免)费|扣款|现金|货币|代币|购|价格|金额|充值|合成|道具处理|[¥$]|\d元', text):
            return True
    return False


def _near_number(
    ocr: dict[str, MatchResultList], label: str, pattern: str, *, above: bool,
) -> int | None:
    """只读紧贴标题的同一列数字，排除其他卡片和奖励档位。"""
    labels = list(ocr.get(label, []))
    if len(labels) != 1 or not .9 <= labels[0].confidence <= 1:
        return None
    anchor: MatchResult = labels[0]
    values = [
        int(match[1]) if .9 <= box.confidence <= 1 else None for text, boxes in ocr.items()
        if (match := re.fullmatch(pattern, text)) is not None
        for box in boxes
        if anchor.x <= box.center.x <= anchor.x + anchor.w
        and 0 < (anchor.center.y - box.center.y) * (1 if above else -1) <= 2.5 * anchor.h
    ]
    return values[0] if len(values) == 1 else None


def tier_reached(marker: MatLike) -> bool | None:
    """灰火未达成，绿火可领，绿勾已领。只看图标中央，避开红点和下方的数字。"""
    if marker is None or marker.size == 0:
        return None
    height, width = marker.shape[:2]
    center = marker[height * 35 // 100:height * 64 // 100, width * 2 // 7:width * 5 // 7]
    if center.size == 0:
        return None
    hsv = cv2.cvtColor(center, cv2.COLOR_RGB2HSV)
    green = cv2.inRange(hsv, (35, 85, 100), (90, 255, 255)).mean() / 255
    gray = cv2.inRange(hsv, (0, 0, 130), (180, 35, 255)).mean() / 255
    if .2 <= green <= .8 and gray < .1:
        return True
    if .25 <= gray <= .75 and green < .02:
        return False
    return None


def activity_points(screen: MatLike, last: Rect) -> int | None:
    """归一化手册画面中四档中心间隔 273 像素。档位和连接线必须一致。"""
    points = 0
    for i in range(4):
        x = last.x1 - (3 - i) * 273
        reached = tier_reached(screen[last.y1:last.y2, x:x + last.x2 - last.x1])
        if reached is None or (reached and points != i * 100):
            return None
        if i:
            link = screen[last.center.y - 5:last.center.y + 5, x - 160:x - 40]
            if link.size == 0:
                return None
            green = cv2.inRange(cv2.cvtColor(link, cv2.COLOR_RGB2HSV), (35, 85, 100), (90, 255, 255)).mean() / 255
            if (reached and green < .8) or (not reached and (green > .03 or not 8 <= link.mean() <= 65)):
                return None
        if reached:
            points += 100
    return points


def daily_charge_left(ocr: dict[str, MatchResultList], *, activity: int | None = None) -> int | None:
    """今日最大活跃度下方的 400 是固定上限，不能当作已达到的进度。"""
    if '活跃度已满' in ocr:
        return 0 if activity in (None, 400) else None
    cap = _near_number(ocr, '今日最大活跃度', r'0?(400)', above=False)
    if cap != 400 or activity not in (0, 100, 200, 300, 400):
        return None
    if activity == 400:
        return 0
    if any(re.search(r'(?<!已)领取|可领(?:取)?|待领(?:取)?', text) for text in ocr):
        return None  # 先领取可得的奖励，再以刷新后的活跃度判断是否需要补电。
    return daily_charge_task_left(ocr)


def daily_charge_task_left(ocr: dict[str, MatchResultList]) -> int | None:
    """只读耗电任务卡。活跃度满档可以停止挑战，但不能据此认定本场已扣电。"""
    done = _near_number(ocr, '今日消耗60点电量', r'进度[：:]\s*([0-9]{1,2})\s*/\s*60', above=True)
    return 60 - done if done is not None and done <= 60 else None


def read_resources(ocr: dict[str, MatchResultList]) -> Resources | None:
    """沿用电量检测流水线的三列锚点。用于恢复时，缺值不能按 0 处理。"""
    values = []
    patterns = (r'([0-9]{1,3})\s*/\s*240', r'([0-9]{1,4})', r'([0-9]{1,3})')
    for column, pattern in zip(RESOURCE_CENTERS, patterns, strict=True):
        texts = [
            text if .9 <= box.confidence <= 1 else '' for text, boxes in ocr.items()
            for box in boxes if abs(box.center.x - column) < 65
        ]
        if len(texts) != 1 or (match := re.fullmatch(pattern, texts[0])) is None:
            return None
        values.append(int(match[1]))
    if values[1] > 2400 or values[2] > 400:
        return None
    return values[0], values[1], values[2]


@dataclass(frozen=True)
class DailyCharge:
    """一场挑战的恢复预算。每次只用一种来源，避免储蓄不足时先把储蓄耗尽。"""

    before: Resources
    source: str
    quantity: int

    @classmethod
    def plan(cls, before: Resources, cost: int) -> 'DailyCharge | None':
        charge, reserve, batteries = before
        missing = cost - charge
        if cost not in (20, 40, 60) or missing <= 0 or min(before) < 0:
            return None
        if reserve >= missing:
            return cls(before, '储蓄电量', missing)
        if batteries > 0:
            return cls(before, '以太电池', 1)
        return None

    @property
    def stock(self) -> int:
        return self.before[1] if self.source == '储蓄电量' else self.before[2]

    @property
    def gained(self) -> int:
        return self.quantity if self.source == '储蓄电量' else 60

    @property
    def after(self) -> Resources:
        charge, reserve, batteries = self.before
        if self.source == '储蓄电量':
            return charge + self.gained, reserve - self.quantity, batteries
        return charge + self.gained, reserve, batteries - 1

    def selected(self, screen: MatLike, ocr: dict[str, MatchResultList]) -> bool:
        """主弹窗同时展示菲林。仅在黄色选中框位于目标库存和名称正上方时继续。"""
        if not {'恢复电量', '取消', '确认'} <= ocr.keys() or has_payment_or_exchange(set(ocr), main_popup=True):
            return False
        if _near_number(ocr, self.source, r'([0-9]+)', above=True) != self.stock:
            return False
        # 三件物品各有一行库存。多出没有对应物品的独立数字时不确认。
        counts = [_near_number(ocr, item, r'([0-9]+)', above=True) for item in ('储蓄电量', '以太电池', '菲林')]
        if sum(len(boxes) for text, boxes in ocr.items() if _plain(text).isdecimal()) != sum(
            n is not None for n in counts
        ):
            return False
        description = r'取出等量储[蓄备]电量?' if self.source == '储蓄电量' else r'使用后(?:获得|恢复)60点?电量'
        descriptions = [box for text, boxes in ocr.items() if re.fullmatch(description, text) for box in boxes]
        if len(descriptions) != 1 or not .9 <= descriptions[0].confidence <= 1:
            return False
        label = ocr[self.source][0]
        yellow = cv2.inRange(screen, (155, 155, 0), (255, 255, 120))
        contours, _ = cv2.findContours(yellow, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        selected = [
            x + w / 2 for x, y, w, h in map(cv2.boundingRect, contours)
            if 4 * label.h <= h <= 6 * label.h and abs(w - h) <= label.h
            and 0 < label.y - (y + h) < 2 * label.h
        ]
        return len(selected) == 1 and abs(selected[0] - label.center.x) < label.h

    def quick_use(self, labels: set[str], stock: int | None, quantity: int | None) -> bool:
        """快捷使用的物品、库存及游戏建议数量必须与独立估算完全相同。"""
        item = f'{self.source}×{self.stock}'
        limits = {'1', str(self.quantity), str(min(self.stock, 240))}
        # 物品说明有固定数值，OCR 可按行切开。其他数字只能来自数量和滑条端点。
        description = '当电量达到或超过240点时,每18分钟恢复1点储蓄电量;储蓄电量最多2400点。'
        for raw in labels:
            text = _plain(raw)
            if text == item or raw in limits or not re.search(r'\d', text):
                continue
            if self.source == '储蓄电量' and text in description and re.search(r'[\u4e00-\u9fff]', text):
                continue
            if self.source == '以太电池' and re.fullmatch(r'使用后(?:获得|恢复)60点?电量[。.]?', text):
                continue
            return False
        return (
            stock == self.stock and quantity == self.quantity
            and {'快捷使用', '兑换数量', item} <= labels
            and not has_payment_or_exchange(labels)
            and sum('×' in text for text in labels) == 1
        )
