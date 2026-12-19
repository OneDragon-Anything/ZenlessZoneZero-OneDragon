from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from one_dragon.launcher.splash.canvas import Align, SplashCanvas, argb, hex_argb
from one_dragon.launcher.splash.models import (
    ButtonHitBox,
    SplashLogLevel,
    SplashSnapshot,
)
from one_dragon.launcher.splash.output_hub import smart_elide_text


class SplashRenderer(Protocol):
    """跨平台加载窗皮肤协议：业务项目实现本协议即可替换视觉风格。

    渲染器仅向 ``SplashCanvas`` 发出平台无关的 2D 指令；底板由平台后端按
    ``(size, dpi_scale, is_error)`` 缓存，每帧仅重绘前景。
    """

    @property
    def shadow_margin(self) -> int: ...

    @property
    def expanded_log_rows(self) -> int: ...

    def canvas_size(self, expanded: bool) -> tuple[int, int]:
        """返回逻辑像素画布尺寸（含阴影边距）。"""
        ...

    def paint_backdrop(
        self,
        canvas: SplashCanvas,
        *,
        expanded: bool,
        is_error: bool,
        dpi_scale: float,
    ) -> None: ...

    def paint_foreground(
        self,
        canvas: SplashCanvas,
        snapshot: SplashSnapshot,
        *,
        dpi_scale: float,
        elapsed_sec: float,
        hovered_action: str | None = None,
    ) -> None: ...

    def hit_test(self, lx: float, ly: float) -> str | None:
        """命中测试（卡片逻辑坐标，不含阴影边距）。"""
        ...


SplashRendererFactory = Callable[[], SplashRenderer]

_LEVEL_COLORS: dict[SplashLogLevel, str] = {
    SplashLogLevel.DEBUG: '#8c8c8c',
    SplashLogLevel.INFO: '#4fc3f7',
    SplashLogLevel.PASS: '#81c784',
    SplashLogLevel.WARNING: '#ffd54f',
    SplashLogLevel.ERROR: '#ef5350',
}


class DefaultSplashRenderer:
    """框架内置的通用深色启动加载窗皮肤（无具体游戏视觉元素，兼作业务皮肤加载失败时的兜底）。"""

    _CARD_W = 620
    _CARD_H_COMPACT = 294
    _CARD_H_EXPANDED = 504
    _SHADOW = 16
    _EXPANDED_ROWS = 10

    def __init__(self) -> None:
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

    def paint_backdrop(
        self,
        canvas: SplashCanvas,
        *,
        expanded: bool,
        is_error: bool,
        dpi_scale: float,
    ) -> None:
        s = dpi_scale
        ox = oy = self._SHADOW * s
        card_h = self._CARD_H_EXPANDED if expanded else self._CARD_H_COMPACT
        canvas.fill_rounded_rect(ox, oy, self._CARD_W * s, card_h * s, 10.0 * s, hex_argb('#14161a'))
        canvas.stroke_rounded_rect(
            ox, oy, self._CARD_W * s, card_h * s, 10.0 * s,
            hex_argb('#d32f2f' if is_error else '#32363e'), 1.5 * s,
        )

    def paint_foreground(
        self,
        canvas: SplashCanvas,
        snapshot: SplashSnapshot,
        *,
        dpi_scale: float,
        elapsed_sec: float,
        hovered_action: str | None = None,
    ) -> None:
        del elapsed_sec
        s = dpi_scale
        ox = oy = self._SHADOW * s
        show_expanded = snapshot.expanded or snapshot.is_error
        card_h = self._CARD_H_EXPANDED if show_expanded else self._CARD_H_COMPACT
        accent = '#ef5350' if snapshot.is_error else '#4fc3f7'
        self._hitboxes = []

        canvas.draw_text(
            f'{snapshot.title}  ({snapshot.mode_tag})', 'Microsoft YaHei', 17.5 * s, hex_argb('#ffffff'),
            ox + 20 * s, oy + 16 * s, 390 * s, 28 * s, bold=True, v_align=Align.CENTER,
        )

        cursor_x = self._CARD_W - 16.0
        if snapshot.is_error:
            cursor_x -= 26.0
            self._draw_btn(canvas, 'close', '×', cursor_x, 16, 26, 26, s, hovered_action == 'close')
            cursor_x -= 8.0
        if snapshot.can_toggle_console:
            cmd_label = '隐藏CMD' if snapshot.console_visible else 'CMD'
            cmd_w = 68.0 if snapshot.console_visible else 50.0
            cursor_x -= cmd_w
            self._draw_btn(
                canvas, 'toggle_cmd', cmd_label, cursor_x, 16, cmd_w, 26, s, hovered_action == 'toggle_cmd'
            )

        title = snapshot.error_title if (snapshot.is_error and snapshot.error_title) else snapshot.stage_title
        canvas.draw_text(
            title, 'Microsoft YaHei', 16.5 * s, hex_argb('#ffffff'),
            ox + 20 * s, oy + 64 * s, 470 * s, 26 * s, bold=True, v_align=Align.CENTER,
        )
        pct_str = 'ERR' if snapshot.is_error else f'{round(max(0.0, min(100.0, snapshot.progress)))}%'
        canvas.draw_text(
            pct_str, 'Consolas', 17.0 * s, hex_argb(accent),
            ox + 500 * s, oy + 64 * s, 100 * s, 26 * s,
            bold=True, h_align=Align.FAR, v_align=Align.CENTER,
        )

        bar_x, bar_y, bar_w, bar_h = ox + 20 * s, oy + 104 * s, (self._CARD_W - 40) * s, 10 * s
        canvas.fill_rounded_rect(bar_x, bar_y, bar_w, bar_h, 5 * s, hex_argb('#262a33'))
        fill_w = bar_w * max(0.0, min(100.0, snapshot.progress)) / 100.0
        if fill_w > 0:
            canvas.fill_rounded_rect(bar_x, bar_y, max(bar_h, fill_w), bar_h, 5 * s, hex_argb(accent))

        canvas.draw_text(
            f'CONSOLE · {len(snapshot.logs)} 行' if snapshot.logs else 'CONSOLE',
            'Consolas', 12.5 * s, hex_argb(accent),
            ox + 20 * s, oy + 124 * s, 220 * s, 22 * s, bold=True, v_align=Align.CENTER,
        )
        if not snapshot.is_error:
            self._draw_btn(
                canvas, 'toggle_log', '收起 ▴' if show_expanded else '展开 ▾',
                self._CARD_W - 86, 123, 66, 24, s, hovered_action == 'toggle_log',
            )

        rows = self._EXPANDED_ROWS if show_expanded else 2
        entries = snapshot.logs
        scroll = max(0, min(snapshot.scroll_offset, max(0, len(entries) - rows))) if show_expanded else 0
        end_i = len(entries) - scroll
        vis = entries[max(0, end_i - rows) : end_i]

        list_y = oy + 154 * s
        text_budget = (self._CARD_W - 56) * s
        for i, entry in enumerate(vis):
            ry = list_y + i * 24 * s
            canvas.fill_rect(
                ox + 20 * s, ry + 4.5 * s, 4 * s, 15 * s,
                hex_argb(_LEVEL_COLORS.get(entry.level, '#4fc3f7')),
            )
            elided = smart_elide_text(
                entry.compact_text, text_budget,
                lambda txt: canvas.measure_text(txt, 'Consolas', 14.5 * s, bold=True),
            )
            canvas.draw_text(
                elided, 'Consolas', 14.5 * s, hex_argb('#e8e8e8'),
                ox + 32 * s, ry, text_budget, 24 * s, bold=True, v_align=Align.CENTER,
            )

        if show_expanded:
            fy = card_h - 44
            self._draw_btn(canvas, 'copy_log', '复制日志', self._CARD_W - 260, fy, 78, 28, s, hovered_action == 'copy_log')
            self._draw_btn(canvas, 'open_log', '打开日志', self._CARD_W - 172, fy, 78, 28, s, hovered_action == 'open_log')
            if snapshot.is_error:
                self._draw_btn(canvas, 'close', '关闭', self._CARD_W - 84, fy, 64, 28, s, hovered_action == 'close')

    def _draw_btn(
        self,
        canvas: SplashCanvas,
        action: str,
        label: str,
        lx: float,
        ly: float,
        lw: float,
        lh: float,
        s: float,
        hovered: bool,
    ) -> None:
        ox = oy = self._SHADOW * s
        canvas.fill_rounded_rect(
            ox + lx * s, oy + ly * s, lw * s, lh * s, 4 * s,
            hex_argb('#2f3542') if hovered else argb(180, 32, 36, 44),
        )
        canvas.draw_text(
            label, 'Microsoft YaHei', 13.0 * s, hex_argb('#ffffff'),
            ox + lx * s, oy + ly * s, lw * s, lh * s,
            bold=True, h_align=Align.CENTER, v_align=Align.CENTER,
        )
        self._hitboxes.append(ButtonHitBox(action=action, x=lx, y=ly, w=lw, h=lh))
