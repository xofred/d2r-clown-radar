"""Diablo II-styled non-focus, click-through PySide6 overlay card.

Features:
- Strict focus-preservation flags (`FramelessWindowHint | WindowStaysOnTopHint | Tool |
  WindowDoesNotAcceptFocus | WindowTransparentForInput`) + Win32 `WS_EX_NOACTIVATE |
  WS_EX_TRANSPARENT | WS_EX_LAYERED` + `WDA_EXCLUDEFROMCAPTURE`.
- Two-stage UX:
  1. Instant (<50ms) mini corner badge: `🔍 正在鉴宝...`
  2. Smooth expansion into verdict card (`UPGRADE` / `KEEP` / `STASH` / `CLOWN`)
     with item name, witty one-liner, 3-4 concise bullet reasons, countdown bar,
     and smooth fade-out after `display_seconds`.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QScreen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from src.gemini_judge import AppraisalCardData
from src.win32_helper import apply_overlay_win32_styles

logger = logging.getLogger(__name__)

FONT_FAMILY_CSS = '"Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif'


@dataclass(frozen=True, slots=True)
class VerdictPalette:
    badge_text: str
    text_hex: str
    badge_bg_rgba: str
    badge_border_hex: str
    card_border_color: QColor
    top_glow_color: QColor


VERDICT_PALETTES: dict[str, VerdictPalette] = {
    "UPGRADE": VerdictPalette(
        badge_text="【直接换上！】",
        text_hex="#46FF86",
        badge_bg_rgba="rgba(20, 92, 44, 225)",
        badge_border_hex="#39E875",
        card_border_color=QColor(72, 214, 118, 225),
        top_glow_color=QColor(46, 204, 102, 52),
    ),
    "KEEP": VerdictPalette(
        badge_text="【留！好货】",
        text_hex="#F5CA6E",
        badge_bg_rgba="rgba(86, 62, 18, 228)",
        badge_border_hex="#D9AE55",
        card_border_color=QColor(199, 166, 98, 230),
        top_glow_color=QColor(214, 170, 76, 48),
    ),
    "STASH": VerdictPalette(
        badge_text="【备胎锁箱】",
        text_hex="#75BFFF",
        badge_bg_rgba="rgba(24, 58, 98, 225)",
        badge_border_hex="#56A3EB",
        card_border_color=QColor(96, 160, 224, 220),
        top_glow_color=QColor(76, 148, 230, 44),
    ),
    "CLOWN": VerdictPalette(
        badge_text="【小丑卖店】",
        text_hex="#FF6B63",
        badge_bg_rgba="rgba(84, 24, 24, 225)",
        badge_border_hex="#CC4740",
        card_border_color=QColor(168, 72, 66, 215),
        top_glow_color=QColor(196, 56, 48, 42),
    ),
}

SCANNING_BORDER_COLOR = QColor(199, 166, 98, 215)
SCANNING_GLOW_COLOR = QColor(199, 166, 98, 34)


class DiabloCardSurface(QWidget):
    """Custom-painted Diablo II obsidian + antique gold frame surface."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._border_color = SCANNING_BORDER_COLOR
        self._glow_color = SCANNING_GLOW_COLOR

    def set_accent(self, border_color: QColor, glow_color: QColor) -> None:
        self._border_color = border_color
        self._glow_color = glow_color
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = 8.0

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        # Deep Diablo obsidian translucent fill: rgba(18, 16, 15, 228)
        painter.fillPath(path, QColor(18, 16, 15, 228))

        # Subtle top verdict aura gradient
        glow_grad = QLinearGradient(rect.topLeft(), QPoint(int(rect.left()), int(rect.top() + 68)))
        glow_grad.setColorAt(0.0, self._glow_color)
        glow_grad.setColorAt(1.0, QColor(18, 16, 15, 0))
        painter.fillPath(path, glow_grad)

        # Outer dark-gold / verdict border
        pen_outer = QPen(self._border_color, 1.4)
        painter.setPen(pen_outer)
        painter.drawPath(path)

        # Subtle inner inset hairline for classic D2R tooltip feel
        inner_rect = rect.adjusted(3.0, 3.0, -3.0, -3.0)
        if inner_rect.width() > 12 and inner_rect.height() > 12:
            inner_path = QPainterPath()
            inner_path.addRoundedRect(inner_rect, radius - 2.0, radius - 2.0)
            painter.setPen(QPen(QColor(199, 166, 98, 42), 0.8))
            painter.drawPath(inner_path)


class ClownRadarOverlay(QWidget):
    """Click-through, non-activating overlay window anchored to game/screen corner."""

    MARGIN_PX = 24
    COUNTDOWN_INTERVAL_MS = 50

    def __init__(
        self,
        overlay_position: str = "top_right",
        overlay_width: int = 440,
        display_seconds: float = 12.0,
    ) -> None:
        super().__init__(None)

        self._overlay_position = overlay_position
        self._overlay_width = overlay_width
        self._display_seconds = display_seconds
        self._anchor_region: tuple[int, int, int, int] | None = None
        self._anchor_source: str = "primary_monitor"
        self._is_active_session: bool = False

        # Strict non-focus & click-through Qt flags
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._build_ui()
        self._setup_timers_and_animations()

        # Pre-initialize native HWND and apply Win32 extended styles before first show()
        hwnd = int(self.winId())
        apply_overlay_win32_styles(hwnd, exclude_from_capture=True)

    @property
    def is_card_active(self) -> bool:
        return self._is_active_session and self.isVisible()

    def update_preferences(
        self,
        overlay_position: str,
        overlay_width: int,
        display_seconds: float,
    ) -> None:
        self._overlay_position = overlay_position
        self._overlay_width = overlay_width
        self._display_seconds = display_seconds
        if self.isVisible() and self._full_box.isVisible():
            self._apply_full_card_geometry()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._surface = DiabloCardSurface(self)
        root_layout.addWidget(self._surface)

        surface_layout = QVBoxLayout(self._surface)
        surface_layout.setContentsMargins(16, 12, 16, 12)
        surface_layout.setSpacing(8)

        # --- Stage 1: Instant Mini Scanning Strip ---
        self._mini_box = QWidget(self._surface)
        mini_layout = QHBoxLayout(self._mini_box)
        mini_layout.setContentsMargins(2, 0, 2, 0)
        mini_layout.setSpacing(8)

        self._mini_label = QLabel("🔍 正在鉴宝...", self._mini_box)
        self._mini_label.setStyleSheet(
            f"color: #E8C97A; font-family: {FONT_FAMILY_CSS}; font-size: 14px; font-weight: 600;"
        )
        mini_layout.addWidget(self._mini_label)
        surface_layout.addWidget(self._mini_box)

        # --- Stage 2: Expanded Verdict Card ---
        self._full_box = QWidget(self._surface)
        full_layout = QVBoxLayout(self._full_box)
        full_layout.setContentsMargins(0, 2, 0, 2)
        full_layout.setSpacing(8)

        # Header row: Verdict Badge + Latency/Hint meta
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)

        self._verdict_badge = QLabel("【留！好货】", self._full_box)
        self._verdict_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_row.addWidget(self._verdict_badge, 0, Qt.AlignmentFlag.AlignLeft)

        header_row.addStretch(1)

        self._meta_label = QLabel("", self._full_box)
        self._meta_label.setStyleSheet(
            f"color: rgba(196, 184, 164, 165); font-family: {FONT_FAMILY_CSS}; font-size: 11px;"
        )
        header_row.addWidget(self._meta_label, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        full_layout.addLayout(header_row)

        # Item Name (Diablo Unique Gold)
        self._item_name_label = QLabel("", self._full_box)
        self._item_name_label.setWordWrap(True)
        self._item_name_label.setStyleSheet(
            f"color: #EAC87A; font-family: {FONT_FAMILY_CSS}; font-size: 16px; font-weight: 700; padding-top: 2px;"
        )
        full_layout.addWidget(self._item_name_label)

        # One-Liner Roast Callout
        self._one_liner_label = QLabel("", self._full_box)
        self._one_liner_label.setWordWrap(True)
        self._one_liner_label.setStyleSheet(
            f"color: #F7EFE0; font-family: {FONT_FAMILY_CSS}; font-size: 13px; font-weight: 600;"
            "background-color: rgba(255, 215, 130, 18);"
            "border-left: 3px solid #C7A662;"
            "border-radius: 3px;"
            "padding: 6px 8px;"
        )
        full_layout.addWidget(self._one_liner_label)

        # Divider line
        divider = QFrame(self._full_box)
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFixedHeight(1)
        divider.setStyleSheet("background-color: rgba(199, 166, 98, 65); border: none;")
        full_layout.addWidget(divider)

        # Bullets container
        self._bullets_label = QLabel("", self._full_box)
        self._bullets_label.setWordWrap(True)
        self._bullets_label.setTextFormat(Qt.TextFormat.RichText)
        self._bullets_label.setStyleSheet(
            f"color: #DDD5C7; font-family: {FONT_FAMILY_CSS}; font-size: 12.5px;"
        )
        full_layout.addWidget(self._bullets_label)

        # Subtle auto-hide countdown bar
        self._countdown_bar = QProgressBar(self._full_box)
        self._countdown_bar.setRange(0, 1000)
        self._countdown_bar.setValue(1000)
        self._countdown_bar.setTextVisible(False)
        self._countdown_bar.setFixedHeight(3)
        self._countdown_bar.setStyleSheet(
            """
            QProgressBar {
                background-color: rgba(255, 255, 255, 18);
                border: none;
                border-radius: 1px;
            }
            QProgressBar::chunk {
                background-color: rgba(199, 166, 98, 195);
                border-radius: 1px;
            }
            """
        )
        full_layout.addWidget(self._countdown_bar)

        self._full_box.hide()
        surface_layout.addWidget(self._full_box)

    def _setup_timers_and_animations(self) -> None:
        # Pulsing dots timer during Stage 1 scanning
        self._dots_step = 0
        self._scan_dots_timer = QTimer(self)
        self._scan_dots_timer.setInterval(260)
        self._scan_dots_timer.timeout.connect(self._tick_scanning_dots)

        # Display countdown timer during Stage 2
        self._remaining_ms = 0
        self._total_ms = 12_000
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(self.COUNTDOWN_INTERVAL_MS)
        self._countdown_timer.timeout.connect(self._tick_countdown)

        # Smooth windowOpacity fade animation (Win32 layered-window friendly)
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(420)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.finished.connect(self._on_fade_finished)
        self._fading_out = False

        # Smooth geometry expansion animation from mini strip -> full card
        self._geom_anim = QPropertyAnimation(self, b"geometry", self)
        self._geom_anim.setDuration(190)
        self._geom_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_overlay_win32_styles(int(self.winId()), exclude_from_capture=True)

    def _tick_scanning_dots(self) -> None:
        self._dots_step = (self._dots_step + 1) % 4
        dots = "." * (self._dots_step if self._dots_step > 0 else 3)
        self._mini_label.setText(f"🔍 正在鉴宝{dots}")

    def _tick_countdown(self) -> None:
        self._remaining_ms -= self.COUNTDOWN_INTERVAL_MS
        if self._remaining_ms <= 0:
            self._countdown_timer.stop()
            self._countdown_bar.setValue(0)
            self.fade_out()
            return
        ratio = max(0, min(1000, int((self._remaining_ms / max(1, self._total_ms)) * 1000)))
        self._countdown_bar.setValue(ratio)

    def _stop_all_animations(self) -> None:
        self._scan_dots_timer.stop()
        self._countdown_timer.stop()
        self._fade_anim.stop()
        self._geom_anim.stop()
        self._fading_out = False

    def _resolve_logical_anchor_rect(self) -> QRect:
        """Convert physical capture bounds (or primary monitor) into safe Qt logical coordinates."""
        primary: QScreen | None = QGuiApplication.primaryScreen()
        if primary is None:
            return QRect(0, 0, 1920, 1080)

        if self._anchor_source == "d2r_window" and self._anchor_region is not None:
            px, py, pw, ph = self._anchor_region
            # Match screen whose physical/scaled geometry best overlaps D2R center
            chosen_screen = primary
            dpr = chosen_screen.devicePixelRatio() or 1.0
            cand = QRect(
                int(round(px / dpr)),
                int(round(py / dpr)),
                int(round(pw / dpr)),
                int(round(ph / dpr)),
            )
            for scr in QGuiApplication.screens():
                s_dpr = scr.devicePixelRatio() or 1.0
                s_cand = QRect(
                    int(round(px / s_dpr)),
                    int(round(py / s_dpr)),
                    int(round(pw / s_dpr)),
                    int(round(ph / s_dpr)),
                )
                if scr.geometry().intersects(s_cand):
                    chosen_screen = scr
                    cand = s_cand
                    break
            clamped = cand.intersected(chosen_screen.availableGeometry())
            if clamped.width() >= 300 and clamped.height() >= 200:
                return clamped

        return primary.availableGeometry()

    def _compute_corner_rect(self, width: int, height: int) -> QRect:
        bounds = self._resolve_logical_anchor_rect()
        m = self.MARGIN_PX

        pos = self._overlay_position
        if pos == "top_left":
            x = bounds.left() + m
            y = bounds.top() + m
        elif pos == "bottom_right":
            x = bounds.right() - width - m + 1
            y = bounds.bottom() - height - m + 1
        elif pos == "bottom_left":
            x = bounds.left() + m
            y = bounds.bottom() - height - m + 1
        else:  # default: top_right
            x = bounds.right() - width - m + 1
            y = bounds.top() + m

        # Clamp strictly inside bounds so high-DPI or tall cards never clip off-screen
        x = max(bounds.left() + 8, min(x, bounds.right() - width - 8))
        y = max(bounds.top() + 8, min(y, bounds.bottom() - height - 8))
        return QRect(x, y, width, height)

    def show_scanning(
        self,
        region: tuple[int, int, int, int] | None = None,
        source: str = "primary_monitor",
    ) -> None:
        """Stage 1 (<50ms): Immediately pop the mini `🔍 正在鉴宝...` status badge."""
        self._stop_all_animations()
        self._is_active_session = True
        if region is not None:
            self._anchor_region = region
            self._anchor_source = source

        self._surface.set_accent(SCANNING_BORDER_COLOR, SCANNING_GLOW_COLOR)
        self._full_box.hide()
        self._mini_label.setText("🔍 正在鉴宝...")
        self._mini_box.show()

        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        self._surface.layout().activate()
        self.layout().activate()
        hint = self.sizeHint()
        mini_w = max(176, hint.width() + 8)
        mini_h = max(44, hint.height())

        target_rect = self._compute_corner_rect(mini_w, mini_h)
        self.setGeometry(target_rect)
        self.setWindowOpacity(0.98)
        self.show()
        apply_overlay_win32_styles(int(self.winId()), exclude_from_capture=True)

        self._dots_step = 0
        self._scan_dots_timer.start()

    def show_appraisal(self, data: AppraisalCardData) -> None:
        """Stage 2: Smoothly expand mini strip into the full Diablo appraisal card."""
        self._stop_all_animations()
        self._is_active_session = True

        palette = VERDICT_PALETTES.get(data.verdict.upper(), VERDICT_PALETTES["CLOWN"])
        self._surface.set_accent(palette.card_border_color, palette.top_glow_color)

        self._verdict_badge.setText(palette.badge_text)
        self._verdict_badge.setStyleSheet(
            f"color: {palette.text_hex};"
            f"background-color: {palette.badge_bg_rgba};"
            f"border: 1.5px solid {palette.badge_border_hex};"
            f"font-family: {FONT_FAMILY_CSS};"
            "font-size: 16px;"
            "font-weight: 800;"
            "border-radius: 5px;"
            "padding: 4px 10px;"
        )

        if data.latency_sec > 0:
            self._meta_label.setText(f"⚡ {data.latency_sec:.1f}s · Esc 关闭")
        else:
            self._meta_label.setText("Esc 关闭")

        self._item_name_label.setText(data.item_name)
        self._one_liner_label.setText(f"“{data.one_liner}”")

        bullet_html_items = []
        for bullet in data.bullets:
            escaped = (
                bullet.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )
            bullet_html_items.append(
                f'<div style="margin-bottom: 5px; line-height: 1.42;">'
                f'<span style="color: #D4AF5A; font-weight: bold;">◆</span> {escaped}'
                f"</div>"
            )
        self._bullets_label.setText("".join(bullet_html_items))

        start_rect = self.geometry() if self.isVisible() else None

        self._mini_box.hide()
        self._full_box.show()
        target_rect = self._apply_full_card_geometry(apply_immediately=start_rect is None)

        self.setWindowOpacity(1.0)
        if not self.isVisible():
            self.show()
        apply_overlay_win32_styles(int(self.winId()), exclude_from_capture=True)

        if start_rect is not None and start_rect != target_rect:
            self._geom_anim.setStartValue(start_rect)
            self._geom_anim.setEndValue(target_rect)
            self._geom_anim.start()

        # Start auto-dismiss countdown
        self._total_ms = max(1000, int(self._display_seconds * 1000))
        self._remaining_ms = self._total_ms
        self._countdown_bar.setValue(1000)
        self._countdown_timer.start()

    def _apply_full_card_geometry(self, apply_immediately: bool = True) -> QRect:
        w = self._overlay_width
        inner_text_w = max(240, w - 36)
        self._item_name_label.setFixedWidth(inner_text_w)
        self._one_liner_label.setFixedWidth(inner_text_w)
        self._bullets_label.setFixedWidth(inner_text_w)

        self.setFixedWidth(w)
        self._full_box.layout().activate()
        self._surface.layout().activate()
        self.layout().activate()
        self.adjustSize()

        h = max(160, self.sizeHint().height())
        # Unlock fixed width constraint gently so QPropertyAnimation on geometry can interpolate smoothly
        self.setMinimumSize(160, 40)
        self.setMaximumSize(16777215, 16777215)

        target_rect = self._compute_corner_rect(w, h)
        if apply_immediately:
            self.setGeometry(target_rect)
        return target_rect

    def fade_out(self) -> None:
        """Smoothly fade out the overlay card without touching OS window focus."""
        if not self.isVisible():
            self._is_active_session = False
            return
        self._scan_dots_timer.stop()
        self._countdown_timer.stop()
        self._fading_out = True
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self.windowOpacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def dismiss_immediately(self) -> None:
        """Immediately hide card (e.g., on `Esc` press or right before fallback re-screenshot)."""
        self._stop_all_animations()
        self._is_active_session = False
        self.hide()

    def _on_fade_finished(self) -> None:
        if self._fading_out:
            self._fading_out = False
            self._is_active_session = False
            self.hide()
            self.setWindowOpacity(1.0)
