from __future__ import annotations

import ctypes
from collections.abc import Sequence
from typing import TYPE_CHECKING

from one_dragon.launcher.splash.canvas import Align, CornerRadius
from one_dragon.launcher.splash.win32.gdiplus import (
    COMBINE_MODE_REPLACE,
    FONT_STYLE_BOLD,
    FONT_STYLE_ITALIC,
    FONT_STYLE_REGULAR,
    MATRIX_ORDER_PREPEND,
    PIXEL_FORMAT_32BPP_PARGB,
    WRAP_MODE_TILE_FLIP_XY,
    GdiplusApi,
    PointF,
)

if TYPE_CHECKING:
    from one_dragon.launcher.splash.models import SplashSnapshot
    from one_dragon.launcher.splash.renderer import SplashRenderer


class Win32SplashCanvas:
    """将跨平台 ``SplashCanvas`` 绘制指令翻译为 GDI+ 矢量 + DirectWrite 文本调用。"""

    def __init__(self, api: GdiplusApi, gfx: ctypes.c_void_p) -> None:
        self._api = api
        self._gfx = gfx
        self._state_stack: list[int] = []

    def save(self) -> None:
        st = ctypes.c_uint32()
        self._api.dll.GdipSaveGraphics(self._gfx, ctypes.byref(st))
        self._state_stack.append(int(st.value))

    def restore(self) -> None:
        if self._state_stack:
            self._api.dll.GdipRestoreGraphics(self._gfx, ctypes.c_uint32(self._state_stack.pop()))

    def translate(self, dx: float, dy: float) -> None:
        self._api.dll.GdipTranslateWorldTransform(self._gfx, dx, dy, MATRIX_ORDER_PREPEND)

    def rotate(self, degrees: float) -> None:
        self._api.dll.GdipRotateWorldTransform(self._gfx, degrees, MATRIX_ORDER_PREPEND)

    def scale(self, sx: float, sy: float) -> None:
        self._api.dll.GdipScaleWorldTransform(self._gfx, sx, sy, MATRIX_ORDER_PREPEND)

    def clip_rounded_rect(
        self, x: float, y: float, w: float, h: float, radius: CornerRadius
    ) -> None:
        path = self._api.rounded_rect_path(x, y, w, h, radius)
        self._api.dll.GdipSetClipPath(self._gfx, path, COMBINE_MODE_REPLACE)
        self._api.dll.GdipDeletePath(path)

    def fill_rect(self, x: float, y: float, w: float, h: float, color: int) -> None:
        brush = self._api.solid_brush(color)
        self._api.dll.GdipFillRectangle(self._gfx, brush, x, y, w, h)
        self._api.dll.GdipDeleteBrush(brush)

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
        grad = ctypes.c_void_p()
        self._api.dll.GdipCreateLineBrush(
            ctypes.byref(PointF(x0, y0)), ctypes.byref(PointF(x1, y1)),
            color0, color1, WRAP_MODE_TILE_FLIP_XY, ctypes.byref(grad),
        )
        self._api.dll.GdipFillRectangle(self._gfx, grad, x, y, w, h)
        self._api.dll.GdipDeleteBrush(grad)

    def fill_rounded_rect(
        self, x: float, y: float, w: float, h: float, radius: CornerRadius, color: int
    ) -> None:
        path = self._api.rounded_rect_path(x, y, w, h, radius)
        brush = self._api.solid_brush(color)
        self._api.dll.GdipFillPath(self._gfx, brush, path)
        self._api.dll.GdipDeleteBrush(brush)
        self._api.dll.GdipDeletePath(path)

    def stroke_rounded_rect(
        self, x: float, y: float, w: float, h: float, radius: CornerRadius, color: int, width: float
    ) -> None:
        path = self._api.rounded_rect_path(x, y, w, h, radius)
        pen = self._api.pen(color, width)
        self._api.dll.GdipDrawPath(self._gfx, pen, path)
        self._api.dll.GdipDeletePen(pen)
        self._api.dll.GdipDeletePath(path)

    def fill_ellipse(self, x: float, y: float, w: float, h: float, color: int) -> None:
        brush = self._api.solid_brush(color)
        self._api.dll.GdipFillEllipse(self._gfx, brush, x, y, w, h)
        self._api.dll.GdipDeleteBrush(brush)

    def stroke_ellipse(
        self, x: float, y: float, w: float, h: float, color: int, width: float
    ) -> None:
        pen = self._api.pen(color, width)
        self._api.dll.GdipDrawEllipse(self._gfx, pen, x, y, w, h)
        self._api.dll.GdipDeletePen(pen)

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
        if not stops:
            return
        d = self._api.dll
        path = ctypes.c_void_p()
        d.GdipCreatePath(0, ctypes.byref(path))
        d.GdipAddPathEllipse(path, x, y, w, h)
        brush = ctypes.c_void_p()
        d.GdipCreatePathGradientFromPath(path, ctypes.byref(brush))
        if center is not None:
            d.GdipSetPathGradientCenterPoint(brush, ctypes.byref(PointF(center[0], center[1])))

        # GDI+ PathGradientPresetBlend 口径为 0.0=外缘、1.0=圆心，与跨平台 (0.0=圆心, 1.0=外缘) 相反
        gdi_stops = sorted(((1.0 - max(0.0, min(1.0, pos)), col) for pos, col in stops), key=lambda it: it[0])
        # GDI+ 要求 positions 首尾必须恰好是 0.0 与 1.0，否则填充结果未定义（实测会画成纯白）
        if gdi_stops[0][0] > 0.0:
            gdi_stops.insert(0, (0.0, gdi_stops[0][1]))
        if gdi_stops[-1][0] < 1.0:
            gdi_stops.append((1.0, gdi_stops[-1][1]))
        count = len(gdi_stops)
        colors = (ctypes.c_uint32 * count)(*(col for _, col in gdi_stops))
        positions = (ctypes.c_float * count)(*(pos for pos, _ in gdi_stops))
        d.GdipSetPathGradientPresetBlend(brush, colors, positions, count)
        d.GdipFillPath(self._gfx, brush, path)
        d.GdipDeleteBrush(brush)
        d.GdipDeletePath(path)

    def fill_polygon(self, points: Sequence[tuple[float, float]], color: int) -> None:
        count = len(points)
        if count < 3:
            return
        pts = (PointF * count)(*(PointF(px, py) for px, py in points))
        brush = self._api.solid_brush(color)
        self._api.dll.GdipFillPolygon(self._gfx, brush, pts, count, 0)
        self._api.dll.GdipDeleteBrush(brush)

    def stroke_polygon(
        self, points: Sequence[tuple[float, float]], color: int, width: float
    ) -> None:
        count = len(points)
        if count < 3:
            return
        pts = (PointF * count)(*(PointF(px, py) for px, py in points))
        pen = self._api.pen(color, width)
        self._api.dll.GdipDrawPolygon(self._gfx, pen, pts, count)
        self._api.dll.GdipDeletePen(pen)

    def draw_line(
        self, x0: float, y0: float, x1: float, y1: float, color: int, width: float
    ) -> None:
        pen = self._api.pen(color, width)
        self._api.dll.GdipDrawLine(self._gfx, pen, x0, y0, x1, y1)
        self._api.dll.GdipDeletePen(pen)

    def draw_polyline(
        self,
        points: Sequence[tuple[float, float]],
        color: int,
        width: float,
        *,
        round_cap: bool = False,
    ) -> None:
        count = len(points)
        if count < 2:
            return
        pts = (PointF * count)(*(PointF(px, py) for px, py in points))
        pen = self._api.pen(color, width, round_cap=round_cap)
        self._api.dll.GdipDrawLines(self._gfx, pen, pts, count)
        self._api.dll.GdipDeletePen(pen)

    def draw_image(self, path: str, x: float, y: float, w: float, h: float) -> None:
        bmp = self._api.load_image(path)
        if bmp is None:
            return
        self._api.dll.GdipDrawImageRectI(self._gfx, bmp, int(x), int(y), int(w), int(h))

    def _resolve_family(self, font_family: str, text: str) -> str:
        # 仅在无 DirectWrite 退回 GDI+ 时规避 Consolas 遇中文回退宋体的问题
        if not self._api.has_dwrite and font_family == 'Consolas' and not text.isascii():
            return 'Microsoft YaHei'
        return font_family

    @staticmethod
    def _font_style(bold: bool, italic: bool) -> int:
        return (FONT_STYLE_BOLD if bold else FONT_STYLE_REGULAR) | (FONT_STYLE_ITALIC if italic else 0)

    def measure_text(
        self, text: str, font_family: str, size_px: float, *, bold: bool = False, italic: bool = False
    ) -> float:
        return self._api.measure_text(
            self._gfx, text, self._resolve_family(font_family, text), size_px, self._font_style(bold, italic)
        )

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
        self._api.draw_text(
            self._gfx, text, self._resolve_family(font_family, text), size_px, color, x, y, w, h,
            style=self._font_style(bold, italic),
            h_align=int(h_align), v_align=int(v_align), allow_dwrite=not transformed,
        )


class Win32SplashSurface:
    """管理 GDI+/DirectWrite 生命周期与静态底板位图缓存，驱动任意跨平台 ``SplashRenderer``。"""

    def __init__(self) -> None:
        self._api = GdiplusApi()
        self._backdrop_key: tuple[int, int, float, bool] | None = None
        self._backdrop_bmp: ctypes.c_void_p | None = None
        self._backdrop_buf: ctypes.Array[ctypes.c_ubyte] | None = None

    def dispose(self) -> None:
        if self._backdrop_bmp is not None:
            self._api.dll.GdipDisposeImage(self._backdrop_bmp)
            self._backdrop_bmp = None
            self._backdrop_buf = None
            self._backdrop_key = None
        self._api.shutdown()

    def _ensure_backdrop(
        self,
        renderer: SplashRenderer,
        pw: int,
        ph: int,
        dpi_scale: float,
        expanded: bool,
        is_error: bool,
    ) -> None:
        key = (pw, ph, round(dpi_scale, 3), is_error)
        if self._backdrop_key == key and self._backdrop_bmp is not None:
            return
        if self._backdrop_bmp is not None:
            self._api.dll.GdipDisposeImage(self._backdrop_bmp)
            self._backdrop_bmp = None

        d = self._api.dll
        buf = (ctypes.c_ubyte * (pw * ph * 4))()
        bmp = ctypes.c_void_p()
        d.GdipCreateBitmapFromScan0(
            pw, ph, pw * 4, PIXEL_FORMAT_32BPP_PARGB, ctypes.cast(buf, ctypes.c_void_p), ctypes.byref(bmp)
        )
        gfx = ctypes.c_void_p()
        d.GdipGetImageGraphicsContext(bmp, ctypes.byref(gfx))
        try:
            self._api.configure_high_quality(gfx)
            d.GdipGraphicsClear(gfx, 0x00000000)
            renderer.paint_backdrop(
                Win32SplashCanvas(self._api, gfx), expanded=expanded, is_error=is_error, dpi_scale=dpi_scale
            )
        finally:
            d.GdipDeleteGraphics(gfx)

        self._backdrop_buf = buf
        self._backdrop_bmp = bmp
        self._backdrop_key = key

    def render_frame(
        self,
        renderer: SplashRenderer,
        snapshot: SplashSnapshot,
        pixel_buffer: ctypes.c_void_p,
        pixel_width: int,
        pixel_height: int,
        dpi_scale: float,
        elapsed_sec: float,
        *,
        hovered_action: str | None = None,
        hdc: int = 0,
    ) -> None:
        d = self._api.dll
        show_expanded = snapshot.expanded or snapshot.is_error
        self._ensure_backdrop(renderer, pixel_width, pixel_height, dpi_scale, show_expanded, snapshot.is_error)

        bmp, gfx = ctypes.c_void_p(), ctypes.c_void_p()
        d.GdipCreateBitmapFromScan0(
            pixel_width, pixel_height, pixel_width * 4, PIXEL_FORMAT_32BPP_PARGB, pixel_buffer, ctypes.byref(bmp)
        )
        d.GdipGetImageGraphicsContext(bmp, ctypes.byref(gfx))
        self._api.begin_text_pass(use_dwrite=bool(hdc))
        try:
            self._api.configure_high_quality(gfx)
            d.GdipGraphicsClear(gfx, 0x00000000)
            if self._backdrop_bmp is not None:
                d.GdipDrawImageRectI(gfx, self._backdrop_bmp, 0, 0, pixel_width, pixel_height)
            renderer.paint_foreground(
                Win32SplashCanvas(self._api, gfx), snapshot,
                dpi_scale=dpi_scale, elapsed_sec=elapsed_sec, hovered_action=hovered_action,
            )
        finally:
            d.GdipDeleteGraphics(gfx)
            d.GdipDisposeImage(bmp)

        if hdc:
            self._api.flush_text_pass(hdc, pixel_width, pixel_height)
