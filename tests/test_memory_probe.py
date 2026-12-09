"""End-to-end tests for Phase 2A Read-Only Memory Probe (`src/memory_probe.py`).

Simulates a realistic 64-bit `D2R.exe` virtual address space (PE headers, Module-Relative
& RIP-Relative AOB instructions, Server `pGame`, shifted `pInventory` `0x01020304` self-healing,
Player quiver `Stat#70 Quantity`, and Valkyrie Rare War Pike with `CTC Amplify Damage`).
"""

from __future__ import annotations

from pathlib import Path
import struct

from src.memory_probe import (
    D2RMemoryAnalyzer,
    INVENTORY_MAGIC_SIGNATURE,
    OFFSET_PGAME_ITEMS,
    OFFSET_PGAME_MONSTERS,
    OFFSET_PGAME_PLAYERS,
    OFFSET_STATLIST_EXTRA_ARR,
    OFFSET_UNIT_DATA,
    OFFSET_UNIT_STATS,
    TXT_VALKYRIE,
    UNIT_ITEM,
    UNIT_MONSTER,
    UNIT_PLAYER,
    decode_ctc_stat,
    parse_ida_pattern,
    run_memory_probe_with_reader,
    scan_pattern_offsets,
)


class FakeProcessMemoryReader:
    """In-memory sparse virtual address space emulating read-only `ReadProcessMemory`."""

    def __init__(self, base_address: int = 0x140000000, image_size: int = 0x20000) -> None:
        self._pid = 4242
        self._base = base_address
        self._size = image_size
        self._exe_path = r"C:\Games\Diablo II Resurrected\D2R.exe"
        self.image = bytearray(image_size)
        self.heap: dict[int, bytes] = {}

    @property
    def pid(self) -> int:
        return self._pid

    @property
    def base_address(self) -> int:
        return self._base

    @property
    def image_size(self) -> int:
        return self._size

    @property
    def exe_path(self) -> str:
        return self._exe_path

    def write_heap(self, addr: int, payload: bytes) -> None:
        self.heap[addr] = payload

    def read_bytes(self, address: int, size: int) -> bytes | None:
        if self._base <= address < self._base + self._size:
            off = address - self._base
            end = min(self._size, off + size)
            return bytes(self.image[off:end])

        # Support reading slices within registered heap blocks
        for block_start, block_data in self.heap.items():
            block_end = block_start + len(block_data)
            if block_start <= address < block_end:
                rel = address - block_start
                if rel + size <= len(block_data):
                    return block_data[rel : rel + size]
                # Allow padded read if partial block requested
                chunk = block_data[rel:]
                return chunk + b"\x00" * (size - len(chunk))
        return None

    def read_module_image(self) -> tuple[bytes, int]:
        return bytes(self.image), len(self.image)

    def close(self) -> None:
        pass


def _build_minimal_pe_header(buf: bytearray) -> None:
    """Write minimal valid MZ/PE64 headers with `.text` (0x1000..0x9000) and `.data` (0xA000..0x18000)."""
    buf[0:2] = b"MZ"
    e_lfanew = 0x80
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"
    # COFF header: Machine=0x8664, NumberOfSections=2, SizeOfOptionalHeader=0xF0
    struct.pack_into("<HHIIIHH", buf, e_lfanew + 4, 0x8664, 2, 0, 0, 0, 0xF0, 0x22)
    sec_off = e_lfanew + 4 + 20 + 0xF0

    # Section 0: .text at RVA 0x1000, VirtualSize 0x8000
    buf[sec_off : sec_off + 8] = b".text\x00\x00\x00"
    struct.pack_into("<IIIIIIHHI", buf, sec_off + 8, 0x8000, 0x1000, 0, 0, 0, 0, 0, 0, 0x60000020)

    # Section 1: .data at RVA 0xA000, VirtualSize 0x8000
    s2 = sec_off + 40
    buf[s2 : s2 + 8] = b".data\x00\x00\x00"
    struct.pack_into("<IIIIIIHHI", buf, s2 + 8, 0x8000, 0xA000, 0, 0, 0, 0, 0, 0, 0xC0000040)


def _make_statlist(
    reader: FakeProcessMemoryReader,
    statlist_addr: int,
    entries_addr: int,
    stats: list[tuple[int, int, int]],
    owner_type: int = UNIT_ITEM,
    owner_id: int = 0,
    capacity: int = 16,
    is_item_child_tree: bool = False,
) -> None:
    """Create a synthetic `StatListEx` (or root-empty + child `pMyLastList` affix tree for Amulets/Rare items)."""
    raw_entries = bytearray()
    for layer, stat_id, value in stats:
        raw_entries += struct.pack("<HHi", layer, stat_id, value)
    reader.write_heap(entries_addr, bytes(raw_entries))

    if is_item_child_tree:
        # Emulate real D2R 3.4.29496.0 0x180-byte StatListEx layout:
        # +0x08/+0x0C = (owner_type, owner_id), +0x1C = 0x80000000 (StatListEx),
        # +0x70 = sibling other-item link (id=999, MUST NOT bleed!),
        # +0xC8 = shifted pMyLastList child affix StatList (beyond old 0xB0 cutoff!).
        child_addr = statlist_addr + 0x400
        child_buf = bytearray(0x58)
        struct.pack_into("<II", child_buf, 0x08, owner_type, owner_id)
        struct.pack_into("<I", child_buf, 0x1C, 0x40)  # STATLIST_MAGIC
        struct.pack_into("<QHHI", child_buf, 0x30, entries_addr, len(stats), max(capacity, len(stats)), 0)
        reader.write_heap(child_addr, bytes(child_buf))

        other_sl_addr = statlist_addr + 0x500
        other_buf = bytearray(0x58)
        struct.pack_into("<II", other_buf, 0x08, UNIT_ITEM, 999)
        struct.pack_into("<QHHI", other_buf, 0x30, entries_addr, len(stats), 16, 0)
        reader.write_heap(other_sl_addr, bytes(other_buf))

        root_buf = bytearray(0x180)
        struct.pack_into("<II", root_buf, 0x08, owner_type, owner_id)
        struct.pack_into("<I", root_buf, 0x1C, 0x80000000)
        struct.pack_into("<Q", root_buf, 0x70, other_sl_addr)  # Sibling at +0x70
        struct.pack_into("<Q", root_buf, 0xC8, child_addr)     # Child affix list at +0xC8 (> 0xB0!)
        reader.write_heap(statlist_addr, bytes(root_buf))
        return

    sl_buf = bytearray(0x180)
    struct.pack_into("<II", sl_buf, 0x08, owner_type, owner_id)
    struct.pack_into("<I", sl_buf, 0x1C, 0x80000000)
    struct.pack_into("<QHHI", sl_buf, OFFSET_STATLIST_EXTRA_ARR, entries_addr, len(stats), max(capacity, len(stats)), 0)
    reader.write_heap(statlist_addr, bytes(sl_buf))


def test_aob_wildcard_scanner_and_ctc_decoder() -> None:
    sample = bytes.fromhex("90 90 48 89 05 11 22 33 44 48 85 C0 0F 84 AA BB CC DD 44 8B C7 90")
    pat = parse_ida_pattern("48 89 05 ? ? ? ? 48 85 C0 0F 84 ? ? ? ? 44 8B C7")
    assert scan_pattern_offsets(sample, pat) == [2]

    # CTC on Striking (198): 5% chance to cast level 1 Amplify Damage (skill_id=66)
    layer = (66 << 6) | 1
    decoded = decode_ctc_stat(198, layer, 5)
    assert "5%" in decoded
    assert "1 级" in decoded
    assert "Amplify Damage" in decoded


def test_full_dual_table_probe_discovers_bow_ammo_and_valkyrie_gear(tmp_path: Path) -> None:
    reader = FakeProcessMemoryReader(base_address=0x140000000, image_size=0x20000)
    _build_minimal_pe_header(reader.image)

    # 1. Embed `client-unit-hash-v3-r14` at RVA 0x1200 pointing to ClientUnitTable RVA 0xB000
    client_table_rva = 0xB000
    reader.image[0x1200 : 0x1207] = bytes.fromhex("48 03 C7 49 8B 8C C6")
    struct.pack_into("<i", reader.image, 0x1207, client_table_rva)

    # 2. Embed `server-pgame-v1-strict` at RVA 0x1400 pointing RIP-relatively to ppGame at RVA 0xA100
    ppgame_rva = 0xA100
    instr_rva = 0x1400
    rel_disp = ppgame_rva - (instr_rva + 7)
    reader.image[instr_rva : instr_rva + 3] = bytes.fromhex("48 89 05")
    struct.pack_into("<i", reader.image, instr_rva + 3, rel_disp)
    reader.image[instr_rva + 7 : instr_rva + 19] = bytes.fromhex("48 85 C0 0F 84 10 00 00 00 44 8B C7")

    # Point *ppGame -> heap pGame at 0x220000000
    pgame_addr = 0x220000000
    struct.pack_into("<Q", reader.image, ppgame_rva, pgame_addr)

    # 3. Build Player ("WillemDafoeBow", Amazon=0, UnitID=1) with deliberately SHIFTED pInventory at +0x98!
    player_addr = 0x230001000
    player_data_addr = 0x230001400
    player_inv_addr = 0x230001800
    reader.write_heap(player_data_addr, b"WillemDafoeBow\x00" + b"\x00" * 32)

    quiver_item_addr = 0x230002000
    quiver_idata_addr = 0x230002400

    p_inv_buf = bytearray(0x48)
    struct.pack_into("<I", p_inv_buf, 0x00, INVENTORY_MAGIC_SIGNATURE)
    struct.pack_into("<Q", p_inv_buf, 0x08, player_addr)
    struct.pack_into("<Q", p_inv_buf, 0x18, quiver_item_addr)  # pFirstItem
    reader.write_heap(player_inv_addr, bytes(p_inv_buf))

    p_unit_buf = bytearray(0x170)
    struct.pack_into("<IIII", p_unit_buf, 0x00, UNIT_PLAYER, 0, 1, 1)
    struct.pack_into("<Q", p_unit_buf, OFFSET_UNIT_DATA, player_data_addr)
    # Deliberately place pInventory at +0x98 instead of +0x90 to test self-healing offset discovery!
    struct.pack_into("<Q", p_unit_buf, 0x98, player_inv_addr)
    reader.write_heap(player_addr, bytes(p_unit_buf))

    # Build Quiver Item (UnitID=101, txtFileNo=528, Quality=2 Normal, BodyLoc=5 LeftArm, Quantity=387)
    q_idata = bytearray(0x90)
    struct.pack_into("<I", q_idata, 0x00, 2)    # Quality = Normal
    struct.pack_into("<I", q_idata, 0x0C, 1)    # OwnerID = Player(1)
    struct.pack_into("<I", q_idata, 0x2C, 85)   # ilvl = 85
    q_idata[0x54] = 5                           # BodyLoc = LeftArm
    q_idata[0x55] = 0xFF                        # InvPage = equipped
    reader.write_heap(quiver_idata_addr, bytes(q_idata))

    _make_statlist(
        reader,
        0x230002800,
        0x230002A00,
        [(0, 70, 387)],
        owner_type=UNIT_ITEM,
        owner_id=101,
    )
    q_unit = bytearray(0x170)
    struct.pack_into("<IIII", q_unit, 0x00, UNIT_ITEM, 528, 101, 1)
    struct.pack_into("<Q", q_unit, OFFSET_UNIT_DATA, quiver_idata_addr)
    struct.pack_into("<Q", q_unit, OFFSET_UNIT_STATS, 0x230002800)
    reader.write_heap(quiver_item_addr, bytes(q_unit))

    # 4. Build Valkyrie (Monster UnitType=1, txtFileNo=357, UnitID=77) on Server pGame with Rare War Pike!
    valk_addr = 0x240001000
    valk_inv_addr = 0x240001500
    pike_addr = 0x240002000
    pike_idata_addr = 0x240002400

    v_inv = bytearray(0x48)
    struct.pack_into("<I", v_inv, 0x00, INVENTORY_MAGIC_SIGNATURE)
    struct.pack_into("<Q", v_inv, 0x08, valk_addr)
    struct.pack_into("<Q", v_inv, 0x18, pike_addr)
    reader.write_heap(valk_inv_addr, bytes(v_inv))

    _make_statlist(
        reader,
        0x240001800,
        0x240001A00,
        [(0, 6, 4200 << 8), (0, 7, 4200 << 8)],
        owner_type=UNIT_MONSTER,
        owner_id=77,
    )
    v_unit = bytearray(0x170)
    struct.pack_into("<IIII", v_unit, 0x00, UNIT_MONSTER, TXT_VALKYRIE, 77, 2)
    struct.pack_into("<Q", v_unit, OFFSET_UNIT_STATS, 0x240001800)
    struct.pack_into("<Q", v_unit, 0x90, valk_inv_addr)
    reader.write_heap(valk_addr, bytes(v_unit))

    p_idata = bytearray(0x90)
    struct.pack_into("<I", p_idata, 0x00, 6)    # Quality = Rare (6)
    struct.pack_into("<I", p_idata, 0x0C, 77)   # OwnerID = Valkyrie(77)
    struct.pack_into("<I", p_idata, 0x2C, 88)   # ilvl = 88
    p_idata[0x54] = 4                           # BodyLoc = RightArm (4)
    p_idata[0x55] = 0xFF
    reader.write_heap(pike_idata_addr, bytes(p_idata))

    amp_layer = (66 << 6) | 1  # Level 1 Amplify Damage
    _make_statlist(
        reader,
        0x240002800,
        0x240002A00,
        [
            (0, 17, 245),           # +245% Enhanced Damage
            (0, 93, 40),            # +40% IAS
            (amp_layer, 198, 5),    # 5% CTC lvl 1 Amplify Damage on Striking
        ],
        owner_type=UNIT_ITEM,
        owner_id=202,
        is_item_child_tree=True,
    )
    pike_unit = bytearray(0x170)
    struct.pack_into("<IIII", pike_unit, 0x00, UNIT_ITEM, 252, 202, 1)
    struct.pack_into("<Q", pike_unit, OFFSET_UNIT_DATA, pike_idata_addr)
    struct.pack_into("<Q", pike_unit, OFFSET_UNIT_STATS, 0x240002800)
    reader.write_heap(pike_addr, bytes(pike_unit))

    # 5. Populate Server pGame UnitHashTables (+0x2230 Players, +0x2630 Monsters, +0x2E30 Items)
    pgame_buf = bytearray(0x3800)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_PLAYERS + (1 & 0x7F) * 8, player_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_MONSTERS + (77 & 0x7F) * 8, valk_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (101 & 0x7F) * 8, quiver_item_addr)
    struct.pack_into("<Q", pgame_buf, OFFSET_PGAME_ITEMS + (202 & 0x7F) * 8, pike_addr)
    reader.write_heap(pgame_addr, bytes(pgame_buf))

    # Also populate Client UnitHashTable for Player
    struct.pack_into("<Q", reader.image, client_table_rva + (1 & 0x7F) * 8, player_addr)

    log_file = tmp_path / "memory_probe.log"
    summary = run_memory_probe_with_reader(
        reader=reader,
        log_path=log_file,
        file_version="3.4.95032.0",
        sha256_hex="deadbeef" * 8,
    )

    assert summary.success is True
    assert summary.pattern_hit is True
    assert any(qty == 387 for _, qty in summary.arrow_quantities)
    assert summary.valkyrie_item_count == 1

    log_text = log_file.read_text(encoding="utf-8")
    assert "3.4.95032.0" in log_text
    assert "WillemDafoeBow" in log_text
    assert "UnitAny+0x98" in log_text  # Proves shifted pInventory auto-discovery worked!
    assert "387" in log_text
    assert "Valkyrie (女武神)" in log_text
    assert "Amplify Damage (伤害加深" in log_text
    assert "245" in log_text


def test_pattern_miss_gracefully_logs_pe_sections(tmp_path: Path) -> None:
    reader = FakeProcessMemoryReader()
    _build_minimal_pe_header(reader.image)

    log_file = tmp_path / "memory_probe.log"
    summary = run_memory_probe_with_reader(reader=reader, log_path=log_file)

    assert summary.success is True
    assert summary.pattern_hit is False
    text = log_file.read_text(encoding="utf-8")
    assert "[PATTERN_MISS]" in text
    assert ".text" in text
    assert ".data" in text


def test_page_edge_statlist_and_parent_backptr_child_affixes() -> None:
    """Verify child affix StatList at +0x138 with dwOwnerId=0 (matched via pParent@+0x68) & strict page edge."""

    class StrictPageEdgeReader(FakeProcessMemoryReader):
        def read_bytes(self, address: int, size: int) -> bytes | None:
            for block_start, block_data in self.heap.items():
                block_end = block_start + len(block_data)
                if block_start <= address < block_end:
                    # Emulate Win32 ERROR_PARTIAL_COPY when read crosses uncommitted page end!
                    if address + size > block_end:
                        return None
                    rel = address - block_start
                    return block_data[rel : rel + size]
            return super().read_bytes(address, size)

    reader = StrictPageEdgeReader()
    item_addr = 0x250001000
    root_sl_addr = 0x250002000
    # Place 0x88-byte child StatList right at the end of a 4KB page (0x250003F78..0x250004000)!
    child_sl_addr = 0x250003F78
    entries_addr = 0x250005000

    # +2 Amazon Skills (stat_id=83, layer=0, val=2) & +19 All Res / Fire Res (stat_id=39, val=19)
    raw_entries = struct.pack("<HHi", 0, 83, 2) + struct.pack("<HHi", 0, 39, 19)
    reader.write_heap(entries_addr, raw_entries)

    # Child StatList has dwOwnerId=0 (no explicit item GUID), but pParent@+0x68 == root_sl_addr,
    # and non-zero compiler alignment padding (0xDEADBEEF) at +0x3C!
    child_buf = bytearray(0x88)
    struct.pack_into("<II", child_buf, 0x08, UNIT_ITEM, 0)
    struct.pack_into("<I", child_buf, 0x1C, 0x40)
    struct.pack_into("<QHHI", child_buf, 0x30, entries_addr, 2, 4, 0xDEADBEEF)
    struct.pack_into("<Q", child_buf, 0x68, root_sl_addr)
    reader.write_heap(child_sl_addr, bytes(child_buf))

    root_buf = bytearray(0x110)
    struct.pack_into("<II", root_buf, 0x08, UNIT_ITEM, 603)
    struct.pack_into("<I", root_buf, 0x1C, 0x80000000)
    struct.pack_into("<Q", root_buf, 0xD0, child_sl_addr)  # Verified D2R 3.4 pMyLastList @ +0xD0!
    reader.write_heap(root_sl_addr, bytes(root_buf))

    item_buf = bytearray(0xC0)
    struct.pack_into("<IIII", item_buf, 0x00, UNIT_ITEM, 535, 603, 1)
    struct.pack_into("<Q", item_buf, OFFSET_UNIT_STATS, root_sl_addr)
    reader.write_heap(item_addr, bytes(item_buf))

    analyzer = D2RMemoryAnalyzer(reader)
    decoded = analyzer.read_unit_stats(item_addr, unit_type=UNIT_ITEM, unit_id=603)
    labels = [s.label for s in decoded]
    assert any("Amazon (亚马逊)" in lb and "+2" in lb for lb in labels)
    assert any("19" in lb for lb in labels)

