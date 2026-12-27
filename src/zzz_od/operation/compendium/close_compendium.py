from __future__ import annotations

from typing import TYPE_CHECKING

from cv2.typing import MatLike

from one_dragon.utils import str_utils
from one_dragon.utils.i18_utils import gt

if TYPE_CHECKING:
    from one_dragon.base.operation.operation_round_result import OperationRoundResult
    from zzz_od.operation.zzz_operation import ZOperation


def try_close_compendium(op: ZOperation, screen: MatLike) -> OperationRoundResult | None:
    """同时识别到至少两个手册标签时，通过当前操作关闭手册。"""
    area = op.ctx.screen_loader.get_area('快捷手册', 'TAB列表')
    labels = [gt(tab.tab_name, 'game') for tab in op.ctx.compendium_service.data.tab_list]
    matches = op.ctx.ocr_service.get_ocr_result_list(image=screen, rect=area.rect)
    count = sum(str_utils.find_best_match_by_difflib(match.data, labels) is not None for match in matches)
    if count >= 2:
        return op.round_by_click_area('快捷手册', '按钮-退出')
    return None
