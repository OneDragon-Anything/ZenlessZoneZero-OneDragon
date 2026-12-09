from __future__ import annotations

import math

from one_dragon.launcher.splash.canvas import (
    HAlign,
    SplashCanvas,
    VAlign,
    argb,
    hex_argb,
    lerp_argb,
)
from one_dragon.launcher.splash.models import (
    ButtonHitBox,
    SplashLogLevel,
    SplashSnapshot,
    SplashStageStatus,
)
from one_dragon.launcher.splash.output_hub import smart_elide_text

# 绝区零专属加载窗尺寸与色板（对齐 overlay_hud.qml 与 angel1254mc/zone-ui）
# 尺寸按 1080p/2K/4K 高分屏清晰可读口径标定（2560×1600 @ 150% 下约 1050×516 物理像素）
_CARD_WIDTH = 700
_CARD_HEIGHT_COMPACT = 344
_CARD_HEIGHT_EXPANDED = 582
_SHADOW_MARGIN = 18
_FRAME_INSET = 8.0
_TITLE_BAR_HEIGHT = 42
_LOG_SECTION_Y = 236
_COMPACT_LOG_ROWS = 2
_EXPANDED_LOG_ROWS = 10
_LOG_ROW_HEIGHT = 25

# 字体与 overlay_hud.qml 对齐：zhFont = Microsoft YaHei，monoFont = Consolas，全粗体
_ZH_FONT = 'Microsoft YaHei'
_MONO_FONT = 'Consolas'

_RGB_LIME = (147, 186, 0)     # #93BA00
_RGB_YELLOW = (252, 220, 0)   # #FCDC00
_HEX_YELLOW = '#ffd400'
_HEX_CYAN = '#00e5ff'
_HEX_DANGER = '#c01e03'
_HEX_DANGER_BRIGHT = '#ff4b3a'
_HEX_PASS = '#93ba00'

_LOG_LEVEL_COLORS: dict[SplashLogLevel, str] = {
    SplashLogLevel.DEBUG: '#8c8c8c',
    SplashLogLevel.INFO: '#00e5ff',
    SplashLogLevel.PASS: '#93ba00',
    SplashLogLevel.WARNING: '#ffd400',
    SplashLogLevel.ERROR: '#ff4b3a',
}


def _zzz_accent_phase(elapsed_sec: float) -> float:
    """zone-ui 1500ms 正弦往返脉冲时钟。"""
    return 0.5 - 0.5 * math.cos(2.0 * math.pi * ((elapsed_sec + 0.3) / 1.5))


class ZzzSplashRenderer:
    """绝区零专属加载窗皮肤（纯跨平台 2D 指令实现，不绑定任何操作系统后端）。"""

    def __init__(self) -> None:
        self._hitboxes: list[ButtonHitBox] = []

    @property
    def shadow_margin(self) -> int:
        return _SHADOW_MARGIN

    @property
    def expanded_log_rows(self) -> int:
        return _EXPANDED_LOG_ROWS

    def canvas_size(self, expanded: bool) -> tuple[int, int]:
        card_h = _CARD_HEIGHT_EXPANDED if expanded else _CARD_HEIGHT_COMPACT
        return _CARD_WIDTH + _SHADOW_MARGIN * 2, card_h + _SHADOW_MARGIN * 2

    def hit_test(self, lx: float, ly: float) -> str | None:
        for box in self._hitboxes:
            if box.contains(lx, ly):
                return box.action
        return None

    # ------------------------------------------------------------------
    # 静态底板（由平台后端缓存：柔边阴影 + 工业受光环 + 39.8° 斜纹 + 菱形点阵 + 水印）
    # ------------------------------------------------------------------
    def paint_backdrop(
        self,
        canvas: SplashCanvas,
        *,
        expanded: bool,
        is_error: bool,
        dpi_scale: float,
    ) -> None:
        card_h = _CARD_HEIGHT_EXPANDED if expanded else _CARD_HEIGHT_COMPACT
        self._paint_shadow(canvas, card_h, dpi_scale, is_error)
        self._paint_panel_shell(canvas, card_h, dpi_scale, is_error)

    def _paint_shadow(self, canvas: SplashCanvas, card_h: int, s: float, is_error: bool) -> None:
        ox = _SHADOW_MARGIN * s
        oy = _SHADOW_MARGIN * s
        shadow_rgb = (110, 14, 6) if is_error else (0, 0, 0)
        steps = 12
        for step in range(steps, 0, -1):
            expand = step * 1.25 * s
            t = 1.0 - (step - 1) / steps
            alpha = max(2, int(2 + 18 * (t * t)))
            canvas.fill_rounded_rect(
                ox - expand,
                oy - expand + 3.0 * s,
                _CARD_WIDTH * s + expand * 2,
                card_h * s + expand * 2,
                (16.0 + step * 0.65) * s,
                argb(alpha, *shadow_rgb),
            )

    def _paint_panel_shell(
        self,
        canvas: SplashCanvas,
        card_h: int,
        s: float,
        is_error: bool,
    ) -> None:
        ox = _SHADOW_MARGIN * s
        oy = _SHADOW_MARGIN * s
        w = _CARD_WIDTH * s
        h = card_h * s

        # 3px 黑 keyline + 1px 左上受光亮边 + 4px 工业描边环
        canvas.fill_rounded_rect(ox, oy, w, h, 16.0 * s, hex_argb('#000000'))
        canvas.fill_rounded_rect(
            ox + 3 * s,
            oy + 3 * s,
            w - 6 * s,
            h - 6 * s,
            13.0 * s,
            hex_argb(_HEX_DANGER if is_error else '#474747'),
        )
        canvas.fill_rounded_rect(
            ox + 4 * s,
            oy + 4 * s,
            w - 7 * s,
            h - 7 * s,
            12.5 * s,
            hex_argb('#5a1710' if is_error else '#333333'),
        )

        inset = _FRAME_INSET * s
        ix, iy = ox + inset, oy + inset
        iw, ih = w - inset * 2, h - inset * 2

        canvas.save()
        canvas.clip_rounded_rect(ix, iy, iw, ih, 9.0 * s)

        canvas.fill_linear_gradient_rect(
            ix, iy, iw, ih, ix, iy, ix, iy + ih, hex_argb('#1d1d1d'), hex_argb('#090909')
        )

        # 39.8° 连续斜纹
        dx_span = ih * math.tan(math.radians(39.8))
        hatch_color = argb(11, 255, 255, 255)
        x_cur = ix - dx_span
        while x_cur < ix + iw + dx_span:
            canvas.draw_line(x_cur, iy + ih, x_cur + dx_span, iy, hatch_color, 2.5 * s)
            x_cur += 12.5 * s

        # 菱形点阵
        dot_color = argb(10, 255, 255, 255)
        step = 11.5 * s
        row_idx = 0
        y_dot = iy + (_TITLE_BAR_HEIGHT + 6.0) * s
        y_limit = oy + (_LOG_SECTION_Y - 2.0) * s
        while y_dot < y_limit:
            x_dot = ix + 7.0 * s + ((step / 2.0) if (row_idx % 2 == 1) else 0.0)
            while x_dot < ix + iw - 5.0 * s:
                canvas.fill_ellipse(x_dot, y_dot, 1.7 * s, 1.7 * s, dot_color)
                x_dot += step
            y_dot += step * 0.85
            row_idx += 1

        # 右上角倾斜水印
        canvas.save()
        canvas.translate(ox + 422.0 * s, oy + 68.0 * s)
        canvas.rotate(-12.0)
        canvas.draw_text(
            'ONE DRAGON',
            'Segoe UI',
            48.0 * s,
            argb(11, 255, 255, 255),
            0.0,
            0.0,
            400.0 * s,
            72.0 * s,
            bold=True,
            italic=True,
            transformed=True,
        )
        canvas.restore()

        # 底部终端暗黑底板
        log_y = oy + _LOG_SECTION_Y * s
        canvas.fill_rect(ix, log_y, iw, (iy + ih) - log_y, hex_argb('#080808'))
        canvas.draw_line(ix, log_y, ix + iw, log_y, hex_argb('#282828'), 2.0 * s)

        canvas.restore()

    # ------------------------------------------------------------------
    # 动态前景
    # ------------------------------------------------------------------
    def paint_foreground(
        self,
        canvas: SplashCanvas,
        snapshot: SplashSnapshot,
        *,
        dpi_scale: float,
        elapsed_sec: float,
        hovered_action: str | None = None,
    ) -> None:
        show_expanded = snapshot.expanded or snapshot.is_error
        card_h = _CARD_HEIGHT_EXPANDED if show_expanded else _CARD_HEIGHT_COMPACT
        self._hitboxes = []
        self._draw_title_bar(canvas, snapshot, dpi_scale, hovered_action)
        self._draw_hero(canvas, snapshot, dpi_scale, elapsed_sec)
        self._draw_step_pips(canvas, snapshot, dpi_scale, elapsed_sec)
        self._draw_progress_bar(canvas, snapshot, dpi_scale, elapsed_sec)
        self._draw_console(canvas, snapshot, card_h, dpi_scale, hovered_action, elapsed_sec)

    # ------------------------------------------------------------------
    # 顶栏标题条
    # ------------------------------------------------------------------
    def _draw_title_bar(
        self,
        canvas: SplashCanvas,
        snap: SplashSnapshot,
        s: float,
        hovered_action: str | None,
    ) -> None:
        ox, oy = _SHADOW_MARGIN * s, _SHADOW_MARGIN * s
        inset = _FRAME_INSET * s
        bar_w = (_CARD_WIDTH - _FRAME_INSET * 2) * s
        bar_h = _TITLE_BAR_HEIGHT * s

        canvas.fill_rounded_rect(
            ox + inset,
            oy + inset,
            bar_w,
            bar_h,
            9 * s,
            hex_argb(_HEX_DANGER if snap.is_error else _HEX_YELLOW),
            r_tr=9 * s,
            r_br=0.0,
            r_bl=0.0,
        )

        fg_hex = '#ffffff' if snap.is_error else '#0d0d0d'
        title_px = 19.5 * s
        sub_px = 13.5 * s
        chip_px = 13.5 * s

        title_w = canvas.measure_text(snap.title, _ZH_FONT, title_px, bold=True)
        canvas.draw_text(
            snap.title,
            _ZH_FONT,
            title_px,
            hex_argb(fg_hex),
            ox + inset + 15 * s,
            oy + inset,
            title_w + 10 * s,
            bar_h,
            bold=True,
            v_align=VAlign.CENTER,
        )

        sub_x = ox + inset + 15 * s + title_w + 8 * s
        sub_w = canvas.measure_text(snap.subtitle, _MONO_FONT, sub_px, bold=True)
        canvas.draw_text(
            snap.subtitle,
            _MONO_FONT,
            sub_px,
            hex_argb(fg_hex, 190 if snap.is_error else 155),
            sub_x,
            oy + inset + 1.5 * s,
            sub_w + 8 * s,
            bar_h,
            bold=True,
            v_align=VAlign.CENTER,
        )

        chip_x = sub_x + sub_w + 10 * s
        chip_tw = canvas.measure_text(snap.mode_tag, _ZH_FONT, chip_px, bold=True)
        chip_w = chip_tw + 18 * s
        chip_h = 25 * s
        chip_y = oy + inset + (bar_h - chip_h) / 2.0
        canvas.fill_rounded_rect(chip_x, chip_y, chip_w, chip_h, 5 * s, hex_argb('#0d0d0d'))
        canvas.draw_text(
            snap.mode_tag,
            _ZH_FONT,
            chip_px,
            hex_argb('#ff9c8f' if snap.is_error else _HEX_YELLOW),
            chip_x,
            chip_y,
            chip_w,
            chip_h,
            bold=True,
            h_align=HAlign.CENTER,
            v_align=VAlign.CENTER,
        )

        # 右侧按钮（顶栏仅保留 CMD 与异常关闭，日志展开收敛到日志框右上角）
        cursor_lx = _CARD_WIDTH - 18.0
        btn_h = 27.0
        btn_ly = _FRAME_INSET + (_TITLE_BAR_HEIGHT - btn_h) / 2.0

        if snap.is_error:
            cursor_lx -= 28.0
            self._draw_title_button(
                canvas, 'close', '×', cursor_lx, btn_ly, 28.0, btn_h, s, snap.is_error, hovered_action == 'close'
            )
            cursor_lx -= 8.0

        if snap.can_toggle_console:
            cmd_label = '隐藏CMD' if snap.console_visible else 'CMD'
            cmd_lw = max(54.0, canvas.measure_text(cmd_label, _ZH_FONT, 13.5 * s, bold=True) / s + 18.0)
            cursor_lx -= cmd_lw
            self._draw_title_button(
                canvas, 'toggle_cmd', cmd_label, cursor_lx, btn_ly, cmd_lw, btn_h, s, snap.is_error, hovered_action == 'toggle_cmd'
            )

    def _draw_title_button(
        self,
        canvas: SplashCanvas,
        action: str,
        label: str,
        lx: float,
        ly: float,
        lw: float,
        lh: float,
        s: float,
        is_error: bool,
        hovered: bool,
    ) -> None:
        x = (_SHADOW_MARGIN + lx) * s
        y = (_SHADOW_MARGIN + ly) * s
        w, h = lw * s, lh * s
        if hovered:
            fill_c = hex_argb('#0d0d0d')
            border_c = hex_argb('#0d0d0d')
            text_c = hex_argb('#ffffff' if is_error else _HEX_YELLOW)
        elif is_error:
            fill_c = argb(72, 0, 0, 0)
            border_c = argb(120, 255, 255, 255)
            text_c = hex_argb('#ffffff')
        else:
            fill_c = argb(34, 13, 13, 13)
            border_c = argb(104, 13, 13, 13)
            text_c = hex_argb('#0d0d0d')

        canvas.fill_rounded_rect(x, y, w, h, h / 2.0, fill_c)
        canvas.stroke_rounded_rect(x, y, w, h, h / 2.0, border_c, 1.5 * s)
        canvas.draw_text(
            label,
            _ZH_FONT,
            13.5 * s,
            text_c,
            x,
            y,
            w,
            h,
            bold=True,
            h_align=HAlign.CENTER,
            v_align=VAlign.CENTER,
        )
        self._hitboxes.append(ButtonHitBox(action=action, x=lx, y=ly, w=lw, h=lh))

    # ------------------------------------------------------------------
    # Hero：Fairy 矢量徽章 + 灵动岛双色流光胶囊
    # ------------------------------------------------------------------
    def _draw_hero(
        self,
        canvas: SplashCanvas,
        snap: SplashSnapshot,
        s: float,
        elapsed_sec: float,
    ) -> None:
        ox, oy = _SHADOW_MARGIN * s, _SHADOW_MARGIN * s
        self._draw_fairy_badge(canvas, ox + 68.0 * s, oy + 102.0 * s, 36.0 * s, elapsed_sec, snap.is_error)
        self._draw_dynamic_island(canvas, ox + 122.0 * s, oy + 66.0 * s, 550.0 * s, 46.0 * s, s, snap, elapsed_sec)

        meta_px = 13.0 * s
        left_meta = (
            'LAUNCH ABORTED // CHECK CONSOLE LOG BELOW'
            if snap.is_error
            else (snap.stage_detail or f'BOOT SEQUENCE // STAGE {snap.stage_index + 1:02d} OF {max(1, len(snap.stages)):02d}')
        )
        right_meta = 'STATUS: ERROR' if snap.is_error else ('STATUS: READY' if snap.is_done else 'FAIRY LINK: ONLINE')
        right_w = canvas.measure_text(right_meta, _MONO_FONT, meta_px, bold=True) + 6 * s
        left_budget = 550.0 * s - right_w - 16 * s
        left_text = smart_elide_text(
            left_meta,
            left_budget,
            lambda txt: canvas.measure_text(txt, _MONO_FONT, meta_px, bold=True),
        )
        canvas.draw_text(
            left_text,
            _MONO_FONT,
            meta_px,
            hex_argb('#a6a6a6'),
            ox + 128.0 * s,
            oy + 120.0 * s,
            left_budget,
            20.0 * s,
            bold=True,
            v_align=VAlign.CENTER,
        )
        right_color = hex_argb(_HEX_DANGER_BRIGHT if snap.is_error else (_HEX_PASS if snap.is_done else _HEX_CYAN))
        canvas.draw_text(
            right_meta,
            _MONO_FONT,
            meta_px,
            right_color,
            ox + 122.0 * s + 550.0 * s - right_w - 4 * s,
            oy + 120.0 * s,
            right_w,
            20.0 * s,
            bold=True,
            h_align=HAlign.FAR,
            v_align=VAlign.CENTER,
        )

    def _draw_fairy_badge(
        self,
        canvas: SplashCanvas,
        cx: float,
        cy: float,
        radius: float,
        elapsed_sec: float,
        is_error: bool,
    ) -> None:
        """按 assets/ui/fairy_badge/q_badge.svg + triangles.svg 比例矢量绘制 Fairy 徽章。"""
        scale = radius / 130.0

        # 逆时针青色椭圆光晕（8s/圈）
        canvas.save()
        canvas.translate(cx, cy)
        if not is_error:
            canvas.rotate(-(elapsed_sec * 45.0) % 360.0)
        canvas.scale(1.0, 0.72)

        glow_r = radius * 1.52
        glow_rgb = (255, 75, 58) if is_error else (0, 229, 255)
        canvas.fill_radial_ellipse(
            -glow_r,
            -glow_r,
            glow_r * 2,
            glow_r * 2,
            (
                (0.0, argb(230, *glow_rgb)),
                (0.48, argb(115, *glow_rgb)),
                (1.0, argb(0, *glow_rgb)),
            ),
        )
        canvas.restore()

        canvas.save()
        canvas.translate(cx, cy)

        canvas.fill_radial_ellipse(
            -radius,
            -radius,
            radius * 2,
            radius * 2,
            (
                (0.0, hex_argb('#3d63e8')),
                (0.55, hex_argb('#1f41de')),
                (1.0, hex_argb('#16359e')),
            ),
            center=(-radius * 0.16, -radius * 0.2),
        )

        for r_svg, sw_svg, color_hex in (
            (130.0, 6.0, '#ffffff'),
            (91.5, 16.0, '#00126e'),
            (61.0, 35.0, '#c4c2c6'),
            (47.0, 13.0, '#7e8eba'),
            (39.0, 5.0, '#5a7ec0'),
            (30.0, 13.0, '#1e64ba'),
        ):
            r_px = r_svg * scale
            canvas.stroke_ellipse(-r_px, -r_px, r_px * 2, r_px * 2, hex_argb(color_hex), max(1.0, sw_svg * scale))

        core_r = 23.0 * scale
        canvas.fill_ellipse(-core_r, -core_r, core_r * 2, core_r * 2, hex_argb('#082f7b'))

        hl_x, hl_y, hl_r = 44.88 * scale, 33.0 * scale, 22.5 * scale
        canvas.fill_ellipse(hl_x - hl_r, hl_y - hl_r, hl_r * 2, hl_r * 2, argb(205, 196, 198, 208))

        # 顺时针旋转四枚三角（6s/圈）
        canvas.save()
        if not is_error:
            canvas.rotate((elapsed_sec * 60.0) % 360.0)
        tri_pts = (
            (0.0, -122.0 * scale),
            (-32.0 * scale, -88.0 * scale),
            (32.0 * scale, -88.0 * scale),
        )
        tri_color = hex_argb('#00126e')
        for _ in range(4):
            canvas.fill_polygon(tri_pts, tri_color)
            canvas.rotate(90.0)
        canvas.restore()
        canvas.restore()

    def _draw_dynamic_island(
        self,
        canvas: SplashCanvas,
        x: float,
        y: float,
        w: float,
        h: float,
        s: float,
        snap: SplashSnapshot,
        elapsed_sec: float,
    ) -> None:
        canvas.fill_rounded_rect(x, y, w, h, h / 2.0, hex_argb('#070707'))
        canvas.stroke_rounded_rect(x, y, w, h, h / 2.0, hex_argb('#2f2f2f'), 1.5 * s)

        period = 1.6 if snap.is_error else 2.5
        flow_pos = (elapsed_sec / period) % 1.0
        perim = 2.0 * (w - h) + math.pi * h
        arc_frac = (86.0 * s) / perim
        c1 = hex_argb(_HEX_DANGER_BRIGHT if snap.is_error else _HEX_YELLOW)
        c2 = hex_argb(_HEX_YELLOW if snap.is_error else _HEX_CYAN)
        self._stroke_capsule_arc(canvas, x, y, w, h, s, flow_pos, flow_pos + arc_frac, c1)
        self._stroke_capsule_arc(canvas, x, y, w, h, s, flow_pos + 0.5, flow_pos + 0.5 + arc_frac, c2)

        dot_c = hex_argb(_HEX_DANGER_BRIGHT if snap.is_error else (_HEX_PASS if snap.is_done else _HEX_CYAN))
        canvas.fill_ellipse(x + 18 * s, y + (h - 10 * s) / 2.0, 10 * s, 10 * s, dot_c)

        pct_px = 19.5 * s
        pct_text = 'ERR' if snap.is_error else f'{round(max(0.0, min(100.0, snap.progress)))}%'
        pct_w = max(56 * s, canvas.measure_text(pct_text, _MONO_FONT, pct_px, bold=True) + 8 * s)
        canvas.draw_text(
            pct_text,
            _MONO_FONT,
            pct_px,
            hex_argb(_HEX_DANGER_BRIGHT if snap.is_error else _HEX_YELLOW),
            x + w - pct_w - 16 * s,
            y,
            pct_w,
            h,
            bold=True,
            h_align=HAlign.FAR,
            v_align=VAlign.CENTER,
        )

        title_px = 18.5 * s
        title_text = snap.error_title if (snap.is_error and snap.error_title) else snap.stage_title
        title_budget = w - 36 * s - pct_w - 22 * s
        fitted = smart_elide_text(
            title_text,
            title_budget,
            lambda txt: canvas.measure_text(txt, _ZH_FONT, title_px, bold=True),
        )
        canvas.draw_text(
            fitted,
            _ZH_FONT,
            title_px,
            hex_argb('#ffffff'),
            x + 36 * s,
            y,
            title_budget,
            h,
            bold=True,
            v_align=VAlign.CENTER,
        )

    def _stroke_capsule_arc(
        self,
        canvas: SplashCanvas,
        x: float,
        y: float,
        w: float,
        h: float,
        s: float,
        t0: float,
        t1: float,
        color: int,
    ) -> None:
        segs = 28
        pts = [
            (x + px, y + py)
            for i in range(segs + 1)
            for px, py in (self._capsule_point_at(w, h, t0 + (t1 - t0) * i / segs),)
        ]
        canvas.draw_polyline(pts, color, 3.0 * s, round_cap=True)

    @staticmethod
    def _capsule_point_at(w: float, h: float, t: float) -> tuple[float, float]:
        r = h / 2.0
        line_len = w - h
        arc_len = math.pi * r
        d = (t % 1.0) * (2.0 * line_len + 2.0 * arc_len)
        if d < line_len:
            return r + d, 0.5
        d -= line_len
        if d < arc_len:
            a = d / r
            return w - r + r * math.sin(a), r - r * math.cos(a)
        d -= arc_len
        if d < line_len:
            return w - r - d, h - 0.5
        d -= line_len
        a2 = d / r
        return r - r * math.sin(a2), h - r + r * math.cos(a2)

    # ------------------------------------------------------------------
    # 倾斜 -24° 阶段 Pips & 无接缝超频进度条
    # ------------------------------------------------------------------
    def _draw_step_pips(
        self,
        canvas: SplashCanvas,
        snap: SplashSnapshot,
        s: float,
        elapsed_sec: float,
    ) -> None:
        count = len(snap.stages)
        if count <= 0:
            return
        ox, oy = _SHADOW_MARGIN * s, _SHADOW_MARGIN * s
        left = ox + 26.0 * s
        total_w = (_CARD_WIDTH - 52.0) * s
        gap = 12.0 * s
        item_w = (total_w - gap * (count - 1)) / count
        pip_y = oy + 154.0 * s
        pip_h = 11.0 * s
        skew_dx = pip_h * math.tan(math.radians(24.0))

        pulse = _zzz_accent_phase(elapsed_sec)
        live_accent = lerp_argb(_RGB_LIME, _RGB_YELLOW, pulse)
        ring_alpha = int(50 + 185 * pulse)

        for idx, stage in enumerate(snap.stages):
            ix = left + idx * (item_w + gap)
            bx = ix + 2.5 * s
            bw = item_w - 5.0 * s
            poly = (
                (bx + skew_dx, pip_y),
                (bx + bw, pip_y),
                (bx + bw - skew_dx, pip_y + pip_h),
                (bx, pip_y + pip_h),
            )
            if stage.status is SplashStageStatus.DONE:
                fill_c, text_c = hex_argb('#c8c8c8'), hex_argb('#d8d8d8')
            elif stage.status is SplashStageStatus.CURRENT:
                fill_c, text_c = live_accent, hex_argb('#fcdc00')
            elif stage.status is SplashStageStatus.ERROR:
                fill_c, text_c = hex_argb(_HEX_DANGER_BRIGHT), hex_argb(_HEX_DANGER_BRIGHT)
            else:
                fill_c, text_c = hex_argb('#2f2f2f'), hex_argb('#808080')

            if stage.status is SplashStageStatus.CURRENT:
                pad = 2.8 * s
                outer = (
                    (bx + skew_dx - pad, pip_y - pad),
                    (bx + bw + pad, pip_y - pad),
                    (bx + bw - skew_dx + pad, pip_y + pip_h + pad),
                    (bx - pad, pip_y + pip_h + pad),
                )
                canvas.stroke_polygon(outer, lerp_argb(_RGB_LIME, _RGB_YELLOW, pulse, alpha=ring_alpha), 1.8 * s)

            canvas.fill_polygon(poly, fill_c)
            canvas.draw_text(
                stage.label,
                _ZH_FONT,
                14.5 * s,
                text_c,
                ix,
                pip_y + pip_h + 6 * s,
                item_w,
                22 * s,
                bold=True,
                v_align=VAlign.CENTER,
            )

    def _draw_progress_bar(
        self,
        canvas: SplashCanvas,
        snap: SplashSnapshot,
        s: float,
        elapsed_sec: float,
    ) -> None:
        x = (_SHADOW_MARGIN + 26.0) * s
        y = (_SHADOW_MARGIN + 203.0) * s
        w = (_CARD_WIDTH - 52.0) * s
        h = 16.0 * s
        r = h / 2.0

        canvas.fill_rounded_rect(x - 2.5 * s, y - 2.5 * s, w + 5 * s, h + 5 * s, r + 2.5 * s, hex_argb('#000000'))
        canvas.fill_rounded_rect(x, y, w, h, r, hex_argb('#171717'))
        canvas.stroke_rounded_rect(x, y, w, h, r, hex_argb('#343434'), 1.5 * s)

        pct = max(0.0, min(100.0, snap.progress)) / 100.0
        fill_w = max(h if pct > 0.0 else 0.0, w * pct)
        if fill_w <= 0.0:
            return

        canvas.save()
        canvas.clip_rounded_rect(x + 1.2 * s, y + 1.2 * s, max(1.0, fill_w - 2.4 * s), h - 2.4 * s, (h - 2.4 * s) / 2.0)
        canvas.fill_linear_gradient_rect(
            x,
            y,
            fill_w,
            h,
            x,
            y,
            x + w,
            y,
            hex_argb('#8b1200' if snap.is_error else '#93ba00'),
            hex_argb(_HEX_DANGER_BRIGHT if snap.is_error else '#fcdc00'),
        )

        period = 26.0 * s
        stripe_w = 10.0 * s
        slant = 11.0 * s
        shift = 0.0 if snap.is_error else ((elapsed_sec * 42.0 * s) % period)
        stripe_c = argb(54, 0, 0, 0)
        sx = x - period - slant + shift
        while sx < x + fill_w + period:
            canvas.fill_polygon(
                (
                    (sx + slant, y),
                    (sx + slant + stripe_w, y),
                    (sx + stripe_w, y + h),
                    (sx, y + h),
                ),
                stripe_c,
            )
            sx += period
        canvas.restore()

    # ------------------------------------------------------------------
    # 底部内嵌命令行区（默认 2 行智能截断，展开/异常态 10 行 + 按钮）
    # ------------------------------------------------------------------
    def _draw_console(
        self,
        canvas: SplashCanvas,
        snap: SplashSnapshot,
        card_h: int,
        s: float,
        hovered_action: str | None,
        elapsed_sec: float,
    ) -> None:
        ox, oy = _SHADOW_MARGIN * s, _SHADOW_MARGIN * s
        pad_x = ox + 24.0 * s
        content_w = (_CARD_WIDTH - 48.0) * s
        show_expanded = snap.expanded or snap.is_error

        header_y = oy + (_LOG_SECTION_Y + 7.0) * s
        header_h = 24.0 * s
        console_w = canvas.measure_text('CONSOLE', _MONO_FONT, 13.5 * s, bold=True)
        canvas.draw_text(
            'CONSOLE',
            _MONO_FONT,
            13.5 * s,
            hex_argb(_HEX_DANGER_BRIGHT if snap.is_error else _HEX_YELLOW),
            pad_x,
            header_y,
            console_w + 6.0 * s,
            header_h,
            bold=True,
            v_align=VAlign.CENTER,
        )

        if snap.logs:
            canvas.draw_text(
                f'· {len(snap.logs)} 行',
                _ZH_FONT,
                12.5 * s,
                hex_argb('#808080'),
                pad_x + console_w + 8.0 * s,
                header_y,
                120.0 * s,
                header_h,
                bold=True,
                v_align=VAlign.CENTER,
            )

        right_edge_lx = _CARD_WIDTH - 24.0
        toggle_btn_lw = 0.0
        if not snap.is_error:
            toggle_label = '收起 ▴' if show_expanded else '展开 ▾'
            toggle_btn_lw = max(
                74.0,
                canvas.measure_text(toggle_label, _ZH_FONT, 13.0 * s, bold=True) / s + 20.0,
            )
            self._draw_console_toggle_button(
                canvas,
                toggle_label,
                right_edge_lx - toggle_btn_lw,
                _LOG_SECTION_Y + 7.0,
                toggle_btn_lw,
                24.0,
                s,
                expanded=show_expanded,
                hovered=(hovered_action == 'toggle_log'),
                pulse_color=lerp_argb(_RGB_LIME, _RGB_YELLOW, _zzz_accent_phase(elapsed_sec)),
            )

        if snap.toast_text and elapsed_sec <= snap.toast_until:
            toast_right = ox + (right_edge_lx - toggle_btn_lw - (10.0 if toggle_btn_lw > 0 else 0.0)) * s
            toast_left = pad_x + console_w + 96.0 * s
            if toast_right > toast_left:
                canvas.draw_text(
                    snap.toast_text,
                    _ZH_FONT,
                    13.0 * s,
                    hex_argb(_HEX_CYAN),
                    toast_left,
                    header_y,
                    toast_right - toast_left,
                    header_h,
                    bold=True,
                    h_align=HAlign.FAR,
                    v_align=VAlign.CENTER,
                )

        max_rows = _EXPANDED_LOG_ROWS if show_expanded else _COMPACT_LOG_ROWS
        list_y = oy + (_LOG_SECTION_Y + 36.0) * s
        row_h = _LOG_ROW_HEIGHT * s
        list_h = max_rows * row_h

        entries = snap.logs
        total = len(entries)
        max_scroll = max(0, total - max_rows)
        scroll = max(0, min(snap.scroll_offset, max_scroll)) if show_expanded else 0
        end_idx = total - scroll
        visible = entries[max(0, end_idx - max_rows) : end_idx]

        log_px = 15.0 * s
        text_budget = content_w - 22.0 * s

        for row_i, entry in enumerate(visible):
            ry = list_y + row_i * row_h
            canvas.fill_rect(
                pad_x,
                ry + 4.5 * s,
                4.0 * s,
                16.0 * s,
                hex_argb(_LOG_LEVEL_COLORS.get(entry.level, _HEX_CYAN)),
            )
            display_text = smart_elide_text(
                entry.compact_text,
                text_budget,
                lambda txt: canvas.measure_text(txt, _MONO_FONT, log_px, bold=True),
            )
            text_c = hex_argb(
                '#ffb4aa'
                if entry.level is SplashLogLevel.ERROR
                else ('#ffe680' if entry.level is SplashLogLevel.WARNING else '#ececec')
            )
            canvas.draw_text(
                display_text,
                _MONO_FONT,
                log_px,
                text_c,
                pad_x + 11.0 * s,
                ry,
                text_budget,
                row_h,
                bold=True,
                v_align=VAlign.CENTER,
            )

        if show_expanded and total > max_rows:
            sb_x = pad_x + content_w - 5.0 * s
            canvas.fill_rect(sb_x, list_y, 4.0 * s, list_h, hex_argb('#181818'))
            thumb_h = max(22.0 * s, list_h * (max_rows / total))
            ratio = 1.0 - (scroll / max_scroll) if max_scroll > 0 else 1.0
            canvas.fill_rect(sb_x, list_y + (list_h - thumb_h) * ratio, 4.0 * s, thumb_h, hex_argb('#5c5c5c'))

        if show_expanded:
            footer_ly = card_h - 50.0
            sep_y = (_SHADOW_MARGIN + footer_ly - 7.0) * s
            canvas.draw_line(pad_x, sep_y, pad_x + content_w, sep_y, hex_argb('#242424'), 1.2 * s)

            if snap.is_error:
                canvas.draw_text(
                    '启动失败 · 窗口已驻留以便查看日志',
                    _ZH_FONT,
                    13.5 * s,
                    hex_argb('#ff8c7e'),
                    pad_x,
                    (_SHADOW_MARGIN + footer_ly + 1.0) * s,
                    310.0 * s,
                    30.0 * s,
                    bold=True,
                    v_align=VAlign.CENTER,
                )

            pulse_c = lerp_argb(_RGB_LIME, _RGB_YELLOW, _zzz_accent_phase(elapsed_sec))
            cursor_lx = _CARD_WIDTH - 24.0
            actions: list[tuple[str, str, bool]] = []
            if snap.is_error:
                actions.append(('close', '关闭', True))
            actions.append(('open_log', '打开日志', False))
            actions.append(('copy_log', '复制日志', False))

            for action_id, label, is_primary in actions:
                blw = max(
                    80.0,
                    canvas.measure_text(label, _ZH_FONT, 13.5 * s, bold=True) / s + 26.0,
                )
                cursor_lx -= blw
                self._draw_action_pill(
                    canvas,
                    action_id,
                    label,
                    cursor_lx,
                    footer_ly + 1.0,
                    blw,
                    30.0,
                    s,
                    is_primary=is_primary,
                    hovered=(hovered_action == action_id),
                    pulse_color=pulse_c,
                )
                cursor_lx -= 10.0

    def _draw_console_toggle_button(
        self,
        canvas: SplashCanvas,
        label: str,
        lx: float,
        ly: float,
        lw: float,
        lh: float,
        s: float,
        *,
        expanded: bool,
        hovered: bool,
        pulse_color: int,
    ) -> None:
        """日志框右上角展开/收起按钮：收起态实心招牌黄引导展开，展开态黑底黄描边降权。"""
        x = (_SHADOW_MARGIN + lx) * s
        y = (_SHADOW_MARGIN + ly) * s
        w, h = lw * s, lh * s
        if hovered:
            fill_c = pulse_color
            border_c = pulse_color
            text_c = hex_argb('#0d0d0d')
        elif not expanded:
            fill_c = hex_argb(_HEX_YELLOW)
            border_c = hex_argb(_HEX_YELLOW)
            text_c = hex_argb('#0d0d0d')
        else:
            fill_c = argb(28, 255, 212, 0)
            border_c = argb(175, 255, 212, 0)
            text_c = hex_argb(_HEX_YELLOW)

        canvas.fill_rounded_rect(x, y, w, h, 5.0 * s, fill_c)
        canvas.stroke_rounded_rect(x, y, w, h, 5.0 * s, border_c, 1.5 * s)
        canvas.draw_text(
            label,
            _ZH_FONT,
            13.0 * s,
            text_c,
            x,
            y,
            w,
            h,
            bold=True,
            h_align=HAlign.CENTER,
            v_align=VAlign.CENTER,
        )
        self._hitboxes.append(ButtonHitBox(action='toggle_log', x=lx, y=ly, w=lw, h=lh))

    def _draw_action_pill(
        self,
        canvas: SplashCanvas,
        action: str,
        label: str,
        lx: float,
        ly: float,
        lw: float,
        lh: float,
        s: float,
        *,
        is_primary: bool,
        hovered: bool,
        pulse_color: int,
    ) -> None:
        x = (_SHADOW_MARGIN + lx) * s
        y = (_SHADOW_MARGIN + ly) * s
        w, h = lw * s, lh * s
        if hovered:
            fill_c = hex_argb(_HEX_DANGER_BRIGHT) if is_primary else pulse_color
            border_c = fill_c
            text_c = hex_argb('#000000')
        elif is_primary:
            fill_c = hex_argb(_HEX_DANGER)
            border_c = hex_argb(_HEX_DANGER_BRIGHT)
            text_c = hex_argb('#ffffff')
        else:
            fill_c = hex_argb('#161616')
            border_c = hex_argb('#3d3d3d')
            text_c = hex_argb('#efefef')

        canvas.fill_rounded_rect(x, y, w, h, h / 2.0, fill_c)
        canvas.stroke_rounded_rect(x, y, w, h, h / 2.0, border_c, 1.8 * s)
        canvas.draw_text(
            label,
            _ZH_FONT,
            13.5 * s,
            text_c,
            x,
            y,
            w,
            h,
            bold=True,
            h_align=HAlign.CENTER,
            v_align=VAlign.CENTER,
        )
        self._hitboxes.append(ButtonHitBox(action=action, x=lx, y=ly, w=lw, h=lh))


if __name__ == '__main__':
    import argparse
    import time
    from pathlib import Path

    from one_dragon.launcher.splash.controller import LauncherSplashController
    from one_dragon.launcher.splash.models import SplashConfig, SplashMode

    parser = argparse.ArgumentParser(description='绝区零启动器加载窗本地预览')
    parser.add_argument('--mode', choices=('source', 'runtime'), default='source')
    parser.add_argument('--error', action='store_true')
    cli_args = parser.parse_args()

    mode = SplashMode(cli_args.mode)
    cfg = SplashConfig(
        title='绝区零 一条龙',
        mode=mode,
        version='v2.6.2',
        stages=(
            ('01 环境核验', '02 代码同步', '03 依赖检查', '04 拉起面板')
            if mode is SplashMode.SOURCE
            else ('01 启动自检', '02 代码同步', '03 加载面板', '04 面板就绪')
        ),
        log_file_path=Path.cwd() / '.log' / 'launcher.log',
        can_toggle_console=True,
    )
    ctrl = LauncherSplashController(cfg, renderer_factory=ZzzSplashRenderer)
    if ctrl.start():
        try:
            ctrl.set_stage(0, '正在校验运行目录与环境...', 16, 'ENV CHECK // PYTHONPATH & UV')
            ctrl.log('当前工作目录：D:\\Games\\ZenlessZoneZero-OneDragon\\workspace\\OneDragon', 'INFO')
            ctrl.log('目录核验通过', 'PASS')
            time.sleep(1.0)
            ctrl.set_stage(1, '正在拉取最新代码...', 52, 'GIT SYNC // CNB MIRROR')
            ctrl.log('Receiving objects: 68% (142/209), 12.40 MiB | 8.20 MiB/s', 'INFO')
            time.sleep(1.2)
            if cli_args.error:
                ctrl.show_error('运行环境同步失败', 'ERROR: uv sync 退出码 1 · 请重试', wait_for_close=True)
            else:
                ctrl.set_stage(3, '正在拉起主界面...', 92, 'PROCESS TREE // WATCHING Qt*QWindow*')
                time.sleep(1.2)
                ctrl.mark_done('主界面已弹出')
                time.sleep(0.6)
        finally:
            ctrl.close(fade=True)
