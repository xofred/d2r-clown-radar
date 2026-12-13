"""Top-right non-focus, click-through Diablo II Bow/Crossbow Ammo Mini-HUD (`src/ammo_hud.py`).

Positioned by default at `(right_margin=140px, top_margin=108px)` inside the D2R client window:
- Sits cleanly BELOW D2R's top-right Area Name / Difficulty / Terror Zone text (`top 12..95px`), and
- Sits cleanly LEFT of D2R's official yellow/red Low-Ammo & Low-Durability icons (`right 18..118px`),
  so the player's eyes check the exact same top-right corner without any UI collision!
"""

from __future__ import annotations

from collections.abc import Callable
import logging

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QScreen,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from src.memory_probe import BowAmmoSnapshot
from src.overlay_window import FONT_FAMILY_CSS
from src.win32_helper import (
    D2RWindowState,
    apply_overlay_win32_styles,
    query_d2r_window_state,
)

logger = logging.getLogger(__name__)


class AmmoPillSurface(QWidget):
    """Compact custom-painted Diablo II obsidian + metallic border pill for Bow Ammo."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._border_color = QColor(199, 166, 98, 210)
        self._glow_color = QColor(199, 166, 98, 32)
        self._bg_color = QColor(16, 14, 13, 216)

    def set_palette(self, border: QColor, glow: QColor, bg: QColor) -> None:
        self._border_color = border
        self._glow_color = glow
        self._bg_color = bg
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = 6.5

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, self._bg_color)

        glow_grad = QLinearGradient(rect.topLeft(), QPoint(int(rect.left()), int(rect.bottom())))
        glow_grad.setColorAt(0.0, self._glow_color)
        glow_grad.setColorAt(1.0, QColor(16, 14, 13, 0))
        painter.fillPath(path, glow_grad)

        painter.setPen(QPen(self._border_color, 1.35))
        painter.drawPath(path)


class BowAmmoHudOverlay(QWidget):
    """Click-through, non-activating top-right Bow/Crossbow ammo counter."""

    def __init__(
        self,
        margin_right: int = 140,
        margin_top: int = 108,
        low_warning: int = 120,
        critical_warning: int = 40,
        language: str = "zh-CN",
        window_state_provider: Callable[[], D2RWindowState] = query_d2r_window_state,
        window_track_interval_ms: int = 300,
    ) -> None:
        super().__init__(None)
        self._margin_right = margin_right
        self._margin_top = margin_top
        self._low_warning = low_warning
        self._critical_warning = critical_warning
        self._language = language
        self._window_state_provider = window_state_provider

        self._last_snapshot = BowAmmoSnapshot()
        self._suppressed_by_card = False
        self._pulse_phase = False
        # Data render key is strictly decoupled from window geometry & foreground focus state!
        self._last_data_render_key: tuple[object, ...] | None = None
        self._data_restyle_count: int = 0
        self._pill_w: int = 78
        self._pill_h: int = 28
        self._has_focus_context: bool = True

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
        apply_overlay_win32_styles(int(self.winId()), exclude_from_capture=True)

        self._window_track_timer = QTimer(self)
        self._window_track_timer.setInterval(max(100, window_track_interval_ms))
        self._window_track_timer.timeout.connect(self.sync_window_tracking)

    @property
    def current_severity(self) -> str:
        """Return `'hidden'`, `'normal'`, `'low'`, or `'critical'` based on total carried (`equipped + reserve`) ammo.

        D2R seamlessly auto-equips a spare backpack quiver when the active quiver hits 0, so yellow/red
        alerts only fire when combined `equipped_qty + reserve_qty` falls below the warning thresholds.
        """
        if not self._last_snapshot.should_show:
            return "hidden"
        total_qty = max(0, self._last_snapshot.equipped_qty) + max(0, self._last_snapshot.reserve_qty)
        if total_qty <= self._critical_warning:
            return "critical"
        if total_qty <= self._low_warning:
            return "low"
        return "normal"

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._surface = AmmoPillSurface(self)
        root.addWidget(self._surface)

        inner = QHBoxLayout(self._surface)
        inner.setContentsMargins(10, 4, 10, 4)
        inner.setSpacing(5)

        self._icon_label = QLabel("🏹", self._surface)
        self._icon_label.setStyleSheet(
            f"font-family: {FONT_FAMILY_CSS}; font-size: 13.5px; background: transparent;"
        )
        inner.addWidget(self._icon_label)

        self._qty_label = QLabel("0", self._surface)
        inner.addWidget(self._qty_label)

        self._reserve_label = QLabel("", self._surface)
        inner.addWidget(self._reserve_label)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_overlay_win32_styles(int(self.winId()), exclude_from_capture=True)

    @property
    def data_restyle_count(self) -> int:
        """Number of times ammo text/palette styles were rebuilt (exposed for deduplication tests)."""
        return self._data_restyle_count

    def update_preferences(
        self,
        margin_right: int,
        margin_top: int,
        low_warning: int,
        critical_warning: int,
        language: str | None = None,
    ) -> None:
        self._margin_right = margin_right
        self._margin_top = margin_top
        self._critical_warning = critical_warning
        self._low_warning = max(critical_warning, low_warning)
        if language is not None and language != self._language:
            self._language = language
            self._last_data_render_key = None
        else:
            # Threshold changes can affect severity without changing qty
            self._last_data_render_key = None
        self.apply_snapshot(self._last_snapshot)

    def set_suppressed_by_card(self, suppressed: bool) -> None:
        """Temporarily hide mini ammo HUD while a large top-right card is open to avoid overlap."""
        if self._suppressed_by_card == suppressed:
            return
        self._suppressed_by_card = suppressed
        if suppressed:
            self._window_track_timer.stop()
            if self.isVisible():
                self.hide()
        else:
            self.apply_snapshot(self._last_snapshot)

    def _resolve_bounds_from_client_rect(
        self,
        client_rect: tuple[int, int, int, int] | None,
    ) -> QRect:
        primary: QScreen | None = QGuiApplication.primaryScreen()
        if primary is None:
            return QRect(0, 0, 1920, 1080)

        if client_rect is not None:
            px, py, pw, ph = client_rect
            for scr in QGuiApplication.screens():
                s_dpr = scr.devicePixelRatio() or 1.0
                cand = QRect(
                    int(round(px / s_dpr)),
                    int(round(py / s_dpr)),
                    int(round(pw / s_dpr)),
                    int(round(ph / s_dpr)),
                )
                if scr.geometry().intersects(cand):
                    clamped = cand.intersected(scr.availableGeometry())
                    if clamped.width() >= 300 and clamped.height() >= 200:
                        return clamped

        return primary.availableGeometry()

    def _resolve_d2r_or_screen_bounds(self) -> QRect:
        win_state = self._window_state_provider()
        return self._resolve_bounds_from_client_rect(win_state.client_rect)

    def _compute_target_geometry_for_bounds(self, bounds: QRect, width: int, height: int) -> QRect:
        x = bounds.right() - width - self._margin_right + 1
        y = bounds.top() + self._margin_top
        x = max(bounds.left() + 6, min(x, bounds.right() - width - 6))
        y = max(bounds.top() + 6, min(y, bounds.bottom() - height - 6))
        return QRect(x, y, width, height)

    def compute_target_geometry(self, width: int, height: int) -> QRect:
        bounds = self._resolve_d2r_or_screen_bounds()
        return self._compute_target_geometry_for_bounds(bounds, width, height)

    def sync_window_tracking(self) -> None:
        """Track D2R window movement, minimization, and foreground focus independently of ammo data updates."""
        if not self._last_snapshot.should_show or self._suppressed_by_card:
            self._window_track_timer.stop()
            if self.isVisible():
                self.hide()
            return

        win_state = self._window_state_provider()
        # Only pause display for minimization / Alt+Tab focus loss when a live D2R HWND is found.
        # When `window_found` is False (e.g. headless Windows CI unit tests without `D2R.exe`, or an
        # unrecognized window wrapper while memory probe already confirmed `should_show=True`),
        # fall back safely to `primary.availableGeometry()` rather than hiding the HUD!
        if win_state.platform_supported and win_state.window_found:
            # Ignore transient NULL foreground HWND during 10-30ms Win32 focus transitions
            if win_state.fg_hwnd_nonzero:
                self._has_focus_context = win_state.is_foreground_or_own
            if win_state.is_minimized or not self._has_focus_context:
                if self.isVisible():
                    self.hide()
                return

        bounds = self._resolve_bounds_from_client_rect(win_state.client_rect)
        target = self._compute_target_geometry_for_bounds(bounds, self._pill_w, self._pill_h)
        if self.geometry() != target:
            self.setGeometry(target)

        if not self.isVisible():
            self.setWindowOpacity(0.96)
            self.show()
            apply_overlay_win32_styles(int(self.winId()), exclude_from_capture=True)
            logger.info(
                "Bow Ammo HUD visible: char='%s' kind=%s qty=%d (+%d) rect=(%d,%d,%dx%d)",
                self._last_snapshot.character_name,
                self._last_snapshot.ammo_kind,
                max(0, self._last_snapshot.equipped_qty),
                max(0, self._last_snapshot.reserve_qty),
                target.x(),
                target.y(),
                target.width(),
                target.height(),
            )

    def apply_snapshot(self, snap: BowAmmoSnapshot) -> None:
        """Update ammo text/severity palette only when ammo data changes; delegate geometry/focus to `sync_window_tracking`."""
        self._last_snapshot = snap

        if not snap.should_show or self._suppressed_by_card:
            self._window_track_timer.stop()
            if self.isVisible():
                logger.info(
                    "Bow Ammo HUD hidden (should_show=%s, suppressed=%s).",
                    snap.should_show,
                    self._suppressed_by_card,
                )
                self.hide()
            self._last_data_render_key = None
            return

        qty = max(0, snap.equipped_qty)
        reserve = max(0, snap.reserve_qty)
        severity = self.current_severity

        if severity == "critical":
            self._pulse_phase = not self._pulse_phase
        else:
            self._pulse_phase = False

        data_key = (
            snap.ammo_kind,
            qty,
            reserve,
            severity,
            self._pulse_phase,
            self._language,
        )
        if data_key != self._last_data_render_key:
            self._last_data_render_key = data_key
            self._data_restyle_count += 1

            # Apply Diablo II severity color palette
            if severity == "critical":
                border_alpha = 248 if self._pulse_phase else 185
                glow_alpha = 78 if self._pulse_phase else 38
                self._surface.set_palette(
                    border=QColor(255, 86, 78, border_alpha),
                    glow=QColor(220, 44, 38, glow_alpha),
                    bg=QColor(28, 12, 12, 228),
                )
                qty_hex = "#FF5E57"
                res_hex = "#E09A96"
            elif severity == "low":
                self._surface.set_palette(
                    border=QColor(245, 196, 66, 235),
                    glow=QColor(230, 172, 36, 52),
                    bg=QColor(24, 19, 11, 224),
                )
                qty_hex = "#FFD24C"
                res_hex = "#D4BA7A"
            else:
                self._surface.set_palette(
                    border=QColor(199, 166, 98, 205),
                    glow=QColor(199, 166, 98, 28),
                    bg=QColor(16, 14, 13, 214),
                )
                qty_hex = "#F5EAD0"
                res_hex = "#B5A892"

            bolt_tag = ""
            if snap.ammo_kind == "bolts":
                bolt_tag = "弩 " if self._language != "en" else "Bolts "
            self._icon_label.setText(f"🏹{bolt_tag}".strip())
            self._icon_label.setStyleSheet(
                f"color: {qty_hex}; font-family: {FONT_FAMILY_CSS}; font-size: 13px; font-weight: 600; background: transparent;"
            )

            self._qty_label.setText(str(qty))
            self._qty_label.setStyleSheet(
                f"color: {qty_hex}; font-family: {FONT_FAMILY_CSS}; font-size: 15px; font-weight: 800; background: transparent;"
            )

            if reserve > 0:
                self._reserve_label.setText(f"(+{reserve})")
                self._reserve_label.setStyleSheet(
                    f"color: {res_hex}; font-family: {FONT_FAMILY_CSS}; font-size: 12px; font-weight: 600; background: transparent;"
                )
                self._reserve_label.show()
            else:
                self._reserve_label.clear()
                self._reserve_label.hide()

            self._surface.layout().activate()
            self.layout().activate()
            self.adjustSize()
            hint = self.sizeHint()
            self._pill_w = max(78, hint.width() + 2)
            self._pill_h = max(28, hint.height())

        if not self._window_track_timer.isActive():
            self._window_track_timer.start()
        self.sync_window_tracking()
