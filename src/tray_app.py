"""System tray controller with live `zh-CN` / `zh-TW` / `en` switching, async appraisal, and Phase 2A memory probe."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from assets.icon import create_tray_qicon
from src import __app_name__, __version__
from src.ammo_hud import BowAmmoHudOverlay
from src.config_manager import ConfigManager
from src.gamepad_listener import GamepadListener
from src.gemini_judge import AppraisalCardData, GeminiJudge
from src.hotkey_listener import GlobalHotkeyListener
from src.i18n import tr
from src.memory_probe import (
    BoundDemonSnapshot,
    BowAmmoSnapshot,
    CombatTelemetryDelta,
    CompanionGossipResult,
    D2RLiveMemorySession,
    ProbeSummary,
    ValkyrieSnapshot,
    execute_live_d2r_memory_probe,
    get_memory_probe_log_path,
)
from src.overlay_window import ClownRadarOverlay
from src.paths import get_log_path, get_stats_db_path
from src.screen_capture import RawScreenShot, encode_raw_screenshot, grab_raw_screen
from src.session_stats import (
    SessionStatsTracker,
    format_career_report_card,
    format_session_report_card,
)
from src.valkyrie_gossip import format_valkyrie_gossip_card
from src.warlock_demon_gossip import format_bound_demon_gossip_card
from src.win32_helper import find_d2r_client_rect

logger = logging.getLogger(__name__)


def open_external_file(path: Path) -> None:
    """Open a local text/config/log file in the OS default editor."""
    if not path.exists():
        path.touch()
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
            return
        subprocess.Popen(["xdg-open", str(path)])
    except Exception as exc:
        logger.warning("Native file opener failed for %s (%s); trying QDesktopServices.", path, exc)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class ClownRadarController(QObject):
    """Coordinates tray icon, hotkey/gamepad listeners, screen capture, Gemini API, memory probe, and overlay UI."""

    trigger_signal = Signal(str)
    valkyrie_trigger_signal = Signal(str)
    probe_trigger_signal = Signal(str)
    stats_trigger_signal = Signal(str)
    career_trigger_signal = Signal(str)
    escape_signal = Signal()
    appraisal_ready_signal = Signal(int, object)
    valkyrie_ready_signal = Signal(object)
    ammo_snapshot_signal = Signal(object)
    combat_telemetry_signal = Signal(object)
    probe_ready_signal = Signal(object)

    def __init__(self, app: QApplication, config_mgr: ConfigManager) -> None:
        super().__init__()
        self._app = app
        self._config_mgr = config_mgr
        self._judge = GeminiJudge()
        self._stats_tracker = SessionStatsTracker(
            db_path=get_stats_db_path(self._config_mgr.base_dir)
        )
        self._session_id: int = 0
        self._probe_running: bool = False
        self._valk_running: bool = False
        self._shutting_down: bool = False

        self._live_mem = D2RLiveMemorySession()
        self._ammo_wake_event = threading.Event()
        self._ammo_worker_thread: threading.Thread | None = None
        self._ammo_emit_epoch: int = 0

        cfg = self._config_mgr.config
        self._overlay = ClownRadarOverlay(
            overlay_position=cfg.overlay_position,
            overlay_width=cfg.overlay_width,
            display_seconds=cfg.display_seconds,
            language=cfg.resolved_language,
        )
        self._ammo_hud = BowAmmoHudOverlay(
            margin_right=cfg.ammo_hud_margin_right,
            margin_top=cfg.ammo_hud_margin_top,
            low_warning=cfg.ammo_low_warning,
            critical_warning=cfg.ammo_critical_warning,
            language=cfg.resolved_language,
        )
        self._overlay.set_visibility_callback(
            lambda vis: self._ammo_hud.set_suppressed_by_card(
                vis and self._config_mgr.config.overlay_position == "top_right"
            )
        )

        self.trigger_signal.connect(self._on_trigger_main_thread)
        self.valkyrie_trigger_signal.connect(self._on_valkyrie_trigger_main_thread)
        self.probe_trigger_signal.connect(self._on_probe_trigger_main_thread)
        self.stats_trigger_signal.connect(self._on_stats_trigger_main_thread)
        self.career_trigger_signal.connect(self._on_career_trigger_main_thread)
        self.escape_signal.connect(self._on_escape_main_thread)
        self.appraisal_ready_signal.connect(self._on_appraisal_ready)
        self.valkyrie_ready_signal.connect(self._on_valkyrie_ready)
        self.ammo_snapshot_signal.connect(self._on_ammo_snapshot_main_thread)
        self.combat_telemetry_signal.connect(self._on_combat_telemetry_main_thread)
        self.probe_ready_signal.connect(self._on_probe_ready)

        self._tray = QSystemTrayIcon(create_tray_qicon(), self)
        self._tray.setToolTip(f"{__app_name__} v{__version__}")
        self._menu = QMenu()
        self._rebuild_tray_menu()
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

        self._hotkey_listener = GlobalHotkeyListener(
            hotkey_spec=cfg.hotkey_keyboard,
            on_trigger=lambda src: self.trigger_signal.emit(src),
            on_escape=lambda: self.escape_signal.emit(),
            probe_hotkey_spec=cfg.memory_probe_hotkey,
            probe_enabled=cfg.memory_probe_enabled,
            on_probe_trigger=lambda src: self.valkyrie_trigger_signal.emit(src),
            stats_hotkey_spec=cfg.stats_hotkey,
            stats_enabled=bool(cfg.stats_hotkey),
            on_stats_trigger=lambda src: self.stats_trigger_signal.emit(src),
            career_hotkey_spec=cfg.career_hotkey,
            career_enabled=bool(cfg.career_hotkey),
            on_career_trigger=lambda src: self.career_trigger_signal.emit(src),
        )

        self._gamepad_listener = GamepadListener(
            on_trigger=lambda src: self.trigger_signal.emit(src),
            combo_enabled=cfg.gamepad_combo_enabled,
            touchpad_long_press_sec=cfg.gamepad_touchpad_long_press_sec,
            stats_combo_enabled=cfg.stats_gamepad_enabled,
            on_stats_trigger=lambda src: self.stats_trigger_signal.emit(src),
        )
        self._gamepad_timer = QTimer(self)
        self._gamepad_timer.setInterval(16)
        self._gamepad_timer.timeout.connect(self._gamepad_listener.poll)

        self._ammo_poll_timer = QTimer(self)
        self._ammo_poll_timer.setInterval(cfg.ammo_hud_poll_ms)
        self._ammo_poll_timer.timeout.connect(self._ammo_wake_event.set)

    def start(self) -> None:
        """Start keyboard & gamepad listeners, background 500ms ammo poller, and startup status."""
        self._hotkey_listener.start()
        self._gamepad_listener.start()
        self._gamepad_timer.start()
        self._start_ammo_worker_if_needed()
        self._sync_ammo_polling_state()

        cfg = self._config_mgr.config
        lang = cfg.resolved_language
        hk_upper = cfg.hotkey_keyboard.upper()

        if not cfg.has_valid_api_key:
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 8.0, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "no_key_title", app=__app_name__),
                    one_liner=tr(lang, "no_key_oneliner"),
                    bullets=[
                        tr(lang, "no_key_b1"),
                        tr(lang, "no_key_b2"),
                        tr(lang, "no_key_b3", hotkey=hk_upper, tp=cfg.gamepad_touchpad_long_press_sec),
                    ],
                )
            )
        else:
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 4.0, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="KEEP",
                    item_name=tr(lang, "ready_title", app=__app_name__),
                    one_liner=tr(lang, "ready_oneliner"),
                    bullets=[
                        tr(lang, "ready_b1", hotkey=hk_upper),
                        tr(lang, "ready_b2", tp=cfg.gamepad_touchpad_long_press_sec),
                        tr(lang, "ready_b3", model=cfg.model),
                    ],
                )
            )
        self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)

        logger.info("%s v%s started (lang=%s) in system tray.", __app_name__, __version__, lang)

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        logger.info("Shutting down %s...", __app_name__)
        self._shutting_down = True
        self._session_id += 1
        self._ammo_poll_timer.stop()
        self._ammo_wake_event.set()
        self._gamepad_timer.stop()
        self._hotkey_listener.stop()
        self._gamepad_listener.stop()
        self._ammo_hud.apply_snapshot(BowAmmoSnapshot())
        self._overlay.dismiss_immediately()
        self._live_mem.close(flush_perf_stats=self._config_mgr.config.ammo_perf_stats_enabled)
        self._stats_tracker.close()
        self._tray.hide()
        self._app.quit()

    def _start_ammo_worker_if_needed(self) -> None:
        if self._ammo_worker_thread is not None and self._ammo_worker_thread.is_alive():
            return

        def _ammo_loop() -> None:
            last_emitted_key: tuple[object, ...] | None = None
            last_combat_poll_mono = 0.0
            last_emitted_combat_key: tuple[object, ...] | None = None
            while not self._shutting_down:
                self._ammo_wake_event.wait()
                self._ammo_wake_event.clear()
                if self._shutting_down:
                    break
                cfg = self._config_mgr.config
                if not cfg.memory_probe_enabled:
                    last_emitted_key = None
                    last_combat_poll_mono = 0.0
                    last_emitted_combat_key = None
                    continue
                epoch = self._ammo_emit_epoch
                snap = self._live_mem.poll_bow_ammo(
                    fast_cache_enabled=cfg.ammo_fast_cache_enabled,
                    perf_stats_enabled=cfg.ammo_perf_stats_enabled,
                )
                if self._shutting_down:
                    break
                emit_key = (
                    epoch,
                    snap.attached,
                    snap.in_game,
                    snap.should_show,
                    snap.ammo_kind,
                    snap.equipped_qty,
                    snap.reserve_qty,
                    snap.character_name,
                    snap.game_session_id,
                )
                total_qty = max(0, snap.equipped_qty) + max(0, snap.reserve_qty)
                needs_critical_pulse = cfg.ammo_hud_enabled and snap.should_show and total_qty <= cfg.ammo_critical_warning
                if emit_key != last_emitted_key or needs_critical_pulse:
                    last_emitted_key = emit_key
                    self.ammo_snapshot_signal.emit(snap)

                # Phase 1B: 1.0s offline combat efficiency & player XP/MF delta poll (strictly in-game only)
                if snap.attached and snap.in_game:
                    now_m = time.monotonic()
                    if (now_m - last_combat_poll_mono) >= 0.95:
                        last_combat_poll_mono = now_m
                        c_delta = self._live_mem.poll_combat_telemetry()
                        if not self._shutting_down and c_delta.attached and c_delta.in_game:
                            c_key = (
                                epoch,
                                c_delta.game_session_id,
                                c_delta.character_name,
                                c_delta.character_level,
                                c_delta.experience_u32,
                                c_delta.magic_find_pct,
                                c_delta.level_id,
                            )
                            if (
                                c_delta.new_total_kills > 0
                                or c_delta.new_merc_deaths > 0
                                or c_key != last_emitted_combat_key
                            ):
                                last_emitted_combat_key = c_key
                                self.combat_telemetry_signal.emit(c_delta)
                else:
                    last_combat_poll_mono = 0.0
                    last_emitted_combat_key = None

        self._ammo_worker_thread = threading.Thread(
            target=_ammo_loop,
            name="d2r-ammo-poller",
            daemon=True,
        )
        self._ammo_worker_thread.start()

    def _on_ammo_snapshot_main_thread(self, result: object) -> None:
        if not isinstance(result, BowAmmoSnapshot):
            return
        cfg = self._config_mgr.config
        if cfg.memory_probe_enabled:
            self._stats_tracker.observe_game_state(
                in_game=bool(result.attached and result.in_game),
                character_name=result.character_name,
                session_token=result.game_session_id,
            )
        if cfg.memory_probe_enabled and cfg.ammo_hud_enabled:
            self._ammo_hud.apply_snapshot(result)
        else:
            self._ammo_hud.apply_snapshot(BowAmmoSnapshot())

    def _on_combat_telemetry_main_thread(self, result: object) -> None:
        if not isinstance(result, CombatTelemetryDelta):
            return
        if not self._config_mgr.config.memory_probe_enabled:
            return
        self._stats_tracker.observe_combat_telemetry(
            in_game=bool(result.attached and result.in_game),
            character_name=result.character_name,
            session_token=result.game_session_id,
            character_level=result.character_level,
            experience_u32=result.experience_u32,
            magic_find_pct=result.magic_find_pct,
            level_id=result.level_id,
            new_total_kills=result.new_total_kills,
            new_elite_kills=result.new_elite_kills,
            new_boss_kills=result.new_boss_kills,
            new_merc_deaths=result.new_merc_deaths,
        )

    def _sync_ammo_polling_state(self) -> None:
        cfg = self._config_mgr.config
        self._ammo_emit_epoch += 1
        self._ammo_hud.update_preferences(
            margin_right=cfg.ammo_hud_margin_right,
            margin_top=cfg.ammo_hud_margin_top,
            low_warning=cfg.ammo_low_warning,
            critical_warning=cfg.ammo_critical_warning,
            language=cfg.resolved_language,
        )
        self._ammo_poll_timer.setInterval(cfg.ammo_hud_poll_ms)
        if cfg.memory_probe_enabled:
            if not cfg.ammo_hud_enabled:
                self._ammo_hud.apply_snapshot(BowAmmoSnapshot())
            self._start_ammo_worker_if_needed()
            if not self._ammo_poll_timer.isActive():
                self._ammo_poll_timer.start()
            self._ammo_wake_event.set()
        else:
            self._ammo_poll_timer.stop()
            if cfg.ammo_perf_stats_enabled:
                self._live_mem.flush_ammo_perf_log("paused")
            self._ammo_hud.apply_snapshot(BowAmmoSnapshot())
            self._live_mem.close(flush_perf_stats=cfg.ammo_perf_stats_enabled)

    def _rebuild_tray_menu(self) -> None:
        cfg = self._config_mgr.config
        lang = cfg.resolved_language
        hk_label = cfg.hotkey_keyboard.upper()

        self._menu.clear()

        act_capture = QAction(tr(lang, "menu_capture", hotkey=hk_label), self._menu)
        act_capture.triggered.connect(
            lambda: QTimer.singleShot(180, lambda: self.trigger_signal.emit("tray_menu"))
        )
        self._menu.addAction(act_capture)

        stats_label = tr(lang, "menu_stats_report")
        if cfg.stats_hotkey:
            stats_label = f"📊 {stats_label} [{cfg.stats_hotkey.upper()}]"
        else:
            stats_label = f"📊 {stats_label}"
        act_stats = QAction(stats_label, self._menu)
        act_stats.triggered.connect(lambda: self.stats_trigger_signal.emit("tray_menu"))
        self._menu.addAction(act_stats)

        career_label = tr(lang, "menu_career_report")
        if cfg.career_hotkey:
            career_label = f"🏛️ {career_label} [{cfg.career_hotkey.upper()}]"
        else:
            career_label = f"🏛️ {career_label}"
        act_career = QAction(career_label, self._menu)
        act_career.triggered.connect(lambda: self.career_trigger_signal.emit("tray_menu"))
        self._menu.addAction(act_career)

        act_stats_reset = QAction(f"🔄 {tr(lang, 'menu_stats_reset')}", self._menu)
        act_stats_reset.triggered.connect(self._reset_session_stats)
        self._menu.addAction(act_stats_reset)

        self._menu.addSeparator()

        # Phase 2B Offline Read-only Memory HUD & Valkyrie Gossip items
        act_mem_toggle = QAction(tr(lang, "menu_memory_toggle"), self._menu)
        act_mem_toggle.setCheckable(True)
        act_mem_toggle.setChecked(cfg.memory_probe_enabled)
        act_mem_toggle.triggered.connect(self._toggle_memory_features)
        self._menu.addAction(act_mem_toggle)

        valk_label = tr(lang, "menu_valkyrie_gossip")
        if cfg.memory_probe_hotkey:
            valk_label = f"🛡️ {valk_label} [{cfg.memory_probe_hotkey.upper()}]"
        act_valk = QAction(valk_label, self._menu)
        act_valk.triggered.connect(lambda: self.valkyrie_trigger_signal.emit("tray_menu"))
        self._menu.addAction(act_valk)

        act_probe = QAction(tr(lang, "menu_probe_run"), self._menu)
        act_probe.triggered.connect(lambda: self.probe_trigger_signal.emit("tray_menu"))
        self._menu.addAction(act_probe)

        act_probe_log = QAction(tr(lang, "menu_probe_log"), self._menu)
        act_probe_log.triggered.connect(
            lambda: open_external_file(get_memory_probe_log_path(self._config_mgr.base_dir))
        )
        self._menu.addAction(act_probe_log)

        self._menu.addSeparator()

        # Language switcher submenu
        lang_menu = self._menu.addMenu(tr(lang, "menu_language"))
        lang_group = QActionGroup(lang_menu)
        lang_group.setExclusive(True)

        lang_options = [
            ("auto", tr(lang, "menu_lang_auto")),
            ("zh-CN", "简体中文 (zh-CN)"),
            ("zh-TW", "繁體中文 (zh-TW)"),
            ("en", "English (en)"),
        ]
        for code, label in lang_options:
            act_lang = QAction(label, lang_menu)
            act_lang.setCheckable(True)
            act_lang.setChecked(cfg.language == code)
            act_lang.triggered.connect(lambda _checked=False, c=code: self._switch_language(c))
            lang_group.addAction(act_lang)
            lang_menu.addAction(act_lang)

        self._menu.addSeparator()

        act_open_cfg = QAction(tr(lang, "menu_open_config"), self._menu)
        act_open_cfg.triggered.connect(lambda: open_external_file(self._config_mgr.config_path))
        menu_actions = [
            act_open_cfg,
        ]
        self._menu.addAction(act_open_cfg)

        act_open_rules = QAction(tr(lang, "menu_open_rules"), self._menu)
        act_open_rules.triggered.connect(lambda: open_external_file(self._config_mgr.rules_path))
        self._menu.addAction(act_open_rules)

        act_reload = QAction(tr(lang, "menu_reload"), self._menu)
        act_reload.triggered.connect(self._reload_configuration)
        self._menu.addAction(act_reload)

        act_open_log = QAction(tr(lang, "menu_open_log"), self._menu)
        act_open_log.triggered.connect(lambda: open_external_file(get_log_path(self._config_mgr.base_dir)))
        self._menu.addAction(act_open_log)

        self._menu.addSeparator()

        act_quit = QAction(tr(lang, "menu_quit"), self._menu)
        act_quit.triggered.connect(self.shutdown)
        self._menu.addAction(act_quit)
        _ = menu_actions

        self._tray.setContextMenu(self._menu)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            open_external_file(self._config_mgr.config_path)

    def _handle_reload_exception(self, action_desc: str, exc: Exception) -> None:
        """Distinguish `json.JSONDecodeError` in `config.json` from unexpected internal errors."""
        lang = self._config_mgr.config.resolved_language
        if isinstance(exc, json.JSONDecodeError):
            logger.warning("%s failed due to invalid config.json JSON syntax: %s", action_desc, exc)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="CLOWN",
                    item_name=tr(lang, "reload_err_title"),
                    one_liner=tr(lang, "reload_err_oneliner"),
                    bullets=[
                        tr(lang, "reload_err_b1", err=exc),
                        tr(lang, "reload_err_b2"),
                        tr(lang, "reload_err_b3"),
                    ],
                )
            )
            return

        logger.exception("%s failed due to internal application error:", action_desc)
        err_summary = f"{type(exc).__name__}: {exc}"
        self._overlay.show_appraisal(
            AppraisalCardData(
                verdict="CLOWN",
                item_name=tr(lang, "reload_internal_err_title"),
                one_liner=tr(lang, "reload_internal_err_oneliner"),
                bullets=[
                    tr(lang, "reload_internal_err_b1", err=err_summary),
                    tr(lang, "reload_internal_err_b2"),
                ],
            )
        )

    def _switch_language(self, lang_code: str) -> None:
        try:
            self._config_mgr.set_language(lang_code)
            self._apply_reloaded_config()
        except Exception as exc:
            self._handle_reload_exception(f"Language switch to '{lang_code}'", exc)

    def _toggle_memory_features(self, checked: bool) -> None:
        try:
            if self._config_mgr.config.ammo_perf_stats_enabled:
                self._live_mem.flush_ammo_perf_log("toggle_flush")
            self._config_mgr.set_memory_probe_enabled(checked)
            self._apply_reloaded_config()
        except Exception as exc:
            self._handle_reload_exception(f"Toggling memory_probe_enabled={checked}", exc)

    def _reload_configuration(self) -> None:
        try:
            if self._config_mgr.config.ammo_perf_stats_enabled:
                self._live_mem.flush_ammo_perf_log("reload_flush")
            self._config_mgr.load()
            self._apply_reloaded_config()
        except Exception as exc:
            self._handle_reload_exception("Hot-reload", exc)

    def _apply_reloaded_config(self) -> None:
        cfg = self._config_mgr.config
        lang = cfg.resolved_language
        self._rebuild_tray_menu()
        self._hotkey_listener.update_hotkey(cfg.hotkey_keyboard)
        self._hotkey_listener.update_probe_hotkey(cfg.memory_probe_hotkey, cfg.memory_probe_enabled)
        self._hotkey_listener.update_stats_hotkey(cfg.stats_hotkey, bool(cfg.stats_hotkey))
        self._hotkey_listener.update_career_hotkey(cfg.career_hotkey, bool(cfg.career_hotkey))
        self._gamepad_listener.update_config(
            combo_enabled=cfg.gamepad_combo_enabled,
            touchpad_long_press_sec=cfg.gamepad_touchpad_long_press_sec,
            stats_combo_enabled=cfg.stats_gamepad_enabled,
        )
        self._overlay.update_preferences(
            overlay_position=cfg.overlay_position,
            overlay_width=cfg.overlay_width,
            display_seconds=4.5,
            language=lang,
        )
        self._overlay.show_appraisal(
            AppraisalCardData(
                verdict="KEEP",
                item_name=tr(lang, "reload_ok_title"),
                one_liner=tr(lang, "reload_ok_oneliner"),
                bullets=[
                    tr(
                        lang,
                        "reload_ok_b1",
                        model=cfg.model,
                        thinking=cfg.thinking_level,
                        key_state=tr(lang, "state_configured" if cfg.has_valid_api_key else "state_missing"),
                    ),
                    tr(
                        lang,
                        "reload_ok_b2",
                        hotkey=cfg.hotkey_keyboard.upper(),
                        sec=cfg.display_seconds,
                        pos=cfg.overlay_position,
                        ui_lang=lang,
                    ),
                    tr(
                        lang,
                        "reload_ok_b3",
                        combo=tr(lang, "state_on" if cfg.gamepad_combo_enabled else "state_off"),
                        tp=cfg.gamepad_touchpad_long_press_sec,
                    ),
                ],
            )
        )
        self._overlay.update_preferences(
            overlay_position=cfg.overlay_position,
            overlay_width=cfg.overlay_width,
            display_seconds=cfg.display_seconds,
            language=lang,
        )
        if cfg.ammo_perf_stats_enabled:
            self._live_mem.flush_ammo_perf_log("reload_flush")
        self._live_mem.reset_ammo_perf_stats()
        self._live_mem.invalidate_ammo_cache("config_reloaded")
        self._sync_ammo_polling_state()

    def _on_escape_main_thread(self) -> None:
        if self._overlay.is_card_active:
            logger.info("Esc pressed while overlay active -> dismissing card immediately.")
            self._session_id += 1
            self._overlay.dismiss_immediately()

    def _on_stats_trigger_main_thread(self, source: str) -> None:
        """Pop or toggle closed the 12-second Sanctuary Session & Run Loot Report card (`F11` / `Select+R3`)."""
        if source != "tray_menu" and self._overlay.is_stats_report_active:
            logger.info("Stats hotkey [%s] pressed while report active -> toggling closed.", source)
            self._overlay.dismiss_immediately()
            return

        cfg = self._config_mgr.config
        lang = cfg.resolved_language
        d2r_rect = find_d2r_client_rect()
        anchor_src = "d2r_window" if d2r_rect is not None else "primary_monitor"

        snap = self._stats_tracker.snapshot()
        view = format_session_report_card(snap, lang=lang)
        logger.info(
            "Showing session loot report via [%s]: runs=%d field_s=%.1f town_s=%.1f lvl_id=%d(town=%s) "
            "kills=%d (E=%d B=%d) xp=%+d merc_rips=%d calls=%d unique=%d (UP=%d KEEP=%d STASH=%d CLOWN=%d)",
            source,
            snap.completed_runs,
            snap.combat_field_total_sec,
            snap.town_total_sec,
            snap.current_level_id,
            snap.currently_in_town,
            snap.total_kills,
            snap.elite_kills,
            snap.boss_kills,
            snap.char_net_exp,
            snap.merc_deaths,
            snap.total_calls,
            snap.unique_items,
            snap.upgrade_count,
            snap.keep_count,
            snap.stash_count,
            snap.clown_count,
        )

        self._overlay.update_preferences(
            cfg.overlay_position,
            cfg.overlay_width,
            cfg.stats_display_seconds,
            lang,
        )
        self._overlay.show_stats_report(
            title=view.title,
            one_liner=view.one_liner,
            html_body=view.html_body,
            has_jackpot=view.has_jackpot,
            region=d2r_rect,
            source=anchor_src,
        )
        self._overlay.update_preferences(
            cfg.overlay_position,
            cfg.overlay_width,
            cfg.display_seconds,
            lang,
        )

    def _on_career_trigger_main_thread(self, source: str) -> None:
        """Pop or toggle closed the Cross-Session Sanctuary Career Loot & ROI Ledger (`Shift+F11` / Tray)."""
        if source != "tray_menu" and self._overlay.is_career_report_active:
            logger.info("Career ledger hotkey [%s] pressed while active -> toggling closed.", source)
            self._overlay.dismiss_immediately()
            return

        cfg = self._config_mgr.config
        lang = cfg.resolved_language
        d2r_rect = find_d2r_client_rect()
        anchor_src = "d2r_window" if d2r_rect is not None else "primary_monitor"

        c_snap = self._stats_tracker.career_snapshot()
        view = format_career_report_card(c_snap, lang=lang)
        logger.info(
            "Showing career loot ledger via [%s]: sessions=%d runs=%d(live=%s) field_s=%.1f town_s=%.1f "
            "kills=%d (E=%d B=%d) unique=%d (UP=%d KEEP=%d STASH=%d CLOWN=%d) heroes=%d areas=%d hof=%d",
            source,
            c_snap.sessions_count,
            c_snap.total_runs,
            c_snap.has_live_run,
            c_snap.combat_field_total_sec,
            c_snap.town_total_sec,
            c_snap.total_kills,
            c_snap.elite_kills,
            c_snap.boss_kills,
            c_snap.unique_items,
            c_snap.upgrade_count,
            c_snap.keep_count,
            c_snap.stash_count,
            c_snap.clown_count,
            len(c_snap.hero_rows),
            len(c_snap.area_rows),
            len(c_snap.hall_of_fame),
        )

        self._overlay.update_preferences(
            cfg.overlay_position,
            cfg.overlay_width,
            cfg.career_display_seconds,
            lang,
        )
        self._overlay.show_career_report(
            title=view.title,
            one_liner=view.one_liner,
            html_body=view.html_body,
            has_jackpot=view.has_jackpot,
            region=d2r_rect,
            source=anchor_src,
        )
        self._overlay.update_preferences(
            cfg.overlay_position,
            cfg.overlay_width,
            cfg.display_seconds,
            lang,
        )

    def _reset_session_stats(self) -> None:
        """Reset tonight's in-memory counters while preserving past runs/appraisals in `stats.db`."""
        self._stats_tracker.reset_session()
        cfg = self._config_mgr.config
        lang = cfg.resolved_language
        hk_label = (cfg.stats_hotkey or "F11").upper()
        logger.info("Session loot statistics reset by user via tray menu.")
        self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 4.5, lang)
        self._overlay.show_appraisal(
            AppraisalCardData(
                verdict="KEEP",
                item_name=tr(lang, "stats_reset_title"),
                one_liner=tr(lang, "stats_reset_oneliner"),
                bullets=[tr(lang, "stats_reset_b1", hotkey=hk_label)],
                is_error=True,
            )
        )
        self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)

    def _on_valkyrie_trigger_main_thread(self, source: str) -> None:
        """Handle `F10` / tray menu class-aware companion gossip (Amazon Valkyrie / Warlock Bound Demon)."""
        cfg = self._config_mgr.config
        lang = cfg.resolved_language

        if not cfg.memory_probe_enabled:
            logger.info("Companion gossip requested via [%s], but memory_probe_enabled is false.", source)
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 5.0, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "probe_disabled_title"),
                    one_liner=tr(lang, "probe_disabled_oneliner"),
                    bullets=[
                        tr(lang, "probe_disabled_b1"),
                        tr(lang, "probe_disabled_b2", hotkey=cfg.memory_probe_hotkey.upper()),
                    ],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
            return

        if self._valk_running:
            return
        self._valk_running = True
        self._session_id += 1
        logger.info("Reading live companion gossip (Valkyrie / Bound Demon) triggered by [%s]...", source)

        def _valk_worker() -> None:
            try:
                snap = self._live_mem.read_companion_gossip_snapshot()
            except Exception as exc:
                logger.exception("Companion snapshot worker unexpected error: %s", exc)
                snap = CompanionGossipResult(error_detail=str(exc))
            finally:
                self._valk_running = False
            self.valkyrie_ready_signal.emit(snap)

        threading.Thread(target=_valk_worker, name="d2r-companion-gossip", daemon=True).start()

    def _on_valkyrie_ready(self, result: object) -> None:
        # Backward-compatible coercion if a caller emits a direct ValkyrieSnapshot or BoundDemonSnapshot
        if isinstance(result, ValkyrieSnapshot):
            result = CompanionGossipResult(
                attached=result.attached,
                in_game=result.in_game,
                player_class_id=0,
                kind="valkyrie",
                valkyrie=result,
                error_detail=result.error_detail,
            )
        elif isinstance(result, BoundDemonSnapshot):
            result = CompanionGossipResult(
                attached=result.attached,
                in_game=result.in_game,
                player_class_id=result.player_class_id,
                player_name=result.player_name,
                kind="bound_demon",
                bound_demon=result,
                error_detail=result.error_detail,
            )
        elif not isinstance(result, CompanionGossipResult):
            return

        cfg = self._config_mgr.config
        lang = cfg.resolved_language
        hk_upper = cfg.memory_probe_hotkey.upper()
        d2r_rect = find_d2r_client_rect()
        anchor_src = "d2r_window" if d2r_rect is not None else "primary_monitor"

        logger.info(
            "Companion gossip result: attached=%s in_game=%s class_id=%s kind=%s",
            result.attached,
            result.in_game,
            result.player_class_id,
            result.kind,
        )
        if not result.attached:
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 6.0, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "valk_not_running_title"),
                    one_liner=tr(lang, "valk_not_running_oneliner"),
                    bullets=[tr(lang, "valk_not_running_b1")],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
            return

        if not result.in_game:
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 6.0, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "valk_not_ingame_title"),
                    one_liner=tr(lang, "valk_not_ingame_oneliner"),
                    bullets=[tr(lang, "valk_not_ingame_b1")],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
            return

        if result.kind == "bound_demon":
            bd = result.bound_demon
            if bd is None or not bd.found:
                self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 6.0, lang)
                self._overlay.show_appraisal(
                    AppraisalCardData(
                        verdict="STASH",
                        item_name=tr(lang, "demon_none_title"),
                        one_liner=tr(lang, "demon_none_oneliner"),
                        bullets=[tr(lang, "demon_none_b1", hotkey=hk_upper)],
                    )
                )
                self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
                return

            bd_view = format_bound_demon_gossip_card(bd, lang=lang)
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
            self._overlay.show_bound_demon_gossip(
                title=bd_view.title,
                one_liner=bd_view.one_liner,
                html_body=bd_view.html_body,
                has_jackpot=bd_view.has_jackpot,
                region=d2r_rect,
                source=anchor_src,
            )
            return

        if result.kind == "unsupported_class":
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 6.0, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "companion_unsupported_title"),
                    one_liner=tr(lang, "companion_unsupported_oneliner", hotkey=hk_upper),
                    bullets=[tr(lang, "companion_unsupported_b1", hotkey=hk_upper)],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
            return

        valk = result.valkyrie
        if valk is None or not valk.found or not valk.items:
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 6.0, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "valk_none_title"),
                    one_liner=tr(lang, "valk_none_oneliner"),
                    bullets=[tr(lang, "valk_none_b1", hotkey=hk_upper)],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
            return

        view = format_valkyrie_gossip_card(valk, lang=lang)
        self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
        self._overlay.show_valkyrie_gossip(
            title=view.title,
            one_liner=view.one_liner,
            html_body=view.html_body,
            has_jackpot=view.has_jackpot,
            region=d2r_rect,
            source=anchor_src,
        )

    def _on_probe_trigger_main_thread(self, source: str) -> None:
        """Handle read-only memory probe trigger from tray menu or `F10` hotkey."""
        cfg = self._config_mgr.config
        lang = cfg.resolved_language

        if not cfg.memory_probe_enabled:
            logger.info("Memory probe requested via [%s], but memory_probe_enabled is false.", source)
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 3.8, lang)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "probe_disabled_title"),
                    one_liner=tr(lang, "probe_disabled_oneliner"),
                    bullets=[
                        tr(lang, "probe_disabled_b1"),
                        tr(lang, "probe_disabled_b2", hotkey=cfg.memory_probe_hotkey.upper()),
                    ],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)
            return

        if self._probe_running:
            logger.debug("Memory probe already in progress; ignoring duplicate trigger.")
            return

        self._probe_running = True
        logger.info("Launching read-only D2R memory probe triggered by [%s]...", source)

        def _probe_worker() -> None:
            try:
                summary = execute_live_d2r_memory_probe(self._config_mgr.base_dir)
            except Exception as exc:
                logger.exception("Memory probe worker unexpected error: %s", exc)
                summary = ProbeSummary(
                    success=False,
                    pattern_hit=False,
                    short_message=str(exc),
                    log_path=get_memory_probe_log_path(self._config_mgr.base_dir),
                )
            finally:
                self._probe_running = False
            self.probe_ready_signal.emit(summary)

        threading.Thread(target=_probe_worker, name="d2r-mem-probe", daemon=True).start()

    def _on_probe_ready(self, result: object) -> None:
        if not isinstance(result, ProbeSummary):
            return
        cfg = self._config_mgr.config
        lang = cfg.resolved_language

        self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 4.0, lang)
        if result.success and result.pattern_hit:
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="KEEP",
                    item_name=tr(lang, "probe_hit_title"),
                    one_liner=tr(lang, "probe_hit_oneliner"),
                    bullets=[
                        tr(lang, "probe_hit_b1", summary=result.short_message),
                        tr(lang, "probe_hit_b2"),
                    ],
                )
            )
        else:
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=tr(lang, "probe_miss_title"),
                    one_liner=tr(lang, "probe_miss_oneliner"),
                    bullets=[
                        tr(lang, "probe_miss_b1", summary=result.short_message[:140]),
                        tr(lang, "probe_miss_b2"),
                    ],
                )
            )
        self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds, lang)

    def _on_trigger_main_thread(self, source: str) -> None:
        self._session_id += 1
        req_id = self._session_id
        logger.info("Appraisal session #%d triggered by [%s]", req_id, source)

        if self._overlay.isVisible():
            self._overlay.dismiss_immediately()
            QApplication.processEvents()

        cfg = self._config_mgr.config
        lang = cfg.resolved_language

        try:
            raw_shot = grab_raw_screen()
        except Exception as exc:
            logger.exception("Screen capture failed on session #%d: %s", req_id, exc)
            self._stats_tracker.record_appraisal(
                verdict="CLOWN",
                item_name=tr(lang, "cap_err_title"),
                one_liner=tr(lang, "cap_err_oneliner"),
                is_error=True,
            )
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="CLOWN",
                    item_name=tr(lang, "cap_err_title"),
                    one_liner=tr(lang, "cap_err_oneliner"),
                    bullets=[
                        tr(lang, "cap_err_b1", err=exc),
                        tr(lang, "cap_err_b2"),
                    ],
                    is_error=True,
                )
            )
            return

        self._overlay.update_preferences(
            overlay_position=cfg.overlay_position,
            overlay_width=cfg.overlay_width,
            display_seconds=cfg.display_seconds,
            language=lang,
        )
        self._sync_ammo_polling_state()
        self._overlay.show_scanning(region=raw_shot.region, source=raw_shot.source)

        system_instruction = self._config_mgr.build_system_instruction()
        worker = threading.Thread(
            target=self._run_appraisal_worker,
            args=(req_id, raw_shot, cfg, system_instruction),
            name=f"gemini-req-{req_id}",
            daemon=True,
        )
        worker.start()

    def _run_appraisal_worker(
        self,
        req_id: int,
        raw_shot: RawScreenShot,
        cfg,
        system_instruction: str,
    ) -> None:
        lang = cfg.resolved_language
        try:
            payload = encode_raw_screenshot(raw_shot)
            result = self._judge.appraise_screenshot(
                jpeg_bytes=payload.jpeg_bytes,
                config=cfg,
                system_instruction=system_instruction,
            )
        except Exception as exc:
            logger.exception("Unexpected worker error on session #%d: %s", req_id, exc)
            result = AppraisalCardData(
                verdict="CLOWN",
                item_name=tr(lang, "worker_err_title"),
                one_liner=tr(lang, "worker_err_oneliner"),
                bullets=[str(exc)[:120], tr(lang, "worker_err_b2")],
                is_error=True,
            )

        self.appraisal_ready_signal.emit(req_id, result)

    def _on_appraisal_ready(self, req_id: int, result: object) -> None:
        if req_id != self._session_id:
            logger.debug("Discarding superseded/cancelled appraisal session #%d (current=#%d)", req_id, self._session_id)
            return
        if isinstance(result, AppraisalCardData):
            self._stats_tracker.record_appraisal(
                verdict=result.verdict,
                item_name=result.item_name,
                one_liner=result.one_liner,
                loot_score=result.loot_score,
                tooltip_fingerprint=result.tooltip_fingerprint,
                is_error=result.is_error,
                is_no_item=result.is_no_item,
                web_searched=result.web_searched,
            )
            self._overlay.show_appraisal(result)
