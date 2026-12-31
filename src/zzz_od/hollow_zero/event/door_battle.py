from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils import cv2_utils
from one_dragon.utils.i18_utils import gt
from zzz_od.context.zzz_context import ZContext
from zzz_od.hollow_zero.event import hollow_event_utils
from zzz_od.hollow_zero.event.event_ocr_result_handler import EventOcrResultHandler
from zzz_od.hollow_zero.game_data.hollow_zero_event import HollowZeroSpecialEvent
from zzz_od.operation.zzz_operation import ZOperation


class DoorBattle(ZOperation):

    def __init__(self, ctx: ZContext):
        """
        确定出现事件后调用
        :param ctx:
        """
        ZOperation.__init__(
            self, ctx,
            op_name='门扉禁闭-善战'
        )

        self._door = EventOcrResultHandler(HollowZeroSpecialEvent.DOOR_BATTLE_ENTRY.value.event_name, click_wait=3)
        self._handlers = [self._door]

        for e in self.ctx.withered_domain.data_service.normal_events:
            if e.entry_name == '门扉禁闭-侵蚀':  # 兼容识别错误的情况
                for opt in e.options:
                    self._handlers.append(EventOcrResultHandler(opt.option_name))

    @operation_node(name='画面识别', is_start_node=True)
    def check_screen(self) -> OperationRoundResult:
        # 整个事件区过滤白字时「开门」可能只剩「开」。先在入口原图精确核对短标题。
        area = self.ctx.screen_loader.get_area('零号空洞-事件', '格子入口选项')
        entries = self.ctx.ocr.run_ocr(cv2_utils.crop_image_only(self.last_screenshot, area.rect))
        for event in HollowZeroSpecialEvent:
            if not event.value.is_entry_opt:
                continue
            matches = entries.get(gt(event.value.event_name, 'game'))
            if matches is None or matches.max is None:
                continue
            if event is not HollowZeroSpecialEvent.DOOR_BATTLE_ENTRY:
                # 移动后仍是商店或决斗入口，不能让通用兜底点击最下方文字。
                return self.round_retry('尚未到达门扉', wait=1)
            rect = matches.max.rect
            rect.add_offset(area.left_top)
            return hollow_event_utils.click_rect(self, self._door.status, rect, wait=self._door.click_wait)

        # 侵蚀门同样使用此操作，保留原来的检疫选项和整区识别。
        return hollow_event_utils.check_event_text_and_run(self, self.last_screenshot, self._handlers)
