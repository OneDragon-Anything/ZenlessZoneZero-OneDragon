import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.debug.debug_trace_bus import DebugTraceBus, VisionTraceItem
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.matcher.match_result import MatchResult, MatchResultList
from one_dragon.base.screen.template_info import TemplateInfo
from one_dragon.base.screen.template_loader import TemplateLoader
from one_dragon.utils import cv2_utils
from one_dragon.utils.log_utils import log

# 判定模板「主体核心框」时的单行/单列掩码覆盖率门槛。
# 掩码是异形轮廓（头像为左右斜切的盾形），低于该门槛的行列落在轮廓之外，
# 对差异的贡献恒为 0，把它们连同框内剩余无效像素一起涂黑即可交给无掩码快路径。
BLACKOUT_CORE_COVERAGE: float = 0.5

# 核心框内有效像素占整块模板的最低比例。低于它就别涂黑——涂黑区太大时，这一片
# 取值相同的黑像素会把 TM_CCOEFF_NORMED 的方差压得过小，分数被系统性抬高：
# 实测圆形能量图标（有效像素占比约两成）从 0.65 抬到 0.85、首领头像中位抬高 0.19，
# 都会直接跨过判定阈值。四套战斗头像的有效占比在 0.68~0.82，留出余量后取 0.6。
BLACKOUT_MIN_FILL: float = 0.6

# 核心框的最小面积。5×5 的跳字、1px 高的进度条这类模板涂黑后只剩几十个像素在比，
# 噪声足以让分数跨过阈值（实测 jane_attack_2_2 从 0.675 抬到 0.714），同样排除。
BLACKOUT_MIN_CORE_AREA: int = 400


def _longest_valid_span(ratio: MatLike) -> tuple[int, int]:
    """
    找出覆盖率达标的最长连续区间。

    取最长连续段而不是首末达标列，是为了不让两块分离的主体的中间空洞被圈进核心框。

    :param ratio: 每行/每列的掩码覆盖率
    :return: 区间 [start, end)，没有达标项时返回 (0, 0)
    """
    flags = ratio >= BLACKOUT_CORE_COVERAGE
    if not flags.any():
        return 0, 0
    padded = np.concatenate(([False], flags, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    starts, ends = edges[0::2], edges[1::2]
    longest = int(np.argmax(ends - starts))
    return int(starts[longest]), int(ends[longest])


def _build_blackout(
    image: MatLike,
    mask: MatLike | None,
) -> tuple[tuple[int, int, int, int], MatLike, MatLike | None] | None:
    """
    从模板原图与掩码算出「涂黑后的核心块」。

    涂黑不是可选的优化而是快 10 倍的原因：matchTemplate 一旦收到 mask 就放弃快速路径，
    与掩码通道数无关（三通道转单通道只省 0.1ms）。把模板核心框内的无效像素抹成 0，
    画面块按同一掩码抹黑，两侧无效区取值一致、对差异的贡献为 0，就能不带 mask 匹配。

    :param image: 模板原图
    :param mask: 模板掩码，为空时整块视为有效
    :return: (核心框 (x, y, w, h)、涂黑后的核心块、核心块的掩码；掩码整块有效时为 None)
    """
    if image is None or image.size == 0:
        return None

    height, width = image.shape[:2]
    usable = mask is not None and mask.size > 0 and mask.shape[:2] == (height, width)
    if not usable:
        core_x, core_y, core_w, core_h = 0, 0, width, height
        core_mask: MatLike | None = None
        block = image
    else:
        valid = (mask[:, :, 0] if mask.ndim == 3 else mask) > 127
        if not valid.any():
            return None
        left, right = _longest_valid_span(valid.mean(axis=0))
        top, bottom = _longest_valid_span(valid.mean(axis=1))
        if right <= left or bottom <= top:
            return None
        core_x, core_y, core_w, core_h = left, top, right - left, bottom - top
        core_mask = valid[top:bottom, left:right]
        block = image[top:bottom, left:right]
        if core_mask.all():
            core_mask = None
        else:
            # copy 是因为要就地涂黑，直接改会污染模板缓存
            block = np.array(block, copy=True)
            block[~core_mask] = 0

    # 纯色模板（未上线皮肤的占位图，raw.png 仅 87 字节）在无掩码的 TM_CCOEFF_NORMED 下
    # 会算出 1.0 满分，而带掩码时算出 NaN 被 ignore_inf 静默过滤。不显式排除的话
    # 去掉掩码后它会把自己认成画面上的任何头像
    if float(np.std(block)) < 1e-6:
        return None

    # 有效像素占比太低、或核心块太小，都不适合涂黑，理由见上面两个常量
    fill = float(core_mask.mean()) if core_mask is not None else 1.0
    fill *= (core_w * core_h) / (width * height)
    if fill < BLACKOUT_MIN_FILL or core_w * core_h < BLACKOUT_MIN_CORE_AREA:
        return None

    return (core_x, core_y, core_w, core_h), block, core_mask


class TemplateMatcher:

    def __init__(
        self,
        template_loader: TemplateLoader,
        debug_trace_bus: DebugTraceBus | None = None,
    ) -> None:
        self.template_loader: TemplateLoader = template_loader
        self.debug_trace_bus: DebugTraceBus | None = debug_trace_bus
        # 涂黑后的核心块只跟模板本身有关，进程内算一次即可
        self._blackout_cache: dict[
            tuple[str, str, str],
            tuple[tuple[int, int, int, int], MatLike, MatLike | None] | None,
        ] = {}

    def match_template(self, source: MatLike,
                       template_sub_dir: str,
                       template_id: str,
                       template_type: str = 'raw',
                       threshold: float = 0.5,
                       mask: MatLike | None = None,
                       ignore_template_mask: bool = False,
                       only_best: bool = True,
                       ignore_inf: bool = True) -> MatchResultList:
        """
        在原图中 匹配模板 如果模板图中有掩码图 会自动使用
        :param source: 原图
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param template_type: 模板类型
        :param threshold: 匹配阈值
        :param mask: 额外使用的掩码 与原模板掩码叠加
        :param ignore_template_mask: 是否忽略模板自身的掩码
        :param only_best: 只返回最好的结果
        :param ignore_inf: 是否忽略无限大的结果
        :return: 所有匹配结果
        """
        template: TemplateInfo = self.template_loader.get_template(template_sub_dir, template_id)
        if template is None:
            log.error(f'未加载模板 {template_id}')
            return MatchResultList()

        mask_usage: MatLike | None = None
        if not ignore_template_mask:
            mask_usage = cv2.bitwise_or(mask_usage, template.mask) if mask_usage is not None else template.mask
        if mask is not None:
            mask_usage = cv2.bitwise_or(mask_usage, mask) if mask_usage is not None else mask
        result = cv2_utils.match_template(source, template.get_image(template_type), threshold, mask=mask_usage,
                                          only_best=only_best, ignore_inf=ignore_inf)
        self._emit_debug_vision(template_sub_dir, template_id, result)
        return result

    def match_template_blackout(
        self,
        source: MatLike,
        template_sub_dir: str,
        template_id: str,
        position: tuple[int, int],
        threshold: float = 0.5,
        tolerance: int = 0,
        template_type: str = 'raw',
        only_best: bool = True,
        ignore_inf: bool = True,
    ) -> MatchResultList:
        """
        在固定落位处匹配模板，无效区涂黑后走无掩码快速路径。

        与 ``match_template`` 的差别只有一条：不搜索。代价是位置必须由调用方给准，
        收益是 matchTemplate 能走无 mask 的 TM_CCOEFF_NORMED 快速路径——同一个
        134×51 模板同一张 170×70 图，单次 1.65ms 降到 0.21ms（见
        ``one_dragon.utils.match_profiler`` 实测）。适合画面位置固定、
        靠逐个模板枚举识别的场景（战斗头像、角色状态）。

        返回坐标是涂黑后核心框在 ``source`` 中的位置，即模板真实轮廓所在处，不是
        ``position``；核心框与外框的偏移由模板掩码决定，调用方不需要知道。

        :param source: 原图
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param position: 模板左上角在 source 中的坐标（模板原始尺寸，非涂黑后的核心框）
        :param threshold: 匹配阈值
        :param tolerance: 落位允许的像素抖动，在 position 上下左右各扩该像素数内取最优
        :param template_type: 模板类型
        :param only_best: 只返回最好的结果
        :param ignore_inf: 是否忽略无限大的结果
        :return: 所有匹配结果；模板不可用或落位越界时返回空
        """
        blackout = self._get_blackout(template_sub_dir, template_id, template_type)
        if blackout is None:
            # 模板不存在，或掩码覆盖不住主体（涂黑区太大，理由见 BLACKOUT_MIN_FILL）。
            # 后一种情况下涂黑会把分数整体抬高、与阈值失去可比性，退回带掩码滑窗：
            # 拿不到提速，但结果与改动前完全一致。
            return self.match_template(source, template_sub_dir, template_id,
                                       template_type=template_type, threshold=threshold,
                                       only_best=only_best, ignore_inf=ignore_inf)

        core_rect, template_block, core_mask = blackout
        core_x, core_y, core_w, core_h = core_rect

        x1 = position[0] + core_x - tolerance
        y1 = position[1] + core_y - tolerance
        x2 = x1 + core_w + 2 * tolerance
        y2 = y1 + core_h + 2 * tolerance
        # 落位越界说明调用方给的 position 与画面规模对不上（常见于窗口尺寸变化），
        # 此时宁可返回不命中，也不要裁一块尺寸不足的图让 matchTemplate 断言失败
        if x1 < 0 or y1 < 0 or x2 > source.shape[1] or y2 > source.shape[0]:
            return MatchResultList(only_best=only_best)

        part = source[y1:y2, x1:x2]
        if core_mask is not None:
            mask_usage = core_mask
            if tolerance > 0:
                mask_usage = np.zeros((core_h + 2 * tolerance, core_w + 2 * tolerance), dtype=bool)
                mask_usage[tolerance:tolerance + core_h, tolerance:tolerance + core_w] = core_mask
            part = np.array(part, copy=True)
            part[~mask_usage] = 0

        result = cv2_utils.match_template(part, template_block, threshold, only_best=only_best,
                                          ignore_inf=ignore_inf)
        if tolerance > 0:
            for match in result.arr:
                match.x += x1
                match.y += y1
        else:
            for match in result.arr:
                match.x = x1
                match.y = y1
        self._emit_debug_vision(template_sub_dir, template_id, result)
        return result

    def _get_blackout(
        self,
        template_sub_dir: str,
        template_id: str,
        template_type: str,
    ) -> tuple[tuple[int, int, int, int], MatLike, MatLike | None] | None:
        """取模板涂黑后的核心块，按 (分类, id, 类型) 缓存。"""
        key = (template_sub_dir, template_id, template_type)
        if key not in self._blackout_cache:
            template: TemplateInfo = self.template_loader.get_template(template_sub_dir, template_id)
            if template is None:
                log.error(f'未加载模板 {template_id}')
                self._blackout_cache[key] = None
            else:
                self._blackout_cache[key] = _build_blackout(template.get_image(template_type),
                                                           template.mask)
        return self._blackout_cache[key]

    def crop_and_match_template_blackout(
            self,
            source: MatLike,
            rect: Rect,
            template_sub_dir: str,
            template_id: str,
            position: tuple[int, int],
            **kwargs,
    ) -> MatchResultList:
        """
        裁剪图片后进行固定落位匹配 自动处理 overlay 坐标偏移
        :param source: 原图
        :param rect: 裁剪区域
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param position: 模板左上角在裁剪区域中的坐标
        :param kwargs: 传递给 match_template_blackout 的额外参数
        """
        part = cv2_utils.crop_image_only(source, rect)
        bus = self.debug_trace_bus
        if bus is not None:
            parent_x, parent_y = bus.crop_offset
            bus.set_crop_offset(parent_x + rect.x1, parent_y + rect.y1)
        try:
            result = self.match_template_blackout(part, template_sub_dir, template_id, position, **kwargs)
        finally:
            if bus is not None:
                bus.reset_crop_offset()
        return result

    def match_one_by_feature(self, source: MatLike,
                             template_sub_dir: str,
                             template_id: str,
                             source_mask: MatLike | None = None,
                             knn_distance_percent: float = 0.7
                             ) -> MatchResult | None:
        """
        使用特征匹配找到模板的位置
        @param source:
        @param template_sub_dir:
        @param template_id:
        @param source_mask:
        @param knn_distance_percent: 越小要求匹配程度越高
        @return:
        """
        source_kps, source_desc = cv2_utils.feature_detect_and_compute(source, source_mask)
        template = self.template_loader.get_template(template_sub_dir, template_id)
        if template is None:
            return None
        template_kps, template_desc = template.features

        return cv2_utils.feature_match_for_one(
            source_kps, source_desc,
            template_kps, template_desc,
            template_width=template.raw.shape[1], template_height=template.raw.shape[0],
            source_mask=source_mask,
            knn_distance_percent=knn_distance_percent
        )

    def match_template_binary(self, source: MatLike,
                              template_sub_dir: str,
                              template_id: str,
                              threshold: float = 0.5,
                              binary_threshold: int = 127,
                              mask: MatLike | None = None,
                              ignore_template_mask: bool = False,
                              only_best: bool = True,
                              ignore_inf: bool = True) -> MatchResultList:
        """
        使用二值化图像进行模板匹配
        :param source: 原图
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param threshold: 匹配阈值
        :param binary_threshold: 二值化阈值，默认为127
        :param mask: 额外使用的掩码 与原模板掩码叠加
        :param ignore_template_mask: 是否忽略模板自身的掩码
        :param only_best: 只返回最好的结果
        :param ignore_inf: 是否忽略无限大的结果
        :return: 所有匹配结果
        """
        template: TemplateInfo = self.template_loader.get_template(template_sub_dir, template_id)
        if template is None:
            log.error(f'未加载模板 {template_id}')
            return MatchResultList()

        # 对原图和模板都进行二值化处理
        source_binary = cv2_utils.to_binary(source, threshold=binary_threshold)
        template_binary = cv2_utils.to_binary(template.raw, threshold=binary_threshold)

        # 处理掩码
        mask_usage: MatLike | None = None
        if not ignore_template_mask and template.mask is not None:
            mask_usage = template.mask
        if mask is not None:
            mask_usage = cv2.bitwise_or(mask_usage, mask) if mask_usage is not None else mask

        # 使用二值化图像进行匹配
        result = cv2_utils.match_template(
            source_binary,
            template_binary,
            threshold,
            mask=mask_usage,
            only_best=only_best,
            ignore_inf=ignore_inf
        )
        self._emit_debug_vision(template_sub_dir, template_id, result)
        return result

    def crop_and_match_template(
            self,
            source: MatLike,
            rect: Rect,
            template_sub_dir: str,
            template_id: str,
            **kwargs,
    ) -> MatchResultList:
        """
        裁剪图片后进行模板匹配 自动处理 overlay 坐标偏移
        :param source: 原图
        :param rect: 裁剪区域
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param kwargs: 传递给 match_template 的额外参数
        """
        part = cv2_utils.crop_image_only(source, rect)
        bus = self.debug_trace_bus
        if bus is not None:
            parent_x, parent_y = bus.crop_offset
            bus.set_crop_offset(parent_x + rect.x1, parent_y + rect.y1)
        try:
            result = self.match_template(part, template_sub_dir, template_id, **kwargs)
        finally:
            if bus is not None:
                bus.reset_crop_offset()
        return result

    def crop_and_match_template_binary(
            self,
            source: MatLike,
            rect: Rect,
            template_sub_dir: str,
            template_id: str,
            **kwargs,
    ) -> MatchResultList:
        """
        裁剪图片后进行二值化模板匹配 自动处理 overlay 坐标偏移
        :param source: 原图
        :param rect: 裁剪区域
        :param template_sub_dir: 模板的子文件夹
        :param template_id: 模板id
        :param kwargs: 传递给 match_template_binary 的额外参数
        """
        part = cv2_utils.crop_image_only(source, rect)
        bus = self.debug_trace_bus
        if bus is not None:
            parent_x, parent_y = bus.crop_offset
            bus.set_crop_offset(parent_x + rect.x1, parent_y + rect.y1)
        try:
            result = self.match_template_binary(part, template_sub_dir, template_id, **kwargs)
        finally:
            if bus is not None:
                bus.reset_crop_offset()
        return result

    def _emit_debug_vision(
        self,
        template_sub_dir: str,
        template_id: str,
        result: MatchResultList,
    ) -> None:
        bus = self.debug_trace_bus
        if bus is None or not bus.enabled or result is None or len(result.arr) == 0:
            return

        for match in result.arr[:20]:
            bus.add_vision(
                VisionTraceItem(
                    source="template",
                    label=f"{template_sub_dir}/{template_id}",
                    x1=match.x,
                    y1=match.y,
                    x2=match.x + match.w,
                    y2=match.y + match.h,
                    score=match.confidence,
                )
            )
