from __future__ import annotations

import contextlib
import ctypes
import sys
from ctypes import wintypes

from one_dragon.launcher.splash.dwrite_text import DirectWriteTextEngine, QueuedTextDraw

# GDI+ 常量（Windows 内置 gdiplus.dll Flat C API）
PIXEL_FORMAT_32BPP_PARGB = 0x000E200B
SMOOTHING_MODE_ANTIALIAS = 4
PIXEL_OFFSET_MODE_HIGH_QUALITY = 2
# TextRenderingHintAntiAlias(4): 纯灰度子像素抗锯齿，不做整数网格强制对齐；
# 与物理像素字号配合可避免 AntiAliasGridFit(3) 在高 DPI 缩放下中文笔画粗细不均。
TEXT_RENDERING_HINT_ANTIALIAS = 4
INTERPOLATION_MODE_HIGH_QUALITY_BICUBIC = 7
UNIT_PIXEL = 2
FONT_STYLE_REGULAR = 0
FONT_STYLE_BOLD = 1
FONT_STYLE_ITALIC = 2
LINE_CAP_ROUND = 2
LINE_JOIN_ROUND = 2
WRAP_MODE_TILE_FLIP_XY = 3
STRING_ALIGNMENT_NEAR = 0
STRING_ALIGNMENT_CENTER = 1
STRING_ALIGNMENT_FAR = 2
STRING_FORMAT_FLAG_NO_WRAP = 0x00001000
COMBINE_MODE_REPLACE = 0
MATRIX_ORDER_PREPEND = 0


class GUID(ctypes.Structure):
    _fields_ = [
        ('Data1', wintypes.DWORD),
        ('Data2', wintypes.WORD),
        ('Data3', wintypes.WORD),
        ('Data4', ctypes.c_ubyte * 8),
    ]


# GDI+ 内置 PNG 编码器 CLSID: {557CF406-1A04-11D3-9A73-0000F81EF32E}
CLSID_ENCODER_PNG = GUID(
    0x557CF406,
    0x1A04,
    0x11D3,
    (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E),
)


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ('GdiplusVersion', wintypes.UINT),
        ('DebugEventCallback', ctypes.c_void_p),
        ('SuppressBackgroundThread', wintypes.BOOL),
        ('SuppressExternalCodecs', wintypes.BOOL),
    ]


class PointF(ctypes.Structure):
    _fields_ = [
        ('X', ctypes.c_float),
        ('Y', ctypes.c_float),
    ]


class RectF(ctypes.Structure):
    _fields_ = [
        ('X', ctypes.c_float),
        ('Y', ctypes.c_float),
        ('Width', ctypes.c_float),
        ('Height', ctypes.c_float),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ('biSize', wintypes.DWORD),
        ('biWidth', wintypes.LONG),
        ('biHeight', wintypes.LONG),
        ('biPlanes', wintypes.WORD),
        ('biBitCount', wintypes.WORD),
        ('biCompression', wintypes.DWORD),
        ('biSizeImage', wintypes.DWORD),
        ('biXPelsPerMeter', wintypes.LONG),
        ('biYPelsPerMeter', wintypes.LONG),
        ('biClrUsed', wintypes.DWORD),
        ('biClrImportant', wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ('bmiHeader', BITMAPINFOHEADER),
        ('bmiColors', wintypes.DWORD * 3),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ('BlendOp', ctypes.c_ubyte),
        ('BlendFlags', ctypes.c_ubyte),
        ('SourceConstantAlpha', ctypes.c_ubyte),
        ('AlphaFormat', ctypes.c_ubyte),
    ]


def argb(a: int, r: int, g: int, b: int) -> int:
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


class GdiplusApi:
    """GDI+ Flat C API 封装与公共绘制/字体缓存工具，供默认和各游戏渲染器复用。"""

    def __init__(self) -> None:
        if sys.platform != 'win32':
            raise RuntimeError('GDI+ 仅支持 Windows 平台')
        self.dll = ctypes.windll.gdiplus
        self._configure_signatures()
        self._token = ctypes.c_void_p()
        startup_input = GdiplusStartupInput(1, None, False, False)
        status = self.dll.GdiplusStartup(
            ctypes.byref(self._token),
            ctypes.byref(startup_input),
            None,
        )
        if status != 0:
            raise RuntimeError(f'GdiplusStartup 失败，状态码: {status}')
        self._font_families: dict[str, ctypes.c_void_p] = {}
        self._fonts: dict[tuple[str, float, int], ctypes.c_void_p] = {}
        self._formats: dict[tuple[int, int], ctypes.c_void_p] = {}
        self._dwrite: DirectWriteTextEngine | None = None
        self._defer_dwrite_text: bool = False
        self._queued_texts: list[QueuedTextDraw] = []
        with contextlib.suppress(Exception):
            self._dwrite = DirectWriteTextEngine()

    @property
    def has_dwrite(self) -> bool:
        return self._dwrite is not None

    def begin_text_pass(self, *, use_dwrite: bool) -> None:
        """开启一帧文本收集；当存在目标 DIB DC 且 DirectWrite 可用时合批延后绘制。"""
        self._queued_texts.clear()
        self._defer_dwrite_text = bool(use_dwrite and self._dwrite is not None)

    def flush_text_pass(self, hdc: int, pixel_width: int, pixel_height: int) -> bool:
        """在 GdipDeleteGraphics 释放图形上下文后，将已收集的文本经 DirectWrite 绘制到同一 DIB。"""
        items = self._queued_texts
        self._queued_texts = []
        self._defer_dwrite_text = False
        if not items or self._dwrite is None or not hdc:
            return True
        return self._dwrite.render_batch(hdc, pixel_width, pixel_height, items)

    def shutdown(self) -> None:
        self._queued_texts.clear()
        self._defer_dwrite_text = False
        if self._dwrite is not None:
            self._dwrite.shutdown()
            self._dwrite = None
        for fmt in self._formats.values():
            self.dll.GdipDeleteStringFormat(fmt)
        self._formats.clear()
        for font in self._fonts.values():
            self.dll.GdipDeleteFont(font)
        self._fonts.clear()
        for fam in self._font_families.values():
            self.dll.GdipDeleteFontFamily(fam)
        self._font_families.clear()
        if self._token.value:
            self.dll.GdiplusShutdown(self._token)
            self._token = ctypes.c_void_p()

    def _configure_signatures(self) -> None:
        d = self.dll
        vp = ctypes.c_void_p
        pvp = ctypes.POINTER(ctypes.c_void_p)
        cf = ctypes.c_float
        ci = ctypes.c_int
        cu = ctypes.c_uint32

        d.GdiplusStartup.argtypes = [pvp, ctypes.POINTER(GdiplusStartupInput), vp]
        d.GdiplusStartup.restype = ci
        d.GdiplusShutdown.argtypes = [vp]
        d.GdiplusShutdown.restype = None

        d.GdipCreateBitmapFromScan0.argtypes = [ci, ci, ci, ci, vp, pvp]
        d.GdipCreateBitmapFromScan0.restype = ci
        d.GdipDisposeImage.argtypes = [vp]
        d.GdipDisposeImage.restype = ci
        d.GdipSaveImageToFile.argtypes = [vp, wintypes.LPCWSTR, ctypes.POINTER(GUID), vp]
        d.GdipSaveImageToFile.restype = ci

        d.GdipGetImageGraphicsContext.argtypes = [vp, pvp]
        d.GdipGetImageGraphicsContext.restype = ci
        d.GdipDeleteGraphics.argtypes = [vp]
        d.GdipDeleteGraphics.restype = ci
        d.GdipGraphicsClear.argtypes = [vp, cu]
        d.GdipGraphicsClear.restype = ci
        d.GdipSetSmoothingMode.argtypes = [vp, ci]
        d.GdipSetSmoothingMode.restype = ci
        d.GdipSetPixelOffsetMode.argtypes = [vp, ci]
        d.GdipSetPixelOffsetMode.restype = ci
        d.GdipSetTextRenderingHint.argtypes = [vp, ci]
        d.GdipSetTextRenderingHint.restype = ci
        d.GdipSetTextContrast.argtypes = [vp, ctypes.c_uint]
        d.GdipSetTextContrast.restype = ci
        d.GdipSetInterpolationMode.argtypes = [vp, ci]
        d.GdipSetInterpolationMode.restype = ci

        d.GdipSaveGraphics.argtypes = [vp, ctypes.POINTER(cu)]
        d.GdipSaveGraphics.restype = ci
        d.GdipRestoreGraphics.argtypes = [vp, cu]
        d.GdipRestoreGraphics.restype = ci
        d.GdipTranslateWorldTransform.argtypes = [vp, cf, cf, ci]
        d.GdipTranslateWorldTransform.restype = ci
        d.GdipRotateWorldTransform.argtypes = [vp, cf, ci]
        d.GdipRotateWorldTransform.restype = ci
        d.GdipScaleWorldTransform.argtypes = [vp, cf, cf, ci]
        d.GdipScaleWorldTransform.restype = ci
        d.GdipResetWorldTransform.argtypes = [vp]
        d.GdipResetWorldTransform.restype = ci

        d.GdipSetClipPath.argtypes = [vp, vp, ci]
        d.GdipSetClipPath.restype = ci
        d.GdipDrawImageRectI.argtypes = [vp, vp, ci, ci, ci, ci]
        d.GdipDrawImageRectI.restype = ci

        d.GdipCreateSolidFill.argtypes = [cu, pvp]
        d.GdipCreateSolidFill.restype = ci
        d.GdipCreateLineBrush.argtypes = [
            ctypes.POINTER(PointF),
            ctypes.POINTER(PointF),
            cu,
            cu,
            ci,
            pvp,
        ]
        d.GdipCreateLineBrush.restype = ci
        d.GdipCreatePathGradientFromPath.argtypes = [vp, pvp]
        d.GdipCreatePathGradientFromPath.restype = ci
        d.GdipSetPathGradientPresetBlend.argtypes = [
            vp,
            ctypes.POINTER(cu),
            ctypes.POINTER(cf),
            ci,
        ]
        d.GdipSetPathGradientPresetBlend.restype = ci
        d.GdipSetPathGradientCenterPoint.argtypes = [vp, ctypes.POINTER(PointF)]
        d.GdipSetPathGradientCenterPoint.restype = ci
        d.GdipDeleteBrush.argtypes = [vp]
        d.GdipDeleteBrush.restype = ci

        d.GdipCreatePen1.argtypes = [cu, cf, ci, pvp]
        d.GdipCreatePen1.restype = ci
        d.GdipSetPenStartCap.argtypes = [vp, ci]
        d.GdipSetPenStartCap.restype = ci
        d.GdipSetPenEndCap.argtypes = [vp, ci]
        d.GdipSetPenEndCap.restype = ci
        d.GdipSetPenLineJoin.argtypes = [vp, ci]
        d.GdipSetPenLineJoin.restype = ci
        d.GdipDeletePen.argtypes = [vp]
        d.GdipDeletePen.restype = ci

        d.GdipCreatePath.argtypes = [ci, pvp]
        d.GdipCreatePath.restype = ci
        d.GdipDeletePath.argtypes = [vp]
        d.GdipDeletePath.restype = ci
        d.GdipAddPathArc.argtypes = [vp, cf, cf, cf, cf, cf, cf]
        d.GdipAddPathArc.restype = ci
        d.GdipAddPathEllipse.argtypes = [vp, cf, cf, cf, cf]
        d.GdipAddPathEllipse.restype = ci
        d.GdipAddPathLine.argtypes = [vp, cf, cf, cf, cf]
        d.GdipAddPathLine.restype = ci
        d.GdipClosePathFigure.argtypes = [vp]
        d.GdipClosePathFigure.restype = ci

        d.GdipFillPath.argtypes = [vp, vp, vp]
        d.GdipFillPath.restype = ci
        d.GdipDrawPath.argtypes = [vp, vp, vp]
        d.GdipDrawPath.restype = ci
        d.GdipFillRectangle.argtypes = [vp, vp, cf, cf, cf, cf]
        d.GdipFillRectangle.restype = ci
        d.GdipFillEllipse.argtypes = [vp, vp, cf, cf, cf, cf]
        d.GdipFillEllipse.restype = ci
        d.GdipDrawEllipse.argtypes = [vp, vp, cf, cf, cf, cf]
        d.GdipDrawEllipse.restype = ci
        d.GdipFillPolygon.argtypes = [vp, vp, ctypes.POINTER(PointF), ci, ci]
        d.GdipFillPolygon.restype = ci
        d.GdipDrawPolygon.argtypes = [vp, vp, ctypes.POINTER(PointF), ci]
        d.GdipDrawPolygon.restype = ci
        d.GdipDrawLine.argtypes = [vp, vp, cf, cf, cf, cf]
        d.GdipDrawLine.restype = ci
        d.GdipDrawLines.argtypes = [vp, vp, ctypes.POINTER(PointF), ci]
        d.GdipDrawLines.restype = ci

        d.GdipCreateFontFamilyFromName.argtypes = [wintypes.LPCWSTR, vp, pvp]
        d.GdipCreateFontFamilyFromName.restype = ci
        d.GdipGetGenericFontFamilySansSerif.argtypes = [pvp]
        d.GdipGetGenericFontFamilySansSerif.restype = ci
        d.GdipDeleteFontFamily.argtypes = [vp]
        d.GdipDeleteFontFamily.restype = ci

        d.GdipCreateFont.argtypes = [vp, cf, ci, ci, pvp]
        d.GdipCreateFont.restype = ci
        d.GdipDeleteFont.argtypes = [vp]
        d.GdipDeleteFont.restype = ci

        d.GdipStringFormatGetGenericTypographic.argtypes = [pvp]
        d.GdipStringFormatGetGenericTypographic.restype = ci
        d.GdipCloneStringFormat.argtypes = [vp, pvp]
        d.GdipCloneStringFormat.restype = ci
        d.GdipSetStringFormatAlign.argtypes = [vp, ci]
        d.GdipSetStringFormatAlign.restype = ci
        d.GdipSetStringFormatLineAlign.argtypes = [vp, ci]
        d.GdipSetStringFormatLineAlign.restype = ci
        d.GdipSetStringFormatFlags.argtypes = [vp, ci]
        d.GdipSetStringFormatFlags.restype = ci
        d.GdipDeleteStringFormat.argtypes = [vp]
        d.GdipDeleteStringFormat.restype = ci

        d.GdipDrawString.argtypes = [
            vp,
            wintypes.LPCWSTR,
            ci,
            vp,
            ctypes.POINTER(RectF),
            vp,
            vp,
        ]
        d.GdipDrawString.restype = ci
        d.GdipMeasureString.argtypes = [
            vp,
            wintypes.LPCWSTR,
            ci,
            vp,
            ctypes.POINTER(RectF),
            vp,
            ctypes.POINTER(RectF),
            ctypes.POINTER(ci),
            ctypes.POINTER(ci),
        ]
        d.GdipMeasureString.restype = ci

    def configure_high_quality(self, gfx: ctypes.c_void_p) -> None:
        self.dll.GdipSetSmoothingMode(gfx, SMOOTHING_MODE_ANTIALIAS)
        self.dll.GdipSetPixelOffsetMode(gfx, PIXEL_OFFSET_MODE_HIGH_QUALITY)
        self.dll.GdipSetTextRenderingHint(gfx, TEXT_RENDERING_HINT_ANTIALIAS)
        self.dll.GdipSetTextContrast(gfx, 4)
        self.dll.GdipSetInterpolationMode(gfx, INTERPOLATION_MODE_HIGH_QUALITY_BICUBIC)

    def solid_brush(self, color: int) -> ctypes.c_void_p:
        brush = ctypes.c_void_p()
        self.dll.GdipCreateSolidFill(color, ctypes.byref(brush))
        return brush

    def pen(self, color: int, width: float, *, round_cap: bool = False) -> ctypes.c_void_p:
        p = ctypes.c_void_p()
        self.dll.GdipCreatePen1(color, width, UNIT_PIXEL, ctypes.byref(p))
        if round_cap:
            self.dll.GdipSetPenStartCap(p, LINE_CAP_ROUND)
            self.dll.GdipSetPenEndCap(p, LINE_CAP_ROUND)
            self.dll.GdipSetPenLineJoin(p, LINE_JOIN_ROUND)
        return p

    def rounded_rect_path(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        r_tl: float,
        r_tr: float | None = None,
        r_br: float | None = None,
        r_bl: float | None = None,
    ) -> ctypes.c_void_p:
        r_tr = r_tl if r_tr is None else r_tr
        r_br = r_tl if r_br is None else r_br
        r_bl = r_tl if r_bl is None else r_bl
        max_r = min(w, h) / 2.0
        r_tl = max(0.0, min(r_tl, max_r))
        r_tr = max(0.0, min(r_tr, max_r))
        r_br = max(0.0, min(r_br, max_r))
        r_bl = max(0.0, min(r_bl, max_r))

        path = ctypes.c_void_p()
        self.dll.GdipCreatePath(0, ctypes.byref(path))
        if r_tl > 0:
            self.dll.GdipAddPathArc(path, x, y, r_tl * 2, r_tl * 2, 180.0, 90.0)
        else:
            self.dll.GdipAddPathLine(path, x, y, x, y)
        if r_tr > 0:
            self.dll.GdipAddPathArc(path, x + w - r_tr * 2, y, r_tr * 2, r_tr * 2, 270.0, 90.0)
        else:
            self.dll.GdipAddPathLine(path, x + w, y, x + w, y)
        if r_br > 0:
            self.dll.GdipAddPathArc(
                path, x + w - r_br * 2, y + h - r_br * 2, r_br * 2, r_br * 2, 0.0, 90.0
            )
        else:
            self.dll.GdipAddPathLine(path, x + w, y + h, x + w, y + h)
        if r_bl > 0:
            self.dll.GdipAddPathArc(path, x, y + h - r_bl * 2, r_bl * 2, r_bl * 2, 90.0, 90.0)
        else:
            self.dll.GdipAddPathLine(path, x, y + h, x, y + h)
        self.dll.GdipClosePathFigure(path)
        return path

    def get_font(self, family_name: str, size_px: float, style: int = FONT_STYLE_REGULAR) -> ctypes.c_void_p:
        key = (family_name, round(size_px, 1), style)
        if key in self._fonts:
            return self._fonts[key]
        fam = self._font_families.get(family_name)
        if fam is None:
            fam = ctypes.c_void_p()
            status = self.dll.GdipCreateFontFamilyFromName(family_name, None, ctypes.byref(fam))
            if status != 0 or not fam.value:
                self.dll.GdipGetGenericFontFamilySansSerif(ctypes.byref(fam))
            self._font_families[family_name] = fam
        font = ctypes.c_void_p()
        self.dll.GdipCreateFont(fam, size_px, style, UNIT_PIXEL, ctypes.byref(font))
        self._fonts[key] = font
        return font

    def get_format(self, h_align: int, v_align: int) -> ctypes.c_void_p:
        key = (h_align, v_align)
        if key in self._formats:
            return self._formats[key]
        generic = ctypes.c_void_p()
        fmt = ctypes.c_void_p()
        self.dll.GdipStringFormatGetGenericTypographic(ctypes.byref(generic))
        self.dll.GdipCloneStringFormat(generic, ctypes.byref(fmt))
        self.dll.GdipSetStringFormatAlign(fmt, h_align)
        self.dll.GdipSetStringFormatLineAlign(fmt, v_align)
        self.dll.GdipSetStringFormatFlags(fmt, STRING_FORMAT_FLAG_NO_WRAP)
        self._formats[key] = fmt
        return fmt

    def measure_text(
        self,
        gfx: ctypes.c_void_p,
        text: str,
        family_name: str,
        size_px: float,
        style: int = FONT_STYLE_REGULAR,
    ) -> float:
        """按物理像素字号测量文本宽度；优先使用 DirectWrite 以与渲染字形严格一致。"""
        if not text:
            return 0.0
        if self._dwrite is not None:
            with contextlib.suppress(Exception):
                return self._dwrite.measure_text(
                    text,
                    family_name,
                    size_px,
                    bold=bool(style & FONT_STYLE_BOLD),
                    italic=bool(style & FONT_STYLE_ITALIC),
                )
        font = self.get_font(family_name, size_px, style)
        fmt = self.get_format(STRING_ALIGNMENT_NEAR, STRING_ALIGNMENT_NEAR)
        bounds = RectF()
        self.dll.GdipMeasureString(
            gfx,
            text,
            -1,
            font,
            ctypes.byref(RectF(0.0, 0.0, 6000.0, 300.0)),
            fmt,
            ctypes.byref(bounds),
            None,
            None,
        )
        return float(bounds.Width)

    def draw_text(
        self,
        gfx: ctypes.c_void_p,
        text: str,
        family_name: str,
        size_px: float,
        color: int,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        style: int = FONT_STYLE_REGULAR,
        h_align: int = STRING_ALIGNMENT_NEAR,
        v_align: int = STRING_ALIGNMENT_NEAR,
        allow_dwrite: bool = True,
    ) -> None:
        """按物理像素坐标与字号绘制抗锯齿文本；默认优先排队交由 DirectWrite 合批渲染。"""
        if not text:
            return
        if allow_dwrite and self._defer_dwrite_text and self._dwrite is not None:
            self._queued_texts.append(
                QueuedTextDraw(
                    text=text,
                    family_name=family_name,
                    size_px=size_px,
                    color_argb=color,
                    x=x,
                    y=y,
                    w=w,
                    h=h,
                    bold=bool(style & FONT_STYLE_BOLD),
                    italic=bool(style & FONT_STYLE_ITALIC),
                    h_align=h_align,
                    v_align=v_align,
                )
            )
            return
        font = self.get_font(family_name, size_px, style)
        fmt = self.get_format(h_align, v_align)
        brush = self.solid_brush(color)
        self.dll.GdipDrawString(
            gfx,
            text,
            -1,
            font,
            ctypes.byref(RectF(x, y, max(1.0, w), max(1.0, h))),
            fmt,
            brush,
        )
        self.dll.GdipDeleteBrush(brush)
