from dataclasses import dataclass

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.template_loader import TemplateLoader


@dataclass(frozen=True)
class LostVoidSupplyCrateTarget:
    """迷失之地挑战中可击破物资箱的屏幕位置。

    Attributes:
        rect: 1080p 屏幕坐标系下的物资箱正面「X」标记外接矩形，转向/攻击用其中心。
        confidence: 多尺度模板匹配得分，仅用于同一物资箱跨尺度去重后排序。
    """

    rect: Rect
    confidence: float


class LostVoidSupplyCrateDetector:
    """通过物资箱正面的青色「X」标记识别物资箱。

    检测模型的标签里没有物资箱类别，因此不能用 YOLO 找到它。箱体本身随视角和光照变化较大，
    正面「X」标记颜色稳定且居中，所以只匹配「X」标记：模板掩码抠出标记像素，
    背景（箱体/场景）不参与匹配，避免光照与箱体纹理影响。

    在 1080p 原图的半分辨率上做多尺度匹配，兼顾远处小标记与近处大标记；返回坐标已还原到
    1080p。尺度上下限覆盖约 45~130px 宽的标记，足够支撑寻路到攻击距离。
    """

    TEMPLATE_SUB_DIR: str = 'lost_void'
    TEMPLATE_ID: str = 'supply_crate_x'

    # 半分辨率匹配，单尺度约 0.1s；多尺度只在战斗结束后的清理流程中运行
    WORKING_SCALE: float = 0.5
    TEMPLATE_SCALES: tuple[float, ...] = (0.55, 0.7, 0.9, 1.15, 1.45, 1.8)
    MATCH_THRESHOLD: float = 0.62

    def __init__(self, template_loader: TemplateLoader) -> None:
        self.template_loader: TemplateLoader = template_loader

    def detect(self, screen: MatLike) -> list[LostVoidSupplyCrateTarget]:
        """识别当前画面中的物资箱标记。

        Args:
            screen: 1080p 游戏画面，RGB 通道。

        Returns:
            按匹配置信度从高到低排列的物资箱目标；同一目标跨尺度重复命中会被合并。
        """
        template = self.template_loader.get_template(self.TEMPLATE_SUB_DIR, self.TEMPLATE_ID)
        if template is None or template.raw is None or template.mask is None:
            return []

        raw = template.raw
        mask = template.mask
        if mask.ndim == 2 or mask.shape[2] == 1:
            mask = cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)

        small = cv2.resize(
            screen,
            None,
            fx=self.WORKING_SCALE,
            fy=self.WORKING_SCALE,
            interpolation=cv2.INTER_AREA,
        )

        candidates: list[LostVoidSupplyCrateTarget] = []
        raw_height, raw_width = raw.shape[:2]
        for scale in self.TEMPLATE_SCALES:
            target_width = max(4, int(round(raw_width * scale * self.WORKING_SCALE)))
            target_height = max(4, int(round(raw_height * scale * self.WORKING_SCALE)))
            if small.shape[0] < target_height or small.shape[1] < target_width:
                continue

            to_match = cv2.resize(raw, (target_width, target_height), interpolation=cv2.INTER_AREA)
            to_mask = cv2.resize(mask, (target_width, target_height), interpolation=cv2.INTER_NEAREST)
            result = cv2.matchTemplate(small, to_match, cv2.TM_CCOEFF_NORMED, mask=to_mask)
            result = np.nan_to_num(result, nan=0.0, posinf=0.0, neginf=0.0)

            y_array, x_array = np.where(result >= self.MATCH_THRESHOLD)
            for y, x in zip(y_array, x_array, strict=True):
                confidence = float(result[y, x])
                # 半分辨率坐标还原到 1080p
                x1 = int(x / self.WORKING_SCALE)
                y1 = int(y / self.WORKING_SCALE)
                x2 = x1 + int(target_width / self.WORKING_SCALE)
                y2 = y1 + int(target_height / self.WORKING_SCALE)
                candidates.append(
                    LostVoidSupplyCrateTarget(
                        rect=Rect(x1, y1, x2, y2),
                        confidence=confidence,
                    )
                )

        return self._merge_candidates(candidates)

    @staticmethod
    def _merge_candidates(
        candidates: list[LostVoidSupplyCrateTarget],
    ) -> list[LostVoidSupplyCrateTarget]:
        """合并同一物资箱在多尺度下的重复命中。"""
        candidates.sort(key=lambda item: item.confidence, reverse=True)
        kept: list[LostVoidSupplyCrateTarget] = []
        for candidate in candidates:
            duplicate = False
            for merged in kept:
                distance = np.hypot(
                    candidate.rect.center.x - merged.rect.center.x,
                    candidate.rect.center.y - merged.rect.center.y,
                )
                merge_distance = max(
                    24.0,
                    min(candidate.rect.width, merged.rect.width) * 0.7,
                )
                if distance < merge_distance:
                    duplicate = True
                    break
            if not duplicate:
                kept.append(candidate)
        return kept
