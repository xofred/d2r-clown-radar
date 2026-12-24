"""Unit & integration tests for Session/Run Loot Stats, SQLite persistence, Select+R3, and F11 toggle."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pynput import keyboard
from PySide6.QtWidgets import QApplication

from src.config_manager import ConfigManager
from src.gamepad_listener import GamepadTriggerStateMachine
from src.gemini_judge import parse_appraisal_json
from src.hotkey_listener import GlobalHotkeyListener
from src.memory_probe import BowAmmoSnapshot
from src.session_stats import SessionStatsTracker, format_session_report_card
from src.tray_app import ClownRadarController


def _ensure_qapp() -> QApplication:
    inst = QApplication.instance()
    if inst is None:
        inst = QApplication([])
    return inst  # type: ignore[return-value]


def test_select_plus_r3_gamepad_chord_and_toggle_cooldown() -> None:
    fsm = GamepadTriggerStateMachine(
        combo_enabled=True,
        touchpad_long_press_sec=0.6,
        stats_combo_enabled=True,
    )

    # 1. Realistic couch chord: hold Select at t=1.00, press R3 0.45s later -> fires Select+R3 (NOT L3+R3!)
    assert fsm.set_select(0, True, 1.00) is None
    assert fsm.set_r3(0, True, 1.45) == "gamepad:Select+R3"

    # Release R3 while still holding Select, tap R3 within 0.55s debounce -> blocked
    fsm.set_r3(0, False, 1.60)
    assert fsm.set_r3(0, True, 1.80) is None
    fsm.set_r3(0, False, 1.85)
    fsm.set_select(0, False, 1.86)

    # 2. Re-press 0.70s after 1.45s (>= 0.55s toggle cooldown), even with R3 landing 0.12s before Select -> toggles!
    assert fsm.set_r3(0, True, 2.10) is None
    assert fsm.set_select(0, True, 2.22) == "gamepad:Select+R3"
    fsm.set_r3(0, False, 2.30)
    fsm.set_select(0, False, 2.30)

    # 3. Disabling stats_combo_enabled suppresses Select+R3 while keeping L3+R3 active
    fsm.update_settings(combo_enabled=True, touchpad_long_press_sec=0.6, stats_combo_enabled=False)
    assert fsm.set_select(0, True, 5.00) is None
    assert fsm.set_r3(0, True, 5.10) is None
    fsm.set_select(0, False, 5.20)
    fsm.set_r3(0, False, 5.20)

    assert fsm.set_l3(0, True, 6.00) is None
    assert fsm.set_r3(0, True, 6.08) == "gamepad:L3+R3"


def test_f11_hotkey_and_modifier_specificity() -> None:
    events: list[tuple[str, str]] = []
    listener = GlobalHotkeyListener(
        hotkey_spec="f9",
        on_trigger=lambda s: events.append(("appraise", s)),
        on_escape=lambda: events.append(("esc", "esc")),
        probe_hotkey_spec="f10",
        probe_enabled=True,
        on_probe_trigger=lambda s: events.append(("probe", s)),
        stats_hotkey_spec="f11",
        stats_enabled=True,
        on_stats_trigger=lambda s: events.append(("stats", s)),
    )

    # 1. Plain F11 triggers stats report
    listener._handle_press(keyboard.Key.f11)
    listener._handle_release(keyboard.Key.f11)
    assert events == [("stats", "keyboard:F11")]

    # 2. Holding D2R `Alt` (show ground items) + pressing `F9` STILL triggers appraisal!
    events.clear()
    listener._handle_press(keyboard.Key.alt_l)
    listener._handle_press(keyboard.Key.f9)
    listener._handle_release(keyboard.Key.f9)
    listener._handle_release(keyboard.Key.alt_l)
    assert events == [("appraise", "keyboard:F9")]

    # 3. If user binds `stats_hotkey = "shift+f9"`, Shift+F9 prefers the more specific chord over plain F9!
    events.clear()
    listener.update_stats_hotkey("shift+f9", True)
    listener._handle_press(keyboard.Key.shift_l)
    listener._handle_press(keyboard.Key.f9)
    listener._handle_release(keyboard.Key.f9)
    listener._handle_release(keyboard.Key.shift_l)
    assert events == [("stats", "keyboard:SHIFT+F9")]


def test_session_stats_dedup_runs_town_attribution_sqlite_and_trilingual_report(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "stats.db"
    tracker = SessionStatsTracker(db_path=db_file, now_mono=100.0, now_epoch=1_700_000_100.0)

    # 1. Transient <2.0s loading blip MUST NOT count as a completed run
    tracker.observe_game_state(in_game=True, character_name="WinnieOff", now_mono=101.0, now_epoch=1_700_000_101.0)
    tracker.observe_game_state(in_game=False, character_name="WinnieOff", now_mono=102.2, now_epoch=1_700_000_102.2)
    assert tracker.snapshot(now_mono=103.0).completed_runs == 0

    # 2. Run #1 (90s in "The Pit", then return to "Rogue Encampment" town to appraise with Cain)
    tracker.observe_game_state(
        in_game=True,
        character_name="WinnieOff",
        area_name="The Pit",
        now_mono=110.0,
        now_epoch=1_700_000_110.0,
    )
    tracker.observe_game_state(
        in_game=True,
        character_name="WinnieOff",
        area_name="Rogue Encampment",  # Town visit — must preserve `last_combat_area == "The Pit"`!
        now_mono=185.0,
        now_epoch=1_700_000_185.0,
    )

    # Empty tooltip mispress & API error MUST go to `skipped_or_errors` (NEVER Clown!)
    no_item_card = parse_appraisal_json(
        '{"verdict": "CLOWN", "item_name": "未检测到装备面板", "one_liner": "请把鼠标放到装备上", "bullets": ["重截"]}'
    )
    assert no_item_card.is_no_item is True
    assert (
        tracker.record_appraisal(
            verdict=no_item_card.verdict,
            item_name=no_item_card.item_name,
            one_liner=no_item_card.one_liner,
            is_no_item=no_item_card.is_no_item,
            now_mono=186.0,
            now_epoch=1_700_000_186.0,
        )
        is False
    )
    assert (
        tracker.record_appraisal(
            verdict="CLOWN",
            item_name="AI 鉴宝连接翻车",
            one_liner="超时",
            is_error=True,
            now_mono=187.0,
            now_epoch=1_700_000_187.0,
        )
        is False
    )

    # Drop 1: Griffon's Eye (UPGRADE, score=98) pressed 4 times in excitement -> 1 unique + 3 duplicates!
    griffon_json = (
        '{"verdict": "UPGRADE", "item_name": "狮鹫之眼 (权冠)", '
        '"one_liner": "满变-20/+15电系毕业神头，直接焊死在头上！", '
        '"bullets": ["-20%敌电抗满变"], "loot_score": 98, '
        '"tooltip_fingerprint": "griffons_eye|218|-20|15"}'
    )
    g_card = parse_appraisal_json(griffon_json)
    assert g_card.loot_score == 98
    assert g_card.tooltip_fingerprint == "griffons_eye|218|-20|15"

    for press_idx in range(4):
        is_new = tracker.record_appraisal(
            verdict=g_card.verdict,
            item_name=g_card.item_name,
            one_liner=g_card.one_liner,
            loot_score=g_card.loot_score,
            tooltip_fingerprint=g_card.tooltip_fingerprint,
            now_mono=188.0 + press_idx,
            now_epoch=1_700_000_188.0 + press_idx,
        )
        assert is_new is (press_idx == 0)

    # Drop 2 & 3: Two DIFFERENT Nagelrings gambled back-to-back (18% MF vs 30% MF) -> 2 distinct unique items!
    assert (
        tracker.record_appraisal(
            verdict="CLOWN",
            item_name="拿各的戒指",
            one_liner="18MF过渡都没人要，喂恰西！",
            loot_score=12,
            tooltip_fingerprint="nagelring|62|18",
            now_mono=193.0,
            now_epoch=1_700_000_193.0,
        )
        is True
    )
    assert (
        tracker.record_appraisal(
            verdict="STASH",
            item_name="拿各的戒指",
            one_liner="30MF满变拿各，小号开荒凑MF可锁箱！",
            loot_score=60,
            tooltip_fingerprint="nagelring|74|30",
            now_mono=196.0,
            now_epoch=1_700_000_196.0,
        )
        is True
    )

    # Finish Run #1 at t=200.0 (duration = 90.0s)
    tracker.observe_game_state(in_game=False, character_name="WinnieOff", now_mono=200.0, now_epoch=1_700_000_200.0)

    # Start Run #2 in "Travincal" at t=210.0, drop a KEEP Highlord's Wrath (score=86), check snapshot at t=330.0 (120s live)
    tracker.observe_game_state(
        in_game=True,
        character_name="WinnieOff",
        area_name="Travincal",
        now_mono=210.0,
        now_epoch=1_700_000_210.0,
    )
    assert (
        tracker.record_appraisal(
            verdict="KEEP",
            item_name="大君之怒",
            one_liner="物理弓马与双热标配项链！",
            loot_score=86,
            tooltip_fingerprint="highlords_wrath|20|35",
            now_mono=260.0,
            now_epoch=1_700_000_260.0,
        )
        is True
    )

    snap = tracker.snapshot(now_mono=330.0)
    assert snap.character_name == "WinnieOff"
    assert snap.completed_runs == 1
    assert snap.in_current_run is True
    assert snap.run_number == 2
    assert snap.current_run_sec == 120.0
    assert snap.in_game_total_sec == 210.0  # 90s completed + 120s live
    assert snap.avg_run_sec == 90.0

    # Calls = 2 skipped/err + 4 Griffon + 2 Nagels + 1 Highlord = 9 total calls, 4 unique, 3 dup, 2 skipped!
    assert snap.total_calls == 9
    assert snap.unique_items == 4
    assert snap.duplicate_calls == 3
    assert snap.skipped_or_errors == 2
    assert (snap.upgrade_count, snap.keep_count, snap.stash_count, snap.clown_count) == (1, 1, 1, 1)
    assert snap.core_hit_rate_pct == 50.0
    assert snap.keepable_rate_pct == 75.0
    assert snap.best_drop is not None
    assert "狮鹫之眼" in snap.best_drop.item_name
    assert snap.best_drop.loot_score == 98
    assert snap.best_drop.area_name == "The Pit"  # Attributed to combat area, NOT Rogue Encampment town!

    # Render tri-language HTML cards (`zh-CN`, `zh-TW`, `en`)
    for lang, expected_phrase in [
        ("zh-CN", "第 2 把进行中"),
        ("zh-TW", "第 2 把進行中"),
        ("en", "Run #2 live"),
    ]:
        view = format_session_report_card(snap, lang=lang)
        assert view.has_jackpot is True
        assert "WinnieOff" in view.title
        assert expected_phrase in view.html_body
        assert "狮鹫之眼" in view.html_body

    # Reset session -> in-memory counters zeroed (while still in-game as Run #1 of new session),
    # AND historical rows remain persisted in SQLite `stats.db`!
    tracker.reset_session(now_mono=340.0, now_epoch=1_700_000_340.0)
    after_reset = tracker.snapshot(now_mono=345.0)
    assert after_reset.total_calls == 0
    assert after_reset.unique_items == 0
    assert after_reset.completed_runs == 0
    assert after_reset.in_current_run is True
    assert after_reset.run_number == 1

    tracker.close(now_mono=350.0, now_epoch=1_700_000_350.0)

    conn = sqlite3.connect(str(db_file))
    try:
        runs_rows = conn.execute("SELECT character_name, area_name, duration_sec FROM runs ORDER BY id").fetchall()
        app_rows = conn.execute(
            "SELECT item_name, area_name, is_duplicate, verdict, loot_score FROM appraisals ORDER BY id"
        ).fetchall()
        assert len(runs_rows) == 3  # Run 1 (90s), Run 2 finalized on reset (130s), new Run 1 finalized on close (10s)
        assert runs_rows[0][0] == "WinnieOff" and runs_rows[0][1] == "The Pit"
        # 4 Griffon rows (1 unique + 3 duplicate) + 2 Nagel + 1 Highlord = 7 valid appraisal rows (errors excluded!)
        assert len(app_rows) == 7
        assert sum(1 for r in app_rows if r[2] == 0) == 4
        assert sum(1 for r in app_rows if r[2] == 1) == 3
        assert app_rows[0][1] == "The Pit"
    finally:
        conn.close()


def test_controller_f11_and_select_r3_toggle_and_battle_net_zero_memory_safety(
    tmp_path: Path,
) -> None:
    app = _ensure_qapp()
    mgr = ConfigManager(base_dir=tmp_path)
    mgr.load()
    assert mgr.config.stats_hotkey == "f11"
    assert mgr.config.stats_gamepad_enabled is True
    assert mgr.config.memory_probe_enabled is False  # Default safe Battle.net screenshot-only mode!

    ctrl = ClownRadarController(app=app, config_mgr=mgr)
    try:
        # Record a sample drop directly via `_on_appraisal_ready`
        ctrl._session_id = 7
        sample = parse_appraisal_json(
            '{"verdict": "KEEP", "item_name": "乔丹之石", "one_liner": "+1全技能法力上限戒指！", '
            '"bullets": ["自用或召唤暗黑破坏神"], "loot_score": 89, "tooltip_fingerprint": "soj|1|25"}'
        )
        ctrl._on_appraisal_ready(7, sample)
        assert ctrl._overlay.is_card_active is True
        assert ctrl._overlay.is_stats_report_active is False

        # 1. Trigger via `keyboard:F11` -> switches overlay into Stats Report card!
        ctrl._on_stats_trigger_main_thread("keyboard:F11")
        assert ctrl._overlay.is_stats_report_active is True
        assert "乔丹之石" in ctrl._overlay._bullets_label.text()

        # 2. Pressing `keyboard:F11` (or `gamepad:Select+R3`) while Stats Report is active TOGGLES IT CLOSED!
        ctrl._on_stats_trigger_main_thread("gamepad:Select+R3")
        assert ctrl._overlay.is_card_active is False
        assert ctrl._overlay.is_stats_report_active is False

        # 3. Pressing `gamepad:Select+R3` again pops it back open!
        ctrl._on_stats_trigger_main_thread("gamepad:Select+R3")
        assert ctrl._overlay.is_stats_report_active is True

        # 4. When `memory_probe_enabled` is toggled True, incoming `BowAmmoSnapshot` drives run state with 0 extra RPMs
        mgr.config.memory_probe_enabled = True
        ctrl._on_ammo_snapshot_main_thread(
            BowAmmoSnapshot(attached=True, in_game=True, should_show=False, character_name="WinnieOff")
        )
        snap = ctrl._stats_tracker.snapshot()
        assert snap.memory_tracking_active is True
        assert snap.in_current_run is True
        assert snap.character_name == "WinnieOff"

        # 5. Tray reset action resets counters cleanly without counting reset notice as an item
        ctrl._reset_session_stats()
        assert ctrl._stats_tracker.snapshot().unique_items == 0
    finally:
        ctrl._ammo_poll_timer.stop()
        ctrl._hotkey_listener.stop()
        ctrl._gamepad_listener.stop()
        ctrl._overlay.dismiss_immediately()
        ctrl._ammo_hud.hide()
        ctrl._stats_tracker.close()
        ctrl._tray.hide()
