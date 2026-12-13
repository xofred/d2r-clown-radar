"""End-to-end Phase 2B unit tests for Top-Right Bow Ammo HUD & Local Valkyrie Gear Gossip."""

from __future__ import annotations

import struct

from PySide6.QtWidgets import QApplication

from src.ammo_hud import BowAmmoHudOverlay
from src.config_manager import ConfigManager
from src.memory_probe import (
    INVENTORY_MAGIC_SIGNATURE,
    OFFSET_PGAME_ITEMS,
    OFFSET_PGAME_MONSTERS,
    OFFSET_PGAME_PLAYERS,
    OFFSET_STATLIST_BASE_ARR,
    OFFSET_STATLIST_FULL_ARR,
    OFFSET_UNIT_DATA,
    OFFSET_UNIT_STATS,
    TXT_ARROWS,
    TXT_VALKYRIE,
    UNIT_ITEM,
    UNIT_MONSTER,
    UNIT_PLAYER,
    BowAmmoSnapshot,
    _PATTERN_CACHE,
    extract_bow_ammo_snapshot_from_reader,
    extract_valkyrie_snapshot_from_reader,
)
from src.overlay_window import ClownRadarOverlay
from src.valkyrie_gossip import format_valkyrie_gossip_card
from tests.test_memory_probe import FakeProcessMemoryReader, _build_minimal_pe_header


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _setup_pgame_reader(pid: int = 9001) -> tuple[FakeProcessMemoryReader, int]:
    _PATTERN_CACHE.clear()
    reader = FakeProcessMemoryReader(base_address=0x140000000, image_size=0x20000)
    reader._pid = pid
    _build_minimal_pe_header(reader.image)

    ppgame_rva = 0xA200
    instr_rva = 0x1500
    rel_disp = ppgame_rva - (instr_rva + 7)
    reader.image[instr_rva : instr_rva + 3] = bytes.fromhex("48 89 05")
    struct.pack_into("<i", reader.image, instr_rva + 3, rel_disp)
    reader.image[instr_rva + 7 : instr_rva + 19] = bytes.fromhex("48 85 C0 0F 84 10 00 00 00 44 8B C7")

    pgame_addr = 0x220000000
    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_addr)
    return reader, pgame_addr


def _write_24b_item(
    reader: FakeProcessMemoryReader,
    item_addr: int,
    unit_id: int,
    txt_no: int,
    quality: int,
    owner_player_id: int,
    body_loc: int,
    inv_page: int,
    inv_ptr: int,
    next_item_addr: int,
    base_stats: list[tuple[int, int, int]],
    affix_stats: list[tuple[int, int, int]] | None = None,
    full_stats: list[tuple[int, int, int]] | None = None,
) -> None:
    idata_addr = item_addr + 0x200
    sl_addr = item_addr + 0x400
    base_ent_addr = item_addr + 0x700
    full_ent_addr = item_addr + 0x800
    child_sl_addr = item_addr + 0x900
    child_ent_addr = item_addr + 0xA00

    idata = bytearray(0x98)
    struct.pack_into("<I", idata, 0x00, quality)
    struct.pack_into("<I", idata, 0x0C, owner_player_id)
    struct.pack_into("<I", idata, 0x2C, 87)
    # Put deliberately misleading grid bytes at +0x44/+0x48 to verify +0x54/+0x55 strict matching!
    idata[0x44] = 9
    idata[0x45] = 0
    idata[0x54] = body_loc
    idata[0x55] = inv_page
    struct.pack_into("<Q", idata, 0x60, inv_ptr)
    if next_item_addr:
        struct.pack_into("<Q", idata, 0x68, next_item_addr)
    reader.write_heap(idata_addr, bytes(idata))

    root_sl = bytearray(0x160)
    struct.pack_into("<II", root_sl, 0x08, UNIT_ITEM, unit_id)
    struct.pack_into("<I", root_sl, 0x1C, 0x80000000)

    if base_stats:
        raw_b = b"".join(struct.pack("<HHi", lay, sid, val) for lay, sid, val in base_stats)
        reader.write_heap(base_ent_addr, raw_b)
        struct.pack_into("<QQQ", root_sl, OFFSET_STATLIST_BASE_ARR, base_ent_addr, len(base_stats), len(base_stats) + 2)

    if full_stats:
        raw_f = b"".join(struct.pack("<HHi", lay, sid, val) for lay, sid, val in full_stats)
        reader.write_heap(full_ent_addr, raw_f)
        struct.pack_into("<QQQ", root_sl, OFFSET_STATLIST_FULL_ARR, full_ent_addr, len(full_stats), len(full_stats) + 4)

    if affix_stats:
        raw_a = b"".join(struct.pack("<HHi", lay, sid, val) for lay, sid, val in affix_stats)
        reader.write_heap(child_ent_addr, raw_a)
        child_sl = bytearray(0x88)
        struct.pack_into("<II", child_sl, 0x08, UNIT_ITEM, unit_id)
        struct.pack_into("<I", child_sl, 0x1C, 0x40)
        struct.pack_into("<QQQ", child_sl, OFFSET_STATLIST_BASE_ARR, child_ent_addr, len(affix_stats), len(affix_stats))
        struct.pack_into("<Q", child_sl, 0x68, sl_addr)
        reader.write_heap(child_sl_addr, bytes(child_sl))
        struct.pack_into("<Q", root_sl, 0xD0, child_sl_addr)

    reader.write_heap(sl_addr, bytes(root_sl))

    u_buf = bytearray(0x170)
    struct.pack_into("<IIII", u_buf, 0x00, UNIT_ITEM, txt_no, unit_id, 1)
    struct.pack_into("<Q", u_buf, OFFSET_UNIT_DATA, idata_addr)
    struct.pack_into("<Q", u_buf, OFFSET_UNIT_STATS, sl_addr)
    reader.write_heap(item_addr, bytes(u_buf))


def test_bow_ammo_snapshot_active_reserve_empty_quiver_and_non_bow_autohide() -> None:
    reader, pgame_addr = _setup_pgame_reader(pid=9101)

    player_addr = 0x230001000
    pdata_addr = 0x230001300
    pinv_addr = 0x230001600
    reader.write_heap(pdata_addr, b"WillemDafoeBow\x00" + b"\x00" * 24)

    bow_addr = 0x230010000
    eq_quiver_addr = 0x230020000
    bag_quiver_addr = 0x230030000
    stash_quiver_addr = 0x230040000

    # Chain ONLY a backpack Key (txt=558) on pInventory.pFirstItem, while placing Bow (302),
    # Equipped Quiver (LeftArm=5, 488), Backpack Quiver (page=0, 80), and Stash Quiver (page=4, 350)
    # in OFFSET_PGAME_ITEMS (reproducing live D2R 3.4 where pFirstItem only seeds backpack grid!).
    key_addr = 0x230008000
    _write_24b_item(reader, key_addr, 100, 558, 2, 1, 0, 0, pinv_addr, 0, [(0, 70, 9)])
    _write_24b_item(reader, stash_quiver_addr, 104, TXT_ARROWS, 2, 1, 0, 4, pinv_addr, 0, [(0, 70, 350)])
    _write_24b_item(reader, bag_quiver_addr, 103, TXT_ARROWS, 2, 1, 0, 0, pinv_addr, 0, [(0, 70, 438)])
    _write_24b_item(reader, eq_quiver_addr, 102, TXT_ARROWS, 2, 1, 5, 0xFF, pinv_addr, 0, [(0, 70, 500)])
    _write_24b_item(reader, bow_addr, 101, 302, 2, 1, 4, 0xFF, pinv_addr, 0, [(0, 23, 14), (0, 24, 72)])

    inv_buf = bytearray(0x48)
    struct.pack_into("<I", inv_buf, 0x00, INVENTORY_MAGIC_SIGNATURE)
    struct.pack_into("<Q", inv_buf, 0x08, player_addr)
    struct.pack_into("<Q", inv_buf, 0x18, key_addr)  # pFirstItem ONLY points to Key (txt=558)!
    reader.write_heap(pinv_addr, bytes(inv_buf))

    p_buf = bytearray(0x170)
    struct.pack_into("<IIII", p_buf, 0x00, UNIT_PLAYER, 0, 1, 1)  # Mode=1 active
    struct.pack_into("<Q", p_buf, OFFSET_UNIT_DATA, pdata_addr)
    struct.pack_into("<Q", p_buf, 0x90, pinv_addr)
    reader.write_heap(player_addr, bytes(p_buf))

    # Add a Mode=0 D2R Stash Tab pseudo-player (UnitID=2) to verify _select_active_player_unit ignores it
    stash_player_addr = 0x230009000
    sp_buf = bytearray(0x170)
    struct.pack_into("<IIII", sp_buf, 0x00, UNIT_PLAYER, 0, 2, 0)
    reader.write_heap(stash_player_addr, bytes(sp_buf))

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (2 & 0x7F) * 8, stash_player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (100 & 0x7F) * 8, key_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (101 & 0x7F) * 8, bow_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (102 & 0x7F) * 8, eq_quiver_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (103 & 0x7F) * 8, bag_quiver_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (104 & 0x7F) * 8, stash_quiver_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    # Case 1: Normal 500 equipped + 438 in backpack (350 in Stash page=4 excluded!)
    snap1 = extract_bow_ammo_snapshot_from_reader(reader)
    assert snap1.should_show is True
    assert snap1.ammo_kind == "arrows"
    assert snap1.equipped_qty == 500
    assert snap1.reserve_qty == 438

    # Case 2: Active quiver runs completely dry (0 arrows -> removed from LeftArm, Bow still in RightArm!)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (102 & 0x7F) * 8, 0)
    reader.write_heap(pgame_addr, bytes(pgame_buf))
    snap2 = extract_bow_ammo_snapshot_from_reader(reader)
    assert snap2.should_show is True
    assert snap2.equipped_qty == 0
    assert snap2.reserve_qty == 438

    # Case 3: Switch to Warlock/Sorceress wand (`txt=12`, no quiver) -> auto-hide!
    _write_24b_item(reader, bow_addr, 101, 12, 2, 1, 4, 0xFF, pinv_addr, 0, [(0, 21, 5), (0, 22, 11)])
    snap3 = extract_bow_ammo_snapshot_from_reader(reader)
    assert snap3.should_show is False


def test_24byte_qqq_valkyrie_war_pike_and_multilingual_gossip_card() -> None:
    reader, pgame_addr = _setup_pgame_reader(pid=9102)

    # Dead/unsummoned Valkyrie UnitID=13 with 0 items (must be skipped!)
    dead_valk_addr = 0x240001000
    dv_buf = bytearray(0x170)
    struct.pack_into("<IIII", dv_buf, 0x00, UNIT_MONSTER, TXT_VALKYRIE, 13, 12)
    reader.write_heap(dead_valk_addr, bytes(dv_buf))

    # Active Valkyrie UnitID=36 with HP 3826/3784 and Rare War Pike + Rare Amulet + Rare Frost Nova Gloves
    valk_addr = 0x240002000
    valk_sl = 0x240002300
    valk_ent = 0x240002600
    valk_inv = 0x240002900

    reader.write_heap(valk_ent, struct.pack("<HHi", 0, 6, 3826 << 8) + struct.pack("<HHi", 0, 7, 3784 << 8))
    vsl_buf = bytearray(0x120)
    struct.pack_into("<II", vsl_buf, 0x08, UNIT_MONSTER, 36)
    struct.pack_into("<I", vsl_buf, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", vsl_buf, OFFSET_STATLIST_BASE_ARR, valk_ent, 2, 4)
    reader.write_heap(valk_sl, bytes(vsl_buf))

    pike_addr = 0x240010000
    amu_addr = 0x240020000
    gloves_addr = 0x240030000

    frost_nova_layer = (44 << 6) | 3  # Lvl 3 Frost Nova
    _write_24b_item(
        reader,
        gloves_addr,
        303,
        453,
        6,
        0,
        10,
        0xFF,
        valk_inv,
        0,
        base_stats=[(0, 31, 69), (0, 72, 18), (0, 73, 18)],
        affix_stats=[(0, 16, 80), (0, 41, 6), (0, 43, 19), (frost_nova_layer, 201, 5)],
    )
    _write_24b_item(
        reader,
        amu_addr,
        302,
        535,
        6,
        0,
        2,
        0xFF,
        valk_inv,
        gloves_addr,
        base_stats=[],
        affix_stats=[
            (0, 7, 26 << 8),
            (0, 11, 5120),      # +20 Max Stamina (shifted >> 8)
            (0, 22, 4),         # +4 Max 1H Dmg
            (0, 24, 4),         # +4 Max 2H Dmg
            (0, 160, 4),        # +4 Max Throw Dmg (must deduplicate with +4 Max!)
            (0, 28, 50),        # +50% Heal Stamina
            (0, 41, 40),
            (41, 188, 2),       # +2 Druid Shape Shifting (layer=41)
            (56, 188, 2),       # +2 Warlock Chaos (layer=56)
            (2821, 204, 8210),  # Lvl 5 Frost Nova (18/32 Charges)
        ],
    )
    # War Pike: Base 33-178, Affixes +61% ED (17 & 18), +2 Min 2H Dmg (23), Poison 54*100f (57/58/59 + 326), +8% PRes
    _write_24b_item(
        reader,
        pike_addr,
        301,
        252,
        6,
        0,
        4,
        0xFF,
        valk_inv,
        amu_addr,
        base_stats=[(0, 23, 33), (0, 24, 178), (0, 68, -20), (0, 72, 25), (0, 73, 25)],
        affix_stats=[(0, 17, 61), (0, 18, 61), (0, 23, 2), (0, 45, 8), (0, 57, 54), (0, 58, 54), (0, 59, 100), (0, 326, 1)],
    )

    vinv_buf = bytearray(0x48)
    struct.pack_into("<I", vinv_buf, 0x00, INVENTORY_MAGIC_SIGNATURE)
    struct.pack_into("<Q", vinv_buf, 0x08, valk_addr)
    struct.pack_into("<Q", vinv_buf, 0x18, pike_addr)
    reader.write_heap(valk_inv, bytes(vinv_buf))

    v_buf = bytearray(0x170)
    struct.pack_into("<IIII", v_buf, 0x00, UNIT_MONSTER, TXT_VALKYRIE, 36, 2)
    struct.pack_into("<Q", v_buf, OFFSET_UNIT_STATS, valk_sl)
    struct.pack_into("<Q", v_buf, 0x90, valk_inv)
    reader.write_heap(valk_addr, bytes(v_buf))

    player_addr = 0x240000500
    p_buf = bytearray(0x170)
    struct.pack_into("<IIII", p_buf, 0x00, UNIT_PLAYER, 0, 1, 1)
    reader.write_heap(player_addr, bytes(p_buf))

    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (13 & 0x7F) * 8, dead_valk_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (36 & 0x7F) * 8, valk_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (301 & 0x7F) * 8, pike_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (302 & 0x7F) * 8, amu_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (303 & 0x7F) * 8, gloves_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    # Add adjacent Valkyrie monster StatListEx right at `amu_sl + 0x110` in contiguous memory
    # carrying innate `+350 AR, +16 Min, +41 Max` to prove strict 0x110-byte boundary NEVER bleeds!
    amu_sl_addr = amu_addr + 0x400
    adj_monster_ent = amu_addr + 0xE00
    reader.write_heap(
        adj_monster_ent,
        struct.pack("<HHi", 0, 19, 350) + struct.pack("<HHi", 0, 21, 16) + struct.pack("<HHi", 0, 22, 41),
    )
    adj_monster_sl = bytearray(0x110)
    struct.pack_into("<II", adj_monster_sl, 0x08, UNIT_MONSTER, 36)
    struct.pack_into("<I", adj_monster_sl, 0x1C, 0x80000000)
    struct.pack_into("<QQQ", adj_monster_sl, OFFSET_STATLIST_FULL_ARR, adj_monster_ent, 3, 4)
    # Concatenate item's 0x110 StatListEx + adjacent 0x110 monster StatListEx in one contiguous 0x220 slab!
    orig_amu_sl = reader.heap[amu_sl_addr][:0x110]
    reader.write_heap(amu_sl_addr, orig_amu_sl + bytes(adj_monster_sl))

    v_snap = extract_valkyrie_snapshot_from_reader(reader)
    assert v_snap.found is True
    assert v_snap.unit_id == 36
    assert v_snap.hp == 3826
    assert v_snap.max_hp == 3784
    assert len(v_snap.items) == 3

    # Verify zh-CN formatting: 55-286 computed weapon damage + preserved +2最小伤 + 21毒伤/4s + Frost Nova highlight
    card_cn = format_valkyrie_gossip_card(v_snap, lang="zh-CN")
    assert "3826 / 3784" in card_cn.title
    assert "55-286" in card_cn.html_body
    assert "+61%增伤" in card_cn.html_body
    assert "+2最小伤" in card_cn.html_body
    assert "+21毒伤/4s" in card_cn.html_body
    assert "Stat#326" not in card_cn.html_body
    assert "+350准确率" not in card_cn.html_body  # Proves 0x110 slab neighbor never bleeds!
    assert "霜之新星" in card_cn.html_body
    assert "+2德鲁伊变形系" in card_cn.html_body
    assert "+2术士混沌系" in card_cn.html_body
    assert "+20耐力" in card_cn.html_body
    assert "耐力恢复+50%" in card_cn.html_body
    assert "Lv5霜之新星(18/32聚气)" in card_cn.html_body
    assert "Stat#160" not in card_cn.html_body
    assert "Stat#204" not in card_cn.html_body
    assert "Stat#188" not in card_cn.html_body
    assert "⚡电+46%" in card_cn.one_liner

    # Verify zh-TW and English rendering
    card_tw = format_valkyrie_gossip_card(v_snap, lang="zh-TW")
    assert "戰槍" in card_tw.html_body
    assert "十字軍鐵手套" in card_tw.html_body

    card_en = format_valkyrie_gossip_card(v_snap, lang="en")
    assert "War Pike" in card_en.html_body
    assert "Frost Nova" in card_en.html_body
    assert "+21 Psn/4s" in card_en.html_body


def test_ammo_hud_overlay_severity_and_top_right_card_suppression(tmp_path) -> None:
    _ensure_qapp()
    cfg_mgr = ConfigManager(base_dir=tmp_path)
    cfg_mgr.load()
    cfg, _ = cfg_mgr.set_memory_probe_enabled(True)
    assert cfg.memory_probe_enabled is True
    assert cfg.ammo_hud_margin_right == 140
    assert cfg.ammo_hud_margin_top == 108

    hud = BowAmmoHudOverlay(
        margin_right=cfg.ammo_hud_margin_right,
        margin_top=cfg.ammo_hud_margin_top,
        low_warning=120,
        critical_warning=40,
        language="zh-CN",
    )
    overlay = ClownRadarOverlay(overlay_position="top_right", language="zh-CN")
    overlay.set_visibility_callback(hud.set_suppressed_by_card)

    # Normal (>120 total): equipped=500 + reserve=438 => 938
    hud.apply_snapshot(BowAmmoSnapshot(attached=True, in_game=True, should_show=True, equipped_qty=500, reserve_qty=438))
    assert hud.current_severity == "normal"
    assert hud.isVisible() is True

    # Equipped quiver is low (25 <= 40), BUT backpack has +438 spare arrows (total=463 > 120):
    # D2R seamlessly auto-equips backpack quivers, so NO false yellow/red warning!
    hud.apply_snapshot(BowAmmoSnapshot(attached=True, in_game=True, should_show=True, equipped_qty=25, reserve_qty=438))
    assert hud.current_severity == "normal"

    # Low (total <= 120): equipped=65 + reserve=40 => 105
    hud.apply_snapshot(BowAmmoSnapshot(attached=True, in_game=True, should_show=True, equipped_qty=65, reserve_qty=40))
    assert hud.current_severity == "low"

    # Critical (total <= 40 and 0): equipped=15 + reserve=20 => 35, and 0 + 0 => 0
    hud.apply_snapshot(BowAmmoSnapshot(attached=True, in_game=True, should_show=True, equipped_qty=15, reserve_qty=20))
    assert hud.current_severity == "critical"
    hud.apply_snapshot(BowAmmoSnapshot(attached=True, in_game=True, should_show=True, equipped_qty=0, reserve_qty=0))
    assert hud.current_severity == "critical"

    # Opening Valkyrie gossip card in top_right temporarily suppresses mini HUD, and Esc/dismiss restores it!
    overlay.show_valkyrie_gossip(
        title="女武神 · ❤️ 3826 / 3784",
        one_liner="冰环控场铁桶桩",
        html_body="<div>[武器] 战枪</div>",
    )
    assert overlay.is_card_active is True
    assert hud.isVisible() is False

    overlay.dismiss_immediately()
    assert overlay.is_card_active is False
    assert hud.isVisible() is True
    hud.hide()
