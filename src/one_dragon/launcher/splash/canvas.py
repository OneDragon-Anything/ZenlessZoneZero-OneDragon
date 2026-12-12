from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Protocol

CornerRadius = float | tuple[float, float, float, float]


class Align(IntEnum):
    """平台无关的轴向对齐方式（同时用于水平与垂直对齐）。"""

    NEAR = 0
    CENTER = 1
    FAR = 2


def expand_radii(radius: CornerRadius) -> tuple[float, float, float, float]:
    """将统一圆角或四角元组规范化为 ``(tl, tr, br, bl)``。"""
    if isinstance(radius, tuple):
        return radius
    return (radius, radius, radius, radius)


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


@dataclass(frozen=True, slots=True)
class DrawOp:
    """单条可录制与回放的跨平台 2D 绘制指令（``op`` 对应 ``SplashCanvas`` 方法名）。"""

    op: str
    args: tuple[object, ...] = ()
    kwargs: tuple[tuple[str, object], ...] = ()


class SplashCanvas(Protocol):
    """跨平台加载窗 2D 绘制指令协议（物理像素坐标）。

    各平台渲染后端（Windows GDI+/DirectWrite、macOS CoreGraphics、Linux Cairo）
    只需实现本协议即可渲染任意皮肤。
    """

    def save(self) -> None: ...
    def restore(self) -> None: ...
    def translate(self, dx: float, dy: float) -> None: ...
    def rotate(self, degrees: float) -> None: ...
    def scale(self, sx: float, sy: float) -> None: ...

    def clip_rounded_rect(
        self, x: float, y: float, w: float, h: float, radius: CornerRadius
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
        self, x: float, y: float, w: float, h: float, radius: CornerRadius, color: int
    ) -> None: ...

    def stroke_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        radius: CornerRadius,
        color: int,
        width: float,
    ) -> None: ...

    def fill_ellipse(self, x: float, y: float, w: float, h: float, color: int) -> None: ...

    def stroke_ellipse(
        self, x: float, y: float, w: float, h: float, color: int, width: float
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
        """径向渐变椭圆；``stops`` 按中心到边缘顺序 ``(0.0=圆心, 1.0=外缘)``。"""
        ...

    def fill_polygon(self, points: Sequence[tuple[float, float]], color: int) -> None: ...

    def stroke_polygon(
        self, points: Sequence[tuple[float, float]], color: int, width: float
    ) -> None: ...

    def draw_line(
        self, x0: float, y0: float, x1: float, y1: float, color: int, width: float
    ) -> None: ...

    def draw_polyline(
        self,
        points: Sequence[tuple[float, float]],
        color: int,
        width: float,
        *,
        round_cap: bool = False,
    ) -> None: ...

    def draw_image(
        self,
        path: str,
        x: float,
        y: float,
        w: float,
        h: float,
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
        h_align: Align = Align.NEAR,
        v_align: Align = Align.NEAR,
        transformed: bool = False,
    ) -> None: ...


def _default_measure_text(
    text: str, font_family: str, size_px: float, bold: bool, italic: bool
) -> float:
    """无图形后端时的近似测宽（CJK 按全角、ASCII 按 0.56 字宽估算）。"""
    del font_family, bold, italic
    return sum(size_px * (1.0 if ord(ch) > 0x7F else 0.56) for ch in text)


class DisplayListCanvas:
    """将绘制调用录制为 ``DrawOp`` 列表的无后端画布，可供回放与离线单测。"""

    def __init__(
        self,
        measure_fn: Callable[[str, str, float, bool, bool], float] = _default_measure_text,
    ) -> None:
        self._measure_fn = measure_fn
        self.ops: list[DrawOp] = []

    def _emit(self, op: str, *args: object, **kwargs: object) -> None:
        self.ops.append(DrawOp(op, args, tuple(kwargs.items())))

    def clear(self) -> None:
        self.ops.clear()

    def save(self) -> None:
        self._emit('save')

    def restore(self) -> None:
        self._emit('restore')

    def translate(self, dx: float, dy: float) -> None:
        self._emit('translate', dx, dy)

    def rotate(self, degrees: float) -> None:
        self._emit('rotate', degrees)

    def scale(self, sx: float, sy: float) -> None:
        self._emit('scale', sx, sy)

    def clip_rounded_rect(
        self, x: float, y: float, w: float, h: float, radius: CornerRadius
    ) -> None:
        self._emit('clip_rounded_rect', x, y, w, h, expand_radii(radius))

    def fill_rect(self, x: float, y: float, w: float, h: float, color: int) -> None:
        self._emit('fill_rect', x, y, w, h, color)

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
        self._emit('fill_linear_gradient_rect', x, y, w, h, x0, y0, x1, y1, color0, color1)

    def fill_rounded_rect(
        self, x: float, y: float, w: float, h: float, radius: CornerRadius, color: int
    ) -> None:
        self._emit('fill_rounded_rect', x, y, w, h, expand_radii(radius), color)

    def stroke_rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        radius: CornerRadius,
        color: int,
        width: float,
    ) -> None:
        self._emit('stroke_rounded_rect', x, y, w, h, expand_radii(radius), color, width)

    def fill_ellipse(self, x: float, y: float, w: float, h: float, color: int) -> None:
        self._emit('fill_ellipse', x, y, w, h, color)

    def stroke_ellipse(
        self, x: float, y: float, w: float, h: float, color: int, width: float
    ) -> None:
        self._emit('stroke_ellipse', x, y, w, h, color, width)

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
        self._emit('fill_radial_ellipse', x, y, w, h, tuple(stops), center=center)

    def fill_polygon(self, points: Sequence[tuple[float, float]], color: int) -> None:
        self._emit('fill_polygon', tuple(points), color)

    def stroke_polygon(
        self, points: Sequence[tuple[float, float]], color: int, width: float
    ) -> None:
        self._emit('stroke_polygon', tuple(points), color, width)

    def draw_line(
        self, x0: float, y0: float, x1: float, y1: float, color: int, width: float
    ) -> None:
        self._emit('draw_line', x0, y0, x1, y1, color, width)

    def draw_polyline(
        self,
        points: Sequence[tuple[float, float]],
        color: int,
        width: float,
        *,
        round_cap: bool = False,
    ) -> None:
        self._emit('draw_polyline', tuple(points), color, width, round_cap=round_cap)

    def draw_image(self, path: str, x: float, y: float, w: float, h: float) -> None:
        self._emit('draw_image', path, x, y, w, h)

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
        h_align: Align = Align.NEAR,
        v_align: Align = Align.NEAR,
        transformed: bool = False,
    ) -> None:
        self._emit(
            'draw_text',
            text,
            font_family,
            size_px,
            color,
            x,
            y,
            w,
            h,
            bold=bold,
            italic=italic,
            h_align=h_align,
            v_align=v_align,
            transformed=transformed,
        )


def replay_draw_ops(ops: Sequence[DrawOp], target: SplashCanvas) -> None:
    """将录制好的跨平台绘制指令回放到任意 ``SplashCanvas`` 后端。"""
    for item in ops:
        getattr(target, item.op)(*item.args, **dict(item.kwargs))
