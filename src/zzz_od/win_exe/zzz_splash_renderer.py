"""绝区零加载窗皮肤：圆角卡片、径向光晕、英文水印、居中图标与底部进度条。

只用 ``SplashCanvas`` 的跨平台指令，不碰任何 Win32 调用，换渲染后端不影响视觉。
深浅两套色板在窗口创建时按系统主题定一次。
"""

from __future__ import annotations

import os

from one_dragon.launcher.splash.canvas import Align, SplashCanvas, argb
from one_dragon.launcher.splash.models import ButtonHitBox, SplashSnapshot

_CARD_W = 520
_CARD_H = 300
_SHADOW = 16
_RADIUS = 12.0

_WATERMARK = 'ONE DRAGON'
_BRAND = '绝区零 一条龙'
_FONT = 'Microsoft YaHei UI'

# 色板：key 与网页版 CSS 变量一一对应
_DARK: dict[str, int] = {
    'bg': argb(255, 0x0E, 0x0E, 0x11),
    'bg_top': argb(255, 0x17, 0x13, 0x1B),
    'muted': argb(255, 0x91, 0x8D, 0x9B),
    'fg': argb(255, 0xED, 0xED, 0xF2),
    'warm': argb(51, 0xFF, 0x79, 0x6F),
    'soft': argb(26, 0xFF, 0xAE, 0x78),
    'cool': argb(41, 0x7E, 0x60, 0xC4),
    'watermark': argb(16, 0xFF, 0xFF, 0xFF),
    'accent': argb(255, 0xFF, 0x79, 0x6F),
    'accent_2': argb(255, 0xFF, 0xC0, 0x6B),
    'track': argb(23, 0xFF, 0xFF, 0xFF),
    'edge': argb(18, 0xFF, 0xFF, 0xFF),
}

_LIGHT: dict[str, int] = {
    'bg': argb(255, 0xF7, 0xF6, 0xFA),
    'bg_top': argb(255, 0xFF, 0xFF, 0xFF),
    'muted': argb(255, 0x78, 0x74, 0x7F),
    'fg': argb(255, 0x1B, 0x1B, 0x21),
    'warm': argb(16, 0xE8, 0x56, 0x4A),
    'soft': argb(18, 0x8C, 0x9A, 0xB8),
    'cool': argb(14, 0x7E, 0x60, 0xC4),
    'watermark': argb(8, 0x00, 0x00, 0x00),
    'accent': argb(255, 0xE8, 0x56, 0x4A),
    'accent_2': argb(255, 0xED, 0x9A, 0x3C),
    'track': argb(26, 0x00, 0x00, 0x00),
    'edge': argb(18, 0x00, 0x00, 0x00),
}


def _fade(color: int) -> int:
    """同色但全透明，用于把光晕边缘收干净。"""
    return color & 0x00FFFFFF


def _is_light_theme() -> bool:
    """系统是否使用浅色主题，读不到时按深色处理。"""
    try:
        import winreg

        key_path = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, 'AppsUseLightTheme')
            return bool(value)
    except Exception:
        return False


def _logo_path() -> str | None:
    """居中显示的图标文件路径，找不到时返回 None。"""
    try:
        from one_dragon.utils import os_utils

        path = os_utils.get_resource_path('assets', 'ui', 'logo.ico')
        return path if os.path.isfile(path) else None
    except Exception:
        return None


class ZzzSplashRenderer:
    """绝区零加载窗皮肤（纯跨平台 ``SplashCanvas`` 指令，不依赖操作系统后端）。"""

    def __init__(self) -> None:
        self._palette = _LIGHT if _is_light_theme() else _DARK
        self._logo = _logo_path()
        self._hitboxes: list[ButtonHitBox] = []

    @property
    def shadow_margin(self) -> int:
        return _SHADOW

    @property
    def expanded_log_rows(self) -> int:
        # 这版皮肤不展示日志列表，滚动与展开都不占行
        return 0

    def canvas_size(self, expanded: bool) -> tuple[int, int]:
        del expanded
        return _CARD_W + _SHADOW * 2, _CARD_H + _SHADOW * 2

    def hit_test(self, lx: float, ly: float) -> str | None:
        for box in self._hitboxes:
            if box.contains(lx, ly):
                return box.action
        return None

    # ---- 底板：阴影 + 卡片底色，按尺寸缓存，每帧只重绘前景 ----

    def paint_backdrop(
        self,
        canvas: SplashCanvas,
        *,
        expanded: bool,
        is_error: bool,
        dpi_scale: float,
    ) -> None:
        del expanded
        s = dpi_scale
        ox = oy = _SHADOW * s
        cw, ch = _CARD_W * s, _CARD_H * s
        radius = _RADIUS * s
        palette = self._palette

        for grow, alpha in ((6.0, 10), (3.0, 14), (1.0, 18)):
            canvas.fill_rounded_rect(
                ox - grow * s, oy - grow * s + 2.0 * s,
                cw + grow * 2 * s, ch + grow * 2 * s,
                radius + grow * s, argb(alpha, 0, 0, 0),
            )

        canvas.save()
        canvas.clip_rounded_rect(ox, oy, cw, ch, radius)
        canvas.fill_linear_gradient_rect(
            ox, oy, cw, ch,
            ox, oy, ox + cw * 0.45, oy + ch,
            palette['bg_top'], palette['bg'],
        )
        self._glow(canvas, ox, oy, cw, ch, 0.84, 0.06, palette['warm'])
        self._glow(canvas, ox, oy, cw, ch, 0.10, 0.96, palette['cool'])
        self._glow(canvas, ox, oy, cw, ch, 0.46, 0.44, palette['soft'])
        canvas.restore()

        canvas.stroke_rounded_rect(ox, oy, cw, ch, radius, palette['edge'], 1.0 * s)

    def _glow(
        self,
        canvas: SplashCanvas,
        ox: float,
        oy: float,
        cw: float,
        ch: float,
        cx_ratio: float,
        cy_ratio: float,
        color: int,
    ) -> None:
        """一团边缘渐隐的径向光晕，位置按卡片宽高比例给。"""
        radius = cw * 0.62
        cx = ox + cw * cx_ratio
        cy = oy + ch * cy_ratio
        canvas.fill_radial_ellipse(
            cx - radius, cy - radius, radius * 2, radius * 2,
            [(0.0, color), (0.62, _fade(color))],
            center=(cx, cy),
        )

    # ---- 前景：水印、图标、品牌名、进度条、失败态 ----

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
        ox = oy = _SHADOW * s
        cw, ch = _CARD_W * s, _CARD_H * s
        palette = self._palette
        self._hitboxes = []

        canvas.draw_text(
            _WATERMARK, _FONT, 40 * s, palette['watermark'],
            ox + 13 * s, oy + 6 * s, cw, 48 * s, bold=True,
        )

        # 角落标注构建形态与版本；mode_tag 已由 controller 拼成「源码 · v0.0.0」
        canvas.draw_text(
            snapshot.mode_tag, _FONT, 12 * s, palette['muted'],
            ox + cw - 148 * s, oy + 12 * s, 128 * s, 16 * s,
            h_align=Align.FAR, v_align=Align.CENTER,
        )

        if snapshot.is_error:
            self._paint_error(canvas, snapshot, ox, oy, cw, ch, s, hovered_action)
            return

        if self._logo is not None:
            size = 74 * s
            canvas.draw_image(self._logo, ox + cw / 2 - size / 2, oy + 96 * s, size, size)

        canvas.draw_text(
            _BRAND, _FONT, 14 * s, palette['muted'],
            ox, oy + 183 * s, cw, 20 * s, h_align=Align.CENTER,
        )

        left = ox + 38 * s
        line_w = cw - 76 * s
        bar_y = oy + (_CARD_H - 28) * s
        canvas.draw_text(
            snapshot.stage_title or '正在准备', _FONT, 14 * s, palette['muted'],
            left, bar_y - 26 * s, line_w, 18 * s,
        )
        percent = round(max(0.0, min(100.0, snapshot.progress)))
        canvas.draw_text(
            f'{percent}%', _FONT, 12 * s, palette['muted'],
            left, bar_y - 26 * s, line_w, 18 * s, h_align=Align.FAR,
        )

        canvas.fill_rounded_rect(left, bar_y, line_w, 2 * s, 1.0 * s, palette['track'])
        fill_w = line_w * percent / 100.0
        if fill_w > 0:
            canvas.fill_linear_gradient_rect(
                left, bar_y, fill_w, 2 * s,
                left, bar_y, left + fill_w, bar_y,
                palette['accent'], palette['accent_2'],
            )

    def _paint_error(
        self,
        canvas: SplashCanvas,
        snapshot: SplashSnapshot,
        ox: float,
        oy: float,
        cw: float,
        ch: float,
        s: float,
        hovered_action: str | None,
    ) -> None:
        """失败提示画在卡片上，等用户点关闭。"""
        palette = self._palette
        canvas.draw_text(
            snapshot.error_title or '启动没有完成', _FONT, 14 * s, palette['accent'],
            ox, oy + 96 * s, cw, 24 * s, bold=True, h_align=Align.CENTER,
        )
        # 错误详情由 controller 追加进日志，这里取最后一条；取不到再退回阶段文案
        detail = snapshot.logs[-1].compact_text if snapshot.logs else ''
        if not detail:
            detail = snapshot.stage_detail or snapshot.stage_title or ''
        lines = self._wrap_text(canvas, detail, 14 * s, cw - 92 * s, 3)
        for index, line in enumerate(lines):
            canvas.draw_text(
                line, _FONT, 14 * s, palette['muted'],
                ox + 46 * s, oy + (128 + index * 24) * s, cw - 92 * s, 24 * s,
                h_align=Align.CENTER,
            )

        # 失败时窗口内不展示日志，只留一扇门：直接打开日志文件
        btn_w, btn_h, gap = 96.0, 34.0, 12.0
        btn_y = 200.0
        open_x = _CARD_W / 2 - btn_w - gap / 2
        close_x = _CARD_W / 2 + gap / 2
        self._draw_button(canvas, 'open_log', '打开日志', ox, oy, open_x, btn_y, btn_w, btn_h, s, hovered_action)
        self._draw_button(canvas, 'close', '关闭', ox, oy, close_x, btn_y, btn_w, btn_h, s, hovered_action)

    def _draw_button(
        self,
        canvas: SplashCanvas,
        action: str,
        label: str,
        ox: float,
        oy: float,
        lx: float,
        ly: float,
        lw: float,
        lh: float,
        s: float,
        hovered_action: str | None,
    ) -> None:
        """画一个胶囊按钮并登记命中区；动作名由 controller 认领。"""
        palette = self._palette
        hovered = hovered_action == action
        canvas.fill_rounded_rect(
            ox + lx * s, oy + ly * s, lw * s, lh * s, 6.0 * s,
            palette['track'] if hovered else _fade(palette['track']),
        )
        canvas.stroke_rounded_rect(
            ox + lx * s, oy + ly * s, lw * s, lh * s, 6.0 * s,
            palette['edge'], 1.0 * s,
        )
        canvas.draw_text(
            label, _FONT, 14 * s, palette['fg'],
            ox + lx * s, oy + ly * s, lw * s, lh * s,
            h_align=Align.CENTER, v_align=Align.CENTER,
        )
        self._hitboxes.append(ButtonHitBox(action=action, x=lx, y=ly, w=lw, h=lh))

    def _wrap_text(
        self,
        canvas: SplashCanvas,
        text: str,
        size_px: float,
        max_width: float,
        max_lines: int,
    ) -> list[str]:
        """按实际字宽把错误信息折成有限行，超出部分丢弃。"""
        lines: list[str] = []
        current = ''
        for char in text:
            candidate = current + char
            if current and canvas.measure_text(candidate, _FONT, size_px) > max_width:
                lines.append(current)
                if len(lines) >= max_lines:
                    return lines
                current = char
            else:
                current = candidate
        if current and len(lines) < max_lines:
            lines.append(current)
        return lines
