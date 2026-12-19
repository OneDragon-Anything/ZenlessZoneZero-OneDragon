import re
import time
from typing import List, Tuple, Any

import cv2
from cv2.typing import MatLike

from one_dragon.base.cv_process.cv_pipeline import CvPipelineContext
from one_dragon.utils import str_utils
from one_dragon.utils.log_utils import log
from zzz_od.context.zzz_context import ZContext
from zzz_od.game_data.target_state import DetectionTask, TargetStateDef, TargetCheckWay


class TargetStateChecker:
    """
    一个完全由数据驱动的通用目标状态检测器
    """

    def __init__(self, ctx: ZContext):
        """
        初始化检测器
        :param ctx: 全局上下文
        """
        self.ctx: ZContext = ctx
        self._check_way_handlers = {
            TargetCheckWay.CONTOUR_COUNT_IN_RANGE: self._check_contour_count,
            TargetCheckWay.OCR_RESULT_AS_NUMBER: self._check_ocr_as_number,
            TargetCheckWay.OCR_TEXT_CONTAINS: self._check_ocr_text_contains,
            TargetCheckWay.OCR_TEXT_SIMILARITY: self._check_ocr_text_similarity,
            TargetCheckWay.MAP_CONTOUR_LENGTH_TO_PERCENT: self._check_map_contour_length_to_percent,
            TargetCheckWay.TEMPLATE_MATCH_CONFIDENCE: self._check_template_match_confidence,
        }
        # 任务 -> 上次命中的状态名 用于下一次优先匹配
        self._preferred_state: dict[str, str] = {}

    def run_task(self, screen: MatLike, task: DetectionTask, debug_mode: bool = False) -> Tuple[CvPipelineContext | None, List[Tuple[str, Any]]]:
        """
        运行一个检测任务组，并返回所有解读出的状态
        :param screen: 屏幕截图
        :param task: 检测任务组的定义
        :param debug_mode: 是否开启CV流水线的调试模式
        :return: CV结果上下文(无流水线时为None), 状态元组列表 (state_name, result)
        """
        # 1. 有流水线时先跑一次，并传入1秒的软超时
        cv_result: CvPipelineContext | None = None
        if task.pipeline_name:
            start_time = time.time()
            cv_result = self.ctx.cv_service.run_pipeline(
                task.pipeline_name,
                screen,
                debug_mode=debug_mode,
                start_time=start_time,
                timeout=1.0  # 自动战斗要求1秒超时
            )

        # 2. 逐个模板匹配类状态：整组只匹配到第一个命中为止，上次命中的优先试
        multi_hit_state = self._resolve_template_match_multi(screen, task)

        # 3. 循环解读结果
        results = []
        for state_def in task.state_definitions:
            if state_def.check_way == TargetCheckWay.TEMPLATE_MATCH_MULTI:
                hit = multi_hit_state is not None and multi_hit_state == state_def.state_name
                results.append((state_def.state_name, True if hit else (None if state_def.clear_on_miss else False)))
                continue
            interpreted_value = self._interpret_result(cv_result, state_def)
            results.append((state_def.state_name, interpreted_value))

        return cv_result, results

    def _resolve_template_match_multi(self, screen: MatLike, task: DetectionTask) -> str | None:
        """
        在同一块屏幕上逐个模板匹配，命中一个即停
        上一次命中的状态优先试，命中过的首领不会被其它模板重复消耗时间
        :return: 命中的状态名，全部未命中返回 None
        """
        defs = [state_def for state_def in task.state_definitions
                if state_def.check_way == TargetCheckWay.TEMPLATE_MATCH_MULTI]
        if len(defs) == 0:
            return None

        if not task.area_name:
            log.error(f'任务 {task.task_id}: 多模板匹配缺少区域名')
            return None
        area = self.ctx.screen_loader.get_area('战斗画面', task.area_name)
        if area is None:
            log.error(f'任务 {task.task_id}: 战斗画面中找不到区域 {task.area_name}')
            return None

        preferred = self._preferred_state.get(task.task_id)
        ordered = sorted(defs, key=lambda state_def: 0 if state_def.state_name == preferred else 1)

        for state_def in ordered:
            params = state_def.check_params
            template_name = params.get('template_name')
            threshold = params.get('threshold', 0.85)
            if not template_name:
                log.error(f'状态 {state_def.state_name}: 缺少模板名称')
                continue
            sub_dir, template_id = template_name.split('/')
            # 首领头像区域与模板同尺寸（126×47），落位恒为 (0,0)，不必滑窗
            match_result = self.ctx.tm.crop_and_match_template_blackout(
                screen,
                area.rect,
                sub_dir,
                template_id,
                (0, 0),
                threshold=threshold,
            )
            if match_result.max is None:
                continue
            log.debug(f'任务 {task.task_id}: {state_def.state_name} 置信度 {match_result.max.confidence:.4f}')
            self._preferred_state[task.task_id] = state_def.state_name
            return state_def.state_name

        return None

    def _interpret_result(self, cv_result: CvPipelineContext | None, state_def: TargetStateDef) -> Any:
        """
        根据单个状态定义，解读一份CV结果。
        现在返回True, (True, value), False, 或 None
        """
        if cv_result is None or not cv_result.is_success:
            # CV失败时，视为未检测到
            return None if state_def.clear_on_miss else False

        handler = self._check_way_handlers.get(state_def.check_way)
        if handler:
            # 将start_time传递给具体的检查函数
            return handler(cv_result, state_def, cv_result.start_time)
        else:
            log.debug(f"未知的 TargetCheckWay: {state_def.check_way} for state {state_def.state_name}")
            return False # 未知check_way视为不处理

    def _check_contour_count(self, cv_result: CvPipelineContext, state_def: TargetStateDef, _start_time: float) -> bool | None:
        """
        处理 CONTOUR_COUNT_IN_RANGE
        """
        # 检查点: 进入函数时检查超时
        if cv_result.check_timeout():
            return None  # 超时则返回None，表示未检测到状态

        params = state_def.check_params
        count = len(cv_result.contours)
        min_count = params.get('min_count', 0)
        max_count = params.get('max_count', 999)
        if min_count <= count <= max_count:
            return True
        else:
            return None if state_def.clear_on_miss else False

    def _check_ocr_as_number(self, cv_result: CvPipelineContext, state_def: TargetStateDef, _start_time: float) -> tuple | bool | None:
        """
        处理 OCR_RESULT_AS_NUMBER
        """
        # 检查点: 进入函数时检查超时
        if cv_result.check_timeout():
            return None  # 超时则返回None，表示未检测到状态

        try:
            # 兼容dict和OcrResult两种返回类型
            ocr_text = "".join(cv_result.ocr_result.keys()) if isinstance(cv_result.ocr_result,
                                                                          dict) else cv_result.ocr_result.get_text()
            match = re.search(r'\d+', ocr_text)
            if match:
                return True, int(match.group(0))
        except (ValueError, TypeError, AttributeError):
            pass  # 异常情况视为未识别到

        # 对于OCR_RESULT_AS_NUMBER，如果没有数字，则根据clear_on_miss决定
        return None if state_def.clear_on_miss else False

    def _check_ocr_text_contains(self, cv_result: CvPipelineContext, state_def: TargetStateDef, _start_time: float) -> bool | None:
        """
        处理 OCR_TEXT_CONTAINS
        """
        # 检查点: 进入函数时检查超时
        if cv_result.check_timeout():
            return None  # 超时则返回None，表示未检测到状态

        params = state_def.check_params
        try:
            # 兼容dict和OcrResult两种返回类型
            ocr_text = "".join(cv_result.ocr_result.keys()) if isinstance(cv_result.ocr_result,
                                                                          dict) else cv_result.ocr_result.get_text()
            if not ocr_text: # 初始的空文本检查
                return None if state_def.clear_on_miss else False

            contains = params.get('contains', [])
            if isinstance(contains, str):
                contains = [contains]

            mode = params.get('mode', 'any')
            case_sensitive = params.get('case_sensitive', False)
            exclude = params.get('exclude', [])
            if isinstance(exclude, str):
                exclude = [exclude]

            # 处理大小写
            processed_ocr_text = ocr_text
            if not case_sensitive:
                processed_ocr_text = ocr_text.lower()
                processed_contains = [c.lower() for c in contains]
                processed_exclude = [e.lower() for e in exclude]
            else:
                processed_contains = contains
                processed_exclude = exclude

            # 检查排除项
            for ex_text in processed_exclude:
                if ex_text in processed_ocr_text:
                    return None if state_def.clear_on_miss else False

            # 检查包含项
            found = False
            if mode == 'any':
                if any(c_text in processed_ocr_text for c_text in processed_contains):
                    found = True
            elif mode == 'all':
                if all(c_text in processed_ocr_text for c_text in processed_contains):
                    found = True

            if found:
                return True

            # 如果以上条件都不满足，则说明未命中
            return None if state_def.clear_on_miss else False

        except (ValueError, TypeError, AttributeError):
            # 异常情况也视为无有效结果
            return None if state_def.clear_on_miss else False

    def _check_map_contour_length_to_percent(self, cv_result: CvPipelineContext, state_def: TargetStateDef, _start_time: float) -> tuple | bool | None:
        """
        处理 MAP_CONTOUR_LENGTH_TO_PERCENT (最终逻辑)
        计算轮廓的【外接矩形宽度】与【遮罩图像宽度】的比值
        """
        # 检查点: 进入函数时检查超时
        if cv_result.check_timeout():
            return None  # 超时则返回None，表示未检测到状态

        # 1. 验证输入
        if not cv_result.contours:
            log.debug(f"状态 {state_def.state_name}: 未找到轮廓")
            return None if state_def.clear_on_miss else False

        if cv_result.mask_image is None:
            log.warn(f"状态 {state_def.state_name} 需要CV流水线提供 mask_image 输出，但未找到。")
            return None if state_def.clear_on_miss else False

        # 2. 获取参数
        contour_index = state_def.check_params.get('contour_index', 0)
        if len(cv_result.contours) <= contour_index:
            log.debug(f"状态 {state_def.state_name}: 轮廓索引 {contour_index} 越界 (共 {len(cv_result.contours)} 个轮廓)")
            return None if state_def.clear_on_miss else False

        # 3. 计算
        try:
            contour = cv_result.contours[contour_index]
            mask_width = cv_result.mask_image.shape[1]

            if mask_width == 0:
                log.debug(f"状态 {state_def.state_name}: 遮罩宽度为0")
                return None if state_def.clear_on_miss else False

            # 【核心修正】: 使用外接矩形的宽度，而不是轮廓周长
            _x, _y, w, _h = cv2.boundingRect(contour)
            contour_width = w

            ratio = min(contour_width, mask_width) / mask_width

            result_percent = int(ratio * 100)

            return True, result_percent

        except (ValueError, TypeError, AttributeError) as e:
            log.exception(f"计算轮廓宽度与遮罩宽度比率时出错: {e}")
            return None if state_def.clear_on_miss else False

    def _check_template_match_confidence(self, cv_result: CvPipelineContext, state_def: TargetStateDef, _start_time: float) -> bool | None:
        """
        处理 TEMPLATE_MATCH_CONFIDENCE
        流水线完成模板匹配后 按最佳匹配置信度判断是否命中
        """
        # 检查点: 进入函数时检查超时
        if cv_result.check_timeout():
            return None  # 超时则返回None，表示未检测到状态

        threshold = state_def.check_params.get('threshold', 0.8)
        match_result = cv_result.match_result
        if match_result is None or match_result.max is None:
            log.debug(f"状态 {state_def.state_name}: 模板匹配无结果")
            return None if state_def.clear_on_miss else False

        confidence = match_result.max.confidence
        log.debug(f"状态 {state_def.state_name}: 模板匹配置信度 {confidence:.4f} (阈值 {threshold})")
        if confidence >= threshold:
            return True
        return None if state_def.clear_on_miss else False

    def _check_ocr_text_similarity(self, cv_result: CvPipelineContext, state_def: TargetStateDef, _start_time: float) -> bool | None:
        """
        处理 OCR_TEXT_SIMILARITY
        使用编辑距离计算相似度
        """
        # 检查点: 进入函数时检查超时
        if cv_result.check_timeout():
            return None  # 超时则返回None，表示未检测到状态

        params = state_def.check_params
        try:
            # 兼容dict和OcrResult两种返回类型
            ocr_text = "".join(cv_result.ocr_result.keys()) if isinstance(cv_result.ocr_result,
                                                                          dict) else cv_result.ocr_result.get_text()
            if not ocr_text:
                return None if state_def.clear_on_miss else False

            expected_texts = params.get('expected_texts', [])
            if isinstance(expected_texts, str):
                expected_texts = [expected_texts]

            threshold = params.get('threshold', 0.5)

            # 在这里，我们不再遍历OCR文本中的每个词，而是将整个OCR文本与候选词进行比较
            # 这更适合短语匹配
            best_match, score = str_utils.find_best_match_by_similarity(ocr_text, expected_texts, threshold)
            log.debug(f"状态 {state_def.state_name}: OCR文本='{ocr_text}', 候选='{expected_texts}', "
                      f"最佳匹配='{best_match}', 分数={score:.2f} (阈值 {threshold})")

            if best_match is not None:
                return True
            else:
                return None if state_def.clear_on_miss else False

        except (ValueError, TypeError, AttributeError):
            # 异常情况视为无有效结果
            return None if state_def.clear_on_miss else False