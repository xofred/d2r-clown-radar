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
from src.session_stats import (
    SessionStatsTracker,
    format_career_report_card,
    format_session_report_card,
)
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


def test_combat_telemetry_poller_corpse_seed_unsigned_lv94_xp_bosses_friendly_pets_and_merc_rips() -> None:
    """Verify 1.0s `CombatTelemetryPoller` against a live-layout `pGame` heap:

    1. Unsigned `uint32` XP above `INT32_MAX` (`Lv.94`, `2,350,000,000` stored as negative signed `<i`) + `MF 268%`.
    2. Cold-attach seeding: already-dead corpses (`mode=12` & `mode=0`) and an already-dead Merc (`mode=12`)
       produce `0` fake kills and `0` fake Merc RIPs on first attach.
    3. Subsequent kills classify Normal, Minion (`0x10` -> NOT Elite), Champion (`0x04`), Unique (`0x08`),
       SuperUnique (`0x02`), and Act Boss (`544` Baal), while unkillable `baalthrone (543)`, `baalclone (570)`,
       `compellingorb (366)`, Necro Revives (`Stat#172 == 2`), Warlock Bound Demons (`Stat#349 > 0`), and
       Shaman-resurrected monsters add `0` false kills.
    4. Mercenary death -> corpse persistence -> town resurrection -> second death counts exact `2` RIPs.
    """
    import struct
    from src.memory_probe import (
        CLASS_ID_WARLOCK,
        CombatTelemetryPoller,
        OFFSET_PGAME_MONSTERS,
        OFFSET_PGAME_PLAYERS,
        OFFSET_SERVER_NEXT,
        OFFSET_STATLIST_FULL_ARR,
        OFFSET_UNIT_DATA,
        OFFSET_UNIT_STATS,
        UNIT_MONSTER,
        UNIT_PLAYER,
    )
    from tests.test_phase2b_hud_and_valkyrie import _setup_pgame_reader

    reader, pgame_addr = _setup_pgame_reader(pid=19501)

    def _pack_signed_i32(u32_val: int) -> int:
        u = u32_val & 0xFFFFFFFF
        return u - (1 << 32) if u >= 0x80000000 else u

    def _write_unit(
        unit_addr: int,
        *,
        u_type: int,
        txt_no: int,
        uid: int,
        mode: int,
        f_flags: int = 0,
        stats: list[tuple[int, int]] | None = None,
        next_ptr: int = 0,
    ) -> None:
        u_buf = bytearray(0x170)
        struct.pack_into("<IIII", u_buf, 0x00, u_type, txt_no, uid, mode)
        if u_type == UNIT_PLAYER:
            pdata = unit_addr + 0x200
            reader.write_heap(pdata, b"WinnieOff\x00" + b"\x00" * 22)
            struct.pack_into("<Q", u_buf, OFFSET_UNIT_DATA, pdata)
        else:
            mdata = unit_addr + 0x200
            md_buf = bytearray(0x30)
            md_buf[0x1A] = f_flags
            reader.write_heap(mdata, bytes(md_buf))
            struct.pack_into("<Q", u_buf, OFFSET_UNIT_DATA, mdata)

        if stats:
            sl_addr = unit_addr + 0x300
            ent_addr = unit_addr + 0x450
            raw_ent = b"".join(struct.pack("<HHi", 0, sid, val) for sid, val in stats)
            reader.write_heap(ent_addr, raw_ent)
            sl_buf = bytearray(0x110)
            struct.pack_into("<II", sl_buf, 0x08, u_type, uid)
            struct.pack_into("<I", sl_buf, 0x1C, 0x80000000)
            struct.pack_into("<QQQ", sl_buf, OFFSET_STATLIST_FULL_ARR, ent_addr, len(stats), len(stats))
            reader.write_heap(sl_addr, bytes(sl_buf))
            struct.pack_into("<Q", u_buf, OFFSET_UNIT_STATS, sl_addr)

        if next_ptr:
            struct.pack_into("<Q", u_buf, OFFSET_SERVER_NEXT, next_ptr)
        reader.write_heap(unit_addr, bytes(u_buf))

    def _set_mode(unit_addr: int, new_mode: int) -> None:
        cur = bytearray(reader.heap[unit_addr])
        struct.pack_into("<I", cur, 0x0C, new_mode)
        reader.write_heap(unit_addr, bytes(cur))

    # Player `WinnieOff`: Lv.94, XP = 2,350,000,000 (> INT32_MAX, negative in signed int32!), MF = 268%
    player_addr = 0x250001000
    lv94_exp = 2_350_000_000
    _write_unit(
        player_addr,
        u_type=UNIT_PLAYER,
        txt_no=CLASS_ID_WARLOCK,
        uid=1,
        mode=1,
        stats=[(12, 94), (13, _pack_signed_i32(lv94_exp)), (80, 268)],
    )

    # Monsters in bucket chains:
    # - Pre-existing dead corpses (`uid=10` mode=12, `uid=11` mode=0) + pre-existing dead Rogue merc (`uid=12`, txt=271, mode=12)
    # - Alive Act 2 Merc Emilio (`uid=13`, txt=338, mode=2)
    # - Alive Normal Fallen (`uid=20`, txt=0, mode=2, flags=0x00)
    # - Alive Minion Carver (`uid=21`, txt=20, mode=2, flags=0x10 MONTYPE_MINION -> NOT Elite!)
    # - Alive Champion (`uid=22`, txt=43, mode=2, flags=0x04)
    # - Alive Unique (`uid=23`, txt=189, mode=2, flags=0x08)
    # - Alive SuperUnique Rakanishu (`uid=24`, txt=20, mode=2, flags=0x02)
    # - Alive Real Baal (`uid=25`, txt=544, mode=2, flags=0x08)
    # - Dummies/Clones: `baalthrone` (`uid=26`, txt=543), `baalclone` (`uid=27`, txt=570), `compellingorb` (`uid=28`, txt=366)
    # - Friendly Necro Revive (`uid=29`, txt=189, mode=2, Stat#172=2 at birth)
    # - Wild Urdar later bound by Warlock (`uid=30`, txt=189, mode=2, Stat#172=0 at birth -> gains Stat#349=73 before dying)
    specs = [
        (0x250010000, 0, 10, 12, 0x00, None),
        (0x250011000, 0, 11, 0, 0x08, None),
        (0x250012000, 271, 12, 12, 0x00, None),
        (0x250013000, 338, 13, 2, 0x00, None),
        (0x250020000, 0, 20, 2, 0x00, None),
        (0x250021000, 20, 21, 2, 0x10, None),
        (0x250022000, 43, 22, 2, 0x04, None),
        (0x250023000, 189, 23, 2, 0x08, None),
        (0x250024000, 20, 24, 2, 0x02, None),
        (0x250025000, 544, 25, 2, 0x08, None),
        (0x250026000, 543, 26, 2, 0x00, None),
        (0x250027000, 570, 27, 2, 0x00, None),
        (0x250028000, 366, 28, 2, 0x00, None),
        (0x250029000, 189, 29, 2, 0x00, [(172, 2)]),
        (0x25002A000, 189, 30, 2, 0x08, [(172, 0)]),
    ]

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    for addr, txt_no, uid, mode, flags, st in specs:
        _write_unit(addr, u_type=UNIT_MONSTER, txt_no=txt_no, uid=uid, mode=mode, f_flags=flags, stats=st)
        struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (uid & 0x7F) * 8, addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    poller = CombatTelemetryPoller()

    # Sweep 1 (Cold attach mid-run): 0 fake kills, 0 fake merc RIPs, exact unsigned Lv.94 XP & 268% MF!
    d1 = poller.poll(reader)
    assert d1.attached is True and d1.in_game is True
    assert d1.character_name == "WinnieOff"
    assert d1.character_level == 94
    assert d1.experience_u32 == 2_350_000_000
    assert d1.magic_find_pct == 268
    assert (d1.new_total_kills, d1.new_elite_kills, d1.new_boss_kills, d1.new_merc_deaths) == (0, 0, 0, 0)

    # Sweep 2: Kill Normal (20), Minion (21), Champ (22), Unique (23), SuperUnique (24), Real Baal (25),
    # AND kill/despawn dummies (26, 27, 28), Revive (29, even if Stat#172 cleared on death!),
    # Bound Urdar (30, gains Stat#349=73 from Bind Demon then dies), AND Emilio (13) dies (`mode=0`)!
    for addr in (
        0x250020000,
        0x250021000,
        0x250022000,
        0x250023000,
        0x250024000,
        0x250025000,
        0x250026000,
        0x250027000,
        0x250028000,
    ):
        _set_mode(addr, 12)
    # Revive loses Stat#172 on corpse frame — still remembered from `_friendly_spawn_uids`!
    _write_unit(0x250029000, u_type=UNIT_MONSTER, txt_no=189, uid=29, mode=12, f_flags=0x00, stats=[(172, 0)])
    # Wild Urdar was bound (`Stat#349=73`) before being unsummoned/killed
    _write_unit(0x25002A000, u_type=UNIT_MONSTER, txt_no=189, uid=30, mode=12, f_flags=0x08, stats=[(349, 73)])
    # Emilio transitions to `mode=0` (dying)
    _set_mode(0x250013000, 0)

    d2 = poller.poll(reader)
    # Expected kills: 1 Normal + 1 Minion + 3 Elites (Champ/Unique/SuperUnique) + 1 Boss (Baal) = 6 total!
    assert d2.new_total_kills == 6
    assert d2.new_elite_kills == 3
    assert d2.new_boss_kills == 1
    assert d2.new_merc_deaths == 1

    # Sweep 3: Emilio settles into `mode=12` corpse; Shaman resurrects Fallen (`uid=20 -> mode=2`) -> 0 extra!
    _set_mode(0x250013000, 12)
    _set_mode(0x250020000, 2)
    d3 = poller.poll(reader)
    assert (d3.new_total_kills, d3.new_merc_deaths) == (0, 0)

    # Sweep 4: Resurrected Fallen dies again (`mode=12` -> 0 extra kills!), Emilio resurrected in town (`mode=2`)
    _set_mode(0x250020000, 12)
    _set_mode(0x250013000, 2)
    d4 = poller.poll(reader)
    assert (d4.new_total_kills, d4.new_merc_deaths) == (0, 0)

    # Sweep 5: Emilio dies a SECOND time (`mode=12`) -> counts RIP #2!
    _set_mode(0x250013000, 12)
    d5 = poller.poll(reader)
    assert d5.new_merc_deaths == 1


def test_phase1a_sqlite_migration_per_char_xp_isolation_eta_and_trilingual_combat_card(
    tmp_path: Path,
) -> None:
    """Verify seamless Phase 1A `stats.db` upgrade, multi-character XP baseline isolation, ETA, Lv.99, and death XP."""
    db_file = tmp_path / "legacy_phase1a.db"

    # 1. Seed a genuine Phase 1A SQLite database (WITHOUT the 5 new Phase 1B `runs` columns!)
    raw_conn = sqlite3.connect(str(db_file))
    try:
        raw_conn.executescript(
            """
            CREATE TABLE sessions (
                session_uuid TEXT PRIMARY KEY,
                started_at REAL NOT NULL,
                ended_at REAL,
                completed_runs INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_uuid TEXT NOT NULL,
                run_index INTEGER NOT NULL,
                character_name TEXT NOT NULL DEFAULT '',
                area_name TEXT NOT NULL DEFAULT '',
                started_at REAL NOT NULL,
                ended_at REAL,
                duration_sec REAL NOT NULL DEFAULT 0.0
            );
            INSERT INTO sessions VALUES ('oldphase1asess00', 1700000000.0, 1700000600.0, 1);
            INSERT INTO runs(session_uuid, run_index, character_name, area_name, started_at, ended_at, duration_sec)
            VALUES ('oldphase1asess00', 1, 'WillemDafoeBow', 'The Pit', 1700000000.0, 1700000600.0, 600.0);
            """
        )
        raw_conn.commit()
    finally:
        raw_conn.close()

    # 2. Open `SessionStatsTracker` on the Phase 1A DB -> must migrate `runs` in-place preserving old row!
    tracker = SessionStatsTracker(db_path=db_file, now_mono=100.0, now_epoch=1_798_200_100.0)

    # Battle.net / pure-screenshot baseline: `combat_telemetry_active` MUST be False (no Combat block rendered!)
    bnet_snap = tracker.snapshot(now_mono=105.0)
    assert bnet_snap.combat_telemetry_active is False
    bnet_card = format_session_report_card(bnet_snap, "zh-CN")
    assert "击杀效率" not in bnet_card.html_body

    # 3. Run #1: `WillemDafoeBow` (`Lv.88`, `1,380,000,000 -> 1,395,000,000` XP = `+15,000,000` in 600s = `9,000万/h`)
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0x1111,
        character_level=88,
        experience_u32=1_380_000_000,
        magic_find_pct=215,
        now_mono=200.0,
        now_epoch=1_798_200_200.0,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0x1111,
        character_level=88,
        experience_u32=1_395_000_000,
        magic_find_pct=215,
        new_total_kills=240,
        new_elite_kills=18,
        new_boss_kills=1,
        new_merc_deaths=1,
        now_mono=800.0,
        now_epoch=1_798_200_800.0,
    )
    tracker.observe_game_state(in_game=False, now_mono=800.0, now_epoch=1_798_200_800.0)

    # 4. Run #2: Switch to `WinnieOff` (`Lv.94`, `2,286,478,756` floor -> starts at `2,350,000,000`, gains `+30,000,000`
    #    to `2,380,000,000` in 1200s = `9,000万/h`, `MF 312%`).
    #    MUST NOT create a fake `+955,000,000` XP jump from `1.395B -> 2.350B`!
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x2222,
        character_level=94,
        experience_u32=2_350_000_000,
        magic_find_pct=312,
        now_mono=810.0,
        now_epoch=1_798_200_810.0,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x2222,
        character_level=94,
        experience_u32=2_380_000_000,
        magic_find_pct=312,
        new_total_kills=360,
        new_elite_kills=24,
        new_boss_kills=2,
        new_merc_deaths=1,
        now_mono=2010.0,
        now_epoch=1_798_202_010.0,
    )

    snap = tracker.snapshot(now_mono=2010.0)
    assert snap.combat_telemetry_active is True
    assert snap.character_name == "WinnieOff"
    assert snap.character_level == 94
    assert snap.magic_find_pct == 312
    assert snap.total_kills == 600
    assert snap.elite_kills == 42
    assert snap.boss_kills == 3
    assert snap.current_run_kills == 360
    assert snap.merc_deaths == 2
    assert snap.current_run_merc_deaths == 1
    assert abs(snap.kills_per_min - 20.0) < 0.01  # 600 kills / 30.0 in-game mins = 20.0/min
    assert snap.char_net_exp == 30_000_000        # Isolated to WinnieOff!
    assert snap.session_net_exp == 45_000_000     # 15M Bowazon + 30M Warlock
    assert abs(snap.exp_per_hour - 90_000_000.0) < 1.0  # 30M in 1200s (1/3 hr) = 90M/hr!
    # Lv.95 threshold = 2,492,671,933 -> remaining = 112,671,933 @ 90M/hr = ~4506.87s (~1h 15m)
    assert 4500.0 <= snap.eta_next_level_sec <= 4515.0

    # Render tri-language HTML cards (`zh-CN`, `zh-TW`, `en`)
    c_cn = format_session_report_card(snap, "zh-CN")
    assert "WinnieOff Lv.94 (本晚2角色)" in c_cn.title
    assert "🍀 MF:" in c_cn.html_body and "312%" in c_cn.html_body
    assert "600 怪" in c_cn.html_body and "20.0/分" in c_cn.html_body and "本把 360" in c_cn.html_body
    assert "👑精英 42" in c_cn.html_body and "💀首领 3" in c_cn.html_body
    assert "本角经验" in c_cn.html_body
    assert "+3,000.0万" in c_cn.html_body and "9,000.0万/h" in c_cn.html_body
    assert "约 1h 15m 升&nbsp;Lv.95" in c_cn.html_body
    assert "因公殉职 2 次 (本把 1 次)" in c_cn.html_body

    c_tw = format_session_report_card(snap, "zh-TW")
    assert "擊殺效率" in c_tw.html_body and "💀首領 3" in c_tw.html_body
    assert "本角經驗" in c_tw.html_body
    assert "+3,000.0萬" in c_tw.html_body and "約 1h 15m 升&nbsp;Lv.95" in c_tw.html_body
    assert "因公殉職 2 次" in c_tw.html_body

    c_en = format_session_report_card(snap, "en")
    assert "WinnieOff Lv.94 (2 chars)" in c_en.title
    assert "20.0/min" in c_en.html_body and "👑Elite 42" in c_en.html_body and "💀Boss 3" in c_en.html_body
    assert "Hero XP" in c_en.html_body
    assert "+30.00M" in c_en.html_body and "90.00M/h" in c_en.html_body
    assert "ETA 1h 15m -&gt;&nbsp;Lv.95" in c_en.html_body
    assert "2 RIP(s) (1 this run)" in c_en.html_body

    # 5. Edge states: death XP penalty (`char_net_exp < 0`) and `Lv.99` Max Level cap
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x2222,
        character_level=94,
        experience_u32=2_340_000_000,  # Lost 10M below session baseline after Hell death
        magic_find_pct=0,
        now_mono=2020.0,
        now_epoch=1_798_202_020.0,
    )
    death_card = format_session_report_card(tracker.snapshot(now_mono=2020.0), "zh-CN")
    assert "跑尸追回中" in death_card.html_body

    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="MaxHero",
        session_token=0x3333,
        character_level=99,
        experience_u32=3_520_485_254,
        magic_find_pct=400,
        now_mono=2030.0,
        now_epoch=1_798_202_030.0,
    )
    lv99_card = format_session_report_card(tracker.snapshot(now_mono=2040.0), "zh-CN")
    assert "Lv.99 (100.0% · 满级封顶)" in lv99_card.html_body

    tracker.close(now_mono=2050.0, now_epoch=1_798_202_050.0)

    # 6. Verify SQLite preserved the legacy Phase 1A row AND wrote full Phase 1B combat metrics on new runs!
    verify_conn = sqlite3.connect(str(db_file))
    try:
        rows = verify_conn.execute(
            "SELECT character_name, kills_total, kills_elite, kills_boss, exp_gained, merc_deaths "
            "FROM runs ORDER BY id"
        ).fetchall()
        assert rows[0] == ("WillemDafoeBow", 0, 0, 0, 0, 0)  # Legacy Phase 1A row intact!
        assert rows[1] == ("WillemDafoeBow", 240, 18, 1, 15_000_000, 1)
        assert rows[2] == ("WinnieOff", 360, 24, 2, -10_000_000, 1)
    finally:
        verify_conn.close()


def test_phase2a_actor_level_id_self_discovery_shifted_offsets_mid_portal_and_probe_log(
    tmp_path: Path,
) -> None:
    """Verify `resolve_actor_level_id` & `CombatTelemetryPoller` across standard & shifted D2R 3.4 struct layouts:

    1. Standard D2R x64 `(Unit+0x38 -> Path+0x20 -> Room1+0x18 <-> Room2+0x90 <-> Level+0x1F8)`.
    2. Shifted patch layout `(Unit+0x40 -> Path+0x28 -> Room1+0x20 <-> Room2+0xA8 <-> Level+0x214)` WITH:
       - A 64-bit heap pointer ending in `0x0000006C` (`108`) at `+0x1F8` (must NOT confuse low 32 bits of a pointer!),
       - A constant `dwDrlgType / flag = 103` at `+0x1FC` shared across sibling `pNextLevel` nodes (must be rejected by
         sibling distinct-ID verification!),
       - True `dwLevelNo = 108` (`The Chaos Sanctuary`) at `+0x214` (`108 -> 107 -> 103` along `pNextLevel`).
    3. 1-frame mid-portal `pRoom1 == 0` retains last valid `level_id` without flickering to `0`, and subsequent
       portal transition to `LevelId = 103` (`Pandemonium Fortress`, town) resolves in 4-RPM cached fast path.
    4. `run_memory_probe_with_reader` logs `当前场景: LevelId=103 【混沌要塞 / The Pandemonium Fortress】 (is_town=True)`.
    """
    import struct
    from src.memory_probe import (
        CLASS_ID_WARLOCK,
        CombatTelemetryPoller,
        D2RMemoryAnalyzer,
        OFFSET_PGAME_PLAYERS,
        OFFSET_UNIT_DATA,
        UNIT_PLAYER,
        _VERIFIED_LEVEL_OFFSETS,
        resolve_actor_level_id,
        run_memory_probe_with_reader,
    )
    from tests.test_phase2b_hud_and_valkyrie import _setup_pgame_reader

    reader, pgame_addr = _setup_pgame_reader(pid=22501)
    _VERIFIED_LEVEL_OFFSETS.clear()

    player_addr = 0x260001000
    pdata_addr = 0x260001300
    pact_addr = 0x260001600
    pmisc_addr = 0x260001900
    path_addr = 0x260002000
    r1_addr = 0x260003000
    r2_addr = 0x260004000
    r2_first_addr = 0x260004400
    lvl_cs_addr = 0x260005000     # 108 = Chaos Sanctuary
    lvl_rof_addr = 0x260005500    # 107 = River of Flame
    lvl_town_addr = 0x260005A00   # 103 = Pandemonium Fortress (Act 4 Town)

    reader.write_heap(pdata_addr, b"WinnieOff\x00" + b"\x00" * 22)
    reader.write_heap(pmisc_addr, struct.pack("<QQ", pact_addr, lvl_town_addr) + b"\x00" * 0x40)
    act_buf = bytearray(0x88)
    struct.pack_into("<Q", act_buf, 0x78, pmisc_addr)
    reader.write_heap(pact_addr, bytes(act_buf))

    # Build shifted layout: Unit+0x40 -> Path+0x28 -> Room1+0x20 -> Room2+0xA8 -> Level+0x214
    path_buf = bytearray(0x60)
    struct.pack_into("<HHHH", path_buf, 0x00, 0, 7780, 0, 5310)
    struct.pack_into("<Q", path_buf, 0x28, r1_addr)
    reader.write_heap(path_addr, bytes(path_buf))

    r1_buf = bytearray(0x50)
    struct.pack_into("<Q", r1_buf, 0x20, r2_addr)
    reader.write_heap(r1_addr, bytes(r1_buf))

    # `r2_addr` has reciprocal back-pointer to `r1_addr` at `+0x18`, and `pLevel` at shifted `+0xA8`
    # while `pLevel.pRoom2First` points to `r2_first_addr` (a DIFFERENT Room2 in the same level whose `+0xA8 == lvl_cs_addr`!)
    r2_buf = bytearray(0xD0)
    struct.pack_into("<Q", r2_buf, 0x18, r1_addr)
    struct.pack_into("<Q", r2_buf, 0xA8, lvl_cs_addr)
    reader.write_heap(r2_addr, bytes(r2_buf))

    r2_first_buf = bytearray(0xD0)
    struct.pack_into("<Q", r2_first_buf, 0xA8, lvl_cs_addr)
    reader.write_heap(r2_first_addr, bytes(r2_first_buf))

    # Trap pointer whose lower 32 bits equal `108 (0x6C)` at `+0x1F8`!
    trap_heap_ptr = 0x000002580000006C
    reader.write_heap(trap_heap_ptr, b"\x00" * 32)

    def _write_shifted_level(addr: int, level_no: int, next_lvl: int) -> None:
        l_buf = bytearray(0x250)
        struct.pack_into("<Q", l_buf, 0x10, r2_first_addr if addr == lvl_cs_addr else 0)
        struct.pack_into("<Q", l_buf, 0x20, pmisc_addr)
        struct.pack_into("<Q", l_buf, 0x1D8, next_lvl)       # Shifted pNextLevel!
        struct.pack_into("<Q", l_buf, 0x1F8, trap_heap_ptr)  # Trap 64-bit heap pointer ending in 108!
        struct.pack_into("<I", l_buf, 0x200, 103)            # Constant Act-4-range value shared across all nodes!
        struct.pack_into("<I", l_buf, 0x214, level_no)       # TRUE shifted dwLevelNo!
        reader.write_heap(addr, bytes(l_buf))

    _write_shifted_level(lvl_town_addr, 103, 0)
    _write_shifted_level(lvl_rof_addr, 107, lvl_town_addr)
    _write_shifted_level(lvl_cs_addr, 108, lvl_rof_addr)

    u_buf = bytearray(0x170)
    struct.pack_into("<IIII", u_buf, 0x00, UNIT_PLAYER, CLASS_ID_WARLOCK, 1, 1)
    struct.pack_into("<Q", u_buf, OFFSET_UNIT_DATA, pdata_addr)
    struct.pack_into("<I", u_buf, 0x18, 3)  # Act 4 (`dwAct == 3`)
    struct.pack_into("<Q", u_buf, 0x20, pact_addr)
    struct.pack_into("<Q", u_buf, 0x40, path_addr)  # Shifted pPath at +0x40!
    reader.write_heap(player_addr, bytes(u_buf))

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    analyzer = D2RMemoryAnalyzer(reader)
    lvl_id, chain = resolve_actor_level_id(analyzer, player_addr)
    assert lvl_id == 108
    assert chain == (0x40, 0x28, 0x20, 0xA8, 0x214)

    poller = CombatTelemetryPoller()
    d1 = poller.poll(reader)
    assert d1.in_game is True and d1.level_id == 108

    # Simulate 1-frame mid-Town-Portal transition (`pRoom1 == 0`) -> must retain `108` without losing cached offsets!
    struct.pack_into("<Q", path_buf, 0x28, 0)
    reader.write_heap(path_addr, bytes(path_buf))
    d_mid = poller.poll(reader)
    assert d_mid.level_id == 108
    assert (reader.pid, reader.base_address) in _VERIFIED_LEVEL_OFFSETS

    # Complete Town Portal arrival into `Pandemonium Fortress (LevelId=103)`!
    struct.pack_into("<Q", r2_buf, 0xA8, lvl_town_addr)
    reader.write_heap(r2_addr, bytes(r2_buf))
    struct.pack_into("<Q", path_buf, 0x28, r1_addr)
    reader.write_heap(path_addr, bytes(path_buf))
    d_town = poller.poll(reader)
    assert d_town.level_id == 103

    # Verify diagnostic `memory_probe.log` outputs exact resolved scene & pointer chain!
    log_path = tmp_path / "probe_area.log"
    run_memory_probe_with_reader(reader, log_path)
    log_txt = log_path.read_text(encoding="utf-8")
    assert "当前场景: LevelId=103 【混沌要塞 / The Pandemonium Fortress】 (is_town=True)" in log_txt
    assert "Unit+0x40->Path+0x28->Room1+0x20->Room2+0xA8->Level+0x214" in log_txt


def test_phase2a_town_gambling_exclusion_preserves_combat_xp_eta_and_localizes_area_provenance(
    tmp_path: Path,
) -> None:
    """Reproduce tonight's Gheed 15-minute town gambling session & afternoon's 22s pure-town stash runs:

    1. Two 22-second pure-town Shared-Stash logins (`LevelId=1`, `0` field seconds) do NOT drag `avg_combat_run_sec`
       down to `00:22`.
    2. In Run #3 (`WinnieOff Lv.97`), fighting 25s in `River of Flame (107)` + 575s in `Chaos Sanctuary (108)`
       (`600s = 10m 00s` total field time, `300` kills = `30.0/min`, `+2,000,000` XP = `1,200.0万/h`), then
       returning to `Rogue Encampment (LevelId=1)` to ID a Unique with Cain & gamble at Gheed for **15 minutes (`900s`)**:
       - `combat_field_total_sec` stays frozen at `600.0s` while `town_total_sec` climbs by `+900.0s`;
       - `kills_per_min` (`30.0/min`), `exp_per_hour` (`12,000,000/h`), and `eta_next_level_sec` stay **100% unchanged**!
       - The Unique ID'd in town with Cain is attributed to **`混沌避难所` / `混沌魔殿` / `The Chaos Sanctuary` (`LevelId=108`)**!
       - SQLite `stats.db` seamlessly migrates from a Phase 1B schema and persists `primary_level_id=108, area_name='混沌避难所', combat_sec=600.0, town_sec=915.0`!
    """
    db_file = tmp_path / "phase1b_upgrade.db"

    # Seed an existing v1.5.0 Phase 1B database (missing Phase 2A `primary_level_id`, `combat_sec`, `town_sec`, `appraisals.level_id`)
    conn0 = sqlite3.connect(str(db_file))
    try:
        conn0.executescript(
            """
            CREATE TABLE sessions (
                session_uuid TEXT PRIMARY KEY,
                started_at REAL NOT NULL,
                ended_at REAL,
                completed_runs INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_uuid TEXT NOT NULL,
                run_index INTEGER NOT NULL,
                character_name TEXT NOT NULL DEFAULT '',
                area_name TEXT NOT NULL DEFAULT '',
                started_at REAL NOT NULL,
                ended_at REAL,
                duration_sec REAL NOT NULL DEFAULT 0.0,
                kills_total INTEGER NOT NULL DEFAULT 0,
                kills_elite INTEGER NOT NULL DEFAULT 0,
                kills_boss INTEGER NOT NULL DEFAULT 0,
                exp_gained INTEGER NOT NULL DEFAULT 0,
                merc_deaths INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE appraisals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_uuid TEXT NOT NULL,
                run_index INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                character_name TEXT NOT NULL DEFAULT '',
                area_name TEXT NOT NULL DEFAULT '',
                item_name TEXT NOT NULL,
                fingerprint TEXT NOT NULL DEFAULT '',
                is_duplicate INTEGER NOT NULL DEFAULT 0,
                verdict TEXT NOT NULL,
                loot_score INTEGER NOT NULL DEFAULT 0,
                one_liner TEXT NOT NULL DEFAULT '',
                web_searched INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        conn0.commit()
    finally:
        conn0.close()

    tracker = SessionStatsTracker(db_path=db_file, now_mono=100.0, now_epoch=1_798_300_100.0)

    # Runs #1 & #2: `WillemDafoeBow` logs into Act 1 Town (`LevelId=1`) twice for ~22s to move items in Shared Stash
    for idx, t_start in enumerate((110.0, 140.0), start=1):
        tok = 0x5000 + idx
        tracker.observe_game_state(
            in_game=True, character_name="WillemDafoeBow", session_token=tok, now_mono=t_start, now_epoch=1_798_300_000.0 + t_start
        )
        # 0.5s later, 1s combat telemetry reports `level_id=1` (Town) -> retro-classifies initial 0.5s as town!
        tracker.observe_combat_telemetry(
            in_game=True,
            character_name="WillemDafoeBow",
            session_token=tok,
            character_level=89,
            experience_u32=1_520_000_000,
            magic_find_pct=210,
            level_id=1,
            now_mono=t_start + 0.5,
            now_epoch=1_798_300_000.5 + t_start,
        )
        tracker.observe_game_state(
            in_game=False, now_mono=t_start + 22.0, now_epoch=1_798_300_022.0 + t_start
        )

    s_after_mules = tracker.snapshot(now_mono=165.0)
    assert s_after_mules.completed_runs == 2
    assert s_after_mules.combat_runs_completed == 0
    assert s_after_mules.combat_field_total_sec == 0.0
    assert abs(s_after_mules.town_total_sec - 44.0) < 0.01

    # Run #3 (`WinnieOff Lv.97`):
    # - t=200 -> 215 (15s in Pandemonium Fortress `LevelId=103`, town)
    # - t=215 -> 240 (25s in River of Flame `LevelId=107`, field)
    # - t=240 -> 815 (575s in Chaos Sanctuary `LevelId=108`, field -> 300 kills, +2,000,000 XP)
    lv97_start_xp = 3_179_000_000
    tracker.observe_game_state(
        in_game=True, character_name="WinnieOff", session_token=0x6003, now_mono=200.0, now_epoch=1_798_300_200.0
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x6003,
        character_level=97,
        experience_u32=lv97_start_xp,
        magic_find_pct=292,
        level_id=103,  # Pandemonium Fortress (Town)
        now_mono=200.4,
        now_epoch=1_798_300_200.4,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x6003,
        character_level=97,
        experience_u32=lv97_start_xp,
        magic_find_pct=292,
        level_id=107,  # River of Flame (Field starts at t=215.0!)
        now_mono=215.0,
        now_epoch=1_798_300_215.0,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x6003,
        character_level=97,
        experience_u32=lv97_start_xp + 120_000,
        magic_find_pct=292,
        level_id=108,  # Chaos Sanctuary (t=240.0)
        new_total_kills=18,
        new_elite_kills=2,
        now_mono=240.0,
        now_epoch=1_798_300_240.0,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x6003,
        character_level=97,
        experience_u32=lv97_start_xp + 2_000_000,
        magic_find_pct=292,
        level_id=108,
        new_total_kills=282,
        new_elite_kills=20,
        new_boss_kills=1,  # Diablo!
        now_mono=815.0,
        now_epoch=1_798_300_815.0,
    )

    snap_field = tracker.snapshot(now_mono=815.0)
    assert abs(snap_field.combat_field_total_sec - 600.0) < 0.01  # 25s RoF + 575s CS = 600s!
    assert abs(snap_field.kills_per_min - 30.0) < 0.01            # 300 kills / 10.0 field mins!
    assert abs(snap_field.exp_per_hour - 12_000_000.0) < 1.0      # 2.0M XP / (1/6 field hr) = 12.0M/hr!
    eta_before_gambling = snap_field.eta_next_level_sec
    assert eta_before_gambling > 0.0

    # At t=815.0, portal to `Rogue Encampment (LevelId=1)`, ID `艾迪亚布罗斯学术` with Cain, and gamble at Gheed for 15 mins (`900s` -> t=1715.0)!
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x6003,
        character_level=97,
        experience_u32=lv97_start_xp + 2_000_000,
        magic_find_pct=292,
        level_id=1,  # Rogue Encampment (Town!)
        now_mono=815.0,
        now_epoch=1_798_300_815.0,
    )
    tracker.record_appraisal(
        verdict="KEEP",
        item_name="艾迪亚布罗斯学术（亵渎魔典）",
        one_liner="TC85火系混沌术士毕业副手，22%火伤极香必留！",
        loot_score=85,
        tooltip_fingerprint="ars_aldiabolos|417|2|25|22|3",
        now_mono=860.0,
        now_epoch=1_798_300_860.0,
    )

    # Snapshot after 15 full minutes (`900s`) of standing at Gheed in town (`t = 1715.0`)!
    snap_after_gambling = tracker.snapshot(now_mono=1715.0)
    assert snap_after_gambling.currently_in_town is True
    assert snap_after_gambling.current_level_id == 1
    assert abs(snap_after_gambling.combat_field_total_sec - 600.0) < 0.01  # ZERO dilution!
    assert abs(snap_after_gambling.town_total_sec - (44.0 + 15.0 + 900.0)) < 0.01
    assert abs(snap_after_gambling.kills_per_min - 30.0) < 0.01            # STILL 30.0/min!
    assert abs(snap_after_gambling.exp_per_hour - 12_000_000.0) < 1.0      # STILL 1,200.0万/h!
    assert abs(snap_after_gambling.eta_next_level_sec - eta_before_gambling) < 0.01  # STILL exact same ETA!
    # Pure-town mule runs (#1, #2) excluded from average combat run time (`10:00`, NOT `00:22`!)
    assert abs(snap_after_gambling.avg_combat_run_sec - 600.0) < 0.01
    assert snap_after_gambling.best_drop is not None
    assert snap_after_gambling.best_drop.level_id == 108

    # Verify tri-language report cards (`zh-CN`, `zh-TW`, `en`) dynamically localize both current town & drop map!
    v_cn = format_session_report_card(snap_after_gambling, "zh-CN")
    assert "⚔️ 野外:" in v_cn.html_body and "0:10:00" in v_cn.html_body
    assert "🏠 城镇:" in v_cn.html_body and "15:59" in v_cn.html_body
    assert "🏠流亡者营地·停表 10:00" in v_cn.html_body
    assert "1,200.0万/h" in v_cn.html_body
    assert "混沌避难所" in v_cn.html_body

    v_tw = format_session_report_card(snap_after_gambling, "zh-TW")
    assert "🏠俠盜營地·停錶 10:00" in v_tw.html_body
    assert "混沌魔殿" in v_tw.html_body

    v_en = format_session_report_card(snap_after_gambling, "en")
    assert "🏠Rogue Encampment·Paused 10:00" in v_en.html_body
    assert "The Chaos Sanctuary" in v_en.html_body

    # Brief 5s step back into River of Flame (107) before exiting -> primary run area in DB MUST STILL be Chaos Sanctuary (108, 575s > 30s)!
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x6003,
        character_level=97,
        experience_u32=lv97_start_xp + 2_000_000,
        magic_find_pct=292,
        level_id=107,
        now_mono=1715.0,
        now_epoch=1_798_301_715.0,
    )
    tracker.close(now_mono=1720.0, now_epoch=1_798_301_720.0)

    v_conn = sqlite3.connect(str(db_file))
    try:
        run_rows = v_conn.execute(
            "SELECT run_index, character_name, area_name, primary_level_id, round(duration_sec,1), "
            "round(combat_sec,1), round(town_sec,1) FROM runs ORDER BY id"
        ).fetchall()
        app_row = v_conn.execute("SELECT area_name, level_id FROM appraisals").fetchone()
        assert run_rows[0] == (1, "WillemDafoeBow", "", 0, 22.0, 0.0, 22.0)
        assert run_rows[1] == (2, "WillemDafoeBow", "", 0, 22.0, 0.0, 22.0)
        assert run_rows[2] == (3, "WinnieOff", "混沌避难所", 108, 1520.0, 605.0, 915.0)
        assert app_row == ("混沌避难所", 108)
    finally:
        v_conn.close()


def test_phase2a_5h_marathon_base_item_dedup_post_exit_cain_id_and_single_line_layout(
    tmp_path: Path,
) -> None:
    """Regression test reproducing the 3 subtle edge cases from the 5h18m 10-run marathon (`战报.png`):

    1. Post-boss `Save & Exit -> New Game -> Cain ID in town`:
       - `WinnieOff` clears `Chaos Sanctuary (108)`, exits, enters the next run in `Pandemonium Fortress (103)`,
         and appraises `塔拉夏的精织腰布（满变15% MF）` 34s later before stepping into combat -> attributed to
         `混沌避难所 (108)` rather than `混沌要塞 (103)`.
       - Switching to a different character (`WillemDafoeBow`) for a pure-town stash check does NOT inherit
         `WinnieOff`'s `Chaos Sanctuary (108)` provenance or pollute the pure-town run's `area_name`.
    2. Base-item `tooltip_fingerprint` drift (`ethereal` vs `eth` + omitted durability `28`) vs Horadric Cube socketing:
       - Re-appraising the same `0孔` Ethereal Giant Thresher (`giant_thresher|99|60|171|28|111|152|66|ethereal` ->
         `giant_thresher|99|60|171|111|152|66|eth`) 110s later in town counts as `is_duplicate=True`.
       - Cubing that base into a `4孔无形巨型斩镰` (`0os` -> `4os`) counts as a NEW unique item!
       - Two `运气守护` sharing `27` defense (`27% MF` vs `39% MF`) stay 2 distinct items (multiset + roll guard).
    3. Long-marathon single-line Section 1 layout (`5:18:27` total, `3:56:57` field, `1:20:48` town, `MF 292%`,
       `第 10 把进行中 (🏠流亡者营地·停表 36:18) · 已完 9 把 (均刷 25:04)`): fits within the 500px stats card
       (`464px` inner label width) with zero orphan wraps!
    """
    from dataclasses import replace
    import html as html_mod
    import re
    from src.overlay_window import ClownRadarOverlay

    _ensure_qapp()
    db_file = tmp_path / "marathon_polish.db"
    tracker = SessionStatsTracker(db_path=db_file, now_mono=100.0, now_epoch=1_798_284_549.0)

    # Run #1: `WinnieOff` clears Chaos Sanctuary (`108`), kills Diablo, clicks Save & Exit
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x9001,
        character_level=97,
        experience_u32=3_180_000_000,
        magic_find_pct=292,
        level_id=108,
        new_total_kills=390,
        new_elite_kills=18,
        new_boss_kills=1,
        now_mono=100.0,
        now_epoch=1_798_284_549.0,
    )
    tracker.observe_game_state(in_game=False, now_mono=868.0, now_epoch=1_798_285_317.0)

    # Run #2: `WinnieOff` spawns in Pandemonium Fortress (`103`, town) and IDs Diablo's Tal Rasha Belt at Cain 34s later
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x9002,
        character_level=97,
        experience_u32=3_181_558_410,
        magic_find_pct=292,
        level_id=103,
        now_mono=872.0,
        now_epoch=1_798_285_321.0,
    )
    assert (
        tracker.record_appraisal(
            verdict="KEEP",
            item_name="塔拉夏的精织腰布（满变15% MF）",
            one_liner="满变15%MF的塔拉夏腰带，电法三件套MF核心必留！",
            loot_score=76,
            tooltip_fingerprint="tal_rashas_fine_spun_cloth|37|47|53|20|30|37|15",
            now_mono=906.0,
            now_epoch=1_798_285_355.0,
        )
        is True
    )
    s_tal = tracker.snapshot(now_mono=907.0)
    assert s_tal.best_drop is not None
    assert s_tal.best_drop.level_id == 108  # Attributed to Chaos Sanctuary, NOT Pandemonium Fortress (103)!

    # Enter Chaos Sanctuary (`108`) in Run #2 and drop Ethereal Giant Thresher -> press F9 on drop, then F9 110s later in town
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x9002,
        character_level=97,
        experience_u32=3_191_476_696,
        magic_find_pct=292,
        level_id=108,
        new_total_kills=729,
        new_elite_kills=49,
        new_boss_kills=1,
        now_mono=1500.0,
        now_epoch=1_798_285_949.0,
    )
    assert (
        tracker.record_appraisal(
            verdict="KEEP",
            item_name="无形巨型斩镰（0孔白板底材，物等99）",
            one_liner="顶级-10极速无形长柄底材，千万别找拉苏克，直接方块赌孔！",
            loot_score=82,
            tooltip_fingerprint="giant_thresher|99|60|171|28|111|152|66|ethereal",
            now_mono=1510.0,
            now_epoch=1_798_285_959.0,
        )
        is True
    )
    # Portal to town (`103`), re-appraise the EXACT SAME 0os Ethereal Giant Thresher 110s later (omitted `28` + `eth`)
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x9002,
        character_level=97,
        experience_u32=3_191_476_696,
        magic_find_pct=292,
        level_id=103,
        now_mono=1520.0,
        now_epoch=1_798_285_969.0,
    )
    assert (
        tracker.record_appraisal(
            verdict="KEEP",
            item_name="无形巨型斩镰（0孔极品底材）",
            one_liner="顶级-10极速无形底材！快拿方块赌4孔做无限/眼光，卖店血亏！",
            loot_score=84,
            tooltip_fingerprint="giant_thresher|99|60|171|111|152|66|eth",
            now_mono=1620.0,
            now_epoch=1_798_286_069.0,
        )
        is False  # Caught as duplicate!
    )

    # Now roll 4 sockets in Horadric Cube (`0孔` -> `4孔`) -> MUST count as a brand-new unique item!
    assert (
        tracker.record_appraisal(
            verdict="UPGRADE",
            item_name="4孔无形巨型斩镰（无限毕业底材）",
            one_liner="一发入魂赌出4孔！直接掏出贝+马尔+贝+伊司特做毕业无限！",
            loot_score=96,
            tooltip_fingerprint="giant_thresher|99|60|171|111|152|66|eth|4os",
            now_mono=1650.0,
            now_epoch=1_798_286_099.0,
        )
        is True
    )

    # Two Chance Guards that both rolled 27 Defense (`27% MF` vs `39% MF`) -> MUST stay 2 distinct items!
    assert (
        tracker.record_appraisal(
            verdict="CLOWN",
            item_name="运气守护（链甲手套 / 27% MF）",
            one_liner="地板27%MF卖贾梅拉！",
            loot_score=15,
            tooltip_fingerprint="chance_guards|27|25|20|15|200|27|2",
            now_mono=1670.0,
            now_epoch=1_798_286_119.0,
        )
        is True
    )
    assert (
        tracker.record_appraisal(
            verdict="KEEP",
            item_name="运气守护（链甲手套 / 39% MF）",
            one_liner="准满变39%MF打钱手套！",
            loot_score=78,
            tooltip_fingerprint="chance_guards|27|25|20|15|200|39|2",
            now_mono=1685.0,
            now_epoch=1_798_286_134.0,
        )
        is True
    )

    # Switch to `WillemDafoeBow` for a 15s pure-town login (`LevelId=1`) -> must NOT inherit `WinnieOff`'s CS (108)!
    tracker.observe_game_state(in_game=False, now_mono=1700.0, now_epoch=1_798_286_149.0)
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0x9003,
        character_level=89,
        experience_u32=1_520_000_000,
        magic_find_pct=210,
        level_id=1,
        now_mono=1705.0,
        now_epoch=1_798_286_154.0,
    )
    assert (
        tracker.record_appraisal(
            verdict="CLOWN",
            item_name="黄头环（+1亚马逊/无高跑）",
            one_liner="基德纯诈骗货！",
            loot_score=10,
            tooltip_fingerprint="rare_circlet|42|1|12|8",
            now_mono=1712.0,
            now_epoch=1_798_286_161.0,
        )
        is True
    )
    tracker.close(now_mono=1720.0, now_epoch=1_798_286_169.0)

    conn = sqlite3.connect(str(db_file))
    try:
        app_rows = conn.execute(
            "SELECT item_name, character_name, area_name, level_id, is_duplicate FROM appraisals ORDER BY id"
        ).fetchall()
        run3_row = conn.execute(
            "SELECT character_name, area_name, primary_level_id, combat_sec FROM runs WHERE run_index=3"
        ).fetchone()
        assert app_rows[0] == ("塔拉夏的精织腰布（满变15% MF）", "WinnieOff", "混沌避难所", 108, 0)
        assert app_rows[1] == ("无形巨型斩镰（0孔白板底材，物等99）", "WinnieOff", "混沌避难所", 108, 0)
        assert app_rows[2] == ("无形巨型斩镰（0孔极品底材）", "WinnieOff", "混沌避难所", 108, 1)
        assert app_rows[3] == ("4孔无形巨型斩镰（无限毕业底材）", "WinnieOff", "混沌避难所", 108, 0)
        assert app_rows[4][4] == 0 and app_rows[5][4] == 0  # Both Chance Guards kept distinct!
        assert app_rows[6] == ("黄头环（+1亚马逊/无高跑）", "WillemDafoeBow", "流亡者营地", 1, 0)
        assert run3_row == ("WillemDafoeBow", "", 0, 0.0)
    finally:
        conn.close()

    # 3. Verify 5h18m marathon Section 1 compact single-line contract & 520px Stats Card geometry
    #    (Avoid `QLabel.sizeHint().width()` pixel assertions under `QT_QPA_PLATFORM=offscreen`: on headless
    #     Windows Server CI, Qt's `qoffscreen` FreeType backend loads no DirectWrite system CJK fonts and
    #     reports ~24px fallback glyph boxes -> 741px!)
    marathon_snap = replace(
        s_tal,
        session_elapsed_sec=5 * 3600 + 18 * 60 + 27,
        combat_field_total_sec=3 * 3600 + 56 * 60 + 57,
        town_total_sec=1 * 3600 + 20 * 60 + 48,
        in_current_run=True,
        run_number=10,
        completed_runs=9,
        currently_in_town=True,
        current_level_id=1,  # 流亡者营地 (5 CJK chars)
        current_run_combat_sec=36 * 60 + 18,
        avg_combat_run_sec=25 * 60 + 4,
        magic_find_pct=292,
        area_tracking_active=True,
        combat_telemetry_active=True,
    )
    rendered = format_session_report_card(marathon_snap, "zh-CN")
    sec1_inner = rendered.html_body.split("</div>", 1)[0].split(">", 1)[1]
    assert sec1_inner.count("<br/>") == 1
    line1_html, line2_html = sec1_inner.split("<br/>", 1)

    # Compact H:MM:SS (no leading zero on single-digit hours) + atomic non-breaking `🍀&nbsp;MF ... 292%`
    assert "5:18:27" in line1_html and "05:18:27" not in line1_html
    assert "3:56:57" in line1_html and "03:56:57" not in line1_html
    assert "1:20:48" in line1_html
    assert (
        '🍀&nbsp;MF</span>&nbsp;<span style="color:#FFE066; font-weight:700;">292%</span>'
        in line1_html
    )
    # Compact town pause badge + atomic non-breaking run summary
    assert "🔄 速刷:" in line2_html
    assert f"第 10 把进行中 (🏠流亡者营地·停表 36:18) · 已完9把 (均\u00a025:04)" in html_mod.unescape(line2_html)

    plain_line1 = html_mod.unescape(re.sub(r"<[^>]+>", "", line1_html))
    plain_line2 = html_mod.unescape(re.sub(r"<[^>]+>", "", line2_html))
    assert len(plain_line1) <= 62, f"Timer+MF plain text too long ({len(plain_line1)}): {plain_line1!r}"
    assert len(plain_line2) <= 52, f"Quick-run plain text too long ({len(plain_line2)}): {plain_line2!r}"

    overlay = ClownRadarOverlay(overlay_width=440)
    try:
        overlay.show_stats_report(
            title=rendered.title,
            one_liner=rendered.one_liner,
            html_body=rendered.html_body,
            has_jackpot=rendered.has_jackpot,
        )
        assert overlay.width() == 520
        assert overlay._bullets_label.width() == 520 - 36
    finally:
        overlay.dismiss_immediately()


def test_phase2b_career_ledger_multi_session_multi_zone_run_areas_live_merge_and_hof_dedup(
    tmp_path: Path,
) -> None:
    """End-to-end Phase 2B verification for Cross-Session Career Ledger & Hero/Map ROI Due-Diligence:

    1. Legacy pre-Phase-2A `v1.5.0` SQLite rows (`combat_sec == 0, town_sec == 0, duration_sec == 1800`,
       English `area_name='The Chaos Sanctuary'`, `level_id=0`) seamlessly migrate, recover `1800s` combat
       time, and unify into canonical `LevelId=108` (`混沌避难所`).
    2. Multi-zone single-game run (`WillemDafoeBow` visiting Town `109`, short 90s transit `107`, `129` WSK2,
       and `39` Secret Cow Level) persists exact per-map pure-field seconds into `run_areas` (excluding town),
       ranks meaningful drop/10m+ zones ahead of 90s 0-drop transit corridors, and survives `reset_session()`.
    3. Cross-session Hall of Fame Top 5 ranks strictly by `(tier, loot_score, id)` while collapsing cross-night
       re-appraisals of the exact same trophy fingerprint (`griffons_eye|218|-20|15`) to its highest score (`98`).
    4. Mid-run live unfinished `_active_run` merges seamlessly with SQLite history (`has_live_run=True`) with
       ZERO double-counting of appraisals and ZERO discontinuity at the moment the run exits.
    """
    from src.session_stats import format_career_report_card

    db_file = tmp_path / "career_phase2b.db"

    # 1. Seed a genuine `v1.5.0` legacy SQLite database (no `run_areas`, `combat_sec`/`town_sec` columns absent!)
    c0 = sqlite3.connect(str(db_file))
    try:
        c0.executescript(
            """
            CREATE TABLE sessions (
                session_uuid TEXT PRIMARY KEY,
                started_at REAL NOT NULL,
                ended_at REAL,
                completed_runs INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_uuid TEXT NOT NULL,
                run_index INTEGER NOT NULL,
                character_name TEXT NOT NULL DEFAULT '',
                area_name TEXT NOT NULL DEFAULT '',
                started_at REAL NOT NULL,
                ended_at REAL,
                duration_sec REAL NOT NULL DEFAULT 0.0,
                kills_total INTEGER NOT NULL DEFAULT 0,
                kills_elite INTEGER NOT NULL DEFAULT 0,
                kills_boss INTEGER NOT NULL DEFAULT 0,
                exp_gained INTEGER NOT NULL DEFAULT 0,
                merc_deaths INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE appraisals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_uuid TEXT NOT NULL,
                run_index INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                character_name TEXT NOT NULL DEFAULT '',
                area_name TEXT NOT NULL DEFAULT '',
                item_name TEXT NOT NULL,
                fingerprint TEXT NOT NULL DEFAULT '',
                is_duplicate INTEGER NOT NULL DEFAULT 0,
                verdict TEXT NOT NULL,
                loot_score INTEGER NOT NULL DEFAULT 0,
                one_liner TEXT NOT NULL DEFAULT '',
                web_searched INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO sessions VALUES ('legacy_v150_sess', 1798000000.0, 1798001800.0, 1);
            INSERT INTO runs(
                session_uuid, run_index, character_name, area_name, started_at, ended_at,
                duration_sec, kills_total, kills_elite, kills_boss, exp_gained, merc_deaths
            )
            VALUES ('legacy_v150_sess', 1, 'WinnieOff', 'The Chaos Sanctuary', 1798000000.0, 1798001800.0,
                    1800.0, 540, 32, 1, 6000000, 1);
            INSERT INTO appraisals(
                session_uuid, run_index, created_at, character_name, area_name, item_name,
                fingerprint, is_duplicate, verdict, loot_score, one_liner, web_searched
            )
            VALUES ('legacy_v150_sess', 1, 1798001500.0, 'WinnieOff', 'The Chaos Sanctuary',
                    '狮鹫之眼 (权冠)', 'griffons_eye|218|-20|15', 0, 'UPGRADE', 98,
                    '满变-20/+15毕业电头！', 0);
            """
        )
        c0.commit()
    finally:
        c0.close()

    # 2. Session 2: `WillemDafoeBow` clears a multi-zone run (`109` town 120s -> `107` transit 90s ->
    #    `129` WSK2 600s -> `39` Cows 1200s)
    tracker = SessionStatsTracker(db_path=db_file, now_mono=100.0, now_epoch=1_798_100_100.0)
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0xA001,
        character_level=93,
        experience_u32=2_050_000_000,
        magic_find_pct=211,
        level_id=109,  # Harrogath (Town)
        now_mono=100.0,
        now_epoch=1_798_100_100.0,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0xA001,
        character_level=93,
        experience_u32=2_050_000_000,
        magic_find_pct=211,
        level_id=107,  # River of Flame (90s transit corridor, 0 appraisals)
        now_mono=220.0,
        now_epoch=1_798_100_220.0,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0xA001,
        character_level=93,
        experience_u32=2_051_000_000,
        magic_find_pct=211,
        level_id=129,  # Worldstone Keep Level 2 (600s)
        new_total_kills=40,
        new_elite_kills=3,
        now_mono=310.0,
        now_epoch=1_798_100_310.0,
    )
    tracker.record_appraisal(
        verdict="KEEP",
        item_name="无形巨型鳞铠胸甲（0孔底材）",
        one_liner="715防无形轻甲，刚毅好坯子！",
        loot_score=76,
        tooltip_fingerprint="great_hauberk|715|eth",
        now_mono=600.0,
        now_epoch=1_798_100_600.0,
    )
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0xA001,
        character_level=93,
        experience_u32=2_055_000_000,
        magic_find_pct=211,
        level_id=39,  # Secret Cow Level (1200s)
        new_total_kills=180,
        new_elite_kills=12,
        now_mono=910.0,
        now_epoch=1_798_100_910.0,
    )
    tracker.record_appraisal(
        verdict="KEEP",
        item_name="3标枪/20攻速 蓝色十字军护手",
        one_liner="标马毕业3/20蓝手！",
        loot_score=88,
        tooltip_fingerprint="magic_gauntlets|68|3|20",
        now_mono=1200.0,
        now_epoch=1_798_101_200.0,
    )
    tracker.record_appraisal(
        verdict="STASH",
        item_name="15%ED 特等君主盾（0孔）",
        one_liner="满变15ED精神盾胚子！",
        loot_score=67,
        tooltip_fingerprint="superior_monarch|171|15",
        now_mono=1300.0,
        now_epoch=1_798_101_300.0,
    )
    tracker.record_appraisal(
        verdict="STASH",
        item_name="纱织（铁网靴）",
        one_liner="电法续航靴",
        loot_score=62,
        tooltip_fingerprint="silkweave|125|180|5",
        now_mono=1400.0,
        now_epoch=1_798_101_400.0,
    )
    tracker.record_appraisal(
        verdict="CLOWN",
        item_name="卡珊的封印",
        one_liner="牛场日常绿戒指喂阿卡拉",
        loot_score=5,
        tooltip_fingerprint="cathans_seal|6|10",
        now_mono=1500.0,
        now_epoch=1_798_101_500.0,
    )
    # Show off the exact same Griffon's Eye from Session 1 (`griffons_eye|218|-20|15`, scored 97 tonight)
    tracker.record_appraisal(
        verdict="UPGRADE",
        item_name="狮鹫之眼 (权冠)",
        one_liner="再次拿出来欣赏满变狮鹫！",
        loot_score=97,
        tooltip_fingerprint="griffons_eye|218|-20|15",
        now_mono=1600.0,
        now_epoch=1_798_101_600.0,
    )

    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WillemDafoeBow",
        session_token=0xA001,
        character_level=93,
        experience_u32=2_068_000_000,
        magic_find_pct=211,
        level_id=39,
        new_total_kills=520,
        new_elite_kills=25,
        new_boss_kills=1,  # Cow King!
        now_mono=2110.0,
        now_epoch=1_798_102_110.0,
    )
    tracker.observe_game_state(in_game=False, now_mono=2110.0, now_epoch=1_798_102_110.0)

    # Verify `run_areas` persisted exact per-zone pure-field seconds (excluding Harrogath town 109!)
    chk_conn = sqlite3.connect(str(db_file))
    try:
        ra_rows = chk_conn.execute(
            "SELECT level_id, round(combat_sec, 1) FROM run_areas ORDER BY level_id"
        ).fetchall()
        assert ra_rows == [(39, 1200.0), (107, 90.0), (129, 600.0)]
    finally:
        chk_conn.close()

    # Reset tonight's in-memory session -> Session 3 starts fresh in-memory, Career Ledger keeps all history!
    tracker.reset_session(now_mono=2200.0, now_epoch=1_798_102_200.0)
    assert tracker.snapshot(now_mono=2201.0).unique_items == 0

    # 3. Session 3: Start a LIVE unfinished run on `WinnieOff` in `Chaos Sanctuary (108)` (`600s` field + `150s` town)
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0xB003,
        character_level=97,
        experience_u32=3_190_000_000,
        magic_find_pct=292,
        level_id=108,
        new_total_kills=210,
        new_elite_kills=14,
        new_boss_kills=1,
        new_merc_deaths=1,
        now_mono=2300.0,
        now_epoch=1_798_102_300.0,
    )
    tracker.record_appraisal(
        verdict="KEEP",
        item_name="无形巨型斩镰（0孔极品底材）",
        one_liner="顶级-10极速无形底材！",
        loot_score=84,
        tooltip_fingerprint="giant_thresher|99|60|171|111|152|66|eth",
        now_mono=2700.0,
        now_epoch=1_798_102_700.0,
    )
    # Portal to Pandemonium Fortress (`103`, town) at t=2900 (`600s` field elapsed), wait `150s` in town -> t=3050!
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0xB003,
        character_level=97,
        experience_u32=3_192_000_000,
        magic_find_pct=292,
        level_id=103,
        now_mono=2900.0,
        now_epoch=1_798_102_900.0,
    )

    # Query Career Ledger MID-RUN at `t=3050.0` (BEFORE exiting Run 3!)
    cs_live = tracker.career_snapshot(now_mono=3050.0)
    assert cs_live.has_live_run is True
    assert cs_live.sessions_count == 3
    assert cs_live.total_runs == 3
    # Pure field total = 1800s (legacy CS) + (90+600+1200=1890s Bowazon) + 600s (live CS) = 4290.0s!
    assert abs(cs_live.combat_field_total_sec - 4290.0) < 0.01
    # Town total = 0s (legacy) + 120s (Bowazon) + 150s (live) = 270.0s!
    assert abs(cs_live.town_total_sec - 270.0) < 0.01
    assert cs_live.total_kills == 540 + 740 + 210  # 1,490
    assert cs_live.boss_kills == 1 + 1 + 1         # 3
    assert cs_live.merc_deaths == 1 + 0 + 1        # 2
    assert cs_live.unique_items == 8               # 1 legacy + 6 Session 2 + 1 live Session 3 (zero double-count!)

    # Hero comparison: WinnieOff (1800+600 = 2400s) vs WillemDafoeBow (1890s)
    assert [h.character_name for h in cs_live.hero_rows] == ["WinnieOff", "WillemDafoeBow"]
    assert abs(cs_live.hero_rows[0].combat_sec - 2400.0) < 0.01
    assert abs(cs_live.hero_rows[1].combat_sec - 1890.0) < 0.01

    # Area ROI comparison:
    # - Legacy English `'The Chaos Sanctuary'` (1800s) + Live `LevelId=108` (600s) unified into ONE `LevelId=108` (2400s)!
    # - `39` Cows (1200s), `129` WSK2 (600s) come ahead of short 90s 0-drop transit `107` River of Flame!
    assert [(a.level_id, round(a.combat_sec, 1), a.unique_items) for a in cs_live.area_rows] == [
        (108, 2400.0, 2),
        (39, 1200.0, 5),
        (129, 600.0, 1),
        (107, 90.0, 0),
    ]

    # Hall of Fame Top 5: Griffon's Eye (`griffons_eye|218|-20|15`) deduplicated across sessions to single 98pt #1!
    assert [(it.verdict, it.loot_score, it.level_id) for it in cs_live.hall_of_fame] == [
        ("UPGRADE", 98, 108),  # 狮鹫之眼 (deduped across Session 1 & 2, kept 98 > 97!)
        ("KEEP", 88, 39),      # 3/20 蓝手
        ("KEEP", 84, 108),     # 无形巨型斩镰
        ("KEEP", 76, 129),     # 无形巨型鳞铠胸甲
        ("STASH", 67, 39),     # 15ED 君主盾 (62pt Silkweave bumped to #6 outside Top 5!)
    ]

    # Now exit Run 3 at the exact same timestamp (`t=3050.0`) -> Career totals MUST have ZERO jump / ZERO double-count!
    tracker.observe_game_state(in_game=False, now_mono=3050.0, now_epoch=1_798_103_050.0)
    cs_after_exit = tracker.career_snapshot(now_mono=3050.0)
    assert cs_after_exit.has_live_run is False
    assert cs_after_exit.total_runs == cs_live.total_runs
    assert abs(cs_after_exit.combat_field_total_sec - cs_live.combat_field_total_sec) < 0.01
    assert abs(cs_after_exit.town_total_sec - cs_live.town_total_sec) < 0.01
    assert cs_after_exit.total_kills == cs_live.total_kills
    assert cs_after_exit.unique_items == cs_live.unique_items

    # Also simulate an 11s pure-town mule login (`MuleStash`, `0s` combat, `0` kills, `0` appraisals)
    # -> must NOT clutter `hero_rows` with `0s (1把) | 👑0好货`, and `combat_runs < total_runs` shows `出城 3把`!
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="MuleStash",
        session_token=0xC004,
        character_level=1,
        experience_u32=0,
        magic_find_pct=0,
        level_id=1,
        now_mono=3051.0,
        now_epoch=1_798_103_051.0,
    )
    tracker.observe_game_state(in_game=False, now_mono=3062.0, now_epoch=1_798_103_062.0)
    cs_with_mule = tracker.career_snapshot(now_mono=3063.0)
    assert cs_with_mule.total_runs == 4
    assert cs_with_mule.combat_runs == 3
    assert [h.character_name for h in cs_with_mule.hero_rows] == ["WinnieOff", "WillemDafoeBow"]
    mule_card_cn = format_career_report_card(cs_with_mule, "zh-CN")
    assert "MuleStash" not in mule_card_cn.html_body
    assert "出城\u00a03把" in mule_card_cn.html_body

    # Verify tri-language localization (`zh-CN`, `zh-TW`, `en`) dynamically translates unified maps & titles!
    for lang, exp_title, exp_cs, exp_cow in [
        ("zh-CN", "生涯历史总账", "混沌避难所", "神秘的奶牛关"),
        ("zh-TW", "生涯歷史總帳", "混沌魔殿", "秘密乳牛關"),
        ("en", "Career Loot & ROI Ledger", "The Chaos Sanctuary", "The Secret Cow Level"),
    ]:
        card = format_career_report_card(cs_live, lang)
        assert card.has_jackpot is True
        assert exp_title in card.title
        assert exp_cs in card.html_body
        assert exp_cow in card.html_body
        assert "WinnieOff" in card.html_body and "WillemDafoeBow" in card.html_body
        assert "狮鹫之眼" in card.html_body

    tracker.close(now_mono=3055.0, now_epoch=1_798_103_055.0)


def test_phase2b_shift_f11_hotkey_specificity_controller_flip_and_bnet_zero_memory_career(
    tmp_path: Path,
) -> None:
    """Verify `Shift+F11` vs `F11` chord specificity, Battle.net pure-screenshot career card, and overlay flipping."""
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
        career_hotkey_spec="shift+f11",
        career_enabled=True,
        on_career_trigger=lambda s: events.append(("career", s)),
    )

    # 1. Plain `F11` -> Session Report; `Shift+F11` -> Career Ledger; `Alt+F11` -> Session; `Alt+Shift+F11` -> Career
    listener._handle_press(keyboard.Key.f11)
    listener._handle_release(keyboard.Key.f11)

    listener._handle_press(keyboard.Key.shift_l)
    listener._handle_press(keyboard.Key.f11)
    listener._handle_release(keyboard.Key.f11)
    listener._handle_release(keyboard.Key.shift_l)

    listener._handle_press(keyboard.Key.alt_l)
    listener._handle_press(keyboard.Key.f11)
    listener._handle_release(keyboard.Key.f11)
    listener._handle_press(keyboard.Key.shift_r)
    listener._handle_press(keyboard.Key.f11)
    listener._handle_release(keyboard.Key.f11)
    listener._handle_release(keyboard.Key.shift_r)
    listener._handle_release(keyboard.Key.alt_l)

    assert events == [
        ("stats", "keyboard:F11"),
        ("career", "keyboard:SHIFT+F11"),
        ("stats", "keyboard:F11"),
        ("career", "keyboard:SHIFT+F11"),
    ]

    # 2. Battle.net Zero-Memory Controller Mode (`memory_probe_enabled=False`)
    app = _ensure_qapp()
    mgr = ConfigManager(base_dir=tmp_path)
    mgr.load()
    assert mgr.config.career_hotkey == "shift+f11"
    assert mgr.config.career_display_seconds == 16.0
    assert mgr.config.memory_probe_enabled is False

    ctrl = ClownRadarController(app=app, config_mgr=mgr)
    try:
        # Empty DB state -> Shift+F11 pops 560px onboarding career card cleanly
        ctrl._on_career_trigger_main_thread("keyboard:SHIFT+F11")
        assert ctrl._overlay.is_career_report_active is True
        assert ctrl._overlay.is_stats_report_active is False
        assert ctrl._overlay.width() == 560

        # Pressing Shift+F11 again while Career Ledger is active toggles it closed!
        ctrl._on_career_trigger_main_thread("keyboard:SHIFT+F11")
        assert ctrl._overlay.is_card_active is False

        # Record a pure-screenshot Battle.net drop (`memory_probe_enabled=False`)
        ctrl._session_id = 11
        soj = parse_appraisal_json(
            '{"verdict": "KEEP", "item_name": "乔丹之石", "one_liner": "+1全技能法力戒指！", '
            '"bullets": ["自用毕业"], "loot_score": 90, "tooltip_fingerprint": "soj|1|20|25"}'
        )
        ctrl._on_appraisal_ready(11, soj)

        # Open Tonight's Session Report (`F11`), then press `Shift+F11` -> flips directly to Career Ledger!
        ctrl._on_stats_trigger_main_thread("keyboard:F11")
        assert ctrl._overlay.is_stats_report_active is True
        assert ctrl._overlay.is_career_report_active is False

        ctrl._on_career_trigger_main_thread("keyboard:SHIFT+F11")
        assert ctrl._overlay.is_career_report_active is True
        assert ctrl._overlay.is_stats_report_active is False
        career_html = ctrl._overlay._bullets_label.text()
        assert "乔丹之石" in career_html
        assert "生涯屠魔" not in career_html  # Pure-screenshot mode hides offline memory combat rows!

        # Pressing `F11` while Career Ledger is active flips smoothly back to Tonight's Session Report!
        ctrl._on_stats_trigger_main_thread("keyboard:F11")
        assert ctrl._overlay.is_stats_report_active is True
        assert ctrl._overlay.is_career_report_active is False
    finally:
        ctrl._ammo_poll_timer.stop()
        ctrl._hotkey_listener.stop()
        ctrl._gamepad_listener.stop()
        ctrl._overlay.dismiss_immediately()
        ctrl._ammo_hud.hide()
        ctrl._stats_tracker.close()
        ctrl._tray.hide()


def test_phase2b_tal_rasha_seven_tombs_unification_and_monotonic_zone_roi_ranking(
    tmp_path: Path,
) -> None:
    """Verify Tal Rasha's 7 Tombs (`LevelId 66..72`) unify into canonical `66` and `15m+` maps outrank short 2-clown maps."""
    db_file = tmp_path / "tombs_roi.db"
    tracker = SessionStatsTracker(db_path=db_file, now_mono=10.0, now_epoch=1_798_500_010.0)

    # Sweep 5 different Tal Rasha's Tombs (`67, 68, 72, 71, 70`) in a single Terror Zone run (`1178s` = `19m 38s` total),
    # plus `962s` (`16m 02s`) in Crystalline Passage (`113`, 1 CLOWN) and `451s` (`7m 31s`) in Arachnid Lair (`84`, 2 CLOWNs).
    t = 10.0
    ep = 1_798_500_010.0
    tomb_legs = [(67, 155.0), (68, 190.0), (72, 244.0), (71, 293.0), (70, 296.0)]
    for lid, dur in tomb_legs:
        tracker.observe_combat_telemetry(
            in_game=True,
            character_name="WinnieOff",
            session_token=0x7701,
            character_level=97,
            experience_u32=3_180_000_000,
            magic_find_pct=292,
            level_id=lid,
            new_total_kills=45,
            new_elite_kills=3,
            now_mono=t,
            now_epoch=ep,
        )
        if lid == 68:
            tracker.record_appraisal(
                verdict="CLOWN",
                item_name="9生命/3%火抗 小护身符",
                one_liner="低变过渡小符",
                loot_score=22,
                tooltip_fingerprint="sc_life_fres|9|3",
                now_mono=t + 60.0,
                now_epoch=ep + 60.0,
            )
        elif lid == 70:
            tracker.record_appraisal(
                verdict="KEEP",
                item_name="5孔无形斩首斧（精英级双手斧底材）",
                one_liner="天然5孔无形斩首斧，做「死神」直接毕业！",
                loot_score=84,
                tooltip_fingerprint="decapitator|73|205|5|eth",
                now_mono=t + 120.0,
                now_epoch=ep + 120.0,
            )
        t += dur
        ep += dur

    # Crystalline Passage (`113`, `962s` = `16m 02s`, 1 CLOWN)
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x7701,
        character_level=97,
        experience_u32=3_182_000_000,
        magic_find_pct=292,
        level_id=113,
        new_total_kills=210,
        now_mono=t,
        now_epoch=ep,
    )
    tracker.record_appraisal(
        verdict="CLOWN",
        item_name="普通黄戒指",
        one_liner="凑数黄戒",
        loot_score=15,
        tooltip_fingerprint="rare_ring|41|12",
        now_mono=t + 300.0,
        now_epoch=ep + 300.0,
    )
    t += 962.0
    ep += 962.0

    # Arachnid Lair (`84`, `451s` = `7m 31s`, 2 CLOWNs, 0 keepable)
    tracker.observe_combat_telemetry(
        in_game=True,
        character_name="WinnieOff",
        session_token=0x7701,
        character_level=97,
        experience_u32=3_183_000_000,
        magic_find_pct=292,
        level_id=84,
        new_total_kills=120,
        now_mono=t,
        now_epoch=ep,
    )
    tracker.record_appraisal(
        verdict="CLOWN",
        item_name="废铁一号",
        one_liner="恰西回收",
        loot_score=10,
        tooltip_fingerprint="junk_a|10",
        now_mono=t + 100.0,
        now_epoch=ep + 100.0,
    )
    tracker.record_appraisal(
        verdict="CLOWN",
        item_name="废铁二号",
        one_liner="恰西回收",
        loot_score=12,
        tooltip_fingerprint="junk_b|12",
        now_mono=t + 200.0,
        now_epoch=ep + 200.0,
    )
    t += 451.0
    ep += 451.0
    tracker.observe_game_state(in_game=False, now_mono=t, now_epoch=ep)

    cs = tracker.career_snapshot(now_mono=t + 1.0)
    # 1. All 5 Tal Rasha Tombs (`67, 68, 70, 71, 72`) unified into canonical `66` (`1178.0s`, 1 run visit, 2 items: 1 KEEP + 1 CLOWN)
    # 2. `113` Crystalline Passage (`962.0s` >= 15m) ranks ABOVE `84` Arachnid Lair (`451.0s`, 2 CLOWNs, 0 keepable)!
    assert [(a.level_id, round(a.combat_sec, 1), a.visits_count, a.unique_items, a.keep_count) for a in cs.area_rows] == [
        (66, 1178.0, 1, 2, 1),
        (113, 962.0, 1, 1, 0),
        (84, 451.0, 1, 2, 0),
    ]
    assert cs.hall_of_fame[0].level_id == 66
    assert cs.hall_of_fame[0].area_name == "塔·拉夏之墓"

    card_cn = format_career_report_card(cs, "zh-CN")
    assert card_cn.html_body.count("• 塔·拉夏之墓:") == 1
    assert "3.1/h" in card_cn.html_body  # 1 KEEP over 19m 38s (1178s >= 300s) -> 3.06/h -> 3.1/h!

    # Verify live WAL TRUNCATE checkpointing: even BEFORE `tracker.close()` (while app is running in tray!),
    # copying ONLY `stats.db` (without `stats.db-wal` / `stats.db-shm`) into a brand-new folder preserves 100% of data!
    wal_file = tmp_path / "tombs_roi.db-wal"
    if wal_file.exists():
        assert wal_file.stat().st_size == 0
    upgraded_dir = tmp_path / "upgraded_release"
    upgraded_dir.mkdir()
    copied_only_db = upgraded_dir / "stats.db"
    copied_only_db.write_bytes(db_file.read_bytes())
    tr_upgraded = SessionStatsTracker(db_path=copied_only_db, now_mono=t + 5.0, now_epoch=ep + 5.0)
    try:
        cs_upgraded = tr_upgraded.career_snapshot(now_mono=t + 6.0)
        assert cs_upgraded.total_runs == 1
        assert cs_upgraded.unique_items == 5
        assert cs_upgraded.keep_count == 1
    finally:
        tr_upgraded.close(now_mono=t + 7.0, now_epoch=ep + 7.0)

    tracker.close(now_mono=t + 2.0, now_epoch=ep + 2.0)
