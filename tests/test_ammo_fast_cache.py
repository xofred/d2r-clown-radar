"""Unit tests for Phase 2C 3-Tier Bow Ammo Hot Cache, A/B Telemetry, Edge-Case Invalidations, and Independent Window Tracking."""

from __future__ import annotations

import struct

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from src.ammo_hud import BowAmmoHudOverlay
from src.memory_probe import (
    INVENTORY_MAGIC_SIGNATURE,
    NEGATIVE_ARMED_FALLBACK_TTL_SEC,
    NEGATIVE_UNARMED_OR_DEAD_TTL_SEC,
    OFFSET_PGAME_ITEMS,
    OFFSET_PGAME_PLAYERS,
    OFFSET_SERVER_NEXT,
    OFFSET_STATLIST_BASE_ARR,
    OFFSET_UNIT_DATA,
    OFFSET_UNIT_STATS,
    POSITIVE_CACHE_TTL_SEC,
    TXT_ARROWS,
    UNIT_ITEM,
    UNIT_PLAYER,
    BowAmmoSnapshot,
    CachedAmmoPoller,
    _PATTERN_CACHE,
)
from src.win32_helper import D2RWindowState
from tests.test_memory_probe import FakeProcessMemoryReader
from tests.test_phase2b_hud_and_valkyrie import _setup_pgame_reader, _write_24b_item


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _set_quiver_qty(reader: FakeProcessMemoryReader, quiver_addr: int, new_qty: int) -> None:
    """Update `Stat#70` value in-place inside `_write_24b_item`'s `base_ent_addr` (`quiver_addr + 0x700`)."""
    reader.write_heap(quiver_addr + 0x700, struct.pack("<HHi", 0, 70, new_qty))


def _build_populated_act_world(pid: int = 9501, clutter_items: int = 160) -> dict[str, int | FakeProcessMemoryReader]:
    """Create a synthetic D2R 3.4 `pGame` with `clutter_items` town/stash items + Bowazon gear."""
    reader, pgame_addr = _setup_pgame_reader(pid=pid)
    ppgame_rva = 0xA200

    player_addr = 0x230001000
    pdata_addr = 0x230001300
    pinv_addr = 0x230001600
    reader.write_heap(pdata_addr, b"CarbonBowazon\x00" + b"\x00" * 24)

    key_addr = 0x230008000
    bow_addr = 0x230010000
    eq_quiver_addr = 0x230020000
    bag_quiver_addr = 0x230030000
    stash_quiver_addr = 0x230040000
    wand_swap_addr = 0x230050000

    _write_24b_item(reader, key_addr, 100, 558, 2, 1, 0, 0, pinv_addr, 0, [(0, 70, 12)])
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 4, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 1, 5, 0xFF, pinv_addr, 0, [(0, 70, 500)])
    _write_24b_item(reader, bag_quiver_addr, 103, TXT_ARROWS, 2, 1, 0, 0, pinv_addr, 0, [(0, 70, 80)])
    _write_24b_item(reader, stash_quiver_addr, 104, TXT_ARROWS, 2, 1, 0, 4, pinv_addr, 0, [(0, 70, 350)])
    # Weapon-swap slot II (`BodyLoc=11`) non-bow wand ready for `W` weapon swap tests
    _write_24b_item(reader, wand_swap_addr, 105, 12, 7, 1, 11, 0xFF, pinv_addr, 0, [(0, 21, 5), (0, 22, 11)])

    inv_buf = bytearray(0x48)
    struct.pack_into("<I", inv_buf, 0x00, INVENTORY_MAGIC_SIGNATURE)
    struct.pack_into("<Q", inv_buf, 0x08, player_addr)
    struct.pack_into("<Q", inv_buf, 0x18, key_addr)
    reader.write_heap(pinv_addr, bytes(inv_buf))

    p_buf = bytearray(0x170)
    struct.pack_into("<IIII", p_buf, 0x00, UNIT_PLAYER, 0, 1, 1)
    struct.pack_into("<Q", p_buf, OFFSET_UNIT_DATA, pdata_addr)
    struct.pack_into("<Q", p_buf, 0x90, pinv_addr)
    reader.write_heap(player_addr, bytes(p_buf))

    # Populate 128 hash buckets in OFFSET_PGAME_ITEMS with chained clutter items (charms, potions, stash gear)
    bucket_heads: dict[int, int] = {}

    def _insert_item_into_buckets(u_addr: int, uid: int) -> None:
        b = uid & 0x7F
        prev_head = bucket_heads.get(b, 0)
        if prev_head:
            raw_u = bytearray(reader.heap[u_addr])
            struct.pack_into("<Q", raw_u, OFFSET_SERVER_NEXT, prev_head)
            reader.write_heap(u_addr, bytes(raw_u))
        bucket_heads[b] = u_addr

    for core_addr, core_uid in (
        (key_addr, 100),
        (bow_addr, 101),
        (eq_quiver_addr, 102),
        (bag_quiver_addr, 103),
        (stash_quiver_addr, 104),
        (wand_swap_addr, 105),
    ):
        _insert_item_into_buckets(core_addr, core_uid)

    for i in range(clutter_items):
        c_uid = 500 + i
        c_addr = 0x231000000 + i * 0x1000
        # Mode=0 stored stash/ground items (`txt=618` Small Charm)
        _write_24b_item(reader, c_addr, c_uid, 618, 4, 1, 0, 4, pinv_addr, 0, [(0, 7, 20 << 8)])
        raw_c = bytearray(reader.heap[c_addr])
        struct.pack_into("<I", raw_c, 0x0C, 0)  # ITEMMODE_STORED
        reader.write_heap(c_addr, bytes(raw_c))
        _insert_item_into_buckets(c_addr, c_uid)

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    for b_idx, head_addr in bucket_heads.items():
        struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + b_idx * 8, head_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    return {
        "reader": reader,
        "pgame_addr": pgame_addr,
        "ppgame_rva": ppgame_rva,
        "player_addr": player_addr,
        "pinv_addr": pinv_addr,
        "bow_addr": bow_addr,
        "eq_quiver_addr": eq_quiver_addr,
        "bag_quiver_addr": bag_quiver_addr,
        "wand_swap_addr": wand_swap_addr,
    }


def test_ab_comparison_rpm_reduction_and_perf_telemetry() -> None:
    ctx = _build_populated_act_world(pid=9501, clutter_items=180)
    reader = ctx["reader"]
    assert isinstance(reader, FakeProcessMemoryReader)
    eq_quiver_addr = int(ctx["eq_quiver_addr"])

    baseline_poller = CachedAmmoPoller()
    cached_poller = CachedAmmoPoller()

    # Run 6 polls within a 3.0s TTL window while firing arrows (500 -> 495)
    t = 100.0
    for shot in range(6):
        qty_now = 500 - shot
        _set_quiver_qty(reader, eq_quiver_addr, qty_now)

        snap_a = baseline_poller.poll(reader, fast_cache_enabled=False, now_monotonic=t)
        snap_b = cached_poller.poll(reader, fast_cache_enabled=True, now_monotonic=t)
        assert snap_b == snap_a
        assert snap_b.should_show is True
        assert snap_b.equipped_qty == qty_now
        assert snap_b.reserve_qty == 80
        t += 0.45

    perf_a = baseline_poller.perf.snapshot()
    perf_b = cached_poller.perf.snapshot()

    # Baseline A has 0% cache hits and scans ~200+ items every single poll
    assert perf_a.total_polls == 6
    assert perf_a.cache_hits == 0
    assert perf_a.invalidation_reasons == {"cache_disabled_ab": 6}
    assert perf_a.avg_rpm_per_poll > 200.0

    # Cached B hits 5/6 polls (>83%), cutting hot-path RPM calls by >93%!
    assert perf_b.total_polls == 6
    assert perf_b.positive_hits == 5
    assert perf_b.cache_misses == 1
    assert perf_b.invalidation_reasons == {"cold_start": 1}
    assert perf_b.avg_rpm_on_hit <= 16.0
    assert perf_b.total_rpm_calls < perf_a.total_rpm_calls * 0.30
    assert perf_b.p95_ms >= perf_b.p50_ms >= 0.0
    assert perf_b.max_ms >= perf_b.p99_ms >= 0.0

    summary_str = perf_b.format_summary()
    for token in (
        "lifetime:",
        "polls=6",
        "hits=5/6",
        "slow_100ms=0",
        "RPM:",
        "recent(window=6/1200):",
        "p95=",
        "p99=",
        "max_ms=",
        "max_rpm=",
        "cold_start",
    ):
        assert token in summary_str


def test_positive_cache_validation_depletion_swap_ownership_ttl_and_fail_closed() -> None:
    ctx = _build_populated_act_world(pid=9502, clutter_items=40)
    reader = ctx["reader"]
    assert isinstance(reader, FakeProcessMemoryReader)
    pgame_addr = int(ctx["pgame_addr"])
    player_addr = int(ctx["player_addr"])
    pinv_addr = int(ctx["pinv_addr"])
    bow_addr = int(ctx["bow_addr"])
    eq_quiver_addr = int(ctx["eq_quiver_addr"])
    bag_quiver_addr = int(ctx["bag_quiver_addr"])
    wand_swap_addr = int(ctx["wand_swap_addr"])

    poller = CachedAmmoPoller()
    t = 200.0

    # 1. Cold start -> caches bow + quiver(500) + reserve(80)
    s0 = poller.poll(reader, now_monotonic=t)
    assert (s0.should_show, s0.equipped_qty, s0.reserve_qty) == (True, 500, 80)

    # 2. Normal arrow consumption -> positive cache hit
    t += 0.5
    _set_quiver_qty(reader, eq_quiver_addr, 1)
    s1 = poller.poll(reader, now_monotonic=t)
    assert (s1.should_show, s1.equipped_qty, s1.reserve_qty) == (True, 1, 80)
    assert poller.perf.snapshot().positive_hits == 1

    # 3. Last arrow depleted (`1 -> 0`, active quiver destroyed/zeroed in memory) -> same-poll fallback to 0 (+80)!
    t += 0.5
    reader.heap.pop(eq_quiver_addr, None)  # Server frees depleted quiver UnitAny
    s2 = poller.poll(reader, now_monotonic=t)
    assert (s2.should_show, s2.equipped_qty, s2.reserve_qty) == (True, 0, 80)
    assert poller.perf.snapshot().invalidation_reasons.get("quiver_invalid_or_empty") == 1

    # 4. Re-equip new quiver (320 arrows) + loot a second backpack reserve quiver (150 arrows) discovered on 3.0s TTL
    t += 1.1  # Empty-quiver positive TTL is 1.0s
    _write_24b_item(reader, eq_quiver_addr, 202, TXT_ARROWS, 2, 1, 5, 0xFF, pinv_addr, 0, [(0, 70, 320)])
    s3 = poller.poll(reader, now_monotonic=t)
    assert (s3.should_show, s3.equipped_qty, s3.reserve_qty) == (True, 320, 80)

    # Add a newly looted backpack quiver (`uid=209`, `qty=150`) into pGame items bucket without touching existing pointers
    new_bag_quiver = 0x230060000
    _write_24b_item(reader, new_bag_quiver, 209, TXT_ARROWS, 2, 1, 0, 0, pinv_addr, 0, [(0, 70, 150)])
    pgame_raw = bytearray(reader.heap[pgame_addr])
    old_head = struct.unpack_from("<Q", pgame_raw, OFFSET_PGAME_ITEMS + (209 & 0x7F) * 8)[0]
    if old_head:
        nb_raw = bytearray(reader.heap[new_bag_quiver])
        struct.pack_into("<Q", nb_raw, OFFSET_SERVER_NEXT, old_head)
        reader.write_heap(new_bag_quiver, bytes(nb_raw))
    struct.pack_into("<Q", pgame_raw, OFFSET_PGAME_ITEMS + (209 & 0x7F) * 8, new_bag_quiver)
    reader.write_heap(pgame_addr, bytes(pgame_raw))

    # Advance past POSITIVE_CACHE_TTL_SEC (3.0s) -> soft TTL refresh picks up +150 = +230 reserve!
    t += POSITIVE_CACHE_TTL_SEC + 0.1
    s4 = poller.poll(reader, now_monotonic=t)
    assert (s4.should_show, s4.equipped_qty, s4.reserve_qty) == (True, 320, 230)
    assert poller.perf.snapshot().invalidation_reasons.get("ttl_positive_refresh", 0) >= 1

    # 5. Lift `bag_quiver_addr` onto cursor (`u_mode = 4 ONCURSOR`) -> invalidated on next poll (`reserve_changed`)!
    t += 0.5
    bq_raw = bytearray(reader.heap[bag_quiver_addr])
    struct.pack_into("<I", bq_raw, 0x0C, 4)  # ITEMMODE_ONCURSOR
    reader.write_heap(bag_quiver_addr, bytes(bq_raw))
    s5 = poller.poll(reader, now_monotonic=t)
    assert (s5.should_show, s5.equipped_qty, s5.reserve_qty) == (True, 320, 150)
    assert poller.perf.snapshot().invalidation_reasons.get("reserve_changed") == 1

    # 6. Ownership invalidation: `new_bag_quiver` loses player ownership & inv back-pointer -> excluded immediately!
    t += 0.5
    _write_24b_item(reader, new_bag_quiver, 209, TXT_ARROWS, 2, 99, 0, 0, 0, 0, [(0, 70, 150)])
    s6 = poller.poll(reader, now_monotonic=t)
    assert (s6.should_show, s6.equipped_qty, s6.reserve_qty) == (True, 320, 0)

    # 7. Press `W` weapon swap: bow + quiver move to Swap slots (`11/12`), wand moves to RightArm (`4`) -> hides HUD!
    t += 0.5
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 11, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 202, TXT_ARROWS, 2, 1, 12, 0xFF, pinv_addr, 0, [(0, 70, 320)])
    _write_24b_item(reader, wand_swap_addr, 105, 12, 7, 1, 4, 0xFF, pinv_addr, 0, [(0, 21, 5), (0, 22, 11)])
    s7 = poller.poll(reader, now_monotonic=t)
    assert s7.should_show is False
    assert poller.perf.snapshot().invalidation_reasons.get("weapon_changed") == 1

    # 8. Fail-closed guarantee: swap back to bow (`should_show=True`), then simulate sudden unreadable player memory!
    t += 0.5
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 4, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 202, TXT_ARROWS, 2, 1, 5, 0xFF, pinv_addr, 0, [(0, 70, 320)])
    _write_24b_item(reader, wand_swap_addr, 105, 12, 7, 1, 11, 0xFF, pinv_addr, 0, [(0, 21, 5), (0, 22, 11)])
    s8 = poller.poll(reader, now_monotonic=t)
    assert (s8.should_show, s8.equipped_qty) == (True, 320)

    t += 0.5
    reader.heap.pop(player_addr, None)  # Simulate transient unreadable player unit
    s_fail = poller.poll(reader, now_monotonic=t)
    # MUST NOT keep displaying stale 320 arrows!
    assert s_fail.should_show is False
    assert s_fail.in_game is False


def test_negative_cache_unarmed_reequip_death_corpse_exit_reenter_and_pid_restart() -> None:
    ctx = _build_populated_act_world(pid=9503, clutter_items=80)
    reader = ctx["reader"]
    assert isinstance(reader, FakeProcessMemoryReader)
    ppgame_rva = int(ctx["ppgame_rva"])
    pgame_addr = int(ctx["pgame_addr"])
    player_addr = int(ctx["player_addr"])
    pinv_addr = int(ctx["pinv_addr"])
    bow_addr = int(ctx["bow_addr"])
    eq_quiver_addr = int(ctx["eq_quiver_addr"])
    wand_swap_addr = int(ctx["wand_swap_addr"])

    # Start completely unarmed (both bow, quiver, and wand in backpack/swap rather than BodyLoc 4/5)
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 0, 0, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 1, 0, 0, pinv_addr, 0, [(0, 70, 440)])
    _write_24b_item(reader, wand_swap_addr, 105, 12, 7, 1, 11, 0xFF, pinv_addr, 0, [(0, 21, 5), (0, 22, 11)])

    poller = CachedAmmoPoller()
    t = 300.0

    # 1. Unarmed cold start -> negative cache (`should_show=False`)
    s0 = poller.poll(reader, now_monotonic=t)
    assert s0.should_show is False

    # Next poll at +0.5s hits unarmed negative cache in ultra-low RPMs
    t += 0.5
    s1 = poller.poll(reader, now_monotonic=t)
    assert s1.should_show is False
    assert poller.perf.snapshot().negative_hits == 1

    # 2. Equip bow + quiver from empty hands without changing pInventory header -> caught by 1.5s unarmed fallback TTL!
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 4, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 1, 5, 0xFF, pinv_addr, 0, [(0, 70, 440)])
    t += NEGATIVE_UNARMED_OR_DEAD_TTL_SEC + 0.1
    s2 = poller.poll(reader, now_monotonic=t)
    assert (s2.should_show, s2.equipped_qty) == (True, 440)
    assert poller.perf.snapshot().invalidation_reasons.get("ttl_negative_fallback") == 1

    # 3. Death & Corpse Recovery (`死亡拾尸`):
    # Player dies (`Mode = 17 PLRMODE_DEAD`) and items leave BodyLoc 4/5 onto corpse (`OwnerID=98`)
    t += 0.5
    p_dead = bytearray(reader.heap[player_addr])
    struct.pack_into("<I", p_dead, 0x0C, 17)
    reader.write_heap(player_addr, bytes(p_dead))
    _write_24b_item(reader, bow_addr, 101, 302, 7, 98, 4, 0xFF, 0, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 98, 5, 0xFF, 0, 0, [(0, 70, 440)])

    s_dead = poller.poll(reader, now_monotonic=t)
    assert s_dead.should_show is False
    assert poller.perf.snapshot().invalidation_reasons.get("player_death_or_revive") == 1

    # Player clicks corpse (`Mode = 1`, gear returns to player `OwnerID=1, inv=pinv_addr`) -> immediate recovery!
    t += 0.5
    p_alive = bytearray(reader.heap[player_addr])
    struct.pack_into("<I", p_alive, 0x0C, 1)
    reader.write_heap(player_addr, bytes(p_alive))
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 4, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 1, 5, 0xFF, pinv_addr, 0, [(0, 70, 440)])

    s_revive = poller.poll(reader, now_monotonic=t)
    assert (s_revive.should_show, s_revive.equipped_qty) == (True, 440)
    assert poller.perf.snapshot().invalidation_reasons.get("player_death_or_revive") == 2

    # 4. Armed Negative Cache fallback TTL: switch to Warlock wand (`BodyLoc 4`), hit negative cache, then verify 3.5s TTL
    t += 0.5
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 11, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 1, 12, 0xFF, pinv_addr, 0, [(0, 70, 440)])
    _write_24b_item(reader, wand_swap_addr, 105, 12, 7, 1, 4, 0xFF, pinv_addr, 0, [(0, 21, 5), (0, 22, 11)])
    assert poller.poll(reader, now_monotonic=t).should_show is False

    t += 0.5
    assert poller.poll(reader, now_monotonic=t).should_show is False  # negative_hit
    t += NEGATIVE_ARMED_FALLBACK_TTL_SEC + 0.1
    assert poller.poll(reader, now_monotonic=t).should_show is False  # mandatory fallback refresh
    assert poller.perf.snapshot().invalidation_reasons.get("ttl_negative_fallback", 0) >= 2

    # 5. Save & Exit to lobby (`*ppgame_ptr = 0`), then enter a brand-new game (`new_pgame`)
    _write_24b_item(reader, bow_addr, 101, 302, 7, 1, 4, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 1, 5, 0xFF, pinv_addr, 0, [(0, 70, 440)])
    _write_24b_item(reader, wand_swap_addr, 105, 12, 7, 1, 11, 0xFF, pinv_addr, 0, [(0, 21, 5), (0, 22, 11)])
    t += 0.5
    assert poller.poll(reader, now_monotonic=t).should_show is True

    t += 0.5
    struct.pack_into("<Q", reader.image, ppgame_rva, 0)  # Exited to lobby!
    s_lobby = poller.poll(reader, now_monotonic=t)
    assert (s_lobby.in_game, s_lobby.should_show) == (False, False)
    assert poller.perf.snapshot().invalidation_reasons.get("left_game") == 1

    # Re-enter a new pGame address (`pgame_addr + 0x500000`) with 275 arrows
    new_pgame = pgame_addr + 0x500000
    reader.write_heap(new_pgame, reader.heap[pgame_addr])
    _set_quiver_qty(reader, eq_quiver_addr, 275)
    struct.pack_into("<Q", reader.image, ppgame_rva, new_pgame)
    t += 0.5
    s_new_game = poller.poll(reader, now_monotonic=t)
    assert (s_new_game.in_game, s_new_game.should_show, s_new_game.equipped_qty) == (True, True, 275)

    # 6. Process Restart (`D2R.exe` closed and reopened under a brand-new PID=9999)
    ctx_restarted = _build_populated_act_world(pid=9999, clutter_items=10)
    new_reader = ctx_restarted["reader"]
    assert isinstance(new_reader, FakeProcessMemoryReader)
    _set_quiver_qty(new_reader, int(ctx_restarted["eq_quiver_addr"]), 333)
    # Seed an old PID entry into _PATTERN_CACHE to confirm pruning on PID switch
    _PATTERN_CACHE[(9503, reader.base_address)] = (0, "", reader.base_address + ppgame_rva, "test")

    t += 0.5
    s_restarted = poller.poll(new_reader, now_monotonic=t)
    assert (s_restarted.should_show, s_restarted.equipped_qty) == (True, 333)
    assert poller.perf.snapshot().invalidation_reasons.get("process_changed") == 1
    assert all(k[0] == 9999 for k in _PATTERN_CACHE)


def test_ui_data_dedup_independent_from_window_move_minimize_and_focus() -> None:
    _ensure_qapp()
    primary = QGuiApplication.primaryScreen()
    assert primary is not None
    avail = primary.availableGeometry()
    dpr = primary.devicePixelRatio() or 1.0

    # Construct two distinct sub-rectangles guaranteed to lie inside primary screen availableGeometry
    base_x = int((avail.left() + 20) * dpr)
    base_y = int((avail.top() + 20) * dpr)
    win_w = int(min(800, max(360, avail.width() - 140)) * dpr)
    win_h = int(min(500, max(260, avail.height() - 120)) * dpr)

    state_box = {
        "state": D2RWindowState(
            platform_supported=True,
            window_found=True,
            is_minimized=False,
            is_foreground_or_own=True,
            fg_hwnd_nonzero=True,
            client_rect=(base_x, base_y, win_w, win_h),
        )
    }

    hud = BowAmmoHudOverlay(
        margin_right=140,
        margin_top=108,
        low_warning=120,
        critical_warning=40,
        language="zh-CN",
        window_state_provider=lambda: state_box["state"],
    )

    snap_same = BowAmmoSnapshot(
        attached=True,
        in_game=True,
        should_show=True,
        ammo_kind="arrows",
        equipped_qty=488,
        reserve_qty=80,
        character_name="Bowazon",
    )

    # 1. Feeding 5 identical snapshots builds styles/layout ONLY ONCE!
    for _ in range(5):
        hud.apply_snapshot(snap_same)
    assert hud.isVisible() is True
    assert hud.data_restyle_count == 1
    initial_geom = hud.geometry()

    # 2. Move D2R window by (+60px, +30px) WITHOUT emitting any new ammo snapshot!
    state_box["state"] = D2RWindowState(
        platform_supported=True,
        window_found=True,
        is_minimized=False,
        is_foreground_or_own=True,
        fg_hwnd_nonzero=True,
        client_rect=(base_x + int(60 * dpr), base_y + int(30 * dpr), win_w, win_h),
    )
    hud.sync_window_tracking()
    moved_geom = hud.geometry()
    assert moved_geom.x() > initial_geom.x()
    assert moved_geom.y() > initial_geom.y()
    assert hud.data_restyle_count == 1  # Zero unnecessary style/layout rebuilds!

    # 3. Transient NULL foreground HWND (Win32 focus transition) -> must NOT flicker/hide!
    state_box["state"] = D2RWindowState(
        platform_supported=True,
        window_found=True,
        is_minimized=False,
        is_foreground_or_own=False,
        fg_hwnd_nonzero=False,
        client_rect=(base_x + int(60 * dpr), base_y + int(30 * dpr), win_w, win_h),
    )
    hud.sync_window_tracking()
    assert hud.isVisible() is True

    # 4. User Alt+Tabs to another foreground app (`fg_hwnd_nonzero=True, is_foreground_or_own=False`) -> hides HUD!
    state_box["state"] = D2RWindowState(
        platform_supported=True,
        window_found=True,
        is_minimized=False,
        is_foreground_or_own=False,
        fg_hwnd_nonzero=True,
        client_rect=(base_x + int(60 * dpr), base_y + int(30 * dpr), win_w, win_h),
    )
    hud.sync_window_tracking()
    assert hud.isVisible() is False

    # 5. User Alt+Tabs back to D2R -> re-shows immediately without any ammo change and without re-styling!
    state_box["state"] = D2RWindowState(
        platform_supported=True,
        window_found=True,
        is_minimized=False,
        is_foreground_or_own=True,
        fg_hwnd_nonzero=True,
        client_rect=(base_x + int(60 * dpr), base_y + int(30 * dpr), win_w, win_h),
    )
    hud.sync_window_tracking()
    assert hud.isVisible() is True
    assert hud.data_restyle_count == 1

    # 6. Minimizing D2R hides HUD; un-minimizing restores it
    state_box["state"] = D2RWindowState(
        platform_supported=True,
        window_found=True,
        is_minimized=True,
        is_foreground_or_own=False,
        fg_hwnd_nonzero=True,
        client_rect=None,
    )
    hud.sync_window_tracking()
    assert hud.isVisible() is False

    # 7. Windows CI / unrecognized HWND fallback (`platform_supported=True, window_found=False` while `should_show=True`)
    # MUST fall back to primary monitor bounds and display cleanly!
    state_box["state"] = D2RWindowState(
        platform_supported=True,
        window_found=False,
        is_minimized=False,
        is_foreground_or_own=False,
        fg_hwnd_nonzero=True,
        client_rect=None,
    )
    hud.sync_window_tracking()
    assert hud.isVisible() is True

    hud.apply_snapshot(BowAmmoSnapshot(should_show=False))
    hud.close()


def test_cold_start_in_lobby_avoids_false_positive_544_offset_sweeps_and_enters_lobby_idle() -> None:
    """Regression test for v1.3.2's 38,451-RPM / 4.56s cold-start spike in Character Selection Lobby."""
    ctx = _build_populated_act_world(pid=9601, clutter_items=20)
    reader = ctx["reader"]
    assert isinstance(reader, FakeProcessMemoryReader)
    ppgame_rva = int(ctx["ppgame_rva"])
    pgame_addr = int(ctx["pgame_addr"])

    # Simulate Character Selection Lobby: real `*ppGame` is 0!
    _PATTERN_CACHE.clear()
    struct.pack_into("<Q", reader.image, ppgame_rva, 0)

    # Plant 8 false-positive `server-pgame-v3-movtest` (`48 89 05 disp32 48 85 C0 74`) instructions in `.text`
    # whose `.data` targets point to non-null DirectX/UI heap objects (`0x260000000 + i*0x10000`),
    # which in v1.3.2 triggered 544-offset blind sweeps per pointer!
    for i in range(8):
        fp_instr = 0x2200 + i * 0x40
        fp_data_rva = 0xB000 + i * 8
        fp_heap_obj = 0x260000000 + i * 0x10000
        reader.write_heap(fp_heap_obj, b"\x11" * 0x4000)
        struct.pack_into("<Q", reader.image, fp_data_rva, fp_heap_obj)

        rel = fp_data_rva - (fp_instr + 7)
        reader.image[fp_instr : fp_instr + 3] = bytes.fromhex("48 89 05")
        struct.pack_into("<i", reader.image, fp_instr + 3, rel)
        reader.image[fp_instr + 7 : fp_instr + 11] = bytes.fromhex("48 85 C0 74")

    poller = CachedAmmoPoller()
    t = 500.0

    # 1. Cold start in lobby: must NOT sweep 544 offsets across the 8 false-positive heap globals!
    s_lobby0 = poller.poll(reader, now_monotonic=t)
    assert (s_lobby0.in_game, s_lobby0.should_show) == (False, False)
    snap0 = poller.perf.snapshot()
    assert snap0.lifetime_max_rpm < 40  # Down from 38,451 RPMs!

    # 2. Subsequent polls in lobby hit `lobby_idle` cache in 1 single 8-byte RPM!
    t += 0.5
    s_lobby1 = poller.poll(reader, now_monotonic=t)
    assert (s_lobby1.in_game, s_lobby1.should_show) == (False, False)
    snap1 = poller.perf.snapshot()
    assert snap1.negative_hits == 1
    assert snap1.total_rpm_calls - snap0.total_rpm_calls == 1

    # 3. Player clicks Start Game (`*ppGame` becomes `pgame_addr`) -> next poll transitions via `enter_game`!
    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_addr)
    t += 0.5
    s_ingame = poller.poll(reader, now_monotonic=t)
    assert (s_ingame.in_game, s_ingame.should_show, s_ingame.equipped_qty) == (True, True, 500)
    assert poller.perf.snapshot().invalidation_reasons.get("enter_game") == 1


def test_ttl_refresh_skips_charm_chain_double_statlist_decoding() -> None:
    """Regression test for v1.3.2's ~6,037-RPM `ttl_positive_refresh` caused by double-decoding inventory charm chains."""
    ctx = _build_populated_act_world(pid=9602, clutter_items=120)
    reader = ctx["reader"]
    assert isinstance(reader, FakeProcessMemoryReader)
    pgame_addr = int(ctx["pgame_addr"])
    pinv_addr = int(ctx["pinv_addr"])
    player_addr = int(ctx["player_addr"])

    # Chain 90 magic/rare charms along `pInventory -> pFirstItem -> pNextItem` AND register them in `items_table`
    prev_charm_addr = 0
    pgame_raw = bytearray(reader.heap[pgame_addr])
    for idx in range(90):
        c_uid = 800 + idx
        c_addr = 0x235000000 + idx * 0x1000
        _write_24b_item(
            reader,
            c_addr,
            c_uid,
            618,  # Small Charm
            6,
            1,
            0,
            0,
            pinv_addr,
            prev_charm_addr,
            base_stats=[(0, 7, 20 << 8)],
            affix_stats=[(0, 39, 11), (0, 80, 7)],
        )
        b_idx = c_uid & 0x7F
        old_head = struct.unpack_from("<Q", pgame_raw, OFFSET_PGAME_ITEMS + b_idx * 8)[0]
        if old_head:
            raw_u = bytearray(reader.heap[c_addr])
            struct.pack_into("<Q", raw_u, OFFSET_SERVER_NEXT, old_head)
            reader.write_heap(c_addr, bytes(raw_u))
        struct.pack_into("<Q", pgame_raw, OFFSET_PGAME_ITEMS + b_idx * 8, c_addr)
        prev_charm_addr = c_addr
    reader.write_heap(pgame_addr, bytes(pgame_raw))

    # Point `pInventory.pFirstItem` to the head of the 90-charm chain
    inv_buf = bytearray(0x48)
    struct.pack_into("<I", inv_buf, 0x00, INVENTORY_MAGIC_SIGNATURE)
    struct.pack_into("<Q", inv_buf, 0x08, player_addr)
    struct.pack_into("<Q", inv_buf, 0x18, prev_charm_addr)
    reader.write_heap(pinv_addr, bytes(inv_buf))

    legacy_poller = CachedAmmoPoller()
    fast_poller = CachedAmmoPoller()

    # Legacy A/B unbuffered full scan walks & double-decodes all 90 charms' StatList trees (>2,000 RPMs)
    snap_legacy = legacy_poller.poll(reader, fast_cache_enabled=False, now_monotonic=10.0)
    legacy_rpm = legacy_poller.perf.snapshot().total_rpm_calls
    assert legacy_rpm > 1800

    # v1.3.3 single-pass `txtFileNo`-filtered scan returns the exact same result while skipping all 90 charms' StatLists!
    snap_fast0 = fast_poller.poll(reader, fast_cache_enabled=True, now_monotonic=10.0)
    assert snap_fast0 == snap_legacy

    # Trigger `ttl_positive_refresh` at +3.1s and measure exact RPM delta for that TTL miss
    rpm_before_ttl = fast_poller.perf.snapshot().total_rpm_calls
    snap_fast_ttl = fast_poller.poll(reader, fast_cache_enabled=True, now_monotonic=10.0 + POSITIVE_CACHE_TTL_SEC + 0.1)
    ttl_miss_rpm = fast_poller.perf.snapshot().total_rpm_calls - rpm_before_ttl

    assert snap_fast_ttl == snap_legacy
    # Only 1 UnitAny read per world item + ItemData/StatList on the 2 bow/arrow items (~240 RPMs vs >1,800 RPMs!)
    assert ttl_miss_rpm < 320
    assert ttl_miss_rpm < legacy_rpm * 0.20


def test_slow_poll_over_100ms_logger_and_sliding_window_vs_lifetime_max(caplog) -> None:
    """Verify `> threshold` `[AmmoSlowPoll]` diagnostic log and `lifetime_max` vs `recent(window=N/W)` separation."""
    import logging
    import time as _time

    ctx = _build_populated_act_world(pid=9603, clutter_items=25)
    base_reader = ctx["reader"]
    assert isinstance(base_reader, FakeProcessMemoryReader)

    class _SlowOnceReader:
        def __init__(self, inner: FakeProcessMemoryReader) -> None:
            self._inner = inner
            self.inject_sleep_sec: float = 0.0

        @property
        def pid(self) -> int:
            return self._inner.pid

        @property
        def base_address(self) -> int:
            return self._inner.base_address

        @property
        def image_size(self) -> int:
            return self._inner.image_size

        @property
        def exe_path(self) -> str:
            return self._inner.exe_path

        def read_bytes(self, address: int, size: int) -> bytes | None:
            if self.inject_sleep_sec > 0.0:
                delay = self.inject_sleep_sec
                self.inject_sleep_sec = 0.0
                _time.sleep(delay)
            return self._inner.read_bytes(address, size)

        def read_module_image(self) -> tuple[bytes, int]:
            return self._inner.read_module_image()

        def close(self) -> None:
            self._inner.close()

    slow_reader = _SlowOnceReader(base_reader)
    # Use a 16-sample rolling window and 25ms slow-poll threshold so the test runs in <0.1s deterministically
    poller = CachedAmmoPoller(window_size=16, slow_poll_threshold_ms=25.0)

    caplog.set_level(logging.WARNING, logger="src.memory_probe")
    slow_reader.inject_sleep_sec = 0.035  # 35ms >= 25ms threshold on cold_start

    t = 1000.0
    s0 = poller.poll(slow_reader, now_monotonic=t)
    assert s0.should_show is True

    # 1. Verify `[AmmoSlowPoll]` recorded path, reason, RPM breakdown, and stage timings
    slow_logs = [rec.message for rec in caplog.records if "[AmmoSlowPoll]" in rec.message]
    assert len(slow_logs) == 1
    for expected_piece in ("path=cold_aob->full_scan", "reason=cold_start", "rpm=", "stages_ms="):
        assert expected_piece in slow_logs[0]

    snap_initial = poller.perf.snapshot()
    assert snap_initial.slow_polls_over_100ms == 1
    assert snap_initial.lifetime_max_ms >= 25.0
    initial_max_rpm = snap_initial.lifetime_max_rpm
    assert initial_max_rpm > 30

    # 2. Run 18 fast cache hits (<1ms, 13 RPMs) so the slow cold_start rolls completely out of `window_size=16`
    for step in range(18):
        t += 0.1
        poller.poll(slow_reader, now_monotonic=t)

    snap_after = poller.perf.snapshot()
    assert snap_after.total_polls == 19
    assert snap_after.recent_window_size == 16
    assert snap_after.recent_samples == 16
    # Lifetime high-water marks remain intact...
    assert snap_after.lifetime_max_ms >= 25.0
    assert snap_after.lifetime_max_rpm == initial_max_rpm
    assert snap_after.slow_polls_over_100ms == 1
    # ...while recent 16-poll sliding window reflects ONLY recent fast hits!
    assert snap_after.recent_max_ms < 20.0
    assert snap_after.recent_max_rpm <= 16


def test_clownradar_started_before_d2r_unpacking_self_heals_valkyrie_and_pgame() -> None:
    """Reproduce starting ClownRadar BEFORE D2R.exe (early `.text` unpacking has `client-unit-hash` but not `server-pgame` yet)."""
    from src.memory_probe import (
        OFFSET_PGAME_MONSTERS,
        TXT_VALKYRIE,
        UNIT_MONSTER,
        _INGAME_RESCAN_COUNTS,
        _LAST_UNVERIFIED_SCAN_AT,
        _VERIFIED_LIVE_PGAME_KEYS,
        extract_valkyrie_snapshot_from_reader,
    )
    from tests.test_memory_probe import _build_minimal_pe_header

    _PATTERN_CACHE.clear()
    _VERIFIED_LIVE_PGAME_KEYS.clear()
    _LAST_UNVERIFIED_SCAN_AT.clear()
    _INGAME_RESCAN_COUNTS.clear()

    reader = FakeProcessMemoryReader(base_address=0x140000000, image_size=0x20000)
    reader._pid = 9701
    _build_minimal_pe_header(reader.image)

    # Phase 1 (`t = 0.2s` of D2R.exe launch): ONLY `client-unit-hash-v3-r14` is decrypted in `.text`!
    # `server-pgame-v1-strict` at RVA 0x1500 is still encrypted (`0xCC` bytes)!
    client_tbl_rva = 0xC000
    c_instr_rva = 0x1200
    reader.image[c_instr_rva : c_instr_rva + 7] = bytes.fromhex("48 03 C7 49 8B 8C C6")
    struct.pack_into("<i", reader.image, c_instr_rva + 7, client_tbl_rva)
    reader.image[0x1500 : 0x1500 + 24] = b"\xCC" * 24

    poller = CachedAmmoPoller()
    # Early 500ms poll attaches while D2R is still unpacking `.text` (`ppgame_ptr == 0`, `c_tbl != 0`)
    early_snap = poller.poll(reader, now_monotonic=10.0)
    assert early_snap.in_game is False
    assert _PATTERN_CACHE[(reader.pid, reader.base_address)][2] == 0

    # Phase 2 (`t = 2.0s`): D2R finishes unpacking `server-pgame-v1-strict`, player enters single-player map
    # and summons a Valkyrie (`UnitID=77`, HP 3500/3500, Rare War Pike)!
    ppgame_rva = 0xA200
    instr_rva = 0x1500
    rel_disp = ppgame_rva - (instr_rva + 7)
    reader.image[instr_rva : instr_rva + 3] = bytes.fromhex("48 89 05")
    struct.pack_into("<i", reader.image, instr_rva + 3, rel_disp)
    reader.image[instr_rva + 7 : instr_rva + 19] = bytes.fromhex("48 85 C0 0F 84 10 00 00 00 44 8B C7")

    pgame_addr = 0x220000000
    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_addr)

    # Populate active Player + summoned Valkyrie in Server `pGame`
    player_addr = 0x240001000
    p_buf = bytearray(0x170)
    struct.pack_into("<IIII", p_buf, 0x00, UNIT_PLAYER, 0, 1, 1)
    reader.write_heap(player_addr, bytes(p_buf))

    valk_addr = 0x240002000
    valk_sl = 0x240002300
    valk_ent = 0x240002600
    valk_inv = 0x240002900
    pike_addr = 0x240010000
    reader.write_heap(valk_ent, struct.pack("<HHi", 0, 6, 3500 << 8) + struct.pack("<HHi", 0, 7, 3500 << 8))
    vsl_buf = bytearray(0x120)
    struct.pack_into("<II", vsl_buf, 0x08, UNIT_MONSTER, 77)
    struct.pack_into("<I", vsl_buf, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", vsl_buf, OFFSET_STATLIST_BASE_ARR, valk_ent, 2, 4)
    reader.write_heap(valk_sl, bytes(vsl_buf))

    _write_24b_item(
        reader,
        pike_addr,
        501,
        252,
        6,
        0,
        4,
        0xFF,
        valk_inv,
        0,
        base_stats=[(0, 23, 33), (0, 24, 178)],
        affix_stats=[(0, 17, 195), (0, 18, 195)],
    )
    vinv_buf = bytearray(0x48)
    struct.pack_into("<I", vinv_buf, 0x00, INVENTORY_MAGIC_SIGNATURE)
    struct.pack_into("<Q", vinv_buf, 0x08, valk_addr)
    struct.pack_into("<Q", vinv_buf, 0x18, pike_addr)
    reader.write_heap(valk_inv, bytes(vinv_buf))

    v_buf = bytearray(0x170)
    struct.pack_into("<IIII", v_buf, 0x00, UNIT_MONSTER, TXT_VALKYRIE, 77, 2)
    struct.pack_into("<Q", v_buf, OFFSET_UNIT_STATS, valk_sl)
    struct.pack_into("<Q", v_buf, 0x90, valk_inv)
    reader.write_heap(valk_addr, bytes(v_buf))

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (77 & 0x7F) * 8, valk_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (501 & 0x7F) * 8, pike_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    # Pressing `F10` MUST self-heal the poisoned `ppgame_ptr == 0` cache entry and find Valkyrie #77!
    v_snap = extract_valkyrie_snapshot_from_reader(reader)
    assert v_snap.attached is True
    assert v_snap.in_game is True
    assert v_snap.found is True
    assert v_snap.unit_id == 77
    assert len(v_snap.items) == 1
    assert _PATTERN_CACHE[(reader.pid, reader.base_address)][2] == reader.base_address + ppgame_rva


