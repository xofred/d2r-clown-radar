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


def test_bowazon_lobby_client_table_and_fast_pgame_reload_split_runs_cleanly(
    tmp_path: Path,
) -> None:
    """Live regression test reproducing tonight's `统计.png` / `app.log` / `memory_probe 2.log` bug:

    1. When D2R sits in the Character Selection Lobby (`*ppGame == 0`), `Client UnitHashTable` STILL holds
       the 3D preview doll (`WillemDafoeBow`, equipped bow + 482 arrows, `c_score > 0`)!
       - Both cold start in lobby AND `Save & Exit` after `3.0s` positive TTL (and after `3.5s` `lobby_idle` TTL!)
         MUST report `in_game=False, should_show=False` (no Bow Ammo pill on lobby screen, and active Run ends!).
    2. Even if an ultra-fast NVMe reload transitions directly from `pgame_1` to `pgame_2` between two 500ms
       ticks without ever seeing `*ppGame == 0`, `game_session_id` (`pgame_addr`) splits the two runs cleanly!
    3. Multi-character evening (`WinnieOff` Run #1 drops `庇护结界 60分`, then switches to `WillemDafoeBow` for
       Runs #2 and #3) displays `(本晚2角色)` and `[备胎锁箱 · 60分 · 第1把 · WinnieOff]`.
    """
    import struct
    from src.memory_probe import (
        CachedAmmoPoller,
        LOBBY_IDLE_FALLBACK_TTL_SEC,
        POSITIVE_CACHE_TTL_SEC,
        UNIT_ITEM,
        UNIT_PLAYER,
        _PATTERN_CACHE,
        _VERIFIED_LIVE_PGAME_KEYS,
    )
    from tests.test_ammo_fast_cache import _build_populated_act_world

    ctx = _build_populated_act_world(pid=14468, clutter_items=20)
    reader = ctx["reader"]
    ppgame_rva = int(ctx["ppgame_rva"])
    pgame_1 = int(ctx["pgame_addr"])
    player_addr = int(ctx["player_addr"])
    bow_addr = int(ctx["bow_addr"])
    eq_quiver_addr = int(ctx["eq_quiver_addr"])

    # ALSO wire a live `Client UnitHashTable` inside `reader.image` holding the 3D lobby preview doll & bow/arrows!
    client_table_rva = 0xC000
    c_instr = 0x1800
    rel_c = client_table_rva - (c_instr + 7)
    # Match `client-unit-hash-v3-r14`: `4C 8D 35 <disp32> 49 8B ...`
    reader.image[c_instr : c_instr + 3] = bytes.fromhex("4C 8D 35")
    struct.pack_into("<i", reader.image, c_instr + 3, rel_c)
    reader.image[c_instr + 7 : c_instr + 15] = bytes.fromhex("49 8B 86 00 04 00 00 48")

    # Populate ClientTable player bucket & item buckets so `validate_client_unit_table` scores > 0 even in lobby!
    struct.pack_into("<Q", reader.image, client_table_rva + UNIT_PLAYER * 0x400 + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", reader.image, client_table_rva + UNIT_ITEM * 0x400 + (101 & 0x7F) * 8, bow_addr)
    struct.pack_into("<Q", reader.image, client_table_rva + UNIT_ITEM * 0x400 + (102 & 0x7F) * 8, eq_quiver_addr)

    _PATTERN_CACHE.clear()
    _VERIFIED_LIVE_PGAME_KEYS.clear()

    poller = CachedAmmoPoller()
    tracker = SessionStatsTracker(db_path=tmp_path / "tonight.db", now_mono=10.0, now_epoch=1_798_114_232.0)

    # Phase A: Start in Character Selection Lobby (`*ppGame == 0`, 3D preview `ClientTable` populated!)
    struct.pack_into("<Q", reader.image, ppgame_rva, 0)
    s_lobby0 = poller.poll(reader, now_monotonic=10.0)
    assert s_lobby0.in_game is False
    assert s_lobby0.should_show is False
    tracker.observe_game_state(
        in_game=s_lobby0.in_game,
        character_name=s_lobby0.character_name,
        session_token=s_lobby0.game_session_id,
        now_mono=10.0,
        now_epoch=1_798_114_232.0,
    )
    assert tracker.snapshot(now_mono=15.0).run_number == 0

    # Phase B: Warlock `WinnieOff` runs 1 game (`t=20 -> t=120`) and finds `庇护结界 (60分)`
    tracker.observe_game_state(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x220001000,
        now_mono=20.0,
        now_epoch=1_798_114_242.0,
    )
    tracker.record_appraisal(
        verdict="STASH",
        item_name="庇护结界（哥德盾·3.3新版自带1孔）",
        one_liner="3.3新版自带1孔且全抗45接近满变",
        loot_score=60,
        tooltip_fingerprint="the_ward|112|45|1",
        now_mono=60.0,
        now_epoch=1_798_114_282.0,
    )
    tracker.observe_game_state(in_game=False, now_mono=120.0, now_epoch=1_798_114_342.0)
    assert tracker.snapshot(now_mono=121.0).completed_runs == 1

    # Phase C: Switch to Bowazon (`CarbonBowazon`) in `pgame_1` at `t=130.0`
    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_1)
    s_in1 = poller.poll(reader, now_monotonic=130.0)
    assert s_in1.in_game is True and s_in1.should_show is True
    assert s_in1.game_session_id == pgame_1
    tracker.observe_game_state(
        in_game=s_in1.in_game,
        character_name=s_in1.character_name,
        session_token=s_in1.game_session_id,
        now_mono=130.0,
        now_epoch=1_798_114_352.0,
    )

    # Save & Exit AFTER `POSITIVE_CACHE_TTL_SEC` (3.0s) expires (`t=235.0`) -> MUST NOT fall back to ClientTable!
    struct.pack_into("<Q", reader.image, ppgame_rva, 0)
    s_exit_ttl = poller.poll(reader, now_monotonic=235.0)
    assert s_exit_ttl.in_game is False and s_exit_ttl.should_show is False
    # Stay in lobby past `LOBBY_IDLE_FALLBACK_TTL_SEC` (`+4.0s`) -> STILL `in_game=False`!
    s_still_lobby = poller.poll(reader, now_monotonic=235.0 + LOBBY_IDLE_FALLBACK_TTL_SEC + 0.5)
    assert s_still_lobby.in_game is False and s_still_lobby.should_show is False

    tracker.observe_game_state(
        in_game=s_still_lobby.in_game,
        character_name=s_still_lobby.character_name,
        session_token=s_still_lobby.game_session_id,
        now_mono=239.0,
        now_epoch=1_798_114_461.0,
    )
    assert tracker.snapshot(now_mono=240.0).completed_runs == 2

    # Phase D: Enter `pgame_2` at `t=250.0`, then simulate <500ms instant NVMe reload directly into `pgame_3` at `t=340.0`!
    pgame_2 = pgame_1 + 0x400000
    pgame_3 = pgame_1 + 0x800000
    reader.write_heap(pgame_2, reader.heap[pgame_1])
    reader.write_heap(pgame_3, reader.heap[pgame_1])

    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_2)
    s_in2 = poller.poll(reader, now_monotonic=250.0)
    assert s_in2.in_game is True and s_in2.game_session_id == pgame_2
    tracker.observe_game_state(
        in_game=s_in2.in_game,
        character_name=s_in2.character_name,
        session_token=s_in2.game_session_id,
        now_mono=250.0,
        now_epoch=1_798_114_472.0,
    )

    # Instant switch to `pgame_3` without intermediate `*ppGame == 0` poll!
    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_3)
    s_in3 = poller.poll(reader, now_monotonic=250.0 + POSITIVE_CACHE_TTL_SEC + 90.0)
    assert s_in3.in_game is True and s_in3.game_session_id == pgame_3
    tracker.observe_game_state(
        in_game=s_in3.in_game,
        character_name=s_in3.character_name,
        session_token=s_in3.game_session_id,
        now_mono=345.0,
        now_epoch=1_798_114_567.0,
    )

    final_snap = tracker.snapshot(now_mono=360.0)
    assert final_snap.completed_runs == 3  # WinnieOff Run 1 + Bowazon Run 2 + Bowazon Run 3!
    assert final_snap.in_current_run is True
    assert final_snap.run_number == 4
    assert final_snap.current_run_sec == 15.0
    assert final_snap.characters_seen == ("WinnieOff", "CarbonBowazon")

    card_cn = format_session_report_card(final_snap, "zh-CN")
    assert "CarbonBowazon (本晚2角色)" in card_cn.title
    assert "第1把 · WinnieOff" in card_cn.html_body

    tracker.close(now_mono=365.0, now_epoch=1_798_114_587.0)
