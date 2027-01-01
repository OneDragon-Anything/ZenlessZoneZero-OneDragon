from typing import ClassVar

import cv2
from cv2.typing import MatLike

from one_dragon.base.debug.debug_trace_bus import DebugTraceBus
from one_dragon.utils import yolo_config_utils
from one_dragon.yolo.detect_utils import DetectFrameResult, DetectObjectResult
from one_dragon.yolo.yolov8_onnx_det import Yolov8Detector


class LostVoidDetector(Yolov8Detector):

    CLASS_INTERACT: ClassVar[str] = '0000-感叹号'
    CLASS_DISTANCE: ClassVar[str] = '0001-距离'
    CLASS_ENTRY: ClassVar[str] = 'xxxx-入口'

    # 模型 labels.csv 类别名与游戏内交互文本不一致时在此归一，避免训练侧缩写渗透到业务层
    _CLASS_NAME_ALIAS: ClassVar[dict[str, str]] = {
        '0015-迷雾': '0015-迷雾区域',
    }

    # 战斗画面左上头像整片区域(1080p)，包住 头像-3-1/3-2/3-3
    # 角色头像易被误检为目标，推理前统一涂黑
    BATTLE_AVATAR_MASK_RECT: ClassVar[tuple[int, int, int, int]] = (104, 40, 844, 110)

    def __init__(self,
                 model_name: str,
                 backup_model_name: str,
                 model_download_url: str,
                 gh_proxy: bool = True,
                 gh_proxy_url: str | None = None,
                 personal_proxy: str | None = None,
                 gpu: bool = False,
                 keep_result_seconds: float = 2,
                 debug_trace_bus: DebugTraceBus | None = None
                 ) -> None:
        """
        崩铁用的YOLO模型 参考自 https://github.com/ibaiGorordo/ONNX-YOLOv8-Object-Detection
        :param model_name: 模型名称 在根目录下会有一个以模型名称创建的子文件夹
        :param backup_model_name: 放置所有模型的根目录
        :param gpu: 是否启用GPU运算
        :param keep_result_seconds: 保留多长时间的识别结果
        """
        Yolov8Detector.__init__(
            self,
            model_name=model_name,
            backup_model_name=backup_model_name,
            model_parent_dir_path=yolo_config_utils.get_model_category_dir('lost_void_det'),
            model_download_url=model_download_url,
            gh_proxy=gh_proxy,
            gh_proxy_url=gh_proxy_url,
            personal_proxy=personal_proxy,
            gpu=gpu,
            keep_result_seconds=keep_result_seconds,
            debug_trace_bus=debug_trace_bus
        )

    def _load_detect_classes(self, model_dir_path: str) -> None:
        Yolov8Detector._load_detect_classes(self, model_dir_path)
        for raw_name, canonical_name in LostVoidDetector._CLASS_NAME_ALIAS.items():
            idx = self.class_2_idx.pop(raw_name, None)
            if idx is None:
                continue
            self.idx_2_class[idx].class_name = canonical_name
            self.class_2_idx[canonical_name] = idx

    @staticmethod
    def has_golden_bangboos(image: MatLike) -> bool:
        """在 1080p RGB 画面中查找成组的黄金邦布。只判定是否开战，不提供移动坐标。"""
        # 只在标准化后的画面使用像素尺寸，避免将缩略图中的其他色块当成敌人。
        if image.shape[:2] != (1080, 1920):
            return False
        # 略过顶部的队伍状态和底部的按键栏。小型敌人状态条随目标移动。
        height, width = image.shape[:2]
        hsv = cv2.cvtColor(image[height // 5:height * 4 // 5], cv2.COLOR_RGB2HSV)
        green = cv2.inRange(hsv, (36, 100, 115), (75, 255, 255))
        contours, _ = cv2.findContours(green, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        matches = 0
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            # 状态条左端的绿色块约 14×8。排除细线、零散色点和较大的角色状态条。
            if not (6 <= h <= 10 and 8 <= w <= 19 and cv2.contourArea(contour) >= 24):
                continue
            if x < 48 or y < 16 or x + 28 > width or y + 48 > hsv.shape[0]:
                continue

            # 右侧两条短槽上蓝下橙；左下方还要有足够大的金色区域，排除单纯的金色服装或特效。
            right = hsv[y:y + h, x + 13:x + 28]
            blue = cv2.inRange(right[:h // 2], (88, 85, 100), (121, 255, 255))
            # 远处的橙槽是半透明的，压缩后饱和度低于蓝槽。
            orange = cv2.inRange(right[h // 2:], (15, 70, 100), (33, 255, 255))
            if cv2.countNonZero(blue) < 10 or cv2.countNonZero(orange) < 10:
                continue
            body = cv2.inRange(hsv[y - 16:y + 48, x - 48:x], (14, 100, 140), (32, 255, 255))
            if cv2.countNonZero(body) < body.size // 8:
                continue
            # 只接管能同时看到两个目标的情况，孤立状态条仍由原有逻辑判断。
            matches += 1
            if matches >= 2:
                return True
        return False

    def mask_battle_avatars(self, image: MatLike) -> MatLike:
        """
        将战斗画面左上角色头像区域涂黑，避免 YOLO 误检
        :param image: 原始游戏画面
        :return: 涂黑头像后的画面副本
        """
        masked = image.copy()
        x1, y1, x2, y2 = LostVoidDetector.BATTLE_AVATAR_MASK_RECT
        cv2.rectangle(masked, (x1, y1), (x2, y2), (0, 0, 0), thickness=-1)
        return masked

    def run(
        self,
        image: MatLike,
        conf: float = 0.6,
        iou: float = 0.5,
        run_time: float | None = None,
        label_list: list[str] | None = None,
        category_list: list[str] | None = None,
    ) -> DetectFrameResult:
        """
        对图片进行识别；推理前先涂黑战斗头像区域
        """
        return Yolov8Detector.run(
            self,
            image=self.mask_battle_avatars(image),
            conf=conf,
            iou=iou,
            run_time=run_time,
            label_list=label_list,
            category_list=category_list,
        )

    def is_frame_with_all(self, frame_result: DetectFrameResult | None = None) -> tuple[bool, bool, bool]:
        """
        判断某帧的识别结果里 是否存在 感叹号、距离、入口
        @param frame_result: 帧识别结果 不传入时使用最后一帧
        @return: 三个bool 是否存在 感叹号、距离、入口
        """
        if frame_result is None:
            frame_result = self.last_run_result
        if frame_result is None:
            return False, False, False

        with_interact = False
        with_distance = False
        with_entry = False
        for result in frame_result.results:
            if result.detect_class.class_name == LostVoidDetector.CLASS_INTERACT:
                with_interact = True
            elif result.detect_class.class_name == LostVoidDetector.CLASS_DISTANCE:
                with_distance = True
            else:
                with_entry = True

        return with_interact, with_distance, with_entry

    def is_frame_with(self, frame_result: DetectFrameResult | None = None,
                      target_type: list[str] | str = None) -> bool:
        """
        判断某帧的识别结果里 是否存在特定的类别
        @param frame_result: 帧识别结果 不传入时使用最后一帧
        @param target_type: 特定的类别 可一个或多个
        @return: 是否存在
        """
        if frame_result is None:
            frame_result = self.last_run_result
        if frame_result is None:
            return False
        target_type_set = set()
        if isinstance(target_type, str):
            target_type_set.add(target_type)
        elif isinstance(target_type, list):
            target_type_set.update(target_type)
        for result in frame_result.results:
            if result.detect_class.class_name in target_type:
                return True
        return False

    def get_result_by_x(self, frame_result: DetectFrameResult | None = None,
                        target_type: str = None, by_max_x: bool = True) -> DetectObjectResult | None:
        """
        获取某帧的识别结果里 特定类别的最右方结果
        @param frame_result: 帧识别结果 不传入时使用最后一帧
        @param target_type: 特定的类别
        @param by_max_x: 选择最大的x
        @return: 最右方的结果
        """
        if frame_result is None:
            frame_result = self.last_run_result
        if frame_result is None:
            return None
        target: DetectObjectResult | None = None
        for result in frame_result.results:
            if result.detect_class.class_name == target_type:
                if (target is None
                        or (by_max_x and result.center[0] > target.center[0])
                        or (not by_max_x and result.center[0] < target.center[0])
                ):
                    target = result

        return target


def __debug():
    from zzz_od.context.zzz_context import ZContext
    ctx = ZContext()
    detector = LostVoidDetector(model_name=ctx.model_config.lost_void_det,
                                backup_model_name=ctx.model_config.lost_void_det_backup,
                                model_download_url=ctx.model_config.get_model_download_base_url(
                                    'lost_void_det',
                                ))

    from one_dragon.utils import debug_utils
    screen = debug_utils.get_debug_image('_1736869628156')
    frame_result = detector.run(screen)

    from one_dragon.yolo import detect_utils
    result_image = detect_utils.draw_detections(frame_result)
    from one_dragon.utils import cv2_utils
    cv2_utils.show_image(result_image, win_name='lost_void_detector', wait=0)
    import cv2
    cv2.destroyAllWindows()
    print(detector.is_frame_with(frame_result, LostVoidDetector.CLASS_INTERACT))


if __name__ == '__main__':
    __debug()
