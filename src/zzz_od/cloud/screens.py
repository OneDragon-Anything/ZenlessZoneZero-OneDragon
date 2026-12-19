"""云画面的区域、识别参数和点击位置校准。"""

from copy import copy, deepcopy
from pathlib import Path

import numpy as np

from one_dragon.base.cv_process.cv_service import CvService
from one_dragon.base.cv_process.steps import (
    CvStepFilterByArea,
    CvStepFilterByAspectRatio,
    CvStepFilterByHSV,
)
from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.screen.screen_area import ScreenArea
from one_dragon.base.screen.screen_info import ScreenInfo
from one_dragon.base.screen.screen_loader import ScreenContext


class _CloudMatchArea(ScreenArea):
    """识别使用云端参数，画面编辑器保存原始分档定义。"""

    def __init__(self, source: ScreenArea, **parameters):
        fields = source.to_dict()
        fields.update(pc_rect=source.rect, pc_alt=source.pc_alt)
        fields.update(parameters)
        super().__init__(**fields)
        self.source = source

    def to_dict(self) -> dict:
        return self.source.to_dict()


class _MapRegionCards(_CloudMatchArea):
    def matched_click_point(self, point: Point) -> Point:
        """同一地名可能出现在卡面或角标，实际点击所属卡片的中心。"""
        grid = self.rect
        if grid.width <= 0 or grid.height <= 0:
            return point
        column = min(2, max(0, (point.x - grid.x1) * 3 // grid.width))
        row = min(2, max(0, (point.y - grid.y1) * 3 // grid.height))
        return Point(
            grid.x1 + (2 * column + 1) * grid.width // 6,
            grid.y1 + (2 * row + 1) * grid.height // 6,
        )


# 这里仅覆盖云画面有差异的字段；其他属性以及编辑器落盘内容由原区域提供。
_AREA_PARAMETERS = {
    # 云流压缩和高亮动画扩大黄色背景的色域。只取选中标签的文字。
    **{
        (f'快捷手册-{tab}', f'TAB-{tab}'): {
            'color_range': [[175, 130, 0], [255, 238, 108]], 'lcs_percent': 1.0,
        } for tab in ('目标', '日常', '训练', '作战', '战术')
    },
    # 灰字与原有文字和位置一起确认，使用矩阵行动独有的标识区分周期页。
    ('迷失之地-入口-周期', '按钮-常规'): {'color_range': None},
    ('迷失之地-入口-周期', '按钮-周期'): {'color_range': None},
    ('迷失之地-入口-周期', '区域-矩阵行动'): {'id_mark': True},
    ('迷失之地-矩阵行动-编队选择', '预备编队'): {'id_mark': True},
    ('大世界', '小地图'): {'gamepad_key': 'map_3d'},
    # 首领血条的头像随敌人变化，左端双条交界保持固定。
    ('恶名狩猎', '标识-BOSS血条'): {
        'pc_rect': Rect(1065, 30, 1210, 110),
        'template_sub_dir': 'cloud', 'template_id': 'boss_gauge',
        'template_match_threshold': 0.86,
    },
}


class CloudScreenContext(ScreenContext):
    """磁盘始终保存原始区域，运行时按云画面校准。"""

    cloud_screen_dir = Path(__file__).with_name('screen_info')

    def reload(self, from_memory: bool = False, from_separated_files: bool = False) -> None:
        super().reload(from_memory=from_memory, from_separated_files=from_separated_files)
        if not from_memory:
            self.load_extra_screen_dir(str(self.cloud_screen_dir))

    def runtime_area(self, screen_name: str, area: ScreenArea) -> ScreenArea:
        source = area.source if isinstance(area, _CloudMatchArea) else area
        key = screen_name, source.area_name
        if key == ('地图', '主区域名称'):
            return _MapRegionCards(source)
        parameters = _AREA_PARAMETERS.get(key)
        if parameters is not None:
            return _CloudMatchArea(source, **deepcopy(parameters))
        return source

    def save_screen(self, screen_info: ScreenInfo) -> None:
        # 编辑器会继续使用同一个副本；内存校准只能替换运行时对象中的区域。
        runtime = copy(screen_info)
        runtime.area_list = deepcopy(screen_info.area_list)
        super().save_screen(runtime)
        screen_info.old_screen_id = runtime.old_screen_id


class CloudCvService(CvService):
    @staticmethod
    def is_colorful(image: np.ndarray) -> bool:
        """云流暗部有轻微偏色，选中标签有大面积肉眼可见的 RGB 色差。"""
        if image is None or not image.size or image.ndim != 3 or image.shape[2] != 3:
            return False
        return bool(np.mean(np.ptp(image, axis=2) > 45) > 0.1)

    def load_runtime_pipeline(self, name):
        pipeline = super().load_runtime_pipeline(name)
        if pipeline is not None and name == '电量检测':
            # 云流的白字有彩色边缘。保留原有裁剪、OCR 和数字解析，直接读原图。
            pipeline.steps = [
                step
                for step in pipeline.steps
                if not isinstance(step, CvStepFilterByHSV)
            ]
        if pipeline is not None and name == '调查战略无等级圈圈':
            # 云画面的暗色圆心直径约 60 px，边缘混色后有效面积约 2500 px²。
            # 保留上游色域和面积上界，同时用圆的外接框排除卡片的横边。
            for index, step in enumerate(pipeline.steps):
                if isinstance(step, CvStepFilterByArea):
                    step.params['min_area'] = min(step.params['min_area'], 2300)
                    shape = CvStepFilterByAspectRatio()
                    shape.params.update(min_ratio=0.9, max_ratio=1.1)
                    pipeline.steps.insert(index, shape)
                    break
        return pipeline
