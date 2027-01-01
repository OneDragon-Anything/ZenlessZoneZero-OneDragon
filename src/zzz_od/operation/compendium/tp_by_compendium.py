from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld
from zzz_od.operation.compendium.compendium_choose_category import (
    CompendiumChooseCategory,
)
from zzz_od.operation.compendium.compendium_choose_mission_type import (
    CompendiumChooseMissionType,
)
from zzz_od.operation.zzz_operation import ZOperation


class TransportByCompendium(ZOperation):

    def __init__(
        self, ctx: ZContext, tab_name: str, category_name: str, mission_type_name: str | None = None,
        *, auto_confirm_story_warning: bool = False,
    ):
        """
        使用快捷手册传送 最后不会等待加载完毕
        :param ctx:
        """
        ZOperation.__init__(
            self, ctx,
            op_name='{} {} {}-{}-{}'.format(
                gt('传送'),
                gt('快捷手册', 'game'),
                gt(tab_name, 'game'), gt(category_name, 'game'), gt(mission_type_name or '', 'game')
            )
        )

        self.tab_name: str = tab_name
        self.category_name: str = category_name
        self.mission_type_name: str | None = mission_type_name
        self.auto_confirm_story_warning = auto_confirm_story_warning
        if self.mission_type_name == '自定义模板':  # 没法直接传送到自定义
            self.mission_type_name = '基础材料'

    @operation_node(name='返回大世界', is_start_node=True)
    def back_to_world(self) -> OperationRoundResult:
        _, can_go = self.check_screen_with_can_go(self.last_screenshot, f'快捷手册-{self.tab_name}')
        if can_go:
            return self.round_success()

        # 先回到大世界
        op = BackToNormalWorld(self.ctx, ensure_normal_world=True)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='返回大世界')
    @operation_node(name='快捷手册')
    def choose_tab(self) -> OperationRoundResult:
        return self.round_by_goto_screen(screen_name=f'快捷手册-{self.tab_name}')

    @node_from(from_name='快捷手册')
    @operation_node(name='选择分类')
    def choose_category(self) -> OperationRoundResult:
        op = CompendiumChooseCategory(self.ctx, self.category_name)
        return self.round_by_op_result(op.execute())

    @node_from(from_name='选择分类')
    @operation_node(name='选择副本分类')
    def choose_mission_type(self) -> OperationRoundResult:
        # 未指定副本时，停在分类页即可；明确指定但找不到时不能当成传送成功。
        if not self.mission_type_name:
            return self.round_success(status='无需选择副本')

        mission_type = self.ctx.compendium_service.get_mission_type_data(
            self.tab_name, self.category_name, self.mission_type_name
        )
        if mission_type is None:
            return self.round_fail(status=f'非法的副本分类 {self.mission_type_name}')

        op = CompendiumChooseMissionType(
            self.ctx, mission_type, auto_confirm_story_warning=self.auto_confirm_story_warning,
        )
        return self.round_by_op_result(op.execute())


def __debug():
    ctx = ZContext()
    ctx.init()
    ctx.init_ocr()
    ctx.run_context.start_running()
    op = TransportByCompendium(ctx, '训练', '区域巡防', '疯子与追随者')
    op.execute()


if __name__ == '__main__':
    __debug()
