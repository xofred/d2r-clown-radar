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
