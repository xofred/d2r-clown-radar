"""Unit & integration tests for Warlock `Bind Demon` inspection, net fire resist stripping, and F10 class dispatch."""

from __future__ import annotations

import os
from pathlib import Path
import struct

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.config_manager import ConfigManager
from src.d2r_monster_dict import (
    MONSTER_BLOCK_INFO,
    MONSTER_SPECIES_I18N,
    STATE_BIND_DEMON_UNDERLING,
    STATE_RESIST_FIRE,
    STATE_VIGOR,
    SUPERUNIQUE_NAMES_I18N,
    TXT_WARLOCK_DEFILER,
    TXT_WARLOCK_GOATMAN,
    TXT_WARLOCK_TAINTED,
)
from src.memory_probe import (
    CLASS_ID_AMAZON,
    CLASS_ID_WARLOCK,
    OFFSET_PGAME_ITEMS,
    OFFSET_PGAME_MONSTERS,
    OFFSET_PGAME_PLAYERS,
    OFFSET_STATLIST_BASE_ARR,
    OFFSET_STATLIST_FULL_ARR,
    OFFSET_STATLIST_MYSTATS,
    OFFSET_UNIT_DATA,
    OFFSET_UNIT_SKILLS,
    OFFSET_UNIT_STATS,
    TXT_VALKYRIE,
    UNIT_MONSTER,
    UNIT_PLAYER,
    extract_bound_demon_snapshot_from_reader,
    extract_companion_gossip_from_reader,
    run_memory_probe_with_reader,
)
from src.tray_app import ClownRadarController
from src.warlock_demon_gossip import format_bound_demon_gossip_card
from tests.test_memory_probe import FakeProcessMemoryReader
from tests.test_phase2b_hud_and_valkyrie import _setup_pgame_reader, _write_24b_item


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _write_state_node(
    reader: FakeProcessMemoryReader,
    node_addr: int,
    entries_addr: int,
    *,
    target_unit_addr: int,
    parent_sl_addr: int,
    owner_type: int,
    owner_id: int,
    state_id: int,
    stats: list[tuple[int, int, int]],
    state_offset: int = 0x14,
    next_my_stats: int = 0,
    foreign_caster_next: int = 0,
) -> None:
    """Write a `0x80`-byte `D2StatListStrc` child buff/state node."""
    buf = bytearray(0x80)
    struct.pack_into("<Q", buf, 0x00, target_unit_addr)
    struct.pack_into("<II", buf, 0x08, owner_type, owner_id)
    struct.pack_into("<I", buf, state_offset, state_id)
    struct.pack_into("<I", buf, 0x1C, 0x20)  # state list flags (non-extended)
    if stats:
        raw_s = b"".join(struct.pack("<HHi", lay, sid, val) for lay, sid, val in stats)
        reader.write_heap(entries_addr, raw_s)
        struct.pack_into("<QQQ", buf, OFFSET_STATLIST_BASE_ARR, entries_addr, len(stats), len(stats))
    if next_my_stats:
        struct.pack_into("<Q", buf, 0x50, next_my_stats)
    if parent_sl_addr:
        struct.pack_into("<Q", buf, 0x68, parent_sl_addr)
    if foreign_caster_next:
        # Caster-side aura link (+0x78) pointing to ANOTHER actor's state node — must NEVER bleed!
        struct.pack_into("<Q", buf, 0x78, foreign_caster_next)
    reader.write_heap(node_addr, bytes(buf))


def _write_skill_chain(
    reader: FakeProcessMemoryReader,
    sk_list_addr: int,
    skills_txt_base: int,
    skill_specs: list[tuple[int, int]],
    *,
    level_offset: int = 0x28,
) -> None:
    """Write `D2SkillListStrc` -> linked `D2SkillStrc` nodes pointing into a contiguous `D2SkillsTxt` table."""
    first_node_addr = sk_list_addr + 0x100
    for idx, (sk_id, slvl) in enumerate(skill_specs):
        txt_addr = skills_txt_base + sk_id * 0x200
        txt_buf = bytearray(0x10)
        struct.pack_into("<I", txt_buf, 0x00, sk_id)
        reader.write_heap(txt_addr, bytes(txt_buf))

        node_addr = first_node_addr + idx * 0x80
        nxt_addr = (first_node_addr + (idx + 1) * 0x80) if (idx + 1) < len(skill_specs) else 0
        sk_buf = bytearray(0x48)
        struct.pack_into("<QQ", sk_buf, 0x00, txt_addr, nxt_addr)
        struct.pack_into("<I", sk_buf, level_offset, slvl)
        reader.write_heap(node_addr, bytes(sk_buf))

    list_buf = bytearray(0x28)
    struct.pack_into("<Q", list_buf, 0x00, first_node_addr if skill_specs else 0)
    reader.write_heap(sk_list_addr, bytes(list_buf))


def _write_actor_unit(
    reader: FakeProcessMemoryReader,
    unit_addr: int,
    *,
    unit_type: int,
    txt_no: int,
    unit_id: int,
    mode: int,
    unit_data_addr: int = 0,
    statlist_addr: int = 0,
    skills_addr: int = 0,
    inv_addr: int = 0,
    server_next: int = 0,
    skills_offset_on_unit: int = OFFSET_UNIT_SKILLS,
) -> None:
    u_buf = bytearray(0x170)
    struct.pack_into("<IIII", u_buf, 0x00, unit_type, txt_no, unit_id, mode)
    if unit_data_addr:
        struct.pack_into("<Q", u_buf, OFFSET_UNIT_DATA, unit_data_addr)
    if statlist_addr:
        struct.pack_into("<Q", u_buf, OFFSET_UNIT_STATS, statlist_addr)
    if inv_addr:
        struct.pack_into("<Q", u_buf, 0x90, inv_addr)
    if skills_addr:
        struct.pack_into("<Q", u_buf, skills_offset_on_unit, skills_addr)
    if server_next:
        struct.pack_into("<Q", u_buf, 0x158, server_next)
    reader.write_heap(unit_addr, bytes(u_buf))


def test_official_casc_dictionary_integrity() -> None:
    assert len(MONSTER_SPECIES_I18N) == 751
    assert MONSTER_SPECIES_I18N[43] == ("黑暗猎手", "黑暗獵人", "Dark Hunter")
    assert MONSTER_SPECIES_I18N[742][2] == "Goatman"
    assert MONSTER_SPECIES_I18N[743] == ("污染魔", "魔汙怪", "Tainted")
    assert MONSTER_SPECIES_I18N[744] == ("污秽者", "褻瀆者", "Defiler")
    assert SUPERUNIQUE_NAMES_I18N[3] == ("拉卡尼休", "拉卡尼休", "Rakanishu")
    # Dark Hunter (43) can block with shield (12%), whereas Venom Lord (360) cannot block despite ToBlock=32 in monstats!
    assert MONSTER_BLOCK_INFO[43] == (12, 12, 12, 1)
    assert 360 not in MONSTER_BLOCK_INFO


def test_warlock_bound_demon_dark_hunter_strips_tainted_fire_aura_and_renders_trilingual(tmp_path: Path) -> None:
    """Acceptance benchmark: Lv.97 Warlock `WinnieOff` + TZ Lv.96 Cursed/Vigor Dark Hunter + Lv.35 Tainted (+66% Fire Res)."""
    reader, pgame_addr = _setup_pgame_reader(pid=9401)
    skills_txt_base = 0x280000000

    # 1. Warlock Player (`class_id == 7`, UnitID=1, `WinnieOff`) with Vigor (+41% FRW, +425% Stamina) & Tainted (+66% Fire)
    player_addr = 0x250001000
    pdata_addr = 0x250001300
    psl_addr = 0x250001600
    reader.write_heap(pdata_addr, b"WinnieOff\x00" + b"\x00" * 22)

    p_fire_node = 0x250002000
    p_vigor_node = 0x250002200
    _write_state_node(
        reader,
        p_fire_node,
        0x250002400,
        target_unit_addr=player_addr,
        parent_sl_addr=psl_addr,
        owner_type=UNIT_MONSTER,
        owner_id=50,  # Tainted
        state_id=STATE_RESIST_FIRE,
        stats=[(0, 39, 66), (0, 999 & 0x1FF, 0)],  # Also verify zero-val ignored; +66% Fire Res on player
    )
    _write_state_node(
        reader,
        p_vigor_node,
        0x250002600,
        target_unit_addr=player_addr,
        parent_sl_addr=psl_addr,
        owner_type=UNIT_MONSTER,
        owner_id=66,  # Bound Demon
        state_id=STATE_VIGOR,
        stats=[(0, 67, 41), (0, 162, 425), (0, 28, 425)],
        next_my_stats=p_fire_node,
    )
    psl_buf = bytearray(0x110)
    struct.pack_into("<Q", psl_buf, 0x00, player_addr)
    struct.pack_into("<II", psl_buf, 0x08, UNIT_PLAYER, 1)
    struct.pack_into("<I", psl_buf, 0x1C, 0x80000000)
    p_base_ent = 0x250002800
    reader.write_heap(p_base_ent, struct.pack("<HHi", 0, 6, 1664 << 8) + struct.pack("<HHi", 0, 12, 97))
    struct.pack_into("<QQQ", psl_buf, OFFSET_STATLIST_BASE_ARR, p_base_ent, 2, 4)
    struct.pack_into("<Q", psl_buf, OFFSET_STATLIST_MYSTATS, p_vigor_node)
    reader.write_heap(psl_addr, bytes(psl_buf))

    _write_actor_unit(
        reader,
        player_addr,
        unit_type=UNIT_PLAYER,
        txt_no=CLASS_ID_WARLOCK,
        unit_id=1,
        mode=1,
        unit_data_addr=pdata_addr,
        statlist_addr=psl_addr,
    )

    # 2. Noise monsters in the exact same map that MUST be excluded:
    #    - Act 1 Rogue Merc (`txt=271`, UnitID=10)
    #    - Fixed Warlock summons: Goatman (`742`, id=49), Tainted (`743`, id=50), Defiler (`744`, id=51)
    #    - Wild Hostile Dark Hunter (`txt=43`, id=80) with Cursed+ExtraStrong, NO bind state!
    #    - Dead previously bound demon (`txt=360`, id=40, mode=12)
    merc_addr = 0x250010000
    goat_addr = 0x250011000
    tainted_addr = 0x250012000
    defiler_addr = 0x250013000
    wild_dh_addr = 0x250014000
    dead_bd_addr = 0x250015000

    for idx, (addr, txt_id, uid, mode) in enumerate(
        [
            (merc_addr, 271, 10, 2),
            (goat_addr, TXT_WARLOCK_GOATMAN, 49, 2),
            (tainted_addr, TXT_WARLOCK_TAINTED, 50, 2),
            (defiler_addr, TXT_WARLOCK_DEFILER, 51, 2),
            (dead_bd_addr, 360, 40, 12),
        ]
    ):
        sl_a = addr + 0x300
        ent_a = addr + 0x500
        reader.write_heap(ent_a, struct.pack("<HHi", 0, 6, 7235 << 8) + struct.pack("<HHi", 0, 7, 7235 << 8))
        sl_b = bytearray(0x110)
        struct.pack_into("<II", sl_b, 0x08, UNIT_MONSTER, uid)
        struct.pack_into("<I", sl_b, 0x1C, 0x80000000)
        struct.pack_into("<QQQ", sl_b, OFFSET_STATLIST_BASE_ARR, ent_a, 2, 2)
        reader.write_heap(sl_a, bytes(sl_b))
        _write_actor_unit(
            reader,
            addr,
            unit_type=UNIT_MONSTER,
            txt_no=txt_id,
            unit_id=uid,
            mode=mode,
            statlist_addr=sl_a,
        )

    # Wild Hostile Dark Hunter (same species `txt=43` as our bound pet, alive with HP 9000, NO bind state!)
    wild_sl = wild_dh_addr + 0x300
    wild_ent = wild_dh_addr + 0x500
    wild_md = wild_dh_addr + 0x700
    reader.write_heap(
        wild_ent,
        b"".join(
            struct.pack("<HHi", 0, sid, val)
            for sid, val in ((6, 9000 << 8), (7, 9000 << 8), (12, 96), (39, 33), (43, 100))
        ),
    )
    wsl_b = bytearray(0x110)
    struct.pack_into("<II", wsl_b, 0x08, UNIT_MONSTER, 80)
    struct.pack_into("<I", wsl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", wsl_b, OFFSET_STATLIST_FULL_ARR, wild_ent, 5, 8)
    reader.write_heap(wild_sl, bytes(wsl_b))
    wmd_b = bytearray(0x40)
    wmd_b[0x1A] = 0x08
    wmd_b[0x20:0x23] = bytes([5, 7, 0])
    reader.write_heap(wild_md, bytes(wmd_b))
    _write_actor_unit(
        reader,
        wild_dh_addr,
        unit_type=UNIT_MONSTER,
        txt_no=43,
        unit_id=80,
        mode=2,
        unit_data_addr=wild_md,
        statlist_addr=wild_sl,
    )

    # 3. Active Bound Demon: Shielded Dark Hunter (`txt=43`, UnitID=66, TZ mlvl=96)
    bd_addr = 0x250020000
    bd_md = 0x250020300
    bd_sl = 0x250020600
    bd_sk = 0x250022000

    # MonsterData: bComponent[0..6] non-zero, bComponent[7] = 2 (buckler shield!), Unique boss (0x08),
    # Enchants = [7=Cursed, 18=Cold Enchanted, 5=Extra Strong, 6=Extra Fast, 27=Spectral Hit, 30=Aura Enchanted]
    md_buf = bytearray(0x40)
    md_buf[0x08:0x10] = bytes([1, 2, 1, 1, 1, 2, 0, 2])  # index 7 == 2 (holding shield!)
    md_buf[0x1A] = 0x08
    md_buf[0x20:0x29] = bytes([7, 18, 5, 6, 27, 30, 0, 0, 0])
    reader.write_heap(bd_md, bytes(md_buf))

    # Child state nodes on Bound Demon:
    # - `bind_demon_underling` (State 227) cast by Warlock Player (0, 1)
    # - `resistfire` (State 3) cast by Tainted (1, 50) granting `+66%` Fire Resist (with foreign_caster_next -> p_fire_node!)
    # - `stamina` / Vigor (State 41) self-aura
    bd_node_bind = 0x250021000
    bd_node_fire = 0x250021200
    bd_node_vigor = 0x250021400
    _write_state_node(
        reader,
        bd_node_bind,
        0x250021600,
        target_unit_addr=bd_addr,
        parent_sl_addr=bd_sl,
        owner_type=UNIT_PLAYER,
        owner_id=1,
        state_id=STATE_BIND_DEMON_UNDERLING,
        stats=[(0, 68, 25), (0, 25, 185), (0, 36, 12), (0, 349, 63)],
    )
    _write_state_node(
        reader,
        bd_node_fire,
        0x250021800,
        target_unit_addr=bd_addr,
        parent_sl_addr=bd_sl,
        owner_type=UNIT_MONSTER,
        owner_id=50,
        state_id=STATE_RESIST_FIRE,
        stats=[(0, 39, 66)],
        next_my_stats=bd_node_bind,
        foreign_caster_next=p_fire_node,  # Caster link to player's node — must NOT double-count to +132%!
    )
    _write_state_node(
        reader,
        bd_node_vigor,
        0x250021A00,
        target_unit_addr=bd_addr,
        parent_sl_addr=bd_sl,
        owner_type=UNIT_MONSTER,
        owner_id=66,
        state_id=STATE_VIGOR,
        stats=[(0, 67, 41), (0, 162, 425)],
        next_my_stats=bd_node_fire,
    )

    bd_base_ent = 0x250020900
    bd_full_ent = 0x250020C00
    reader.write_heap(
        bd_base_ent,
        b"".join(
            struct.pack("<HHi", 0, sid, val)
            for sid, val in ((6, 13200 << 8), (7, 13200 << 8), (12, 96), (39, 33), (41, 33), (43, 100), (45, 20))
        ),
    )
    # FullStats includes Blood Oath (+63% elem res, +12% DR) AND Tainted's +66% Fire Res (33+63+66 = 162% raw -> 96% net!)
    reader.write_heap(
        bd_full_ent,
        b"".join(
            struct.pack("<HHi", 0, sid, val)
            for sid, val in (
                (6, 13200 << 8),
                (7, 13200 << 8),
                (12, 96),
                (25, 185),
                (31, 2415),
                (36, 32),   # 20 innate + 12 Blood Oath
                (37, 20),
                (39, 162),  # 96 net + 66 Tainted aura!
                (41, 96),
                (43, 238),  # 100 innate + 75 Cold Enchanted + 63 Blood Oath -> Cold Immune!
                (45, 83),
                (67, 41),
                (68, 25),
                (349, 63),
            )
        ),
    )
    bd_sl_buf = bytearray(0x110)
    struct.pack_into("<Q", bd_sl_buf, 0x00, bd_addr)
    struct.pack_into("<II", bd_sl_buf, 0x08, UNIT_MONSTER, 66)
    struct.pack_into("<I", bd_sl_buf, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", bd_sl_buf, OFFSET_STATLIST_BASE_ARR, bd_base_ent, 7, 8)
    struct.pack_into("<QQQ", bd_sl_buf, OFFSET_STATLIST_FULL_ARR, bd_full_ent, 14, 16)
    struct.pack_into("<Q", bd_sl_buf, OFFSET_STATLIST_MYSTATS, bd_node_vigor)
    reader.write_heap(bd_sl, bytes(bd_sl_buf))

    # Skill chain on Bound Demon: Attack (0, Lv.1) -> Vigor (115, Lv.16)
    _write_skill_chain(reader, bd_sk, skills_txt_base, [(0, 1), (115, 16)])

    _write_actor_unit(
        reader,
        bd_addr,
        unit_type=UNIT_MONSTER,
        txt_no=43,
        unit_id=66,
        mode=2,
        unit_data_addr=bd_md,
        statlist_addr=bd_sl,
        skills_addr=bd_sk,
    )

    # Wire all units into Server pGame hash buckets
    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    for uid, addr in (
        (10, merc_addr),
        (40, dead_bd_addr),
        (49, goat_addr),
        (50, tainted_addr),
        (51, defiler_addr),
        (66, bd_addr),
        (80, wild_dh_addr),
    ):
        struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (uid & 0x7F) * 8, addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    # --- Verify Memory Extraction ---
    snap = extract_bound_demon_snapshot_from_reader(reader)
    assert snap.found is True
    assert snap.unit_id == 66
    assert snap.txt_file_no == 43
    assert snap.has_bind_state is True
    assert snap.level == 96
    assert snap.hp == 13200
    assert snap.max_hp == 13200
    assert snap.defense == 2415
    assert snap.damage_percent == 185
    assert snap.block_pct == 12
    assert snap.block_source == "shield"

    # Net Fire Resist MUST be 96% (162% raw - 66% Tainted Resist Fire, NOT 162% and NOT double-subtracted to 30%!)
    assert snap.res_fire_raw == 162
    assert snap.tainted_fire_res_stripped == 66
    assert snap.res_fire == 96
    assert snap.res_physical == 32
    assert snap.res_magic == 20
    assert snap.res_light == 96
    assert snap.res_cold == 238
    assert snap.res_poison == 83

    assert snap.enchants == [7, 18, 5, 6, 27, 30]
    assert len(snap.auras) == 1
    assert snap.auras[0].skill_id == 115
    assert snap.auras[0].skill_level == 16
    assert snap.auras[0].live_effect_stats[67] == 41
    assert snap.auras[0].live_effect_stats[162] == 425

    # --- Verify Tri-Language Card Formatting ---
    view_cn = format_bound_demon_gossip_card(snap, lang="zh-CN")
    assert view_cn.has_jackpot is True
    assert "黑暗猎手 (Dark Hunter)" in view_cn.title
    assert "🔥TZ Lv.96" in view_cn.title
    assert "13,200 / 13,200" in view_cn.html_body
    assert "3.2+封顶" in view_cn.html_body
    assert "2,415" in view_cn.html_body
    assert "12% (持盾生效)" in view_cn.html_body
    assert "96%" in view_cn.html_body
    assert "剥离魔污怪临时光环 (+66%，叠光环后 162%)" in view_cn.html_body
    assert "238%" in view_cn.html_body and ">免<" in view_cn.html_body
    assert "诅咒(5%破免)" in view_cn.html_body
    assert "活力 (Vigor)" in view_cn.html_body and "Lv.16" in view_cn.html_body
    assert "+41% 高跑" in view_cn.html_body and "+425% 耐力上限" in view_cn.html_body

    view_tw = format_bound_demon_gossip_card(snap, lang="zh-TW")
    assert "黑暗獵人 (Dark Hunter)" in view_tw.title
    assert "施加詛咒(5%破免)" in view_tw.html_body
    assert "灌能打擊" in view_tw.html_body
    assert "靈氣強化" in view_tw.html_body
    assert "剝離魔汙怪臨時靈氣 (+66%，疊靈氣後 162%)" in view_tw.html_body

    view_en = format_bound_demon_gossip_card(snap, lang="en")
    assert "Dark Hunter" in view_en.title
    assert "Cursed (5% Amp)" in view_en.html_body
    assert "Vigor Lv.16" in view_en.html_body
    assert "Net Fire Res strips Tainted aura (+66%; 162% w/ aura)" in view_en.html_body

    # --- Verify Diagnostic `memory_probe.log` Target C Output ---
    log_file = tmp_path / "memory_probe.log"
    summary = run_memory_probe_with_reader(reader, log_file, file_version="3.4.29496.0")
    assert summary.bound_demon_found is True
    log_txt = log_file.read_text(encoding="utf-8")
    assert "★ 命中绑定恶魔: 【黑暗猎手 (Dark Hunter)】" in log_txt
    assert "剥离魔污怪光环=66%" in log_txt


def test_superunique_mon_holy_freeze_shifted_offsets_and_block_edge_cases() -> None:
    """Verify SuperUnique name, D2R 3.x `MonHolyFreeze (365)`, `+0x10` state offset, `+0xA8` pSkills fallback, and shield/no-shield block."""
    reader, pgame_addr = _setup_pgame_reader(pid=9402)
    skills_txt_base = 0x290000000

    player_addr = 0x260001000
    _write_actor_unit(reader, player_addr, unit_type=UNIT_PLAYER, txt_no=CLASS_ID_WARLOCK, unit_id=1, mode=1)

    # Case A: SuperUnique Rakanishu (`wUniqueNo=3`, `fTypeFlags=0x02`, `txt=20` Carver) WITHOUT shield (`bComponent[7]==0`)
    # and with `MonHolyFreeze (Skill 365)` at `Lv.14` stored at shifted `UnitAny + 0xA8`, `dwSkillLevel @ +0x30`, `dwStateNo @ +0x10`!
    bd_addr = 0x260010000
    bd_md = 0x260010300
    bd_sl = 0x260010600
    bd_sk = 0x260011000

    md_buf = bytearray(0x40)
    md_buf[0x08:0x10] = bytes([1, 1, 1, 1, 1, 1, 0, 0])  # Body components present, shield_comp == 0 (unshielded!)
    md_buf[0x1A] = 0x02  # MONTYPE_SUPERUNIQUE
    md_buf[0x20:0x25] = bytes([17, 5, 6, 27, 30])
    struct.pack_into("<H", md_buf, 0x2A, 3)  # wUniqueNo = 3 (Rakanishu)
    reader.write_heap(bd_md, bytes(md_buf))

    bind_node = 0x260010900
    _write_state_node(
        reader,
        bind_node,
        0x260010B00,
        target_unit_addr=bd_addr,
        parent_sl_addr=bd_sl,
        owner_type=UNIT_PLAYER,
        owner_id=1,
        state_id=STATE_BIND_DEMON_UNDERLING,
        stats=[(0, 25, 140)],
        state_offset=0x10,  # Test `+0x10` dwStateNo layout!
    )
    full_ent = 0x260010D00
    reader.write_heap(
        full_ent,
        b"".join(
            struct.pack("<HHi", 0, sid, val)
            for sid, val in ((6, 9800 << 8), (7, 11200 << 8), (12, 88), (31, 1840), (39, 75), (41, 115))
        ),
    )
    sl_buf = bytearray(0x110)
    struct.pack_into("<II", sl_buf, 0x08, UNIT_MONSTER, 77)
    struct.pack_into("<I", sl_buf, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", sl_buf, OFFSET_STATLIST_FULL_ARR, full_ent, 6, 8)
    struct.pack_into("<Q", sl_buf, OFFSET_STATLIST_MYSTATS, bind_node)
    reader.write_heap(bd_sl, bytes(sl_buf))

    _write_skill_chain(reader, bd_sk, skills_txt_base, [(0, 1), (365, 14)], level_offset=0x30)
    _write_actor_unit(
        reader,
        bd_addr,
        unit_type=UNIT_MONSTER,
        txt_no=20,  # Carver (static ToBlock=16 when holding shield)
        unit_id=77,
        mode=2,
        unit_data_addr=bd_md,
        statlist_addr=bd_sl,
        skills_addr=bd_sk,
        skills_offset_on_unit=0xA8,  # Self-probed fallback offset!
    )

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (77 & 0x7F) * 8, bd_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    snap = extract_bound_demon_snapshot_from_reader(reader)
    assert snap.found is True
    assert snap.superunique_id == 3
    assert snap.block_pct == 0
    assert snap.block_source == "no_shield"
    assert snap.static_shield_block_pct == 16
    assert len(snap.auras) == 1
    assert snap.auras[0].skill_id == 365
    assert snap.auras[0].skill_level == 14

    card = format_bound_demon_gossip_card(snap, lang="zh-CN")
    assert "拉卡尼休" in card.title
    assert "无盾个体/持盾种16%" in card.html_body
    assert "神圣冰冻 (Holy Freeze) Lv.14" in card.html_body
    assert "全场敌军减速 -51%" in card.html_body

    # Case B: Venom Lord (`txt=360`) has `ToBlock=32` in monstats.txt but cannot block -> MUST report 0% (`none`), never 32%!
    _write_actor_unit(
        reader,
        bd_addr,
        unit_type=UNIT_MONSTER,
        txt_no=360,
        unit_id=77,
        mode=2,
        unit_data_addr=bd_md,
        statlist_addr=bd_sl,
        skills_addr=bd_sk,
        skills_offset_on_unit=0xA8,
    )
    snap_venom = extract_bound_demon_snapshot_from_reader(reader)
    assert snap_venom.block_pct == 0
    assert snap_venom.block_source == "none"


def test_f10_class_dispatch_and_controller_overlay_routing(tmp_path: Path) -> None:
    """Verify F10 routes Amazon -> Valkyrie, Warlock -> Bound Demon (or clean empty prompt), Sorceress -> Unsupported/Peace Valk."""
    app = _ensure_qapp()
    reader, pgame_addr = _setup_pgame_reader(pid=9403)

    player_addr = 0x270001000
    tainted_addr = 0x270002000
    valk_addr = 0x270003000
    valk_inv = 0x270003400
    valk_sl = 0x270003600
    pike_addr = 0x270004000

    # Prepare fixed summon Tainted (`743`) so we prove Warlock with ONLY fixed summons reports `found=False` cleanly
    t_sl = tainted_addr + 0x200
    t_ent = tainted_addr + 0x300
    reader.write_heap(t_ent, struct.pack("<HHi", 0, 6, 5000 << 8) + struct.pack("<HHi", 0, 7, 5000 << 8))
    tsl_b = bytearray(0x110)
    struct.pack_into("<II", tsl_b, 0x08, UNIT_MONSTER, 50)
    struct.pack_into("<I", tsl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", tsl_b, OFFSET_STATLIST_BASE_ARR, t_ent, 2, 2)
    reader.write_heap(t_sl, bytes(tsl_b))
    _write_actor_unit(reader, tainted_addr, unit_type=UNIT_MONSTER, txt_no=TXT_WARLOCK_TAINTED, unit_id=50, mode=2, statlist_addr=t_sl)

    # 1. Warlock with NO wild bound demon (only Tainted alive) -> `kind == "bound_demon"`, `found is False`
    _write_actor_unit(reader, player_addr, unit_type=UNIT_PLAYER, txt_no=CLASS_ID_WARLOCK, unit_id=1, mode=1)
    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (50 & 0x7F) * 8, tainted_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    res_war_empty = extract_companion_gossip_from_reader(reader)
    assert res_war_empty.kind == "bound_demon"
    assert res_war_empty.bound_demon is not None and res_war_empty.bound_demon.found is False

    # 2. Sorceress (`class_id == 1`) with no Valkyrie -> `kind == "unsupported_class"`
    _write_actor_unit(reader, player_addr, unit_type=UNIT_PLAYER, txt_no=1, unit_id=1, mode=1)
    res_sorc = extract_companion_gossip_from_reader(reader)
    assert res_sorc.kind == "unsupported_class"

    # 3. Amazon (`class_id == 0`) with active Valkyrie -> `kind == "valkyrie"` & 100% intact items!
    _write_24b_item(
        reader,
        pike_addr,
        201,
        252,
        6,
        0,
        4,
        0xFF,
        valk_inv,
        0,
        base_stats=[(0, 23, 33), (0, 24, 178)],
        affix_stats=[(0, 17, 185), (0, 18, 185)],
    )
    vinv_b = bytearray(0x48)
    struct.pack_into("<I", vinv_b, 0x00, 0x01020304)
    struct.pack_into("<Q", vinv_b, 0x08, valk_addr)
    struct.pack_into("<Q", vinv_b, 0x18, pike_addr)
    reader.write_heap(valk_inv, bytes(vinv_b))

    v_ent = valk_sl + 0x180
    reader.write_heap(v_ent, struct.pack("<HHi", 0, 6, 4100 << 8) + struct.pack("<HHi", 0, 7, 4100 << 8))
    vsl_b = bytearray(0x110)
    struct.pack_into("<II", vsl_b, 0x08, UNIT_MONSTER, 36)
    struct.pack_into("<I", vsl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", vsl_b, OFFSET_STATLIST_BASE_ARR, v_ent, 2, 2)
    reader.write_heap(valk_sl, bytes(vsl_b))
    _write_actor_unit(
        reader,
        valk_addr,
        unit_type=UNIT_MONSTER,
        txt_no=TXT_VALKYRIE,
        unit_id=36,
        mode=2,
        statlist_addr=valk_sl,
        inv_addr=valk_inv,
    )
    _write_actor_unit(reader, player_addr, unit_type=UNIT_PLAYER, txt_no=CLASS_ID_AMAZON, unit_id=1, mode=1)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (36 & 0x7F) * 8, valk_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (201 & 0x7F) * 8, pike_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    res_ama = extract_companion_gossip_from_reader(reader)
    assert res_ama.kind == "valkyrie"
    assert res_ama.valkyrie is not None and res_ama.valkyrie.found is True
    assert len(res_ama.valkyrie.items) == 1

    # 4. Verify ClownRadarController UI handling for empty Warlock, active Warlock Bound Demon, and Amazon Valkyrie
    mgr = ConfigManager(base_dir=tmp_path)
    mgr.set_language("zh-CN")
    ctrl = ClownRadarController(app=app, config_mgr=mgr)
    try:
        ctrl._on_valkyrie_ready(res_war_empty)
        assert "暂无已绑定的野外恶魔" in ctrl._overlay._item_name_label.text()

        ctrl._on_valkyrie_ready(res_sorc)
        assert "暂无专属召唤物八卦面板" in ctrl._overlay._item_name_label.text()

        ctrl._on_valkyrie_ready(res_ama)
        assert "女武神" in ctrl._overlay._verdict_badge.text()
        assert "战枪" in ctrl._overlay._bullets_label.text()

        # Emit an active BoundDemonSnapshot -> switches badge to 【🔥 术士绑定恶魔】!
        active_bd = res_war_empty.bound_demon
        assert active_bd is not None
        active_bd.found = True
        active_bd.txt_file_no = 43
        active_bd.level = 96
        active_bd.hp = 13200
        active_bd.max_hp = 13200
        active_bd.enchants = [7, 30]
        ctrl._on_valkyrie_ready(active_bd)
        assert "术士绑定恶魔" in ctrl._overlay._verdict_badge.text()
        assert "黑暗猎手" in ctrl._overlay._item_name_label.text()
    finally:
        ctrl._ammo_poll_timer.stop()
        ctrl._hotkey_listener.stop()
        ctrl._gamepad_listener.stop()
        ctrl._overlay.dismiss_immediately()
        ctrl._ammo_hud.hide()
        ctrl._tray.hide()


def test_mid_unpack_pgame_poisoning_urdar_block_gate_mempool_statlists_and_skilltxt_flags() -> None:
    """Live D2R 3.4.29496.0 regression test reproducing all 4 findings from real-machine `app.log` & `memory_probe.log`:

    1. Early `.text` unpacking (`ClientTable == 0`, `server-pgame-v1-strict` still encrypted, 1 single
       `server-pgame-v3-movtest` match pointing to a non-game DirectX/UI heap block) MUST NOT poison
       `_PATTERN_CACHE` or `_VERIFIED_LIVE_PGAME_KEYS`, and `F10` MUST self-heal even if pre-poisoned!
    2. Caster-owned `D2StatListStrc` nodes where `+0x00` is a `pMemPool` heap pointer (`!= unit_addr`),
       `+0x08/+0x0C` is the caster (`Warlock` / `Tainted`), `+0x68` is a sibling node pointer (`!= actor_sl`),
       and `pParent == actor_sl` sits at `+0x58` MUST still decode `State 227` & strip Tainted's `+66%` Fire Res!
    3. `D2SkillsTxt` records with non-zero flag bits in `+0x02..+0x03` (`w_hi = 0x2820 > 0x00FF`) and
       `UnitAny.pSkills` at `+0x178` MUST decode `MonHolyFreeze (365)` + `slvl` cleanly!
    4. Bound Urdar (`txt=189`) with `Stat ID 20 = 42` in `FullStats` MUST report `0%` block (`none`) because
       Urdar lacks `ShieldBlockOverride` and `mBL & SH`.
    """
    from src.memory_probe import (
        CachedAmmoPoller,
        _INGAME_RESCAN_COUNTS,
        _LAST_UNVERIFIED_SCAN_AT,
        _PATTERN_CACHE,
        _VERIFIED_LIVE_PGAME_KEYS,
    )
    from tests.test_memory_probe import _build_minimal_pe_header

    _PATTERN_CACHE.clear()
    _VERIFIED_LIVE_PGAME_KEYS.clear()
    _LAST_UNVERIFIED_SCAN_AT.clear()
    _INGAME_RESCAN_COUNTS.clear()

    reader = FakeProcessMemoryReader(base_address=0x140000000, image_size=0x30000)
    reader._pid = 10476
    _build_minimal_pe_header(reader.image)

    # Phase 1: D2R.exe mid-unpacking (`ClientTable == 0`, `v1-strict` at 0x1500 still encrypted `0xCC`,
    # while ONE `server-pgame-v3-movtest` at 0x2200 points to a fake DirectX heap object with unit-like bytes!)
    reader.image[0x1500 : 0x1500 + 24] = b"\xCC" * 24
    bogus_ppgame_rva = 0xB100
    bogus_heap_addr = 0x210000000
    bogus_player_like = 0x210010000
    # Plant accidental bytes at `bogus_heap_addr + 0x1A00` that would have scored >= 30 on an unguarded 544-offset sweep!
    reader.write_heap(bogus_player_like, struct.pack("<IIII", UNIT_PLAYER, 0, 1, 1) + b"\x00" * 0x40)
    bogus_block = bytearray(0x4000)
    struct.pack_into("<Q", bogus_block, 0x1A00, bogus_player_like)
    reader.write_heap(bogus_heap_addr, bytes(bogus_block))
    struct.pack_into("<Q", reader.image, bogus_ppgame_rva, bogus_heap_addr)

    fp_instr = 0x2200
    rel_fp = bogus_ppgame_rva - (fp_instr + 7)
    reader.image[fp_instr : fp_instr + 3] = bytes.fromhex("48 89 05")
    struct.pack_into("<i", reader.image, fp_instr + 3, rel_fp)
    reader.image[fp_instr + 7 : fp_instr + 11] = bytes.fromhex("48 85 C0 74")

    poller = CachedAmmoPoller()
    early_poll = poller.poll(reader, now_monotonic=100.0)
    assert early_poll.in_game is False
    # MUST NOT have poisoned `_PATTERN_CACHE` or `_VERIFIED_LIVE_PGAME_KEYS` with `bogus_ppgame_rva`!
    cache_key = (reader.pid, reader.base_address)
    assert cache_key not in _PATTERN_CACHE
    assert cache_key not in _VERIFIED_LIVE_PGAME_KEYS

    # Phase 2: D2R finishes unpacking `server-pgame-v1-strict` at 0x1500 -> `ppgame_rva = 0xA200`
    ppgame_rva = 0xA200
    instr_rva = 0x1500
    rel_disp = ppgame_rva - (instr_rva + 7)
    reader.image[instr_rva : instr_rva + 3] = bytes.fromhex("48 89 05")
    struct.pack_into("<i", reader.image, instr_rva + 3, rel_disp)
    reader.image[instr_rva + 7 : instr_rva + 19] = bytes.fromhex("48 85 C0 0F 84 10 00 00 00 44 8B C7")

    pgame_addr = 0x220000000
    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_addr)

    # Populate Warlock `WinnieOff` + Tainted (`743`, uid=50) + Bound Urdar (`189`, uid=2) in town/field!
    player_addr = 0x250001000
    pdata_addr = 0x250001300
    reader.write_heap(pdata_addr, b"WinnieOff\x00" + b"\x00" * 22)
    _write_actor_unit(
        reader,
        player_addr,
        unit_type=UNIT_PLAYER,
        txt_no=CLASS_ID_WARLOCK,
        unit_id=1,
        mode=5,
        unit_data_addr=pdata_addr,
    )

    tainted_addr = 0x250012000
    t_sl = tainted_addr + 0x300
    t_ent = tainted_addr + 0x500
    reader.write_heap(t_ent, struct.pack("<HHi", 0, 6, 7235 << 8) + struct.pack("<HHi", 0, 7, 7235 << 8))
    tsl_b = bytearray(0x110)
    struct.pack_into("<II", tsl_b, 0x08, UNIT_MONSTER, 50)
    struct.pack_into("<I", tsl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", tsl_b, OFFSET_STATLIST_BASE_ARR, t_ent, 2, 2)
    reader.write_heap(t_sl, bytes(tsl_b))
    _write_actor_unit(reader, tainted_addr, unit_type=UNIT_MONSTER, txt_no=TXT_WARLOCK_TAINTED, unit_id=50, mode=2, statlist_addr=t_sl)

    # Bound Urdar (`txt=189`, uid=2, mlvl=88, HP=17680/17680, Stat#20=42, FireRes=289 raw w/ +66 Tainted -> 223 net!)
    urdar_addr = 0x250020000
    urdar_md = 0x250020300
    urdar_sl = 0x250020600
    urdar_sk = 0x250022000
    mempool_ptr = 0x250099000
    reader.write_heap(mempool_ptr, b"\xAA" * 0x40)

    md_b = bytearray(0x40)
    md_b[0x1A] = 0x08
    md_b[0x20:0x27] = bytes([7, 9, 17, 5, 6, 27, 30])
    reader.write_heap(urdar_md, bytes(md_b))

    # Build child `D2StatListStrc` nodes with `+0x00 = mempool_ptr (!= urdar_addr)`, `pParent @ +0x58 == urdar_sl`,
    # AND `+0x68 = sibling_node_ptr (!= urdar_sl)` — the exact layout that previously failed `matches_target_unit`!
    node_bind = 0x250021000
    node_fire = 0x250021200
    ent_bind = 0x250021500
    ent_fire = 0x250021700

    reader.write_heap(ent_bind, struct.pack("<HHi", 0, 25, 694) + struct.pack("<HHi", 0, 349, 73))
    nb_buf = bytearray(0x80)
    struct.pack_into("<Q", nb_buf, 0x00, mempool_ptr)
    struct.pack_into("<II", nb_buf, 0x08, UNIT_PLAYER, 1)
    struct.pack_into("<I", nb_buf, 0x14, STATE_BIND_DEMON_UNDERLING)
    struct.pack_into("<I", nb_buf, 0x1C, 0x20)
    struct.pack_into("<QQQ", nb_buf, OFFSET_STATLIST_BASE_ARR, ent_bind, 2, 2)
    struct.pack_into("<Q", nb_buf, 0x58, urdar_sl)  # pParent at +0x58!
    reader.write_heap(node_bind, bytes(nb_buf))

    reader.write_heap(ent_fire, struct.pack("<HHi", 0, 39, 66))
    nf_buf = bytearray(0x80)
    struct.pack_into("<Q", nf_buf, 0x00, mempool_ptr)
    struct.pack_into("<II", nf_buf, 0x08, UNIT_MONSTER, 50)
    struct.pack_into("<I", nf_buf, 0x14, STATE_RESIST_FIRE)
    struct.pack_into("<I", nf_buf, 0x1C, 0x20)
    struct.pack_into("<QQQ", nf_buf, OFFSET_STATLIST_BASE_ARR, ent_fire, 1, 1)
    struct.pack_into("<Q", nf_buf, 0x58, urdar_sl)   # pParent at +0x58!
    struct.pack_into("<Q", nf_buf, 0x68, node_bind)  # Sibling link at +0x68!
    reader.write_heap(node_fire, bytes(nf_buf))

    full_ent = 0x250020C00
    reader.write_heap(
        full_ent,
        b"".join(
            struct.pack("<HHi", 0, sid, val)
            for sid, val in (
                (6, 17680 << 8),
                (7, 17680 << 8),
                (12, 88),
                (20, 42),   # Engine-populated ToBlock=42 on Urdar — must be gated to 0% ('none')!
                (25, 694),
                (31, 1590),
                (36, 66),
                (37, 0),
                (39, 289),  # 223 own + 66 Tainted aura -> must strip back to 223!
                (41, 223),
                (43, 148),
                (45, 73),
                (349, 73),
            )
        ),
    )
    usl_b = bytearray(0x110)
    struct.pack_into("<II", usl_b, 0x08, UNIT_MONSTER, 2)
    struct.pack_into("<I", usl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", usl_b, OFFSET_STATLIST_FULL_ARR, full_ent, 13, 16)
    struct.pack_into("<Q", usl_b, OFFSET_STATLIST_MYSTATS, node_fire)
    reader.write_heap(urdar_sl, bytes(usl_b))

    # Build `D2SkillsTxt` entries WITH high flag bits at `+0x02..+0x03` (`0x2820 > 0x00FF`)
    # and store `pSkills` on `UnitAny + 0x178` (beyond old 0x160 read cap!), with `dwSkillLevel` at `+0x38`
    # while `+0x28` holds `par3 = 1`!
    skills_txt_base = 0x2A0000000
    for sk_id in (0, 365):
        t_addr = skills_txt_base + sk_id * 0x260
        reader.write_heap(t_addr, struct.pack("<HHIII", sk_id, 0x2820, 0x11223344, 0, 0))

    sk_node0 = urdar_sk + 0x100
    sk_node1 = urdar_sk + 0x180
    n0 = bytearray(0x48)
    struct.pack_into("<QQ", n0, 0x00, skills_txt_base + 0 * 0x260, sk_node1)
    struct.pack_into("<I", n0, 0x38, 1)
    reader.write_heap(sk_node0, bytes(n0))

    n1 = bytearray(0x48)
    struct.pack_into("<QQ", n1, 0x00, skills_txt_base + 365 * 0x260, 0)
    struct.pack_into("<I", n1, 0x28, 1)   # Non-level param=1 at +0x28
    struct.pack_into("<I", n1, 0x38, 15)  # Real MonHolyFreeze Lv.15 at +0x38!
    reader.write_heap(sk_node1, bytes(n1))

    reader.write_heap(urdar_sk, struct.pack("<QQQQ", sk_node0, sk_node0, 0, 0))

    u_raw = bytearray(0x190)
    struct.pack_into("<IIII", u_raw, 0x00, UNIT_MONSTER, 189, 2, 2)
    struct.pack_into("<Q", u_raw, OFFSET_UNIT_DATA, urdar_md)
    struct.pack_into("<Q", u_raw, OFFSET_UNIT_STATS, urdar_sl)
    struct.pack_into("<Q", u_raw, 0x178, urdar_sk)
    reader.write_heap(urdar_addr, bytes(u_raw))

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (2 & 0x7F) * 8, urdar_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (50 & 0x7F) * 8, tainted_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    # Deliberately poison BOTH `_PATTERN_CACHE` AND `_VERIFIED_LIVE_PGAME_KEYS` to prove `F10` STILL self-heals!
    _PATTERN_CACHE[cache_key] = (0, "", reader.base_address + bogus_ppgame_rva, "server-pgame-v3-movtest")
    _VERIFIED_LIVE_PGAME_KEYS.add(cache_key)

    comp = extract_companion_gossip_from_reader(reader)
    assert comp.in_game is True
    assert comp.kind == "bound_demon"
    bd = comp.bound_demon
    assert bd is not None and bd.found is True
    assert bd.txt_file_no == 189
    assert bd.has_bind_state is True
    assert bd.block_pct == 0 and bd.block_source == "none"
    assert bd.res_fire_raw == 289
    assert bd.tainted_fire_res_stripped == 66
    assert bd.res_fire == 223
    assert len(bd.auras) == 1
    assert bd.auras[0].skill_id == 365
    assert bd.auras[0].skill_level == 15


def test_urdar_single_hit_club_damage_anti_double_count_and_differential_tainted_fire_strip(
    tmp_path: Path,
) -> None:
    """Verify exact real-machine Lv.88 Hell Urdar (`IMG_8394..8396`) single-hit math & town/field Tainted Fire Res differential.

    Covers:
    1. Warlock `Bind Demon` `Lv.35` (`20` hard points + `+15` gear `+Skills`: `item_allskills=8`, `Warlock=3`,
       `DemonsTab=4`) -> `flat_normal_damage = +900`, `ED = +694%` (`595%` skill + `99%` Extra Strong already in
       `FullStats[25]`, never double-multiplied!):
       - `A1` club hit = `(90 + 900)..(140 + 900) * 794 // 100` = `7,860 - 8,257` physical
       - `A2` heavy smash = `(120 + 900)..(155 + 900) * 794 // 100` = `8,098 - 8,376` physical
       - `25%` Crushing Blow (`monprop=blunderbore`), `5%` Crit, `+59-140` Fire, `+59-140` Light, `+59-140` Spectral.
    2. Anti-double-count when `FullStats[21..24]` already folds `+900` (`990..1040` / `1020..1055`) vs raw `90..140`.
    3. Differential Tainted Fire Res stripping when `pMyStats` lacks a `State 3` node:
       - Outside town (`IMG_8395`: `FullStats[39]=288`, `Lv.32` Tainted -> `+65%`): strips `65%` -> `223%` net!
       - Inside town (`IMG_8394`: `FullStats[39]=223` with Tainted still alive): strips `0%` -> stays `223%` net!
    4. Tri-language (`zh-CN`, `zh-TW`, `en`) HTML damage lines & `memory_probe.log` `[RawStats]` / `[PlayerSkillCheck]`.
    """
    reader, pgame_addr = _setup_pgame_reader(pid=11888)
    skills_txt_base = 0x290000000

    # 1. Warlock Player (`class_id=7`, `uid=1`) with 20 hard points in `Bind Demon (382)` & 17 hard points in
    #    `Summon Tainted (376)`, plus `+15` Demons-tab `+Skills` (`127=+8`, `83[7]=+3`, `188[21]=+4`) -> Lv.35 / Lv.32!
    player_addr = 0x260001000
    pdata_addr = 0x260001300
    psl_addr = 0x260001600
    psk_addr = 0x260001900
    reader.write_heap(pdata_addr, b"WinnieOff\x00" + b"\x00" * 22)

    p_full_ent = 0x260001C00
    reader.write_heap(
        p_full_ent,
        b"".join(
            struct.pack("<HHi", lay, sid, val)
            for lay, sid, val in (
                (0, 6, 2100 << 8),
                (0, 12, 93),
                (0, 13, 2_097_310_703),     # Lv.93 experience > 500,000,000 — must NOT reject FullStats!
                (0, 30, -1_990_000_000),    # High-level nextexp wrapped in signed int32 — must NOT reject FullStats!
                (0, 127, 8),                # +8 All Skills
                (CLASS_ID_WARLOCK, 83, 3),  # +3 Warlock Skills
                (56, 188, 4),               # +4 Demons Skill Tab (packed `(7 << 3) | 0 = 56`, matching live log!)
            )
        ),
    )
    psl_b = bytearray(0x110)
    struct.pack_into("<II", psl_b, 0x08, UNIT_PLAYER, 1)
    struct.pack_into("<I", psl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", psl_b, OFFSET_STATLIST_FULL_ARR, p_full_ent, 7, 8)
    reader.write_heap(psl_addr, bytes(psl_b))

    _write_skill_chain(reader, psk_addr, skills_txt_base, [(376, 17), (382, 20)])
    _write_actor_unit(
        reader,
        player_addr,
        unit_type=UNIT_PLAYER,
        txt_no=CLASS_ID_WARLOCK,
        unit_id=1,
        mode=2,
        unit_data_addr=pdata_addr,
        statlist_addr=psl_addr,
        skills_addr=psk_addr,
    )

    # 2. Alive Tainted (`txt=743`, `uid=50`) — no `State 3` node linked onto Urdar's `pMyStats`!
    tainted_addr = 0x260012000
    t_sl = tainted_addr + 0x300
    t_ent = tainted_addr + 0x500
    reader.write_heap(t_ent, struct.pack("<HHi", 0, 6, 7235 << 8) + struct.pack("<HHi", 0, 7, 7235 << 8))
    tsl_b = bytearray(0x110)
    struct.pack_into("<II", tsl_b, 0x08, UNIT_MONSTER, 50)
    struct.pack_into("<I", tsl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", tsl_b, OFFSET_STATLIST_BASE_ARR, t_ent, 2, 2)
    reader.write_heap(t_sl, bytes(tsl_b))
    _write_actor_unit(
        reader,
        tainted_addr,
        unit_type=UNIT_MONSTER,
        txt_no=TXT_WARLOCK_TAINTED,
        unit_id=50,
        mode=2,
        statlist_addr=t_sl,
    )

    # 3. Bound Lv.88 Hell Urdar (`txt=189`, `uid=2`) matching `IMG_8394` / `IMG_8395`:
    #    Enchants = [7=Cursed, 9=Fire, 17=Light, 5=Strong, 6=Fast, 27=Spectral, 30=Aura], Holy Freeze (365) Lv.12
    urdar_addr = 0x260020000
    urdar_md = 0x260020300
    urdar_sl = 0x260020600
    urdar_sk = 0x260022000

    umd_b = bytearray(0x40)
    umd_b[0x1A] = 0x08
    umd_b[0x20:0x27] = bytes([7, 9, 17, 5, 6, 27, 30])
    reader.write_heap(urdar_md, bytes(umd_b))

    # Only `STATE_BIND_DEMON_UNDERLING` in `pMyStats` (NO `State 3` node -> forces differential Tainted stripping!)
    node_bind = 0x260021000
    _write_state_node(
        reader,
        node_bind,
        0x260021400,
        target_unit_addr=urdar_addr,
        parent_sl_addr=urdar_sl,
        owner_type=UNIT_PLAYER,
        owner_id=1,
        state_id=STATE_BIND_DEMON_UNDERLING,
        stats=[(0, 25, 694), (0, 349, 73)],
    )
    _write_skill_chain(reader, urdar_sk, skills_txt_base, [(0, 1), (365, 12)])

    full_ent = 0x260020C00

    def _write_urdar_full_stats(extra_stats: list[tuple[int, int]]) -> None:
        raw_bytes = b"".join(struct.pack("<HHi", 0, sid, val) for sid, val in extra_stats)
        reader.write_heap(full_ent, raw_bytes)
        usl_b = bytearray(0x110)
        struct.pack_into("<Q", usl_b, 0x00, urdar_addr)
        struct.pack_into("<II", usl_b, 0x08, UNIT_MONSTER, 2)
        struct.pack_into("<I", usl_b, 0x1C, 0x80000000)
        struct.pack_into("<QQQ", usl_b, OFFSET_STATLIST_FULL_ARR, full_ent, len(extra_stats), len(extra_stats) + 2)
        struct.pack_into("<Q", usl_b, OFFSET_STATLIST_MYSTATS, node_bind)
        reader.write_heap(urdar_sl, bytes(usl_b))

    _write_actor_unit(
        reader,
        urdar_addr,
        unit_type=UNIT_MONSTER,
        txt_no=189,
        unit_id=2,
        mode=2,
        unit_data_addr=urdar_md,
        statlist_addr=urdar_sl,
        skills_addr=urdar_sk,
    )

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (2 & 0x7F) * 8, urdar_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (50 & 0x7F) * 8, tainted_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    # Case A: Outside Town (`IMG_8395`: Fire Res = 288% raw, no Stat#21..24/111 in FullStats -> CASC + effective Skill 382 Lv.35!)
    _write_urdar_full_stats(
        [
            (6, 17680 << 8),
            (7, 17680 << 8),
            (12, 88),
            (25, 694),
            (31, 1590),
            (36, 66),
            (37, 0),
            (39, 288),  # 223 own + 65 Lv.32 Tainted Resist Fire!
            (41, 223),
            (43, 148),
            (45, 73),
            (349, 73),
        ]
    )
    snap_field = extract_bound_demon_snapshot_from_reader(reader)
    assert snap_field.found is True
    assert snap_field.damage_source == "casc_table"
    assert (snap_field.base_a1_min, snap_field.base_a1_max) == (90, 140)
    assert (snap_field.base_a2_min, snap_field.base_a2_max) == (120, 155)
    assert snap_field.flat_normal_damage == 900
    assert (snap_field.phys_a1_min, snap_field.phys_a1_max) == (7860, 8257)
    assert (snap_field.phys_a2_min, snap_field.phys_a2_max) == (8098, 8376)
    assert snap_field.crushing_blow_pct == 25
    assert snap_field.crit_pct == 5
    assert (snap_field.elem_fire_min, snap_field.elem_fire_max) == (66, 100)
    assert (snap_field.elem_light_min, snap_field.elem_light_max) == (66, 100)
    assert (snap_field.spectral_hit_min, snap_field.spectral_hit_max) == (66, 100)
    # Differential Tainted Fire Res stripping outside town: 288 -> 223 (+65 stripped!)
    assert snap_field.res_fire_raw == 288
    assert snap_field.tainted_fire_res_stripped == 65
    assert snap_field.res_fire == 223

    # Verify tri-language card rendering (`zh-CN`, `zh-TW`, `en`)
    card_cn = format_bound_demon_gossip_card(snap_field, "zh-CN")
    assert "单次普攻" in card_cn.html_body
    assert "7,860 - 8,257 物理" in card_cn.html_body
    assert "重击 8,098 - 8,376" in card_cn.html_body
    assert "基础 90-140 + 束缚点伤 +900" in card_cn.html_body
    assert "25%粉碎打击" in card_cn.html_body
    assert "+66-100火" in card_cn.html_body
    assert "+66-100电" in card_cn.html_body
    assert "魔法打击 +66-100随机元素" in card_cn.html_body
    assert "+65%，叠光环后 288%" in card_cn.html_body

    card_tw = format_bound_demon_gossip_card(snap_field, "zh-TW")
    assert "單次普攻" in card_tw.html_body
    assert "重擊 8,098 - 8,376" in card_tw.html_body
    assert "束縛點傷 +900" in card_tw.html_body
    assert "25%粉碎打擊" in card_tw.html_body
    assert "灌能打擊 +66-100隨機元素" in card_tw.html_body

    card_en = format_bound_demon_gossip_card(snap_field, "en")
    assert "Melee Hit" in card_en.html_body
    assert "7,860 - 8,257 Phys" in card_en.html_body
    assert "Heavy 8,098 - 8,376" in card_en.html_body
    assert "Bind Flat +900" in card_en.html_body
    assert "25% CB" in card_en.html_body
    assert "Spectral +66-100 Rand Elem" in card_en.html_body

    # Verify `memory_probe.log` Target C outputs `[RawStats]`, `单锤物理伤害`, and `[PlayerSkillCheck]`
    probe_log = tmp_path / "memory_probe_urdar.log"
    summary = run_memory_probe_with_reader(reader, probe_log)
    assert summary.bound_demon_found is True
    log_txt = probe_log.read_text(encoding="utf-8")
    assert "单锤物理伤害 (casc_table): A1=7860-8257 (base 90-140) | A2=8098-8376 (base 120-155)" in log_txt
    assert "[RawStats] FullStats(" in log_txt
    assert "[PlayerSkillCheck] BindDemon(382): base=20, eff=35 | SummonTainted(376): base=17, eff=32" in log_txt

    # Case B: Inside Town (`IMG_8394`: Fire Res = 223%, AND `FullStats[21..24]` ALREADY folded `+900` = `990..1040`!)
    # Must strip `0%` Fire Res in town AND must NOT double-add `+900` onto `990..1040`!
    _write_urdar_full_stats(
        [
            (6, 17680 << 8),
            (7, 17680 << 8),
            (12, 88),
            (21, 990),
            (22, 1040),
            (23, 1020),
            (24, 1055),
            (25, 694),
            (31, 1590),
            (36, 66),
            (37, 0),
            (39, 223),  # Town: Tainted aura inactive!
            (41, 223),
            (43, 148),
            (45, 73),
            (111, 900),
            (349, 73),
        ]
    )
    snap_town = extract_bound_demon_snapshot_from_reader(reader)
    assert snap_town.damage_source == "memory_stats"
    assert (snap_town.base_a1_min, snap_town.base_a1_max) == (90, 140)
    assert (snap_town.phys_a1_min, snap_town.phys_a1_max) == (7860, 8257)
    assert (snap_town.phys_a2_min, snap_town.phys_a2_max) == (8098, 8376)
    assert snap_town.tainted_fire_res_stripped == 0
    assert snap_town.res_fire == 223

    # Case C: Exact live `memory_probe.log` + `大胖子野外面板.png` reproduction:
    # - `BaseStats(26)` has `25=694, 48=66, 49=100, 50=66, 51=100, 111=900, 349=73`
    # - `FullStats` outside town with Act 2 Might Merc (`25=944` = 694 self + 250 Might!), `19=8149`,
    #   `21=90, 22=140`, `54=85, 55=90` (Holy Freeze Lv.12 cold!), `136=25`, `172=2`,
    #   PLUS transient `Spectral Hit` last-swing roll (`52=66, 53=100` Magic OR `57=66, 58=100, 59=40` Poison),
    #   PLUS `Skill 97 (Smite Lv.8 -> 50 frames = 2.0s stun)`!
    _write_skill_chain(reader, urdar_sk, skills_txt_base, [(97, 8), (365, 12)])
    base_ent = 0x260020900
    base_stats_live = [
        (6, 4526080),
        (7, 4526080),
        (12, 88),
        (19, 4275),
        (20, 42),
        (25, 694),
        (31, 1590),
        (36, 66),
        (39, 150),
        (41, 150),
        (43, 75),
        (48, 66),
        (49, 100),
        (50, 66),
        (51, 100),
        (67, 211),
        (68, 100),
        (111, 900),
        (119, 66),
        (349, 73),
    ]
    reader.write_heap(base_ent, b"".join(struct.pack("<HHi", 0, s, v) for s, v in base_stats_live))

    for transient_spec in (
        [(52, 66), (53, 100)],
        [(57, 66), (58, 100), (59, 40)],
        [(54, 151), (55, 190), (56, 40)],  # Holy Freeze 85-90 + Spectral Cold 66-100 (40f coldlength)!
    ):
        full_stats_live = [
            (6, 4526080),
            (7, 4526080),
            (12, 88),
            (19, 8149),
            (20, 42),
            (21, 90),
            (22, 140),
            (25, 944),   # 694% self + 250% Act 2 Might Merc!
            (31, 1590),
            (36, 66),
            (39, 288),
            (41, 223),
            (43, 148),
            (45, 73),
            (48, 66),
            (49, 100),
            (50, 66),
            (51, 100),
            (54, 85),
            (55, 90),
            (67, 211),
            (68, 125),
            (111, 900),
            (136, 25),
            (172, 2),
            (349, 73),
            (350, 365),
            (351, 12),
            *transient_spec,
        ]
        reader.write_heap(full_ent, b"".join(struct.pack("<HHi", 0, s, v) for s, v in full_stats_live))
        usl_b = bytearray(0x110)
        struct.pack_into("<Q", usl_b, 0x00, urdar_addr)
        struct.pack_into("<II", usl_b, 0x08, UNIT_MONSTER, 2)
        struct.pack_into("<I", usl_b, 0x1C, 0x80000000)
        struct.pack_into("<QQQ", usl_b, OFFSET_STATLIST_BASE_ARR, base_ent, len(base_stats_live), len(base_stats_live))
        struct.pack_into("<QQQ", usl_b, OFFSET_STATLIST_FULL_ARR, full_ent, len(full_stats_live), len(full_stats_live))
        reader.write_heap(urdar_sl, bytes(usl_b))

        snap_might = extract_bound_demon_snapshot_from_reader(reader)
        assert (snap_might.phys_a1_min, snap_might.phys_a1_max) == (10335, 10857)
        assert (snap_might.phys_a2_min, snap_might.phys_a2_max) == (10648, 11014)
        assert snap_might.own_damage_percent == 694
        assert snap_might.damage_percent == 944
        assert snap_might.smite_stun_frames == 50
        # Permanent enchants + Holy Freeze cold preserved; transient Spectral Hit Magic/Poison stripped!
        assert (snap_might.elem_fire_min, snap_might.elem_fire_max) == (66, 100)
        assert (snap_might.elem_light_min, snap_might.elem_light_max) == (66, 100)
        assert (snap_might.elem_cold_min, snap_might.elem_cold_max) == (85, 90)
        assert (snap_might.elem_magic_min, snap_might.elem_magic_max) == (0, 0)
        assert snap_might.elem_poison_total == 0
        assert (snap_might.spectral_hit_min, snap_might.spectral_hit_max) == (66, 100)

        card_might_cn = format_bound_demon_gossip_card(snap_might, "zh-CN")
        assert "10,335 - 10,857 物理" in card_might_cn.html_body
        assert "盾击重锤 10,648 - 11,014 · 2.0s眩晕" in card_might_cn.html_body
        assert "+944% ED: 自身694%+光环250%" in card_might_cn.html_body
        assert "+85-90冰" in card_might_cn.html_body
        assert "+66-100魔" not in card_might_cn.html_body
        assert "毒/" not in card_might_cn.html_body
        assert "魔法打击 +66-100随机元素" in card_might_cn.html_body


def test_patch32_blessed_aim_nerfed_to_clown_thorns_and_other_replaced_auras() -> None:
    """Reproduce live 2027-01-01 `祝福瞄准.png` / `memory_probe.log` (`Blood Clan`, txt=55, mlvl=98):

    1. Official Patch 3.2+ removes `Blessed Aim (108)`, `Might (98)`, `Holy Fire (102/368)`,
       `Holy Shock (118/369)`, and `Conviction (123)` from Bound Demons, appending & activating the
       replacement aura (`Thorns 103`, `Concentration 113`, `Vigor 115`, `Fanaticism 122`) at the tail
       of `pSkills` WITHOUT unlinking the dormant pre-bind skill node!
    2. `_resolve_bound_demon_auras` MUST strip the dormant pre-bind `Blessed Aim Lv.19` node, expose ONLY
       the active `Thorns Lv.9` with `replaced_from_skill_id=108, replaced_from_level=19`, and `Thorns`
       MUST be styled & roasted as the F-tier `"clown"` aura (`has_jackpot=False` even with Stone Skin!).
    """
    reader, pgame_addr = _setup_pgame_reader(pid=9701)
    skills_txt_base = 0x295000000

    # 1. Warlock `WinnieOff` (`Bind Demon` base=20, eff=35) in Rogue Encampment
    player_addr = 0x270001000
    pdata_addr = 0x270001300
    psl_addr = 0x270001600
    psk_addr = 0x270001900
    reader.write_heap(pdata_addr, b"WinnieOff\x00" + b"\x00" * 22)
    p_stats = [(6, 1734 << 8), (12, 97), (83_007, 0), (127, 4)]
    p_ent = 0x270001C00
    reader.write_heap(
        p_ent,
        b"".join(
            struct.pack("<HHi", 7 if s == 83_007 else (56 if s == 188_56 else 0), 83 if s == 83_007 else s, v)
            for s, v in [(6, 1734 << 8), (12, 97), (127, 15)]
        ),
    )
    psl_b = bytearray(0x110)
    struct.pack_into("<Q", psl_b, 0x00, player_addr)
    struct.pack_into("<II", psl_b, 0x08, UNIT_PLAYER, 1)
    struct.pack_into("<I", psl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", psl_b, OFFSET_STATLIST_FULL_ARR, p_ent, 3, 4)
    reader.write_heap(psl_addr, bytes(psl_b))
    _write_skill_chain(reader, psk_addr, skills_txt_base, [(382, 20), (376, 20)])
    _write_actor_unit(
        reader,
        player_addr,
        unit_type=UNIT_PLAYER,
        txt_no=CLASS_ID_WARLOCK,
        unit_id=1,
        mode=5,
        unit_data_addr=pdata_addr,
        statlist_addr=psl_addr,
        skills_addr=psk_addr,
    )

    # 2. Bound Demon: `Blood Clan` (`txt=55`, UnitID=112, TZ mlvl=98) from live `memory_probe.log`
    goat_addr = 0x270020000
    goat_md = 0x270020300
    goat_sl = 0x270020600
    goat_sk = 0x270022000

    md_b = bytearray(0x40)
    md_b[0x1A] = 0x08  # Unique boss
    md_b[0x20:0x29] = bytes([30, 26, 28, 5, 6, 27, 0, 0, 0])  # Wild Aura, Teleport, Stone Skin + Bind Demon 5/6/27
    reader.write_heap(goat_md, bytes(md_b))

    base_stats_goat = [
        (6, 4055040),
        (7, 4055040),
        (12, 98),
        (19, 4275),
        (25, 694),
        (31, 2484),
        (36, 111),
        (39, 100),
        (100, 5),
        (111, 900),
        (119, 66),
        (349, 73),
    ]
    full_stats_goat = [
        (6, 4055040),
        (7, 4055040),
        (12, 98),
        (19, 7591),
        (21, 72),
        (22, 133),
        (25, 694),
        (31, 2484),
        (36, 111),
        (39, 173),
        (41, 73),
        (43, 73),
        (45, 73),
        (50, 73),
        (51, 111),
        (100, 5),
        (111, 900),
        (119, 161),
        (131, 570),  # Thorns Lv.9 active (250 + 40*8 = 570%), ZERO Blessed Aim (+345% AR absent)!
        (172, 2),
        (349, 73),
    ]
    b_ent = 0x270021000
    f_ent = 0x270021400
    reader.write_heap(b_ent, b"".join(struct.pack("<HHi", 0, s, v) for s, v in base_stats_goat))
    reader.write_heap(f_ent, b"".join(struct.pack("<HHi", 0, s, v) for s, v in full_stats_goat))
    gsl_b = bytearray(0x110)
    struct.pack_into("<Q", gsl_b, 0x00, goat_addr)
    struct.pack_into("<II", gsl_b, 0x08, UNIT_MONSTER, 112)
    struct.pack_into("<I", gsl_b, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", gsl_b, OFFSET_STATLIST_BASE_ARR, b_ent, len(base_stats_goat), len(base_stats_goat))
    struct.pack_into("<QQQ", gsl_b, OFFSET_STATLIST_FULL_ARR, f_ent, len(full_stats_goat), len(full_stats_goat))
    reader.write_heap(goat_sl, bytes(gsl_b))

    # Exact 3-node skill chain from `memory_probe.log`: dormant `108 (Blessed Aim Lv.19)` -> `184 (Teleport Lv.1)` -> active `103 (Thorns Lv.9)`
    _write_skill_chain(reader, goat_sk, skills_txt_base, [(108, 19), (184, 1), (103, 9)])
    _write_actor_unit(
        reader,
        goat_addr,
        unit_type=UNIT_MONSTER,
        txt_no=55,
        unit_id=112,
        mode=1,
        unit_data_addr=goat_md,
        statlist_addr=goat_sl,
        skills_addr=goat_sk,
    )

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (112 & 0x7F) * 8, goat_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    snap = extract_bound_demon_snapshot_from_reader(reader)
    assert snap.found is True
    assert len(snap.auras) == 1
    assert snap.auras[0].skill_id == 103
    assert snap.auras[0].skill_level == 9
    assert snap.auras[0].replaced_from_skill_id == 108
    assert snap.auras[0].replaced_from_level == 19

    card_cn = format_bound_demon_gossip_card(snap, "zh-CN")
    card_tw = format_bound_demon_gossip_card(snap, "zh-TW")
    card_en = format_bound_demon_gossip_card(snap, "en")

    # Dormant Blessed Aim MUST NOT appear as an active `★ 祝福瞄准` aura or praise headline;
    # Thorns MUST be badged & roasted as a clown aura with `has_jackpot=False`!
    assert card_cn.has_jackpot is False
    assert "★ 祝福瞄准" not in card_cn.html_body
    assert "实用光环" not in card_cn.one_liner
    assert "🤡 荆棘 (Thorns) Lv.9" in card_cn.html_body
    assert "野生祝福瞄准 Lv.19 → 3.2+绑定转荆棘" in card_cn.html_body
    assert "小丑【荆棘】" in card_cn.one_liner

    assert "🤡 荊棘 (Thorns) Lv.9" in card_tw.html_body
    assert "野生精準祝福 Lv.19 → 3.2+綁定轉荊棘" in card_tw.html_body
    assert "小丑【荊棘】" in card_tw.one_liner

    assert "🤡 Thorns Lv.9" in card_en.html_body
    assert "wild Blessed Aim Lv.19 → 3.2+ Thorns" in card_en.html_body
    assert "clown Thorns" in card_en.one_liner

    # 3. Also verify Conviction (123, Lv.12) -> Fanaticism (122, Lv.12) strips dead Conviction & awards Fanaticism jackpot!
    _write_skill_chain(reader, goat_sk, skills_txt_base, [(123, 12), (184, 1), (122, 12)])
    snap_fana = extract_bound_demon_snapshot_from_reader(reader)
    assert len(snap_fana.auras) == 1
    assert snap_fana.auras[0].skill_id == 122
    assert snap_fana.auras[0].replaced_from_skill_id == 123
    card_fana_cn = format_bound_demon_gossip_card(snap_fana, "zh-CN")
    assert card_fana_cn.has_jackpot is True
    assert "★ 信念" not in card_fana_cn.html_body
    assert "★ 狂热 (Fanaticism) Lv.12" in card_fana_cn.html_body
    assert "野生信念 Lv.12 → 3.2+绑定转狂热" in card_fana_cn.html_body




