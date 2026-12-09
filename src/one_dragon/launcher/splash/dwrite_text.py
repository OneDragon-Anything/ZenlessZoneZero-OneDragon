from __future__ import annotations

import contextlib
import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

# DirectWrite / Direct2D 常量（使用 Windows 内置 d2d1.dll + dwrite.dll，零外部依赖）
_D2D1_FACTORY_TYPE_SINGLE_THREADED = 0
_DWRITE_FACTORY_TYPE_SHARED = 0
_DXGI_FORMAT_B8G8R8A8_UNORM = 87
_D2D1_ALPHA_MODE_PREMULTIPLIED = 1
_D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE = 2
_D2D1_DRAW_TEXT_OPTIONS_CLIP = 0x00000002
_DWRITE_FONT_WEIGHT_REGULAR = 400
_DWRITE_FONT_WEIGHT_BOLD = 700
_DWRITE_FONT_STYLE_NORMAL = 0
_DWRITE_FONT_STYLE_ITALIC = 2
_DWRITE_FONT_STRETCH_NORMAL = 5
_DWRITE_WORD_WRAPPING_NO_WRAP = 1

# GDI+ 对齐值 (NEAR=0, CENTER=1, FAR=2) → DirectWrite 对齐值 (NEAR/LEADING=0, FAR/TRAILING=1, CENTER=2)
_H_ALIGN_MAP: dict[int, int] = {0: 0, 1: 2, 2: 1}
_V_ALIGN_MAP: dict[int, int] = {0: 0, 1: 2, 2: 1}


class _GUID(ctypes.Structure):
    _fields_ = [
        ('Data1', wintypes.DWORD),
        ('Data2', wintypes.WORD),
        ('Data3', wintypes.WORD),
        ('Data4', ctypes.c_ubyte * 8),
    ]


class _D2D1_PIXEL_FORMAT(ctypes.Structure):
    _fields_ = [('format', ctypes.c_uint32), ('alphaMode', ctypes.c_uint32)]


class _D2D1_RENDER_TARGET_PROPERTIES(ctypes.Structure):
    _fields_ = [
        ('type', ctypes.c_uint32),
        ('pixelFormat', _D2D1_PIXEL_FORMAT),
        ('dpiX', ctypes.c_float),
        ('dpiY', ctypes.c_float),
        ('usage', ctypes.c_uint32),
        ('minLevel', ctypes.c_uint32),
    ]


class _D2D1_COLOR_F(ctypes.Structure):
    _fields_ = [
        ('r', ctypes.c_float),
        ('g', ctypes.c_float),
        ('b', ctypes.c_float),
        ('a', ctypes.c_float),
    ]


class _D2D1_RECT_F(ctypes.Structure):
    _fields_ = [
        ('left', ctypes.c_float),
        ('top', ctypes.c_float),
        ('right', ctypes.c_float),
        ('bottom', ctypes.c_float),
    ]


class _DWRITE_TEXT_METRICS(ctypes.Structure):
    _fields_ = [
        ('left', ctypes.c_float),
        ('top', ctypes.c_float),
        ('width', ctypes.c_float),
        ('widthIncludingTrailingWhitespace', ctypes.c_float),
        ('height', ctypes.c_float),
        ('layoutWidth', ctypes.c_float),
        ('layoutHeight', ctypes.c_float),
        ('maxBidiReorderingDepth', ctypes.c_uint32),
        ('lineCount', ctypes.c_uint32),
    ]


_IID_ID2D1Factory = _GUID(
    0x06152247, 0x6F50, 0x465A, (ctypes.c_ubyte * 8)(0x92, 0x45, 0x11, 0x8B, 0xFD, 0x3B, 0x60, 0x07)
)
_IID_IDWriteFactory = _GUID(
    0xB859EE5A, 0xD838, 0x4B5B, (ctypes.c_ubyte * 8)(0xA2, 0xE8, 0x1A, 0xDC, 0x7D, 0x93, 0xDB, 0x48)
)


def _com_call(
    obj: ctypes.c_void_p,
    vtable_index: int,
    restype: object,
    argtypes: list[object],
    *args: object,
) -> object:
    """按 COM 虚表索引调用接口方法（0/1/2 为 IUnknown）。"""
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[vtable_index])
    return fn(obj, *args)


def _com_release(obj: ctypes.c_void_p | None) -> None:
    if obj is not None and obj.value:
        with contextlib.suppress(Exception):
            _com_call(obj, 2, wintypes.ULONG, [])


@dataclass(frozen=True, slots=True)
class QueuedTextDraw:
    """帧内延迟提交的 DirectWrite 文本绘制项（物理像素坐标系，帧渲染期快照）。"""

    text: str
    family_name: str
    size_px: float
    color_argb: int
    x: float
    y: float
    w: float
    h: float
    bold: bool
    italic: bool
    h_align: int
    v_align: int


class DirectWriteTextEngine:
    """基于 Direct2D + DirectWrite 的透明分层文本渲染器。

    与 Qt Quick (overlay) 同源使用 DirectWrite 字形光栅化与字体回退链路（如 Consolas 自动
    回退 Microsoft YaHei 而非宋体），在预乘 Alpha 的 32bpp DIB 上保持无锯齿与透明背景完好。
    """

    def __init__(self) -> None:
        if sys.platform != 'win32':
            raise RuntimeError('DirectWrite 仅支持 Windows 平台')
        d2d1 = ctypes.windll.d2d1
        dwrite = ctypes.windll.dwrite
        d2d1.D2D1CreateFactory.argtypes = [
            ctypes.c_uint,
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        d2d1.D2D1CreateFactory.restype = ctypes.c_long
        dwrite.DWriteCreateFactory.argtypes = [
            ctypes.c_uint,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        dwrite.DWriteCreateFactory.restype = ctypes.c_long

        self._d2d_factory = ctypes.c_void_p()
        self._dw_factory = ctypes.c_void_p()
        self._dc_target = ctypes.c_void_p()
        self._formats: dict[tuple[str, float, bool, bool, int, int], ctypes.c_void_p] = {}
        self._brushes: dict[int, ctypes.c_void_p] = {}

        hr1 = d2d1.D2D1CreateFactory(
            _D2D1_FACTORY_TYPE_SINGLE_THREADED,
            ctypes.byref(_IID_ID2D1Factory),
            None,
            ctypes.byref(self._d2d_factory),
        )
        if hr1 != 0 or not self._d2d_factory.value:
            raise RuntimeError(f'D2D1CreateFactory 失败: {hr1:#x}')

        hr2 = dwrite.DWriteCreateFactory(
            _DWRITE_FACTORY_TYPE_SHARED,
            ctypes.byref(_IID_IDWriteFactory),
            ctypes.byref(self._dw_factory),
        )
        if hr2 != 0 or not self._dw_factory.value:
            self.shutdown()
            raise RuntimeError(f'DWriteCreateFactory 失败: {hr2:#x}')

        # ID2D1Factory::CreateDCRenderTarget (vtable 16)，DPI 固定 96 以直接使用物理像素坐标
        props = _D2D1_RENDER_TARGET_PROPERTIES(
            0,
            _D2D1_PIXEL_FORMAT(_DXGI_FORMAT_B8G8R8A8_UNORM, _D2D1_ALPHA_MODE_PREMULTIPLIED),
            96.0,
            96.0,
            0,
            0,
        )
        hr3 = _com_call(
            self._d2d_factory,
            16,
            ctypes.c_long,
            [ctypes.POINTER(_D2D1_RENDER_TARGET_PROPERTIES), ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(props),
            ctypes.byref(self._dc_target),
        )
        if hr3 != 0 or not self._dc_target.value:
            self.shutdown()
            raise RuntimeError(f'CreateDCRenderTarget 失败: {hr3:#x}')

        # GRAYSCALE 抗锯齿在透明分层窗口上保留预乘 Alpha，不产生 ClearType 黑边/彩边
        _com_call(self._dc_target, 34, None, [ctypes.c_uint32], _D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE)

    def shutdown(self) -> None:
        for br in self._brushes.values():
            _com_release(br)
        self._brushes.clear()
        for fmt in self._formats.values():
            _com_release(fmt)
        self._formats.clear()
        _com_release(self._dc_target)
        self._dc_target = ctypes.c_void_p()
        _com_release(self._dw_factory)
        self._dw_factory = ctypes.c_void_p()
        _com_release(self._d2d_factory)
        self._d2d_factory = ctypes.c_void_p()

    def _get_format(
        self,
        family_name: str,
        size_px: float,
        bold: bool,
        italic: bool,
        h_align: int,
        v_align: int,
    ) -> ctypes.c_void_p:
        key = (family_name, round(size_px, 1), bold, italic, h_align, v_align)
        cached = self._formats.get(key)
        if cached is not None:
            return cached

        fmt = ctypes.c_void_p()
        # IDWriteFactory::CreateTextFormat (vtable 15)
        hr = _com_call(
            self._dw_factory,
            15,
            ctypes.c_long,
            [
                wintypes.LPCWSTR,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.c_float,
                wintypes.LPCWSTR,
                ctypes.POINTER(ctypes.c_void_p),
            ],
            family_name,
            None,
            _DWRITE_FONT_WEIGHT_BOLD if bold else _DWRITE_FONT_WEIGHT_REGULAR,
            _DWRITE_FONT_STYLE_ITALIC if italic else _DWRITE_FONT_STYLE_NORMAL,
            _DWRITE_FONT_STRETCH_NORMAL,
            float(size_px),
            'zh-cn',
            ctypes.byref(fmt),
        )
        if hr != 0 or not fmt.value:
            raise RuntimeError(f'CreateTextFormat({family_name}) 失败: {hr:#x}')

        # IDWriteTextFormat: SetTextAlignment(3), SetParagraphAlignment(4), SetWordWrapping(5)
        _com_call(fmt, 3, ctypes.c_long, [ctypes.c_uint32], _H_ALIGN_MAP.get(h_align, 0))
        _com_call(fmt, 4, ctypes.c_long, [ctypes.c_uint32], _V_ALIGN_MAP.get(v_align, 0))
        _com_call(fmt, 5, ctypes.c_long, [ctypes.c_uint32], _DWRITE_WORD_WRAPPING_NO_WRAP)
        self._formats[key] = fmt
        return fmt

    def _get_brush(self, color_argb: int) -> ctypes.c_void_p:
        cached = self._brushes.get(color_argb)
        if cached is not None:
            return cached
        a = ((color_argb >> 24) & 0xFF) / 255.0
        r = ((color_argb >> 16) & 0xFF) / 255.0
        g = ((color_argb >> 8) & 0xFF) / 255.0
        b = (color_argb & 0xFF) / 255.0
        color = _D2D1_COLOR_F(r, g, b, a)
        br = ctypes.c_void_p()
        # ID2D1RenderTarget::CreateSolidColorBrush (vtable 8)
        hr = _com_call(
            self._dc_target,
            8,
            ctypes.c_long,
            [ctypes.POINTER(_D2D1_COLOR_F), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.byref(color),
            None,
            ctypes.byref(br),
        )
        if hr != 0 or not br.value:
            raise RuntimeError(f'CreateSolidColorBrush 失败: {hr:#x}')
        self._brushes[color_argb] = br
        return br

    def measure_text(
        self,
        text: str,
        family_name: str,
        size_px: float,
        *,
        bold: bool = False,
        italic: bool = False,
    ) -> float:
        if not text:
            return 0.0
        fmt = self._get_format(family_name, size_px, bold, italic, 0, 0)
        layout = ctypes.c_void_p()
        # IDWriteFactory::CreateTextLayout (vtable 18)
        hr = _com_call(
            self._dw_factory,
            18,
            ctypes.c_long,
            [
                wintypes.LPCWSTR,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_float,
                ctypes.c_float,
                ctypes.POINTER(ctypes.c_void_p),
            ],
            text,
            len(text),
            fmt,
            10000.0,
            400.0,
            ctypes.byref(layout),
        )
        if hr != 0 or not layout.value:
            return 0.0
        try:
            metrics = _DWRITE_TEXT_METRICS()
            # IDWriteTextLayout::GetMetrics (vtable 60)
            hr_m = _com_call(
                layout,
                60,
                ctypes.c_long,
                [ctypes.POINTER(_DWRITE_TEXT_METRICS)],
                ctypes.byref(metrics),
            )
            return float(metrics.widthIncludingTrailingWhitespace) if hr_m == 0 else 0.0
        finally:
            _com_release(layout)

    def render_batch(
        self,
        hdc: int,
        pixel_width: int,
        pixel_height: int,
        items: list[QueuedTextDraw],
    ) -> bool:
        """将当前帧的全部文本项一次合批绘制到已包含 GDI+ 图形的 32bpp DIB DC 上。"""
        if not hdc or not items:
            return True
        rc = wintypes.RECT(0, 0, pixel_width, pixel_height)
        # ID2D1DCRenderTarget::BindDC (vtable 57)
        hr = _com_call(
            self._dc_target,
            57,
            ctypes.c_long,
            [wintypes.HDC, ctypes.POINTER(wintypes.RECT)],
            wintypes.HDC(hdc),
            ctypes.byref(rc),
        )
        if hr != 0:
            return False

        # BeginDraw (48) -> DrawText (27) * N -> EndDraw (49)
        _com_call(self._dc_target, 48, None, [])
        try:
            for item in items:
                fmt = self._get_format(
                    item.family_name,
                    item.size_px,
                    item.bold,
                    item.italic,
                    item.h_align,
                    item.v_align,
                )
                br = self._get_brush(item.color_argb)
                rect = _D2D1_RECT_F(
                    item.x,
                    item.y,
                    item.x + max(1.0, item.w),
                    item.y + max(1.0, item.h),
                )
                _com_call(
                    self._dc_target,
                    27,
                    None,
                    [
                        wintypes.LPCWSTR,
                        ctypes.c_uint32,
                        ctypes.c_void_p,
                        ctypes.POINTER(_D2D1_RECT_F),
                        ctypes.c_void_p,
                        ctypes.c_uint32,
                        ctypes.c_uint32,
                    ],
                    item.text,
                    len(item.text),
                    fmt,
                    ctypes.byref(rect),
                    br,
                    _D2D1_DRAW_TEXT_OPTIONS_CLIP,
                    0,
                )
        finally:
            t1, t2 = ctypes.c_uint64(), ctypes.c_uint64()
            hr_end = _com_call(
                self._dc_target,
                49,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64)],
                ctypes.byref(t1),
                ctypes.byref(t2),
            )
        return hr_end == 0
