from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol


class HAlign(IntEnum):
    """文本水平对齐方式（平台无关语义）。"""

    NEAR = 0
    CENTER = 1
    FAR = 2


class VAlign(IntEnum):
    """文本垂直对齐方式（平台无关语义）。"""

    NEAR = 0
    CENTER = 1
    FAR = 2


def argb(a: int, r: int, g: int, b: int) -> int:
    """将 0-255 的 ARGB 分量打包为 32 位无符号整型颜色值。"""
    return (
        ((max(0, min(255, int(a))) & 0xFF) << 24)
        | ((max(0, min(255, int(r))) & 0xFF) << 16)
        | ((max(0, min(255, int(g))) & 0xFF) << 8)
        | (max(0, min(255, int(b))) & 0xFF)
    )


def hex_argb(hex_color: str, alpha: int = 255) -> int:
    s = hex_color.lstrip('#')
    return argb(alpha, int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def lerp_argb(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    t: float,
    alpha: int = 255,
) -> int:
    clamped = max(0.0, min(1.0, float(t)))
    return argb(
        alpha,
        round(c1[0] + (c2[0] - c1[0]) * clamped),
        round(c1[1] + (c2[1] - c1[1]) * clamped),
        round(c1[2] + (c2[2] - c1[2]) * clamped),
    )


# ----------------------------------------------------------------------
# 跨平台 2D 绘制指令（用于录制、回放、跨平台后端消费与无 GUI 单元测试）
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SaveOp:
    pass


@dataclass(frozen=True, slots=True)
class RestoreOp:
    pass


@dataclass(frozen=True, slots=True)
class TranslateOp:
    dx: float
    dy: float


@dataclass(frozen=True, slots=True)
class RotateOp:
    degrees: float


@dataclass(frozen=True, slots=True)
class ScaleOp:
    sx: float
    sy: float


@dataclass(frozen=True, slots=True)
class ClipRoundedRectOp:
    x: float
    y: float
    w: float
    h: float
    r_tl: float
    r_tr: float
    r_br: float
    r_bl: float


@dataclass(frozen=True, slots=True)
class FillRectOp:
    x: float
    y: float
    w: float
    h: float
    color: int


@dataclass(frozen=True, slots=True)
class FillLinearGradientRectOp:
    x: float
    y: float
    w: float
    h: float
    x0: float
    y0: float
    x1: float
    y1: float
    color0: int
    color1: int


@dataclass(frozen=True, slots=True)
class FillRoundedRectOp:
    x: float
    y: float
    w: float
    h: float
    r_tl: float
    r_tr: float
    r_br: float
    r_bl: float
    color: int


@dataclass(frozen=True, slots=True)
class StrokeRoundedRectOp:
    x: float
    y: float
    w: float
    h: float
    r_tl: float
    r_tr: float
    r_br: float
    r_bl: float
    color: int
    width: float


@dataclass(frozen=True, slots=True)
class FillEllipseOp:
    x: float
    y: float
    w: float
    h: float
    color: int


@dataclass(frozen=True, slots=True)
class StrokeEllipseOp:
    x: float
    y: float
    w: float
    h: float
    color: int
    width: float


@dataclass(frozen=True, slots=True)
class FillRadialEllipseOp:
    """径向渐变椭圆；stops 按标准中心到边缘顺序 (0.0=圆心, 1.0=外缘)。"""

    x: float
    y: float
    w: float
    h: float
    stops: tuple[tuple[float, int], ...]
    center: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class FillPolygonOp:
    points: tuple[tuple[float, float], ...]
    color: int


@dataclass(frozen=True, slots=True)
class StrokePolygonOp:
    points: tuple[tuple[float, float], ...]
    color: int
    width: float


@dataclass(frozen=True, slots=True)
class DrawLineOp:
    x0: float
    y0: float
    x1: float
    y1: float
    color: int
    width: float


@dataclass(frozen=True, slots=True)
class DrawPolylineOp:
    points: tuple[tuple[float, float], ...]
    color: int
    width: float
    round_cap: bool = False


@dataclass(frozen=True, slots=True)
class DrawTextOp:
    text: str
    font_family: str
    size_px: float
    color: int
    x: float
    y: float
    w: float
    h: float
    bold: bool = False
    italic: bool = False
    h_align: HAlign = HAlign.NEAR
    v_align: VAlign = VAlign.NEAR
    transformed: bool = False


DrawOp = (
    SaveOp
    | RestoreOp
    | TranslateOp
    | RotateOp
    | ScaleOp
    | ClipRoundedRectOp
    | FillRectOp
    | FillLinearGradientRectOp
    | FillRoundedRectOp
    | StrokeRoundedRectOp
    | FillEllipseOp
    | StrokeEllipseOp
    | FillRadialEllipseOp
    | FillPolygonOp
    | StrokePolygonOp
    | DrawLineOp
    | DrawPolylineOp
    | DrawTextOp
)


class SplashCanvas(Protocol):
    """跨平台加载窗 2D 绘制指令接口。

    各平台渲染后端（Windows GDI+/DirectWrite、macOS CoreGraphics/CoreText、Linux Cairo/Pango）
    只需实现本协议即可执行任意皮肤产生的绘制逻辑；所有坐标与字号均采用物理像素。
    """

    def save(self) -> None: ...

    def restore(self) -> None: ...

    def translate(self, dx: float, dy: float) -> None: ...

    def rotate(self, degrees: float) -> None: ...

    def scale(self, sx: float, sy: float) -> None: ...

    def clip_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r_tl: float,
        *,
        r_tr: float | None = None,
        r_br: float | None = None,
        r_bl: float | None = None,
    ) -> None: ...

    def fill_rect(self, x: float, y: float, w: float, h: float, color: int) -> None: ...

    def fill_linear_gradient_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        color0: int,
        color1: int,
    ) -> None: ...

    def fill_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r_tl: float,
        color: int,
        *,
        r_tr: float | None = None,
        r_br: float | None = None,
        r_bl: float | None = None,
    ) -> None: ...

    def stroke_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r_tl: float,
        color: int,
        width: float,
        *,
        r_tr: float | None = None,
        r_br: float | None = None,
        r_bl: float | None = None,
    ) -> None: ...

    def fill_ellipse(self, x: float, y: float, w: float, h: float, color: int) -> None: ...

    def stroke_ellipse(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        color: int,
        width: float,
    ) -> None: ...

    def fill_radial_ellipse(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        stops: Sequence[tuple[float, int]],
        *,
        center: tuple[float, float] | None = None,
    ) -> None:
        """绘制径向渐变椭圆；``stops`` 按中心到边缘顺序 ``(0.0=圆心, 1.0=外缘)``。"""
        ...

    def fill_polygon(self, points: Sequence[tuple[float, float]], color: int) -> None: ...

    def stroke_polygon(
        self,
        points: Sequence[tuple[float, float]],
        color: int,
        width: float,
    ) -> None: ...

    def draw_line(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        color: int,
        width: float,
    ) -> None: ...

    def draw_polyline(
        self,
        points: Sequence[tuple[float, float]],
        color: int,
        width: float,
        *,
        round_cap: bool = False,
    ) -> None: ...

    def measure_text(
        self,
        text: str,
        font_family: str,
        size_px: float,
        *,
        bold: bool = False,
        italic: bool = False,
    ) -> float: ...

    def draw_text(
        self,
        text: str,
        font_family: str,
        size_px: float,
        color: int,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        bold: bool = False,
        italic: bool = False,
        h_align: HAlign = HAlign.NEAR,
        v_align: VAlign = VAlign.NEAR,
        transformed: bool = False,
    ) -> None: ...


def _default_measure_text(
    text: str,
    font_family: str,
    size_px: float,
    bold: bool,
    italic: bool,
) -> float:
    """无图形后端时的跨平台近似测宽（CJK 按全角、ASCII 按约 0.56 字宽估算）。"""
    del font_family, bold, italic
    width = 0.0
    for ch in text:
        width += size_px * (1.0 if ord(ch) > 0x7F else 0.56)
    return width


class DisplayListCanvas:
    """将绘制调用录制为跨平台 ``DrawOp`` 指令列表的画布实现，可供回放与离线单测。"""

    def __init__(
        self,
        measure_fn: Callable[[str, str, float, bool, bool], float] = _default_measure_text,
    ) -> None:
        self._measure_fn = measure_fn
        self.ops: list[DrawOp] = []

    def clear(self) -> None:
        self.ops.clear()

    def save(self) -> None:
        self.ops.append(SaveOp())

    def restore(self) -> None:
        self.ops.append(RestoreOp())

    def translate(self, dx: float, dy: float) -> None:
        self.ops.append(TranslateOp(dx, dy))

    def rotate(self, degrees: float) -> None:
        self.ops.append(RotateOp(degrees))

    def scale(self, sx: float, sy: float) -> None:
        self.ops.append(ScaleOp(sx, sy))

    def clip_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r_tl: float,
        *,
        r_tr: float | None = None,
        r_br: float | None = None,
        r_bl: float | None = None,
    ) -> None:
        self.ops.append(
            ClipRoundedRectOp(
                x,
                y,
                w,
                h,
                r_tl,
                r_tl if r_tr is None else r_tr,
                r_tl if r_br is None else r_br,
                r_tl if r_bl is None else r_bl,
            )
        )

    def fill_rect(self, x: float, y: float, w: float, h: float, color: int) -> None:
        self.ops.append(FillRectOp(x, y, w, h, color))

    def fill_linear_gradient_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        color0: int,
        color1: int,
    ) -> None:
        self.ops.append(FillLinearGradientRectOp(x, y, w, h, x0, y0, x1, y1, color0, color1))

    def fill_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r_tl: float,
        color: int,
        *,
        r_tr: float | None = None,
        r_br: float | None = None,
        r_bl: float | None = None,
    ) -> None:
        self.ops.append(
            FillRoundedRectOp(
                x,
                y,
                w,
                h,
                r_tl,
                r_tl if r_tr is None else r_tr,
                r_tl if r_br is None else r_br,
                r_tl if r_bl is None else r_bl,
                color,
            )
        )

    def stroke_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r_tl: float,
        color: int,
        width: float,
        *,
        r_tr: float | None = None,
        r_br: float | None = None,
        r_bl: float | None = None,
    ) -> None:
        self.ops.append(
            StrokeRoundedRectOp(
                x,
                y,
                w,
                h,
                r_tl,
                r_tl if r_tr is None else r_tr,
                r_tl if r_br is None else r_br,
                r_tl if r_bl is None else r_bl,
                color,
                width,
            )
        )

    def fill_ellipse(self, x: float, y: float, w: float, h: float, color: int) -> None:
        self.ops.append(FillEllipseOp(x, y, w, h, color))

    def stroke_ellipse(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        color: int,
        width: float,
    ) -> None:
        self.ops.append(StrokeEllipseOp(x, y, w, h, color, width))

    def fill_radial_ellipse(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        stops: Sequence[tuple[float, int]],
        *,
        center: tuple[float, float] | None = None,
    ) -> None:
        self.ops.append(FillRadialEllipseOp(x, y, w, h, tuple(stops), center))

    def fill_polygon(self, points: Sequence[tuple[float, float]], color: int) -> None:
        self.ops.append(FillPolygonOp(tuple(points), color))

    def stroke_polygon(
        self,
        points: Sequence[tuple[float, float]],
        color: int,
        width: float,
    ) -> None:
        self.ops.append(StrokePolygonOp(tuple(points), color, width))

    def draw_line(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        color: int,
        width: float,
    ) -> None:
        self.ops.append(DrawLineOp(x0, y0, x1, y1, color, width))

    def draw_polyline(
        self,
        points: Sequence[tuple[float, float]],
        color: int,
        width: float,
        *,
        round_cap: bool = False,
    ) -> None:
        self.ops.append(DrawPolylineOp(tuple(points), color, width, round_cap))

    def measure_text(
        self,
        text: str,
        font_family: str,
        size_px: float,
        *,
        bold: bool = False,
        italic: bool = False,
    ) -> float:
        return self._measure_fn(text, font_family, size_px, bold, italic)

    def draw_text(
        self,
        text: str,
        font_family: str,
        size_px: float,
        color: int,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        bold: bool = False,
        italic: bool = False,
        h_align: HAlign = HAlign.NEAR,
        v_align: VAlign = VAlign.NEAR,
        transformed: bool = False,
    ) -> None:
        self.ops.append(
            DrawTextOp(
                text,
                font_family,
                size_px,
                color,
                x,
                y,
                w,
                h,
                bold,
                italic,
                h_align,
                v_align,
                transformed,
            )
        )


def replay_draw_ops(ops: Sequence[DrawOp], target: SplashCanvas) -> None:
    """将录制好的跨平台绘制指令回放到任意平台的 ``SplashCanvas`` 后端。"""
    for op in ops:
        if isinstance(op, SaveOp):
            target.save()
        elif isinstance(op, RestoreOp):
            target.restore()
        elif isinstance(op, TranslateOp):
            target.translate(op.dx, op.dy)
        elif isinstance(op, RotateOp):
            target.rotate(op.degrees)
        elif isinstance(op, ScaleOp):
            target.scale(op.sx, op.sy)
        elif isinstance(op, ClipRoundedRectOp):
            target.clip_rounded_rect(
                op.x, op.y, op.w, op.h, op.r_tl, r_tr=op.r_tr, r_br=op.r_br, r_bl=op.r_bl
            )
        elif isinstance(op, FillRectOp):
            target.fill_rect(op.x, op.y, op.w, op.h, op.color)
        elif isinstance(op, FillLinearGradientRectOp):
            target.fill_linear_gradient_rect(
                op.x, op.y, op.w, op.h, op.x0, op.y0, op.x1, op.y1, op.color0, op.color1
            )
        elif isinstance(op, FillRoundedRectOp):
            target.fill_rounded_rect(
                op.x, op.y, op.w, op.h, op.r_tl, op.color, r_tr=op.r_tr, r_br=op.r_br, r_bl=op.r_bl
            )
        elif isinstance(op, StrokeRoundedRectOp):
            target.stroke_rounded_rect(
                op.x, op.y, op.w, op.h, op.r_tl, op.color, op.width, r_tr=op.r_tr, r_br=op.r_br, r_bl=op.r_bl
            )
        elif isinstance(op, FillEllipseOp):
            target.fill_ellipse(op.x, op.y, op.w, op.h, op.color)
        elif isinstance(op, StrokeEllipseOp):
            target.stroke_ellipse(op.x, op.y, op.w, op.h, op.color, op.width)
        elif isinstance(op, FillRadialEllipseOp):
            target.fill_radial_ellipse(op.x, op.y, op.w, op.h, op.stops, center=op.center)
        elif isinstance(op, FillPolygonOp):
            target.fill_polygon(op.points, op.color)
        elif isinstance(op, StrokePolygonOp):
            target.stroke_polygon(op.points, op.color, op.width)
        elif isinstance(op, DrawLineOp):
            target.draw_line(op.x0, op.y0, op.x1, op.y1, op.color, op.width)
        elif isinstance(op, DrawPolylineOp):
            target.draw_polyline(op.points, op.color, op.width, round_cap=op.round_cap)
        elif isinstance(op, DrawTextOp):
            target.draw_text(
                op.text,
                op.font_family,
                op.size_px,
                op.color,
                op.x,
                op.y,
                op.w,
                op.h,
                bold=op.bold,
                italic=op.italic,
                h_align=op.h_align,
                v_align=op.v_align,
                transformed=op.transformed,
            )
