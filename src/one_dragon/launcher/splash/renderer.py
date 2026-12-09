from __future__ import annotations

import ctypes
from collections.abc import Callable
from typing import Protocol

from one_dragon.launcher.splash.gdiplus import (
    FONT_STYLE_BOLD,
    PIXEL_FORMAT_32BPP_PARGB,
    STRING_ALIGNMENT_CENTER,
    STRING_ALIGNMENT_FAR,
    GdiplusApi,
    argb,
    hex_argb,
)
from one_dragon.launcher.splash.models import (
    ButtonHitBox,
    SplashLogLevel,
    SplashSnapshot,
)
from one_dragon.launcher.splash.output_hub import smart_elide_text


class SplashRenderer(Protocol):
    """加载窗渲染器协议：业务项目实现本协议即可替换完整视觉风格。"""

    @property
    def shadow_margin(self) -> int: ...

    @property
    def expanded_log_rows(self) -> int: ...

    def canvas_size(self, expanded: bool) -> tuple[int, int]:
        """返回逻辑像素画布尺寸（含阴影边距）。"""
        ...

    def render_to_buffer(
        self,
        snapshot: SplashSnapshot,
        pixel_buffer: ctypes.c_void_p,
        pixel_width: int,
        pixel_height: int,
        dpi_scale: float,
        elapsed_sec: float,
        *,
        hovered_action: str | None = None,
        hdc: int = 0,
    ) -> None: ...

    def hit_test(self, lx: float, ly: float) -> str | None:
        """命中测试（卡片逻辑坐标，不含阴影边距）。"""
        ...

    def dispose(self) -> None: ...


SplashRendererFactory = Callable[[GdiplusApi], SplashRenderer]

_LEVEL_COLORS: dict[SplashLogLevel, str] = {
    SplashLogLevel.DEBUG: '#8c8c8c',
    SplashLogLevel.INFO: '#4fc3f7',
    SplashLogLevel.PASS: '#81c784',
    SplashLogLevel.WARNING: '#ffd54f',
    SplashLogLevel.ERROR: '#ef5350',
}


class DefaultSplashRenderer:
    """框架内置的通用深色启动加载窗渲染器（无具体游戏视觉元素）。

    其他复用 OneDragon 框架的项目在不自定义美术皮肤时可直接开箱使用，
    也作为业务渲染器加载失败时的安全兜底。
    """

    _CARD_W = 620
    _CARD_H_COMPACT = 294
    _CARD_H_EXPANDED = 504
    _SHADOW = 16
    _EXPANDED_ROWS = 10

    def __init__(self, api: GdiplusApi) -> None:
        self.api = api
        self._hitboxes: list[ButtonHitBox] = []

    @property
    def shadow_margin(self) -> int:
        return self._SHADOW

    @property
    def expanded_log_rows(self) -> int:
        return self._EXPANDED_ROWS

    def canvas_size(self, expanded: bool) -> tuple[int, int]:
        h = self._CARD_H_EXPANDED if expanded else self._CARD_H_COMPACT
        return self._CARD_W + self._SHADOW * 2, h + self._SHADOW * 2

    def hit_test(self, lx: float, ly: float) -> str | None:
        for box in self._hitboxes:
            if box.contains(lx, ly):
                return box.action
        return None

    def dispose(self) -> None:
        self._hitboxes.clear()

    def render_to_buffer(
        self,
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
        del elapsed_sec
        d = self.api.dll
        bmp = ctypes.c_void_p()
        d.GdipCreateBitmapFromScan0(
            pixel_width,
            pixel_height,
            pixel_width * 4,
            PIXEL_FORMAT_32BPP_PARGB,
            pixel_buffer,
            ctypes.byref(bmp),
        )
        gfx = ctypes.c_void_p()
        d.GdipGetImageGraphicsContext(bmp, ctypes.byref(gfx))
        self.api.begin_text_pass(use_dwrite=bool(hdc))
        try:
            self.api.configure_high_quality(gfx)
            d.GdipGraphicsClear(gfx, 0x00000000)
            s = dpi_scale
            ox = self._SHADOW * s
            oy = self._SHADOW * s
            show_expanded = snapshot.expanded or snapshot.is_error
            card_h = self._CARD_H_EXPANDED if show_expanded else self._CARD_H_COMPACT

            # 简洁深色圆角卡片
            card_path = self.api.rounded_rect_path(ox, oy, self._CARD_W * s, card_h * s, 10.0 * s)
            b_bg = self.api.solid_brush(hex_argb('#14161a'))
            p_bd = self.api.pen(
                hex_argb('#d32f2f' if snapshot.is_error else '#32363e'),
                1.5 * s,
            )
            d.GdipFillPath(gfx, b_bg, card_path)
            d.GdipDrawPath(gfx, p_bd, card_path)
            d.GdipDeleteBrush(b_bg)
            d.GdipDeletePen(p_bd)
            d.GdipDeletePath(card_path)

            self._hitboxes = []
            accent = '#ef5350' if snapshot.is_error else '#4fc3f7'

            # 顶栏标题与模式标签
            self.api.draw_text(
                gfx,
                f'{snapshot.title}  ({snapshot.mode_tag})',
                'Microsoft YaHei',
                17.5 * s,
                hex_argb('#ffffff'),
                ox + 20 * s,
                oy + 16 * s,
                390 * s,
                28 * s,
                style=FONT_STYLE_BOLD,
                v_align=STRING_ALIGNMENT_CENTER,
            )

            # 右上角按钮（顶栏仅保留 CMD 与关闭，日志展开按钮位于日志区右上角）
            cursor_x = self._CARD_W - 16.0
            if snapshot.is_error:
                cursor_x -= 26.0
                self._draw_btn(gfx, 'close', '×', cursor_x, 16, 26, 26, s, hovered_action == 'close')
                cursor_x -= 8.0
            if snapshot.can_toggle_console:
                cmd_label = '隐藏CMD' if snapshot.console_visible else 'CMD'
                cmd_w = 68.0 if snapshot.console_visible else 50.0
                cursor_x -= cmd_w
                self._draw_btn(
                    gfx, 'toggle_cmd', cmd_label, cursor_x, 16, cmd_w, 26, s, hovered_action == 'toggle_cmd'
                )

            # 当前阶段与百分比
            title = snapshot.error_title if (snapshot.is_error and snapshot.error_title) else snapshot.stage_title
            self.api.draw_text(
                gfx,
                title,
                'Microsoft YaHei',
                16.5 * s,
                hex_argb('#ffffff'),
                ox + 20 * s,
                oy + 64 * s,
                470 * s,
                26 * s,
                style=FONT_STYLE_BOLD,
                v_align=STRING_ALIGNMENT_CENTER,
            )
            pct_str = 'ERR' if snapshot.is_error else f'{round(max(0.0, min(100.0, snapshot.progress)))}%'
            self.api.draw_text(
                gfx,
                pct_str,
                'Consolas',
                17.0 * s,
                hex_argb(accent),
                ox + 500 * s,
                oy + 64 * s,
                100 * s,
                26 * s,
                style=FONT_STYLE_BOLD,
                h_align=STRING_ALIGNMENT_FAR,
                v_align=STRING_ALIGNMENT_CENTER,
            )

            # 进度条
            bar_x = ox + 20 * s
            bar_y = oy + 104 * s
            bar_w = (self._CARD_W - 40) * s
            bar_h = 10 * s
            track = self.api.rounded_rect_path(bar_x, bar_y, bar_w, bar_h, 5 * s)
            b_tr = self.api.solid_brush(hex_argb('#262a33'))
            d.GdipFillPath(gfx, b_tr, track)
            d.GdipDeleteBrush(b_tr)
            d.GdipDeletePath(track)
            fill_w = bar_w * max(0.0, min(100.0, snapshot.progress)) / 100.0
            if fill_w > 0:
                fp = self.api.rounded_rect_path(bar_x, bar_y, max(bar_h, fill_w), bar_h, 5 * s)
                b_fl = self.api.solid_brush(hex_argb(accent))
                d.GdipFillPath(gfx, b_fl, fp)
                d.GdipDeleteBrush(b_fl)
                d.GdipDeletePath(fp)

            # 底部命令行日志区（右上角放展开/收起按钮）
            self.api.draw_text(
                gfx,
                f'CONSOLE · {len(snapshot.logs)} 行' if snapshot.logs else 'CONSOLE',
                'Consolas',
                12.5 * s,
                hex_argb(accent),
                ox + 20 * s,
                oy + 124 * s,
                220 * s,
                22 * s,
                style=FONT_STYLE_BOLD,
                v_align=STRING_ALIGNMENT_CENTER,
            )
            if not snapshot.is_error:
                self._draw_btn(
                    gfx,
                    'toggle_log',
                    '收起 ▴' if show_expanded else '展开 ▾',
                    self._CARD_W - 86,
                    123,
                    66,
                    24,
                    s,
                    hovered_action == 'toggle_log',
                )

            rows = self._EXPANDED_ROWS if show_expanded else 2
            entries = snapshot.logs
            max_scroll = max(0, len(entries) - rows)
            scroll = max(0, min(snapshot.scroll_offset, max_scroll)) if show_expanded else 0
            end_i = len(entries) - scroll
            vis = entries[max(0, end_i - rows) : end_i]

            list_y = oy + 154 * s
            text_budget = (self._CARD_W - 56) * s
            log_font = 'Consolas' if self.api.has_dwrite else 'Microsoft YaHei'
            for i, entry in enumerate(vis):
                ry = list_y + i * 24 * s
                b_lv = self.api.solid_brush(hex_argb(_LEVEL_COLORS.get(entry.level, '#4fc3f7')))
                d.GdipFillRectangle(gfx, b_lv, ox + 20 * s, ry + 4.5 * s, 4 * s, 15 * s)
                d.GdipDeleteBrush(b_lv)
                elided = smart_elide_text(
                    entry.compact_text,
                    text_budget,
                    lambda txt: self.api.measure_text(gfx, txt, log_font, 14.5 * s, FONT_STYLE_BOLD),
                )
                self.api.draw_text(
                    gfx,
                    elided,
                    log_font,
                    14.5 * s,
                    hex_argb('#e8e8e8'),
                    ox + 32 * s,
                    ry,
                    text_budget,
                    24 * s,
                    style=FONT_STYLE_BOLD,
                    v_align=STRING_ALIGNMENT_CENTER,
                )

            if show_expanded:
                fy = card_h - 44
                self._draw_btn(gfx, 'copy_log', '复制日志', self._CARD_W - 260, fy, 78, 28, s, hovered_action == 'copy_log')
                self._draw_btn(gfx, 'open_log', '打开日志', self._CARD_W - 172, fy, 78, 28, s, hovered_action == 'open_log')
                if snapshot.is_error:
                    self._draw_btn(gfx, 'close', '关闭', self._CARD_W - 84, fy, 64, 28, s, hovered_action == 'close')
        finally:
            d.GdipDeleteGraphics(gfx)
            d.GdipDisposeImage(bmp)
        if hdc:
            self.api.flush_text_pass(hdc, pixel_width, pixel_height)

    def _draw_btn(
        self,
        gfx: ctypes.c_void_p,
        action: str,
        label: str,
        lx: float,
        ly: float,
        lw: float,
        lh: float,
        s: float,
        hovered: bool,
    ) -> None:
        ox = self._SHADOW * s
        oy = self._SHADOW * s
        p = self.api.rounded_rect_path(ox + lx * s, oy + ly * s, lw * s, lh * s, 4 * s)
        b = self.api.solid_brush(hex_argb('#2f3542') if hovered else argb(180, 32, 36, 44))
        self.api.dll.GdipFillPath(gfx, b, p)
        self.api.dll.GdipDeleteBrush(b)
        self.api.dll.GdipDeletePath(p)
        self.api.draw_text(
            gfx,
            label,
            'Microsoft YaHei',
            13.0 * s,
            hex_argb('#ffffff'),
            ox + lx * s,
            oy + ly * s,
            lw * s,
            lh * s,
            style=FONT_STYLE_BOLD,
            h_align=STRING_ALIGNMENT_CENTER,
            v_align=STRING_ALIGNMENT_CENTER,
        )
        self._hitboxes.append(ButtonHitBox(action=action, x=lx, y=ly, w=lw, h=lh))
