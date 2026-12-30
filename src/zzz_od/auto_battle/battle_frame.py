"""自动战斗的等比例截图。各检测器从同一帧取视图，不拼接画面。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import cv2

if TYPE_CHECKING:
    from cv2.typing import MatLike

    from one_dragon.base.geometry.rectangle import Rect

STANDARD_SIZE = (1920, 1080)
WIDE_SIZE = (3440, 1440)
WIDE_WIDTH = WIDE_SIZE[0] * STANDARD_SIZE[1] // WIDE_SIZE[1]
EXTRA_WIDTH = WIDE_WIDTH - STANDARD_SIZE[0]


def normalize_battle_frame(image: MatLike, size: tuple[int, int]) -> MatLike:
    """仅对原生超宽客户区启用三种锚点，其他分辨率沿用标准缩放。"""
    source_size = image.shape[1], image.shape[0]
    if source_size == size:
        return image
    if source_size == WIDE_SIZE and size == STANDARD_SIZE:
        # 16:9 画面带纯黑侧边时，先裁到实际画面，UID 也会回到标准位置。
        border = (WIDE_SIZE[0] - WIDE_SIZE[1] * size[0] // size[1]) // 2
        if not image[:, 0].any() and not image[:, :border].any() and not image[:, -border:].any():
            return cv2.resize(image[:, border:-border], size)
        return cv2.resize(image, (WIDE_WIDTH, STANDARD_SIZE[1]))
    return cv2.resize(image, size)


def is_wide_frame(screen: MatLike) -> bool:
    """只处理按标准高度缩放后的 3440×1440 战斗帧。"""
    return screen.shape[:2] == (STANDARD_SIZE[1], WIDE_WIDTH)


def battle_view(screen: MatLike, anchor: Literal['left', 'center', 'right']) -> MatLike:
    """每个视图仍为模型和模板使用的 1920 × 1080 RGB 坐标系。"""
    if not is_wide_frame(screen):
        return screen
    offset = 0 if anchor == 'left' else EXTRA_WIDTH if anchor == 'right' else EXTRA_WIDTH // 2
    return screen[:, offset:offset + STANDARD_SIZE[0]]


def agent_state_view(screen: MatLike, rect: Rect | None) -> MatLike:
    """角色状态模板中，格挡提示跨中线，头像与技能键分居两侧。无定位点时保留标准全景。"""
    middle = STANDARD_SIZE[0] // 2
    if rect is None or rect.x1 <= middle <= rect.x2:
        return battle_view(screen, 'center')
    return battle_view(screen, 'left' if rect.x1 < middle else 'right')
