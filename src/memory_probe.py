"""Phase 2A Offline Read-Only Memory Probe for Diablo II: Resurrected (3.4.95032 / Warlock DLC).

 architectural highlights (Carbon Dual-Table Strategy):
1. STRICT READ-ONLY: Uses only Win32 `OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION)`
   and `ReadProcessMemory` / `VirtualQueryEx`. Never requests write permissions or injects code.
2. DUAL-TABLE DISCOVERY (Client + Single-Player Local Server):
   - Client `UnitHashTable` (resolved via D2R 3.x Module-Base-Relative `[r14 + rax*8 + disp32]`
     as well as legacy RIP-relative AOB patterns): holds local player & client-replicated items.
   - Offline Server `pGame` (resolved via RIP-relative `currentGame` AOB patterns + structural
     bucket scoring at `pGame + 0x2230..0x3230`): holds authoritative server-side `UnitAny`
     entities—CRITICAL for summoned **Valkyrie**, whose rolled Rare/Magic items (`pInventory` +
     full `StatList` affixes) exist only on the Server `UnitAny` and are not synced to Client UI!
3. SELF-HEALING OFFSET DIAGNOSTICS:
   - Automatically verifies Blizzard's `Inventory` magic signature (`0x01020304`) across
     `UnitAny + 0x70..0xE0` in case patch 3.4 shifted `pInventory` from `+0x90`.
   - Recovers owned items via BOTH `pInventory -> pFirstItem -> pNextItem` linked-list traversal
     AND reverse owner-ID / owner-inventory matching across `UNIT_ITEM (4)` hash buckets.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import logging
import math
from pathlib import Path
import struct
import sys
import threading
import time
from typing import Protocol

from src.d2r_monster_dict import (
    ACT_AND_UBER_BOSS_IDS,
    AURA_SKILL_INFO,
    BIND_DEMON_REPLACED_AURA_MAP,
    DEMON_SPECIES_TXT_IDS,
    HOSTILE_EXP_MONSTER_IDS,
    LEVEL_ACT_MAP,
    LEVEL_NAMES_I18N,
    MERCENARY_TXT_IDS,
    MONLVL_SCALE_TABLE,
    MONSTER_BLOCK_INFO,
    MONSTER_COMBAT_INFO,
    MONSTER_INNATE_RES_TABLE,
    MONSTER_SPECIES_I18N,
    MONUMOD_INFO,
    NON_BINDABLE_PET_TXT_IDS,
    STATE_BIND_DEMON_CASTER,
    STATE_BIND_DEMON_UNDERLING,
    STATE_RESIST_FIRE,
    STATE_SHRINE_RES_FIRE,
    SUPERUNIQUE_NAMES_I18N,
    TOWN_LEVEL_IDS,
    TXT_WARLOCK_TAINTED,
    WARLOCK_FIXED_DEMON_TXT_IDS,
    get_level_name_i18n,
    is_town_level_id,
)
from src.paths import get_app_dir

logger = logging.getLogger(__name__)

# In-process cache: (pid, base_address) -> (client_table_addr, client_pat_name, ppgame_addr, pgame_pat_name)
_PATTERN_CACHE: dict[tuple[int, int], tuple[int, str, int, str]] = {}
# Tracks `(pid, base_address)` keys whose `ppgame_addr` has been live-validated (`g_score > 0`) inside a map
_VERIFIED_LIVE_PGAME_KEYS: set[tuple[int, int]] = set()
# Throttles `.text` re-scans while `D2R.exe` is still unpacking `.text` at title screen / startup
_LAST_UNVERIFIED_SCAN_AT: dict[tuple[int, int], float] = {}
_UNVERIFIED_SCAN_ATTEMPTS: dict[tuple[int, int], int] = {}
_INGAME_RESCAN_COUNTS: dict[tuple[int, int], int] = {}
# Cached verified `(off_path, off_room1, off_room2, off_level, off_level_no)` per `(pid, base_address)`
_VERIFIED_LEVEL_OFFSETS: dict[tuple[int, int], tuple[int, int, int, int, int]] = {}
IS_WINDOWS = sys.platform == "win32"

# User-mode valid canonical x64 pointer bounds on Windows
MIN_USER_ADDR = 0x10000
MAX_USER_ADDR = 0x7FFFFFFFFFFF

# Classic & D2R 3.x constants
INVENTORY_MAGIC_SIGNATURE = 0x01020304
UNIT_PLAYER = 0
UNIT_MONSTER = 1
UNIT_OBJECT = 2
UNIT_MISSILE = 3
UNIT_ITEM = 4

UNIT_HASH_BUCKETS = 128
MAX_CHAIN_STEPS = 500
MAX_STATS_PER_ARRAY = 256

# Standard D2R 3.x UnitAny offsets (with runtime self-probing fallbacks)
OFFSET_UNIT_TYPE = 0x00       # uint32
OFFSET_UNIT_TXT = 0x04        # uint32 (dwTxtFileNo)
OFFSET_UNIT_ID = 0x08         # uint32 (dwUnitId)
OFFSET_UNIT_MODE = 0x0C       # uint32 (dwMode)
OFFSET_UNIT_DATA = 0x10       # uintptr_t (PlayerData* / MonsterData* / ItemData*)
OFFSET_UNIT_STATS = 0x88      # uintptr_t (StatListEx*)
OFFSET_UNIT_INVENTORY = 0x90  # uintptr_t (Inventory*)
OFFSET_UNIT_SKILLS = 0x108    # uintptr_t (D2SkillListStrc* pSkills, self-probed across +0x98..+0x148)
OFFSET_CLIENT_NEXT = 0x150    # uintptr_t (Client UnitHashTable next pointer)
OFFSET_SERVER_NEXT = 0x158    # uintptr_t (Server pGame UnitTable next pointer)

CLASS_ID_AMAZON = 0
CLASS_ID_WARLOCK = 7

# StatListEx internal offsets (verified from live D2R 3.4.29496.0 slab dump:
# sizeof(D2StatListStrc) == 0x80 bytes, sizeof(D2StatListExStrc) == 0x110 bytes!)
SIZEOF_STATLIST_BASE = 0x80
SIZEOF_STATLIST_EX = 0x110
OFFSET_STATLIST_BASE_ARR = 0x30   # BaseStats: 24B <QQQ> (pStat, uint64 nStatCount, uint64 nStatCap)
OFFSET_STATLIST_EXTRA_ARR = 0x80  # Legacy/synthetic extra array slot
OFFSET_STATLIST_MYLAST = 0xD0     # D2StatListStrc* pMyLastList (child affix list tail)
OFFSET_STATLIST_MYSTATS = 0xD8    # D2StatListStrc* pMyStats (child affix list head)
OFFSET_STATLIST_FULL_ARR = 0xE8   # Verified D2R 3.4 FullStats: 24B <QQQ> at +0xE8..+0xFF

# Server pGame internal UnitHashTable offsets (D2R 3.x x64, 128 * 8 = 0x400 stride each)
OFFSET_PGAME_PLAYERS = 0x2230
OFFSET_PGAME_MONSTERS = 0x2630
OFFSET_PGAME_OBJECTS = 0x2A30
OFFSET_PGAME_ITEMS = 0x2E30
OFFSET_PGAME_MISSILES = 0x3230

# Classic Monster txtFileNo IDs (monstats.txt)
TXT_VALKYRIE = 357

# Verified Quiver, Bow, and Crossbow txtFileNo IDs (D2R 3.4.29496.0 weapons.txt & misc.txt)
TXT_ARROWS = 541
TXT_BOLTS = 543
BOW_TXT_IDS: frozenset[int] = frozenset(
    set(range(68, 76))      # Normal Bows (Short Bow .. Long War Bow)
    | set(range(161, 169))  # Exceptional Bows (Edge Bow .. Gothic Bow)
    | set(range(264, 272))  # Elite Bows (Spider Bow .. Hydra Bow; Diamond Bow=268)
    | {282, 283, 292, 293, 302, 303}  # Amazon Bows (Stag/Reflex, Ashwood/Ceremonial, Matriarchal=302/GMB=303)
)
CROSSBOW_TXT_IDS: frozenset[int] = frozenset(
    set(range(76, 80))      # Normal Crossbows
    | set(range(169, 173))  # Exceptional Crossbows
    | set(range(272, 276))  # Elite Crossbows
)
RELEVANT_AMMO_AND_BOW_TXT_IDS: frozenset[int] = (
    frozenset({TXT_ARROWS, TXT_BOLTS}) | BOW_TXT_IDS | CROSSBOW_TXT_IDS
)
KNOWN_SUMMON_OR_MERC_TXT: dict[int, str] = {
    271: "Act 1 Rogue Mercenary (罗格佣兵)",
    338: "Act 2 Desert Mercenary (米山/沙漠佣兵)",
    356: "Decoy (诱饵)",
    357: "Valkyrie (女武神)",
    359: "Act 3 Iron Wolf Mercenary (铁狼佣兵)",
    289: "Clay Golem (粘土石魔)",
    290: "Blood Golem (鲜血石魔)",
    291: "Iron Golem (钢铁石魔 - 带献祭装备!)",
    292: "Fire Golem (火焰石魔)",
    417: "Shadow Warrior (影子战士)",
    418: "Shadow Master (影子大师 - 带随机装备!)",
    560: "Act 5 Barbarian Mercenary (野蛮人佣兵)",
    561: "Act 5 Barbarian Mercenary (双持野蛮人佣兵)",
}

PLAYER_CLASS_NAMES: dict[int, str] = {
    0: "Amazon (亚马逊)",
    1: "Sorceress (法师)",
    2: "Necromancer (死灵法师)",
    3: "Paladin (圣骑士)",
    4: "Barbarian (野蛮人)",
    5: "Druid (德鲁伊)",
    6: "Assassin (刺客)",
    7: "Warlock (术士 DLC)",
}

ITEM_QUALITY_NAMES: dict[int, str] = {
    1: "Inferior (劣等的)",
    2: "Normal (普通白板)",
    3: "Superior (特等的)",
    4: "Magic (蓝色魔法)",
    5: "Set (绿色套装)",
    6: "Rare (黄色稀有)",
    7: "Unique (暗金独特)",
    8: "Crafted (橙色手工)",
    9: "Tempered (淬炼)",
}

BODY_LOC_NAMES: dict[int, str] = {
    0: "None/Grid (背包或未穿戴)",
    1: "Head (头盔)",
    2: "Neck (项链)",
    3: "Torso (盔甲)",
    4: "RightArm (主手槽1 - 弓/武器/箭袋)",
    5: "LeftArm (副手槽1 - 箭袋/盾/副武器)",
    6: "RightRing (右戒指)",
    7: "LeftRing (左戒指)",
    8: "Belt (腰带)",
    9: "Feet (鞋子)",
    10: "Gloves (手套)",
    11: "SwapRight (切手主槽2)",
    12: "SwapLeft (切手副槽2)",
}

# Common D2R 3.4 txtFileNo base item names (verified from live 3.4.29496.0 probe!)
KNOWN_ITEM_TXT_NAMES: dict[int, str] = {
    99: " Gull / Unique Swap Weapon",
    182: "Lance (长枪)",
    252: "War Pike (战枪 - 女武神顶级武器底材)",
    254: "Colossus Voulge (巨神之斧)",
    268: "Diamond Bow (钻石弓 - 升级版狂巫之弦底材)",
    281: "Blade Bow (刀锋弓)",
    282: "Great Bow (巨弓)",
    292: "Gothic Bow / Unique Bow",
    302: "Matriarchal Bow (大院长之弓 - 迷雾底材)",
    327: "Mage Plate / Archon Armor",
    354: "Crown of Thieves (盗贼皇冠底材)",
    373: "Mercenary Treachery/Hustle Armor",
    389: "War Boots (战靴 - 蚀肉骑士底材)",
    394: "War Belt (巨战腰带 - 雷神之力底材)",
    418: "Tiara (三重冠 - 女武神头环)",
    419: "Diadem (权冠)",
    428: "Corona / Crown (佣兵头盔)",
    442: "Sacred Armor (神圣盔甲 - 女武神顶级重甲)",
    450: "Bramble Mitts (荆棘连指手套 - 按手礼底材)",
    453: "Crusader Gauntlets (十字军铁手套 - 女武神手套)",
    459: "Myrmidon Greaves (急速靴 - 女武神鞋子)",
    464: "Colossus Girdle (巨神腰带 - 女武神腰带)",
    531: "Healing/Mana Potion (药水)",
    533: "Tome of Identify (辨识书)",
    534: "Tome of Town Portal (回城书)",
    535: "Amulet (项链)",
    537: "Ring (戒指)",
    541: "Arrows (箭矢)",
    543: "Bolts (弩箭)",
    558: "Key (钥匙)",
    618: "Small Charm (小护身符)",
    619: "Large Charm (大型护身符)",
    620: "Grand Charm (超大型护身符)",
}

# Human-readable Diablo II StatID dictionary (ItemStatCost.txt)
STAT_NAMES: dict[int, str] = {
    0: "力量 (Strength)",
    1: "精力 (Energy)",
    2: "敏捷 (Dexterity)",
    3: "体能 (Vitality)",
    6: "当前生命 (HP>>8)",
    7: "最大生命 (MaxHP>>8)",
    8: "当前法力 (Mana>>8)",
    9: "最大法力 (MaxMana>>8)",
    16: "增强防御% (Enhanced Defense %)",
    17: "增强最大伤害% (Enhanced Max Damage %)",
    18: "增强最小伤害% (Enhanced Min Damage %)",
    19: "攻击准确率 (Attack Rating)",
    20: "格挡率% (Increased Blocking %)",
    21: "最小单手伤害 (+Min 1H Dmg)",
    22: "最大单手伤害 (+Max 1H Dmg)",
    23: "最小双手伤害 (+Min 2H Dmg)",
    24: "最大双手伤害 (+Max 2H Dmg)",
    25: "增强伤害% (+Damage %)",
    31: "基础防御 (+Defense)",
    34: "物理伤害减免 (DR Flat)",
    35: "魔法伤害减免 (MDR Flat)",
    36: "物理伤害减免% (DR %)",
    39: "火焰抗性% (Fire Res %)",
    41: "闪电抗性% (Lightning Res %)",
    43: "冰寒抗性% (Cold Res %)",
    45: "毒素抗性% (Poison Res %)",
    67: "移速惩罚/加成% (Armor/Velocity %)",
    48: "附加火焰最小伤害 (Fire Min Dmg)",
    49: "附加火焰最大伤害 (Fire Max Dmg)",
    50: "附加闪电最小伤害 (Light Min Dmg)",
    51: "附加闪电最大伤害 (Light Max Dmg)",
    52: "附加魔法最小伤害 (Magic Min Dmg)",
    53: "附加魔法最大伤害 (Magic Max Dmg)",
    54: "附加冰寒最小伤害 (Cold Min Dmg)",
    55: "附加冰寒最大伤害 (Cold Max Dmg)",
    56: "冰冷持续帧数 (Cold Length Frames)",
    57: "附加毒素最小伤害/帧 (Poison Min/Frame)",
    58: "附加毒素最大伤害/帧 (Poison Max/Frame)",
    59: "中毒持续帧数 (Poison Length Frames)",
    60: "生命窃取% (Life Stolen %)",
    62: "法力窃取% (Mana Stolen %)",
    68: "攻击速度加成 (Skill IAS)",
    70: "数量/弹药数 (Quantity)",
    72: "当前耐久度 (Durability)",
    73: "最大耐久度 (Max Durability)",
    74: "生命回复 (Replenish Life)",
    75: "最大耐久度加成% (+Max Durability %)",
    78: "攻击者受到伤害 (Attacker Takes Damage)",
    79: "额外金币获取% (Gold Find %)",
    80: "寻获魔法物品率% (Magic Find %)",
    81: "击退 (Knockback)",
    83: "职业全技能等级 (+Class Skills)",
    86: "击杀恢复生命 (+Life After Each Kill)",
    89: "照亮范围 (+Light Radius)",
    91: "需求降低% (Requirements -%)",
    92: "等级需求 (+Level Req)",
    93: "提升攻击速度% (IAS %)",
    96: "高跑/移速% (FRW %)",
    99: "快速打击恢复% (FHR %)",
    102: "快速格挡速度% (FBR %)",
    105: "快速施法速度% (FCR %)",
    107: "单一技能加成 (+Single Skill)",
    110: "毒素持续时间减少% (PLR %)",
    112: "击中使怪物逃跑% (Hit Causes Monster to Flee)",
    113: "击中致盲目标 (Hit Blinds Target)",
    114: "受损生命转化为法力% (Damage Taken Goes To Mana %)",
    115: "无视目标防御 (Ignore Target's Defense)",
    116: "-目标防御% (-% Target Defense)",
    117: "防止怪物自疗 (Prevent Monster Heal)",
    118: "冰冻时间减半 (Half Freeze Duration)",
    119: "攻击准确率加成% (Bonus to AR %)",
    121: "对恶魔伤害% (+% Damage to Demons)",
    122: "对不死生物伤害% (+% Damage to Undead)",
    123: "对恶魔准确率 (+AR vs Demons)",
    124: "对不死准确率 (+AR vs Undead)",
    126: "元素技能等级 (+Elemental Skills)",
    127: "所有技能等级 (+All Skills)",
    128: "攻击者受到闪电伤害 (Attacker Takes Light Dmg)",
    134: "冻结目标 (Freezes Target)",
    135: "撕开伤口几率% (Open Wounds %)",
    136: "粉碎性打击几率% (Crushing Blow %)",
    138: "击杀恢复法力 (+Mana After Each Kill)",
    141: "致命攻击几率% (Deadly Strike %)",
    142: "火焰吸收% (Fire Absorb %)",
    143: "火焰吸收 (Fire Absorb)",
    144: "闪电吸收% (Lightning Absorb %)",
    145: "闪电吸收 (Lightning Absorb)",
    146: "魔法吸收% (Magic Absorb %)",
    147: "魔法吸收 (Magic Absorb)",
    148: "冰寒吸收% (Cold Absorb %)",
    149: "冰寒吸收 (Cold Absorb)",
    150: "减慢目标速度% (Slows Target %)",
    152: "无法破坏 (Indestructible)",
    153: "无法冰冻 (Cannot Be Frozen)",
    156: "穿透攻击% (Piercing Attack %)",
    188: "单系技能加成 (+Skill Tab)",
    194: "镶孔数量 (Sockets)",
    195: "攻击时触发技能 (CTC on Attack)",
    196: "击杀时触发技能 (CTC on Kill)",
    197: "阵亡时触发技能 (CTC on Death)",
    198: "击中时触发技能 (CTC on Striking)",
    199: "升级时触发技能 (CTC on Level-Up)",
    201: "受击时触发技能 (CTC When Struck)",
    214: "随角色等级增加防御 (+Def/clvl)",
    216: "随角色等级增加生命 (+Life/clvl)",
    218: "随角色等级增加最大伤害 (+MaxDmg/clvl - 愚人词缀一半)",
    224: "随角色等级增加准确率 (+AR/clvl - 愚人词缀另一半)",
    225: "随角色等级增加最大伤害&准确率 (Fool's Mod 愚人词缀!)",
    252: "自动恢复耐久度 (Repairs Durability)",
    253: "自动补充数量 (Replenishes Quantity)",
}

# Notable CTC skill IDs for Valkyrie / Mercenary gossip!
CTC_SKILL_NAMES: dict[int, str] = {
    38: "Charged Bolt (充能弹)",
    42: "Static Field (静态力场)",
    44: "Frost Nova (霜之新星)",
    48: "Nova (新星)",
    49: "Lightning (闪电)",
    53: "Chain Lightning (连锁闪电)",
    59: "Blizzard (暴风雪)",
    64: "Frozen Orb (冰封球)",
    66: "Amplify Damage (伤害加深 —— 神级破物免大奖!!)",
    71: "Dim Vision (微暗灵视)",
    72: "Weaken (削弱)",
    76: "Iron Maiden (钢铁处女)",
    77: "Terror (恐惧)",
    78: "Bone Wall (骨墙)",
    82: "Life Tap (偷取生命)",
    87: "Decrepify (衰老 —— 控场破免大奖!!)",
    91: "Lower Resist (降低抵抗)",
    225: "Firestorm (火焰风暴)",
    245: "Twister (小旋风)",
    278: "Venom (淬毒)",
}


def is_valid_user_ptr(addr: int) -> bool:
    """Return True if `addr` is within canonical Windows x64 user-mode virtual address bounds."""
    return MIN_USER_ADDR < addr < MAX_USER_ADDR


@dataclass(frozen=True, slots=True)
class PatternSpec:
    """AOB signature candidate definition."""

    name: str
    category: str          # "client_unit_table" | "server_pgame"
    mode: str              # "module_relative" | "rip_relative"
    signature: str         # IDA-style hex string e.g. "48 03 C7 49 8B 8C C6"
    disp_offset: int       # Byte offset from pattern start to int32/uint32 displacement
    instr_end_offset: int = 0   # For rip_relative: total instruction length (end of disp32)
    addr_adjust: int = 0        # Optional constant added to resolved target


# Candidate AOB signatures covering D2R 2.x, 3.x, and 3.4.95032 (Warlock DLC)
CANDIDATE_PATTERNS: tuple[PatternSpec, ...] = (
    # --- Group A: Client UnitHashTable ---
    # 1. D2R 3.x MSVC ImageBase-relative (`add rax, rdi; mov rcx, [r14 + rax*8 + RVA]`)
    PatternSpec(
        name="client-unit-hash-v3-r14",
        category="client_unit_table",
        mode="module_relative",
        signature="48 03 C7 49 8B 8C C6",
        disp_offset=7,
    ),
    # 2. Variant register allocation (`add rax, r?; mov r?, [r12..r15 + rax*8 + RVA]`)
    PatternSpec(
        name="client-unit-hash-v3-altreg",
        category="client_unit_table",
        mode="module_relative",
        signature="48 03 C7 49 8B ? C7",
        disp_offset=7,
    ),
    # 3. Classic D2R 2.5-2.7 d2go / MapAssist module-relative (`48 03 C7 49 8B 8C C6` / `48 8D ...`)
    PatternSpec(
        name="client-unit-hash-2x-shift",
        category="client_unit_table",
        mode="module_relative",
        signature="48 C1 E0 07 49 8B 8C 06",
        disp_offset=8,
    ),
    # 4. RIP-relative LEA candidate (`lea rcx/rdx, [rip + disp32]` before `* 0x400` unit table index)
    PatternSpec(
        name="client-unit-hash-rip-lea-shl10",
        category="client_unit_table",
        mode="rip_relative",
        signature="48 8D 0D ? ? ? ? 48 C1 E0 0A 48 03 C8",
        disp_offset=3,
        instr_end_offset=7,
    ),
    PatternSpec(
        name="client-unit-hash-rip-lea-rdx",
        category="client_unit_table",
        mode="rip_relative",
        signature="48 8D 15 ? ? ? ? 48 C1 E0 0A 48 03 D0",
        disp_offset=3,
        instr_end_offset=7,
    ),
    # --- Group B: Offline Single-Player Server `pGame` (`currentSinglePlayerGameAddress`) ---
    # Essential for reading Valkyrie's server-authoritative rolled Rare/Magic items!
    PatternSpec(
        name="server-pgame-v1-strict",
        category="server_pgame",
        mode="rip_relative",
        signature="48 89 05 ? ? ? ? 48 85 C0 0F 84 ? ? ? ? 44 8B C7",
        disp_offset=3,
        instr_end_offset=7,
    ),
    PatternSpec(
        name="server-pgame-v2-branch",
        category="server_pgame",
        mode="rip_relative",
        signature="48 89 05 ? ? ? ? 48 85 C0 0F 84 ? ? ? ?",
        disp_offset=3,
        instr_end_offset=7,
    ),
    PatternSpec(
        name="server-pgame-v3-movtest",
        category="server_pgame",
        mode="rip_relative",
        signature="48 89 05 ? ? ? ? 48 85 C0 74",
        disp_offset=3,
        instr_end_offset=7,
    ),
)


class ProcessMemoryReader(Protocol):
    """Abstract read-only memory reader (enables deterministic unit testing on macOS/Linux)."""

    @property
    def pid(self) -> int: ...

    @property
    def base_address(self) -> int: ...

    @property
    def image_size(self) -> int: ...

    @property
    def exe_path(self) -> str: ...

    def read_bytes(self, address: int, size: int) -> bytes | None: ...

    def read_module_image(self) -> tuple[bytes, int]: ...

    def close(self) -> None: ...


@dataclass(slots=True)
class PeSectionInfo:
    name: str
    virtual_address: int
    virtual_size: int
    characteristics: int


@dataclass(slots=True)
class DecodedStat:
    stat_id: int
    layer: int
    value: int
    label: str


@dataclass(slots=True)
class DecodedItem:
    unit_addr: int
    unit_id: int
    txt_file_no: int
    quality: int
    quality_name: str
    body_loc: int
    body_loc_name: str
    inv_page: int
    item_level: int
    quantity: int | None
    stats: list[DecodedStat] = field(default_factory=list)
    base_stats: list[DecodedStat] = field(default_factory=list)
    affix_stats: list[DecodedStat] = field(default_factory=list)
    full_stats: list[DecodedStat] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class BowAmmoSnapshot:
    """Lightweight live Bow/Crossbow ammo snapshot polled every 500ms."""

    attached: bool = False
    in_game: bool = False
    should_show: bool = False
    ammo_kind: str = "arrows"  # "arrows" | "bolts"
    equipped_qty: int = 0
    reserve_qty: int = 0
    character_name: str = ""
    game_session_id: int = 0


@dataclass(slots=True)
class ValkyrieSnapshot:
    """Live snapshot of the active summoned Valkyrie and her rolled items."""

    attached: bool = False
    in_game: bool = False
    found: bool = False
    unit_id: int = 0
    hp: int | None = None
    max_hp: int | None = None
    items: list[DecodedItem] = field(default_factory=list)
    error_detail: str = ""


@dataclass(slots=True)
class ValkyrieReport:
    source_table: str  # "Server (pGame)" | "Client (UnitHashTable)"
    unit_addr: int
    unit_id: int
    txt_file_no: int
    monster_label: str
    inventory_addr: int
    inventory_offset_used: int
    hp: int | None
    max_hp: int | None
    items: list[DecodedItem] = field(default_factory=list)


@dataclass(slots=True)
class ProbeSummary:
    success: bool
    pattern_hit: bool
    short_message: str
    log_path: Path
    arrow_quantities: list[tuple[str, int]] = field(default_factory=list)
    valkyrie_count: int = 0
    valkyrie_item_count: int = 0
    bound_demon_found: bool = False


@dataclass(slots=True)
class DecodedSkill:
    """Single skill entry decoded from a unit's `pSkills -> pFirstSkill` linked list."""

    skill_id: int
    skill_level: int
    skill_mode: int = 0
    raw_dwords: tuple[int, ...] = ()


@dataclass(slots=True)
class DecodedStateNode:
    """Child `D2StatListStrc` (`0x80` bytes) state/buff node attached to an Actor's `StatListEx`."""

    state_id: int
    owner_type: int
    owner_id: int
    stats: dict[tuple[int, int], int] = field(default_factory=dict)
    header_dwords: tuple[int, ...] = ()


@dataclass(slots=True)
class BoundDemonAuraInfo:
    """Resolved aura skill, exact skill level, and live buff stats for a Warlock's Bound Demon."""

    skill_id: int
    skill_level: int
    state_id: int = 0
    level_source: str = "skill_list"  # "skill_list" | "state_formula" | "state_only"
    live_effect_stats: dict[int, int] = field(default_factory=dict)
    replaced_from_skill_id: int = 0
    replaced_from_level: int = 0


@dataclass(slots=True)
class BoundDemonSnapshot:
    """Live server-authoritative snapshot of a Warlock's wild Bound Demon (`Bind Demon`, Skill 382)."""

    attached: bool = False
    in_game: bool = False
    found: bool = False
    player_class_id: int = CLASS_ID_WARLOCK
    player_name: str = ""
    unit_id: int = 0
    unit_addr: int = 0
    txt_file_no: int = 0
    monster_type_flags: int = 0
    superunique_id: int | None = None
    has_bind_state: bool = False
    level: int = 0
    hp: int | None = None
    max_hp: int | None = None
    defense: int = 0
    damage_percent: int = 0
    attack_rating: int = 0
    velocity_percent: int = 0
    attack_rate: int = 0
    block_pct: int = 0
    block_source: str = "none"  # "dynamic" | "shield" | "innate" | "no_shield" | "none"
    static_shield_block_pct: int = 0
    res_physical: int = 0
    res_magic: int = 0
    res_fire: int = 0
    res_fire_raw: int = 0
    tainted_fire_res_stripped: int = 0
    res_light: int = 0
    res_cold: int = 0
    res_poison: int = 0
    enchants: list[int] = field(default_factory=list)
    skills: list[DecodedSkill] = field(default_factory=list)
    auras: list[BoundDemonAuraInfo] = field(default_factory=list)
    active_states: list[int] = field(default_factory=list)
    # Single-hit physical & elemental combat damage breakdown
    base_a1_min: int = 0
    base_a1_max: int = 0
    base_a2_min: int = 0
    base_a2_max: int = 0
    flat_normal_damage: int = 0   # Stat#111 `item_normaldamage` (Bind Demon Grief-style flat +Dmg!)
    phys_a1_min: int = 0
    phys_a1_max: int = 0
    phys_a2_min: int = 0
    phys_a2_max: int = 0
    damage_source: str = "none"   # "memory_stats" | "casc_table" | "none"
    elem_fire_min: int = 0
    elem_fire_max: int = 0
    elem_light_min: int = 0
    elem_light_max: int = 0
    elem_cold_min: int = 0
    elem_cold_max: int = 0
    elem_magic_min: int = 0
    elem_magic_max: int = 0
    elem_poison_total: int = 0
    elem_poison_sec: int = 0
    spectral_hit_min: int = 0
    spectral_hit_max: int = 0
    crushing_blow_pct: int = 0
    crit_pct: int = 0
    own_damage_percent: int = 0
    smite_stun_frames: int = 0
    error_detail: str = ""


@dataclass(slots=True)
class CompanionGossipResult:
    """Class-dispatched `F10` companion inspection result (Amazon Valkyrie vs Warlock Bound Demon)."""

    attached: bool = False
    in_game: bool = False
    player_class_id: int | None = None
    player_name: str = ""
    kind: str = "none"  # "valkyrie" | "bound_demon" | "unsupported_class" | "none"
    valkyrie: ValkyrieSnapshot | None = None
    bound_demon: BoundDemonSnapshot | None = None
    error_detail: str = ""


def parse_ida_pattern(signature: str) -> list[int]:
    """Parse an IDA-style AOB string (`'48 89 05 ? ? ? ?'`) into ints (`0..255`, or `-1` for wildcard)."""
    tokens = signature.strip().split()
    out: list[int] = []
    for tok in tokens:
        if "?" in tok:
            out.append(-1)
        else:
            out.append(int(tok, 16) & 0xFF)
    return out


def scan_pattern_offsets(data: bytes, pattern: list[int], max_matches: int = 32) -> list[int]:
    """Fast wildcard AOB scan returning matching byte offsets within `data`.

    Selects the longest contiguous non-wildcard byte sequence as the C-level `bytes.find()`
    anchor so ubiquitous x64 prefix bytes like `0x48` (`REX.W`) do not trigger millions of
    Python loop iterations across a 30MB `.text` section!
    """
    if not data or not pattern or len(data) < len(pattern):
        return []

    pat_len = len(pattern)
    best_run_start = -1
    best_run_len = 0
    cur_start = -1
    cur_len = 0
    for idx, val in enumerate(pattern):
        if val >= 0:
            if cur_len == 0:
                cur_start = idx
            cur_len += 1
            if cur_len > best_run_len:
                best_run_len = cur_len
                best_run_start = cur_start
        else:
            cur_len = 0

    if best_run_len == 0:
        return [0]

    anchor_idx = best_run_start
    anchor_bytes = bytes(pattern[anchor_idx : anchor_idx + best_run_len])
    anchor_end = anchor_idx + best_run_len

    matches: list[int] = []
    limit = len(data) - pat_len
    search_pos = anchor_idx
    max_anchor_pos = limit + anchor_idx

    while search_pos <= max_anchor_pos:
        found_at = data.find(anchor_bytes, search_pos)
        if found_at < 0 or found_at > max_anchor_pos:
            break
        cand_start = found_at - anchor_idx

        ok = True
        for j in range(pat_len):
            if anchor_idx <= j < anchor_end:
                continue
            pv = pattern[j]
            if pv >= 0 and data[cand_start + j] != pv:
                ok = False
                break
        if ok:
            matches.append(cand_start)
            if len(matches) >= max_matches:
                break
        search_pos = found_at + 1

    return matches


def resolve_pattern_target(
    image: bytes,
    module_base: int,
    match_rva: int,
    spec: PatternSpec,
) -> int | None:
    """Compute target virtual address from an AOB match using either Module-Relative or RIP-Relative math."""
    disp_pos = match_rva + spec.disp_offset
    if disp_pos < 0 or disp_pos + 4 > len(image):
        return None

    if spec.mode == "module_relative":
        # Signed or unsigned 32-bit RVA added to module_base (e.g. `mov rcx, [r14 + rax*8 + RVA]`)
        (rva_disp,) = struct.unpack_from("<i", image, disp_pos)
        if rva_disp <= 0:
            return None
        return module_base + rva_disp + spec.addr_adjust

    if spec.mode == "rip_relative":
        (rel_disp,) = struct.unpack_from("<i", image, disp_pos)
        instr_end = spec.instr_end_offset if spec.instr_end_offset > 0 else (spec.disp_offset + 4)
        return module_base + match_rva + instr_end + rel_disp + spec.addr_adjust

    return None


def parse_pe_sections_from_image(image: bytes) -> list[PeSectionInfo]:
    """Extract `.text`, `.rdata`, `.data` PE section headers from in-memory module bytes."""
    sections: list[PeSectionInfo] = []
    try:
        if len(image) < 0x400 or image[:2] != b"MZ":
            return sections
        (e_lfanew,) = struct.unpack_from("<I", image, 0x3C)
        if e_lfanew <= 0 or e_lfanew + 0x18 > len(image):
            return sections
        if image[e_lfanew : e_lfanew + 4] != b"PE\x00\x00":
            return sections

        (_, num_sections, _, _, _, size_opt_hdr, _) = struct.unpack_from(
            "<HHIIIHH", image, e_lfanew + 4
        )
        sec_table_off = e_lfanew + 4 + 20 + size_opt_hdr
        for i in range(min(num_sections, 24)):
            off = sec_table_off + i * 40
            if off + 40 > len(image):
                break
            raw_name = image[off : off + 8].split(b"\x00", 1)[0].decode("ascii", errors="replace")
            (vsize, vaddr, _, _, _, _, _, _, chars) = struct.unpack_from("<IIIIIIHHI", image, off + 8)
            sections.append(
                PeSectionInfo(
                    name=raw_name,
                    virtual_address=vaddr,
                    virtual_size=vsize,
                    characteristics=chars,
                )
            )
    except Exception as exc:
        logger.debug("PE section parse skipped: %s", exc)
    return sections


def decode_ctc_stat(stat_id: int, layer: int, value: int) -> str:
    """Decode Diablo II Chance-To-Cast `(layer, value)` encoding into human-readable skill & %."""
    # In D2 ItemStatCost (stats 195..201): `value` = % chance; `layer` packs `(skill_id << 6) | slvl`
    # (6 bits = 0..63 skill level, upper 10 bits = skill ID)!
    slvl = layer & 0x3F
    skill_id = layer >> 6
    skill_name = CTC_SKILL_NAMES.get(skill_id, f"Skill#{skill_id}")
    trigger_label = STAT_NAMES.get(stat_id, f"CTC#{stat_id}")
    return f"{trigger_label}: {value}% 几率施放 {slvl} 级 【{skill_name}】"


def format_stat_entry(stat_id: int, layer: int, value: int) -> DecodedStat:
    """Format a raw `(stat_id, layer, value)` entry into a readable D2R description."""
    if stat_id in {195, 196, 197, 198, 199, 201} and layer > 0:
        desc = decode_ctc_stat(stat_id, layer, value)
        return DecodedStat(stat_id=stat_id, layer=layer, value=value, label=desc)

    base_name = STAT_NAMES.get(stat_id, f"Stat#{stat_id}")
    if stat_id in {6, 7, 8, 9, 10, 11}:
        desc = f"{base_name}: {value >> 8} (raw={value})"
    elif stat_id == 204 and layer > 0:
        slvl = layer & 0x3F
        sk_id = layer >> 6
        cur_c = value & 0xFF
        max_c = (value >> 8) & 0xFF
        sk_name = CTC_SKILL_NAMES.get(sk_id, f"Skill#{sk_id}")
        desc = f"聚气技能 (Charged Skill): {slvl} 级 【{sk_name}】 ({cur_c}/{max_c} 聚气)"
    elif stat_id == 83:
        cls_name = PLAYER_CLASS_NAMES.get(layer, f"Class#{layer}")
        desc = f"{base_name} [{cls_name}]: +{value}"
    elif stat_id in {214, 216, 218, 224, 225}:
        per_lvl = value / 8.0
        desc = f"{base_name}: +{per_lvl:.3g}/每级 (raw={value})"
    elif layer != 0:
        desc = f"{base_name} [layer={layer}]: {value}"
    else:
        desc = f"{base_name}: {value}"
    return DecodedStat(stat_id=stat_id, layer=layer, value=value, label=desc)


# ---------------------------------------------------------------------------
# Reader Helpers Over `ProcessMemoryReader`
# ---------------------------------------------------------------------------


class D2RMemoryAnalyzer:
    """Safe, crash-proof D2R memory structure inspector working over any `ProcessMemoryReader`."""

    def __init__(self, reader: ProcessMemoryReader) -> None:
        self.r = reader

    def read_u32(self, addr: int) -> int | None:
        if not is_valid_user_ptr(addr):
            return None
        b = self.r.read_bytes(addr, 4)
        return struct.unpack("<I", b)[0] if b and len(b) == 4 else None

    def read_i32(self, addr: int) -> int | None:
        if not is_valid_user_ptr(addr):
            return None
        b = self.r.read_bytes(addr, 4)
        return struct.unpack("<i", b)[0] if b and len(b) == 4 else None

    def read_u64(self, addr: int) -> int | None:
        if not is_valid_user_ptr(addr):
            return None
        b = self.r.read_bytes(addr, 8)
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else None

    def is_heap_ptr(self, addr: int) -> bool:
        """Return True if `addr` is a canonical user pointer OUTSIDE the main `.exe` image."""
        if not is_valid_user_ptr(addr):
            return False
        mod_start = self.r.base_address
        mod_end = mod_start + self.r.image_size
        return not (mod_start <= addr < mod_end)

    def validate_client_unit_table(self, table_addr: int) -> tuple[int, dict[int, int]]:
        """Score a candidate Client `UnitHashTable` address (`5 types * 128 buckets * 8 bytes`)."""
        type_counts: dict[int, int] = {t: 0 for t in range(5)}
        if not is_valid_user_ptr(table_addr):
            return 0, type_counts

        raw = self.r.read_bytes(table_addr, 5 * UNIT_HASH_BUCKETS * 8)
        if not raw or len(raw) < 5 * UNIT_HASH_BUCKETS * 8:
            return 0, type_counts

        for utype in range(5):
            base_off = utype * UNIT_HASH_BUCKETS * 8
            for b_idx in range(UNIT_HASH_BUCKETS):
                (ptr,) = struct.unpack_from("<Q", raw, base_off + b_idx * 8)
                if ptr == 0:
                    continue
                if not self.is_heap_ptr(ptr):
                    continue
                hdr = self.r.read_bytes(ptr, 16)
                if not hdr or len(hdr) < 16:
                    continue
                u_type, txt_no, u_id, _ = struct.unpack("<IIII", hdr)
                if u_type == utype and u_id != 0xFFFFFFFF and txt_no < 200_000:
                    type_counts[utype] += 1

        score = (
            type_counts[UNIT_PLAYER] * 25
            + type_counts[UNIT_MONSTER] * 4
            + type_counts[UNIT_ITEM] * 3
            + type_counts[UNIT_OBJECT] * 2
        )
        return score, type_counts

    def validate_server_pgame(
        self,
        pgame_ptr_addr: int,
        *,
        allow_offset_sweep: bool = True,
    ) -> tuple[int, int, int, dict[int, int]]:
        """Dereference `*pgame_ptr_addr -> pGame` and locate/score Server `UnitHashTable` base offset.

        When `allow_offset_sweep=True`, auto-scans `pGame + 0x1800..0x3A00` in 0x10 steps if `0x2230`
        scores 0. Live 500ms polling passes `allow_offset_sweep=False` during AOB candidate screening
        and lobby/loading-screen checks so false-positive `.data` pointers or empty loading-screen
        `pGame` structs never trigger 544-offset blind sweeps!
        Returns `(pGame_addr, players_table_offset, score, type_counts)`.
        """
        empty = {t: 0 for t in range(5)}
        pgame = self.read_u64(pgame_ptr_addr)
        if pgame is None or not self.is_heap_ptr(pgame):
            return 0, 0, 0, empty

        # Try known 3.x offset 0x2230 first; only sweep 0x1800..0x3A00 when explicitly permitted
        if allow_offset_sweep:
            candidate_offsets = [OFFSET_PGAME_PLAYERS] + [
                off for off in range(0x1800, 0x3A00, 0x10) if off != OFFSET_PGAME_PLAYERS
            ]
        else:
            candidate_offsets = [OFFSET_PGAME_PLAYERS]

        for base_off in candidate_offsets:
            # Server layout order in pGame: Players(+0x000), Monsters(+0x400), Objects(+0x800), Items(+0xC00), Missiles(+0x1000)
            server_type_map = {
                UNIT_PLAYER: base_off + 0x000,
                UNIT_MONSTER: base_off + 0x400,
                UNIT_OBJECT: base_off + 0x800,
                UNIT_ITEM: base_off + 0xC00,
                UNIT_MISSILE: base_off + 0x1000,
            }
            block = self.r.read_bytes(pgame + base_off, 5 * 0x400)
            if not block or len(block) < 5 * 0x400:
                if base_off == OFFSET_PGAME_PLAYERS:
                    continue
                break

            counts: dict[int, int] = {t: 0 for t in range(5)}
            invalid_buckets = 0
            for utype, rel in server_type_map.items():
                sub_off = rel - base_off
                for b_idx in range(UNIT_HASH_BUCKETS):
                    (ptr,) = struct.unpack_from("<Q", block, sub_off + b_idx * 8)
                    if ptr == 0:
                        continue
                    if not self.is_heap_ptr(ptr):
                        invalid_buckets += 1
                        if invalid_buckets > 6:
                            break
                        continue
                    hdr = self.r.read_bytes(ptr, 16)
                    if not hdr or len(hdr) < 16:
                        continue
                    u_type, txt_no, u_id, _ = struct.unpack("<IIII", hdr)
                    if u_type == utype and u_id != 0xFFFFFFFF and txt_no < 200_000:
                        counts[utype] += 1
                if invalid_buckets > 6:
                    break

            if invalid_buckets <= 6 and (counts[UNIT_PLAYER] > 0 or counts[UNIT_MONSTER] > 0):
                score = (
                    counts[UNIT_PLAYER] * 30
                    + counts[UNIT_MONSTER] * 4
                    + counts[UNIT_ITEM] * 3
                    + counts[UNIT_OBJECT] * 2
                )
                if score >= 25:
                    # Extra guard for non-0x2230 blind sweeps: verify at least one genuine Player unit
                    # (with valid ASCII PlayerData name or 0x01020304 pInventory) so DirectX/UI heap
                    # buffers can NEVER false-positive during early D2R.exe `.text` unpacking!
                    if base_off != OFFSET_PGAME_PLAYERS:
                        verified_player = False
                        for b_idx in range(UNIT_HASH_BUCKETS):
                            (p_ptr,) = struct.unpack_from("<Q", block, b_idx * 8)
                            if not p_ptr or not self.is_heap_ptr(p_ptr):
                                continue
                            p_hdr = self.r.read_bytes(p_ptr, 16)
                            if not p_hdr or len(p_hdr) < 16:
                                continue
                            ut, tno, uid, _ = struct.unpack("<IIII", p_hdr)
                            if ut == UNIT_PLAYER and uid != 0xFFFFFFFF and tno <= 16:
                                inv_a, _ = self.find_unit_inventory(p_ptr)
                                if inv_a != 0 or self.read_player_name(p_ptr) != "":
                                    verified_player = True
                                    break
                        if not verified_player:
                            continue
                    return pgame, base_off, score, counts

        return pgame, OFFSET_PGAME_PLAYERS, 0, empty

    def enumerate_units_in_table(
        self,
        table_addr: int,
        expected_type: int,
        next_offset: int,
        max_total: int = 2048,
    ) -> list[tuple[int, int, int, int]]:
        """Traverse 128 hash buckets safely (max 500 nodes/chain).

        Returns list of `(unit_addr, txt_file_no, unit_id, mode)`.
        """
        results: list[tuple[int, int, int, int]] = []
        visited: set[int] = set()

        raw_buckets = self.r.read_bytes(table_addr, UNIT_HASH_BUCKETS * 8)
        if not raw_buckets or len(raw_buckets) < UNIT_HASH_BUCKETS * 8:
            return results

        for b_idx in range(UNIT_HASH_BUCKETS):
            (curr,) = struct.unpack_from("<Q", raw_buckets, b_idx * 8)
            steps = 0
            while curr and self.is_heap_ptr(curr) and steps < MAX_CHAIN_STEPS and len(results) < max_total:
                if curr in visited:
                    break
                visited.add(curr)
                steps += 1

                snap = self.r.read_bytes(curr, max(0x20, next_offset + 16))
                if not snap or len(snap) < next_offset + 8:
                    break

                u_type, txt_no, u_id, u_mode = struct.unpack_from("<IIII", snap, 0x00)
                if u_type == expected_type and u_id != 0xFFFFFFFF:
                    results.append((curr, txt_no, u_id, u_mode))

                # Follow linked-list next pointer (with automatic +-0x08 fallback if chain looks shifted)
                (nxt,) = struct.unpack_from("<Q", snap, next_offset)
                if nxt != 0 and not self.is_heap_ptr(nxt):
                    alt_off = OFFSET_CLIENT_NEXT if next_offset == OFFSET_SERVER_NEXT else OFFSET_SERVER_NEXT
                    if alt_off + 8 <= len(snap):
                        (alt_nxt,) = struct.unpack_from("<Q", snap, alt_off)
                        nxt = alt_nxt if self.is_heap_ptr(alt_nxt) else 0
                curr = nxt

        return results

    def read_player_name(self, unit_addr: int) -> str:
        """Read player character ASCII/UTF-8 name from `*(unit_addr + 0x10)` (`PlayerData.szName`)."""
        pdata = self.read_u64(unit_addr + OFFSET_UNIT_DATA)
        if not pdata or not self.is_heap_ptr(pdata):
            return ""
        raw = self.r.read_bytes(pdata, 32)
        if not raw:
            return ""
        nul_split = raw.split(b"\x00", 1)[0]
        if 1 <= len(nul_split) <= 24 and all(32 <= c < 127 for c in nul_split):
            return nul_split.decode("ascii", errors="replace")
        return ""

    def find_unit_inventory(self, unit_addr: int) -> tuple[int, int]:
        """Locate `(pInventory_addr, offset_on_UnitAny)` using `0x01020304` signature + owner back-ptr."""
        snap = self.r.read_bytes(unit_addr, 0xE8)
        if not snap or len(snap) < 0xA0:
            return 0, 0

        # Check standard +0x90 first, then sweep +0x70..+0xDF (8-byte aligned)
        probe_order = [OFFSET_UNIT_INVENTORY] + [
            off for off in range(0x70, 0xE0, 0x08) if off != OFFSET_UNIT_INVENTORY
        ]
        for off in probe_order:
            if off + 8 > len(snap):
                continue
            (cand_ptr,) = struct.unpack_from("<Q", snap, off)
            if not self.is_heap_ptr(cand_ptr):
                continue
            inv_hdr = self.r.read_bytes(cand_ptr, 0x48)
            if not inv_hdr or len(inv_hdr) < 0x30:
                continue
            (sig,) = struct.unpack_from("<I", inv_hdr, 0x00)
            if sig == INVENTORY_MAGIC_SIGNATURE:
                return cand_ptr, off
            # Fallback if signature changed: check owner back-pointer at +0x08 or +0x10 pointing to unit_addr
            for owner_off in (0x08, 0x10):
                (owner_ptr,) = struct.unpack_from("<Q", inv_hdr, owner_off)
                if owner_ptr == unit_addr:
                    return cand_ptr, off

        return 0, 0

    def dump_unit_pointer_neighborhood(self, unit_addr: int) -> list[str]:
        """Diagnostic dump of all 8-byte aligned heap pointers in `UnitAny + 0x70..0xD0`."""
        lines: list[str] = []
        snap = self.r.read_bytes(unit_addr, 0xD8)
        if not snap or len(snap) < 0xD8:
            return ["    (无法读取 UnitAny +0x70..+0xD0 内存快照)"]

        for off in range(0x70, 0xD8, 8):
            (val,) = struct.unpack_from("<Q", snap, off)
            if not self.is_heap_ptr(val):
                lines.append(f"    +0x{off:02X}: 0x{val:016X} (non-heap/null)")
                continue
            peek = self.r.read_bytes(val, 24)
            tag = "heap_ptr"
            if peek and len(peek) >= 16:
                d0, d1, q1 = struct.unpack_from("<IIQ", peek, 0)
                if d0 == INVENTORY_MAGIC_SIGNATURE:
                    tag = "MATCH: Inventory(sig=0x01020304)!"
                elif q1 == unit_addr:
                    tag = "owner_backref(==unit_addr)"
                else:
                    tag = f"first_dwords=(0x{d0:08X}, 0x{d1:08X})"
            lines.append(f"    +0x{off:02X}: 0x{val:016X} -> {tag}")
        return lines

    def _read_struct_prefix(self, addr: int, max_size: int = 0x240, min_size: int = 0x48) -> bytes | None:
        """Read up to `max_size` bytes from `addr`, clamping safely at 4KB page edges if needed.

        Prevents Win32 `ReadProcessMemory` `ERROR_PARTIAL_COPY` when a small `0x80`-byte child
        `StatList` sits near the end of a committed heap page!
        """
        if not is_valid_user_ptr(addr):
            return None
        raw = self.r.read_bytes(addr, max_size)
        if raw and len(raw) >= min_size:
            return raw

        page_rem = 0x1000 - (addr & 0xFFF)
        candidates = [page_rem, 0x180, 0x100, 0x88, min_size]
        for sz in candidates:
            if min_size <= sz < max_size:
                raw = self.r.read_bytes(addr, sz)
                if raw and len(raw) >= min_size:
                    return raw
        return None

    def _looks_like_stat_array(
        self,
        sl_raw: bytes,
        arr_off: int,
        allow_zero_cap: bool = False,
    ) -> tuple[int, int]:
        """Parse D2R x64 `D2StatArrayStrc`.

        Verified from live D2R 3.4.29496.0 memory dump (`BaseStats @ +0x30`, `FullStats @ +0xE8`):
        Real D2R 3.4 `D2StatArrayStrc` is 24 bytes `<QQQ` (`uintptr_t pStat`, `uint64 nStatCount`,
        `uint64 nStatCapacity`). Also supports legacy/synthetic 16-byte `<QHH` layouts seamlessly.
        """
        if arr_off + 12 > len(sl_raw):
            return 0, 0
        (first_ptr,) = struct.unpack_from("<Q", sl_raw, arr_off)
        if not self.is_heap_ptr(first_ptr):
            return 0, 0

        # Check 16-byte `<QHH` layout (`uint16 wCount`, `uint16 wCap` where `wCap > 0`)
        w_count, w_cap = struct.unpack_from("<HH", sl_raw, arr_off + 8)
        if 0 < w_count <= MAX_STATS_PER_ARRAY and w_cap >= w_count and w_cap <= 1024:
            return first_ptr, int(w_count)

        # Check verified D2R 3.4 24-byte `<QQQ` layout (`uint64 qCount`, `uint64 qCap`)
        if arr_off + 24 <= len(sl_raw):
            q_count, q_cap = struct.unpack_from("<QQ", sl_raw, arr_off + 8)
            if 0 < q_count <= MAX_STATS_PER_ARRAY:
                if q_cap >= q_count and q_cap <= 1024:
                    return first_ptr, int(q_count)
                if allow_zero_cap and q_cap == 0:
                    return first_ptr, int(q_count)

        if allow_zero_cap and 0 < w_count <= MAX_STATS_PER_ARRAY and w_cap == 0:
            return first_ptr, int(w_count)
        return 0, 0

    def _statlist_owner_info(self, sl_raw: bytes) -> tuple[int, int]:
        """Extract `(dwOwnerType, dwOwnerId)` from a D2R 3.4 x64 `StatList` header.

        Verified from live 3.4.29496.0 memory dump:
          +0x00: UnitAny* pParentUnit (8B)
          +0x08: uint32 dwOwnerType (4B, e.g. 4 = UNIT_ITEM)
          +0x0C: uint32 dwOwnerId   (4B, item's dwUnitId)
          +0x1C: uint32 dwFlags     (4B, 0x80000000 = StatListEx)
        """
        if len(sl_raw) >= 0x10:
            o_type, o_id = struct.unpack_from("<II", sl_raw, 0x08)
            if o_type <= 5 and o_id != 0:
                return o_type, o_id
        if len(sl_raw) >= 0x18:
            o_type, o_id = struct.unpack_from("<II", sl_raw, 0x10)
            if o_type <= 5 and o_id != 0:
                return o_type, o_id
        return 0xFFFFFFFF, 0xFFFFFFFF

    def _statlist_matches_owner(self, sl_raw: bytes, expected_type: int, expected_id: int) -> bool:
        """Verify `StatList` node header `(dwOwnerType, dwOwnerId)` matches `(expected_type, expected_id)`."""
        for off in (0x08, 0x10):
            if off + 8 <= len(sl_raw):
                o_type, o_id = struct.unpack_from("<II", sl_raw, off)
                if o_type == expected_type and o_id == expected_id:
                    return True
        return False

    def _statlist_is_child_of_item(
        self,
        sl_raw: bytes,
        item_unit_id: int,
        root_sl_addr: int,
    ) -> bool:
        """Return True if `sl_raw` is an affix/sub-list owned by `(UNIT_ITEM, item_unit_id)` or `root_sl_addr`.

        Accepts either:
        1. Explicit `(dwOwnerType == 4, dwOwnerId == item_unit_id)` at `+0x08` (or `+0x10`), OR
        2. Direct child back-pointer `pParent == root_sl_addr` at `+0x68` (provided its header does NOT
           declare a conflicting non-zero `dwOwnerId` belonging to a sibling item or actor!).
        """
        if self._statlist_matches_owner(sl_raw, UNIT_ITEM, item_unit_id):
            return True
        if root_sl_addr and len(sl_raw) >= 0x70:
            for p_off in (0x70, 0x68):
                if p_off + 8 <= len(sl_raw):
                    (parent_ptr,) = struct.unpack_from("<Q", sl_raw, p_off)
                    if parent_ptr == root_sl_addr:
                        o_type, o_id = struct.unpack_from("<II", sl_raw, 0x08)
                        # Reject if explicitly owned by a different non-zero item ID or actor type
                        if o_type == UNIT_ITEM and o_id not in (0, 0xFFFFFFFF, item_unit_id):
                            return False
                        if o_type in (UNIT_PLAYER, UNIT_MONSTER) and o_id != 0:
                            return False
                        return True
        return False

    def _read_stat_array_entries(
        self,
        sl_raw: bytes,
        arr_off: int,
        merged: dict[tuple[int, int], int],
        require_strict_stat_id: bool = False,
    ) -> int:
        """Read `(layer, stat_id, value)` entries from a `StatArray` at `sl_raw[arr_off]`."""
        first_ptr, cnt = self._looks_like_stat_array(
            sl_raw,
            arr_off,
            allow_zero_cap=(arr_off == OFFSET_STATLIST_BASE_ARR),
        )
        if not first_ptr or cnt <= 0:
            return 0
        entries_raw = self.r.read_bytes(first_ptr, cnt * 8)
        if not entries_raw or len(entries_raw) < 8:
            return 0

        parsed: list[tuple[int, int, int]] = []
        non_zero_entries = 0
        for i in range(len(entries_raw) // 8):
            layer, stat_id, val = struct.unpack_from("<HHi", entries_raw, i * 8)
            # Experience (13, 30) and Gold (14, 15) legitimately exceed 500,000,000 on Lv.80..99 players
            if require_strict_stat_id and (
                stat_id >= 512 or (stat_id not in {13, 14, 15, 30} and abs(val) > 500_000_000)
            ):
                return 0
            if stat_id < 512:
                if stat_id != 0 or layer != 0 or val != 0:
                    non_zero_entries += 1
                parsed.append((stat_id, layer, val))

        if not parsed or (require_strict_stat_id and non_zero_entries == 0):
            return 0
        for stat_id, layer, val in parsed:
            merged[(stat_id, layer)] = val
        return len(parsed)

    def _collect_item_statlist_tree(
        self,
        sl_addr: int,
        item_unit_id: int,
        root_sl_addr: int,
        merged: dict[tuple[int, int], int],
        visited: set[int],
        is_root: bool,
        depth: int = 0,
    ) -> None:
        """Collect base, `FullStats`, and child Magic/Rare/Crafted/Unique/Runeword `StatList`s for ONE item.

        Verified against live D2R 3.4.29496.0 (`StatListEx` size up to `0x240` bytes):
        - `+0x08/+0x0C` holds `(dwOwnerType=4, dwOwnerId=item_unit_id)`.
        - `+0x1C` (or `+0x18`) holds `dwFlags` (`0x80000000 = StatListEx`).
        - `+0x68` is `pParent`; `+0x70/+0x78` on equipped items are sibling `pPrevLink/pNextLink`
          in the Actor's equipped list (shifted down by `+0x30` in D2R 3.4, pushing `pMyLastList`,
          `pMyStats`, and `FullStats` past `+0xA8` into `+0xB0..+0x238`!).
        """
        if depth > 24 or sl_addr in visited or not self.is_heap_ptr(sl_addr):
            return
        visited.add(sl_addr)

        # CRITICAL SLAB BOUNDARY: sizeof(D2StatListExStrc) == 0x110 and sizeof(D2StatListStrc) == 0x80!
        # Never read past 0x110 (root) or 0x80 (child), otherwise we cross into the adjacent StatListEx
        # in Blizzard's slab pool (e.g. Valkyrie's own monster StatListEx holding +350 AR / +16-41 Dmg)!
        read_cap = SIZEOF_STATLIST_EX if is_root else SIZEOF_STATLIST_BASE
        sl_raw = self._read_struct_prefix(sl_addr, max_size=read_cap, min_size=0x48)
        if not sl_raw or len(sl_raw) < 0x48:
            return

        if not is_root and not self._statlist_is_child_of_item(sl_raw, item_unit_id, root_sl_addr):
            return

        dw_flags_18, dw_flags_1c = struct.unpack_from("<II", sl_raw, 0x18) if len(sl_raw) >= 0x20 else (0, 0)
        is_extended = ((dw_flags_18 | dw_flags_1c) & 0x80000000) != 0

        # 1. Always read BaseStats at +0x30
        self._read_stat_array_entries(sl_raw, OFFSET_STATLIST_BASE_ARR, merged)

        # 2. On StatListEx (0x110 bytes), check FullStats (+0xE8) or synthetic +0x80
        if is_extended:
            for arr_off in (OFFSET_STATLIST_FULL_ARR, OFFSET_STATLIST_EXTRA_ARR):
                if arr_off + 12 <= len(sl_raw):
                    p_cand, c_cand = self._looks_like_stat_array(sl_raw, arr_off, allow_zero_cap=False)
                    if p_cand and 0 < c_cand <= 64 and p_cand != root_sl_addr:
                        self._read_stat_array_entries(
                            sl_raw, arr_off, merged, require_strict_stat_id=True
                        )

        # 3. Follow child affix lists:
        #    - On ROOT StatListEx (0x110B): ONLY check child list slots +0x80..+0x108 (e.g. +0xD0/+0xD8).
        #    - On plain 0x80B child StatList (depth >= 1): ONLY check +0x40..+0x78 (`pPrevLink/+0x68`, `pNextLink/+0x78`).
        start_link_off = 0x80 if is_root else 0x40
        ptr_limit = min(len(sl_raw) - 8, 0x108 if is_extended else 0x78)
        for link_off in range(start_link_off, ptr_limit + 1, 8):
            (next_sl,) = struct.unpack_from("<Q", sl_raw, link_off)
            if not self.is_heap_ptr(next_sl) or next_sl in visited:
                continue
            child_hdr = self._read_struct_prefix(next_sl, max_size=SIZEOF_STATLIST_BASE, min_size=0x20)
            if not child_hdr or len(child_hdr) < 0x20:
                continue
            if self._statlist_is_child_of_item(child_hdr, item_unit_id, root_sl_addr):
                self._collect_item_statlist_tree(
                    next_sl,
                    item_unit_id,
                    root_sl_addr,
                    merged,
                    visited,
                    is_root=False,
                    depth=depth + 1,
                )

    def read_item_stat_layers(
        self,
        unit_addr: int,
        unit_id: int = 0,
    ) -> tuple[list[DecodedStat], list[DecodedStat], list[DecodedStat], list[DecodedStat]]:
        """Read `(merged_stats, base_stats, affix_stats, full_stats)` for an Item (`UNIT_ITEM`).

        Keeping `base_stats (+0x30)`, child `affix_stats (+0xD0/+0xD8)`, and `full_stats (+0xE8)`
        distinct prevents flat `+Min/+Max Damage` affixes from clobbering the weapon's base white
        damage while still capturing Unique/Set/Runeword merged `FullStats`!
        """
        snap = self.r.read_bytes(unit_addr, 0xC0)
        if not snap or len(snap) < 0x98:
            return [], [], [], []

        statlist_ptr = 0
        for off in (OFFSET_UNIT_STATS, 0x80, 0x98):
            if off + 8 <= len(snap):
                (cand,) = struct.unpack_from("<Q", snap, off)
                if self.is_heap_ptr(cand):
                    sl_hdr = self.r.read_bytes(cand, 0x28)
                    if sl_hdr and len(sl_hdr) >= 0x20 and self._statlist_matches_owner(sl_hdr, UNIT_ITEM, unit_id):
                        statlist_ptr = cand
                        break
        if not statlist_ptr:
            (fallback_cand,) = struct.unpack_from("<Q", snap, OFFSET_UNIT_STATS)
            if self.is_heap_ptr(fallback_cand):
                statlist_ptr = fallback_cand

        if not statlist_ptr:
            return [], [], [], []

        # Strictly clamp root StatListEx to SIZEOF_STATLIST_EX (0x110 bytes) so we NEVER read into
        # the next adjacent StatListEx in Blizzard's 0x110-byte slab allocator!
        root_raw = self._read_struct_prefix(statlist_ptr, max_size=SIZEOF_STATLIST_EX, min_size=0x48)
        base_map: dict[tuple[int, int], int] = {}
        full_map: dict[tuple[int, int], int] = {}
        affix_map: dict[tuple[int, int], int] = {}

        if root_raw and len(root_raw) >= 0x48:
            self._read_stat_array_entries(root_raw, OFFSET_STATLIST_BASE_ARR, base_map)
            dw_f18, dw_f1c = struct.unpack_from("<II", root_raw, 0x18) if len(root_raw) >= 0x20 else (0, 0)
            if ((dw_f18 | dw_f1c) & 0x80000000) != 0:
                if len(root_raw) >= OFFSET_STATLIST_FULL_ARR + 16:
                    self._read_stat_array_entries(
                        root_raw, OFFSET_STATLIST_FULL_ARR, full_map, require_strict_stat_id=True
                    )
                if not full_map and len(root_raw) >= OFFSET_STATLIST_EXTRA_ARR + 12:
                    self._read_stat_array_entries(
                        root_raw, OFFSET_STATLIST_EXTRA_ARR, full_map, require_strict_stat_id=True
                    )

                # Walk child affix StatLists (depth >= 1) strictly within 0x80..0x108 (e.g. +0xD0/+0xD8)!
                visited_children: set[int] = {statlist_ptr}
                for link_off in range(0x80, min(len(root_raw) - 7, 0x109), 8):
                    (next_sl,) = struct.unpack_from("<Q", root_raw, link_off)
                    if not self.is_heap_ptr(next_sl) or next_sl in visited_children:
                        continue
                    child_hdr = self._read_struct_prefix(next_sl, max_size=SIZEOF_STATLIST_BASE, min_size=0x20)
                    if child_hdr and len(child_hdr) >= 0x20 and self._statlist_is_child_of_item(
                        child_hdr, unit_id, statlist_ptr
                    ):
                        self._collect_item_statlist_tree(
                            next_sl,
                            unit_id,
                            statlist_ptr,
                            affix_map,
                            visited_children,
                            is_root=False,
                            depth=1,
                        )

        # If item had no separate child affix list matched (e.g. Unique/Runeword/synthetic FullStats),
        # populate affix_map with non-base entries from full_map
        if not affix_map and full_map:
            for k, v in full_map.items():
                if base_map.get(k) != v:
                    affix_map[k] = v

        merged_map: dict[tuple[int, int], int] = {}
        merged_map.update(base_map)
        merged_map.update(full_map)
        merged_map.update(affix_map)

        to_list = lambda d: [format_stat_entry(sid, lay, v) for (sid, lay), v in sorted(d.items())]
        return to_list(merged_map), to_list(base_map), to_list(affix_map), to_list(full_map)

    def read_unit_stats(
        self,
        unit_addr: int,
        unit_type: int = UNIT_MONSTER,
        unit_id: int = 0,
    ) -> list[DecodedStat]:
        """Read stats for either an Actor (`Player`/`Monster`) or an `Item` (`UNIT_ITEM`)."""
        if unit_type == UNIT_ITEM:
            merged_stats, _, _, _ = self.read_item_stat_layers(unit_addr, unit_id=unit_id)
            return merged_stats

        snap = self.r.read_bytes(unit_addr, 0xC0)
        if not snap or len(snap) < 0x98:
            return []

        # Actor (Player / Monster): read strict 0x110-byte StatListEx (Base @ +0x30 and FullStats @ +0xE8)
        (actor_sl,) = struct.unpack_from("<Q", snap, OFFSET_UNIT_STATS)
        if not self.is_heap_ptr(actor_sl):
            return []
        sl_raw = self._read_struct_prefix(actor_sl, max_size=SIZEOF_STATLIST_EX, min_size=0x48)
        if not sl_raw or len(sl_raw) < 0x48:
            return []

        merged_actor: dict[tuple[int, int], int] = {}
        self._read_stat_array_entries(sl_raw, OFFSET_STATLIST_BASE_ARR, merged_actor)
        for arr_off in (OFFSET_STATLIST_FULL_ARR, OFFSET_STATLIST_EXTRA_ARR):
            if arr_off + 12 <= len(sl_raw):
                p_cand, c_cand = self._looks_like_stat_array(sl_raw, arr_off, allow_zero_cap=False)
                if p_cand and 0 < c_cand <= 128:
                    self._read_stat_array_entries(
                        sl_raw, arr_off, merged_actor, require_strict_stat_id=True
                    )
        return [format_stat_entry(sid, lay, v) for (sid, lay), v in sorted(merged_actor.items())]

    @staticmethod
    def _infer_statlist_state_id(
        child_raw: bytes,
        node_stats: dict[tuple[int, int], int],
    ) -> int:
        """Extract `dwStateNo` (`1..235`) from a `0x80`-byte child `D2StatListStrc` header.

        Handles both `+0x10` and `+0x14` (and `+0x18`/`+0x20` fallbacks) across D2R 3.x x64 builds,
        using known stat-signature landmarks to disambiguate `dwStateNo` from `dwSkillNo`/`dwSLvl`.
        """
        if len(child_raw) < 0x18:
            return 0
        d10, d14 = struct.unpack_from("<II", child_raw, 0x10)
        d18 = struct.unpack_from("<I", child_raw, 0x18)[0] if len(child_raw) >= 0x1C else 0
        d20 = struct.unpack_from("<I", child_raw, 0x20)[0] if len(child_raw) >= 0x24 else 0
        d24 = struct.unpack_from("<I", child_raw, 0x24)[0] if len(child_raw) >= 0x28 else 0
        header_dwords = (d14, d10, d18, d20)

        stat_ids = {sid for (sid, _lay), val in node_stats.items() if val != 0}

        # 1. Stat-signature disambiguation for Tainted / Paladin Resist Fire (`STATE_RESIST_FIRE == 3`)
        if 39 in stat_ids and not (stat_ids & {41, 43, 45}):
            if STATE_RESIST_FIRE in header_dwords:
                return STATE_RESIST_FIRE
            if 420 in (d14, d18, d20, d24) or (100 in (d18, d20, d24) and 40 in stat_ids):
                return STATE_RESIST_FIRE

        # 2. Unmistakable high state IDs (`195..227` > max normal `slvl` 99, while skill IDs are `373..428`)
        for landmark in (STATE_BIND_DEMON_UNDERLING, STATE_BIND_DEMON_CASTER, 195, 196, 208, 210, 211, 214):
            if landmark in header_dwords:
                return landmark
        if 382 in (d14, d18, d20, d24) and ({68, 25, 31, 36, 349} & stat_ids):
            return STATE_BIND_DEMON_UNDERLING

        # 3. Aura stat landmarks (Vigor `162 -> 41`, Concentration `164 -> 42`)
        if 162 in stat_ids and 41 in header_dwords:
            return 41
        if 164 in stat_ids and 42 in header_dwords:
            return 42

        # 4. Standard `D2StatListStrc` header slots (`+0x10` or `+0x14`)
        v10_ok = 1 <= d10 <= 235
        v14_ok = 1 <= d14 <= 235
        if v10_ok and not v14_ok:
            return int(d10)
        if v14_ok and not v10_ok:
            return int(d14)
        if v14_ok and v10_ok:
            # Prefer +0x14 if +0x10 looks like low small flag bits (1/2) while +0x14 is a specific state,
            # unless +0x10 is a known aura/curse state and +0x14 is skill level
            return int(d10) if d10 in {3, 8, 9, 28, 29, 33, 35, 36, 37, 40, 41, 42, 43, 44, 46, 48, 49, 60, 61, 159} else int(d14)
        if 1 <= d18 <= 235:
            return int(d18)
        return 0

    def read_actor_stat_details(
        self,
        unit_addr: int,
        unit_type: int = UNIT_MONSTER,
        unit_id: int = 0,
    ) -> tuple[
        dict[tuple[int, int], int],
        dict[tuple[int, int], int],
        dict[tuple[int, int], int],
        list[DecodedStateNode],
    ]:
        """Read `(merged_map, base_map, full_map, state_nodes)` from an Actor's `StatListEx` (`+0x88`).

        Strictly enforces `0x110`-byte root and `0x80`-byte child slab boundaries and traverses only
        `pMyStats` / `pMyLastList` child `D2StatListStrc` nodes belonging to THIS actor (`unit_addr`).
        """
        snap = self.r.read_bytes(unit_addr, 0xC0)
        if not snap or len(snap) < 0x90:
            return {}, {}, {}, []

        (actor_sl,) = struct.unpack_from("<Q", snap, OFFSET_UNIT_STATS)
        if not self.is_heap_ptr(actor_sl):
            return {}, {}, {}, []

        root_raw = self._read_struct_prefix(actor_sl, max_size=SIZEOF_STATLIST_EX, min_size=0x48)
        if not root_raw or len(root_raw) < 0x48:
            return {}, {}, {}, []

        base_map: dict[tuple[int, int], int] = {}
        full_map: dict[tuple[int, int], int] = {}
        self._read_stat_array_entries(root_raw, OFFSET_STATLIST_BASE_ARR, base_map)

        dw_f18, dw_f1c = struct.unpack_from("<II", root_raw, 0x18) if len(root_raw) >= 0x20 else (0, 0)
        is_extended = ((dw_f18 | dw_f1c) & 0x80000000) != 0

        if is_extended:
            for arr_off in (OFFSET_STATLIST_FULL_ARR, OFFSET_STATLIST_EXTRA_ARR):
                if arr_off + 12 <= len(root_raw):
                    p_cand, c_cand = self._looks_like_stat_array(root_raw, arr_off, allow_zero_cap=False)
                    if p_cand and 0 < c_cand <= 160:
                        if self._read_stat_array_entries(
                            root_raw, arr_off, full_map, require_strict_stat_id=True
                        ) > 0:
                            break

        merged_map: dict[tuple[int, int], int] = dict(base_map)
        merged_map.update(full_map)

        state_nodes: list[DecodedStateNode] = []
        if is_extended and len(root_raw) >= 0x88:
            full_arr_ptr = (
                struct.unpack_from("<Q", root_raw, OFFSET_STATLIST_FULL_ARR)[0]
                if len(root_raw) >= OFFSET_STATLIST_FULL_ARR + 8
                else 0
            )
            base_arr_ptr = struct.unpack_from("<Q", root_raw, OFFSET_STATLIST_BASE_ARR)[0]
            excluded_root_offs = {
                OFFSET_STATLIST_FULL_ARR,
                OFFSET_STATLIST_FULL_ARR + 8,
                OFFSET_STATLIST_FULL_ARR + 16,
            }

            # Seed traversal from `pMyStats (+0xD8)` and `pMyLastList (+0xD0)` first, then all extended
            # (`0x80..0x108`) and base (`0x48..0x78`) child state pointer slots on `StatListEx`!
            seed_offsets = [OFFSET_STATLIST_MYSTATS, OFFSET_STATLIST_MYLAST] + [
                off
                for off in list(range(0x80, len(root_raw) - 7, 8)) + list(range(0x48, min(len(root_raw) - 7, 0x79), 8))
                if off not in (OFFSET_STATLIST_MYSTATS, OFFSET_STATLIST_MYLAST) and off not in excluded_root_offs
            ]
            queue: deque[tuple[int, bool]] = deque()
            for s_off in seed_offsets:
                if s_off + 8 <= len(root_raw):
                    (s_ptr,) = struct.unpack_from("<Q", root_raw, s_off)
                    if (
                        self.is_heap_ptr(s_ptr)
                        and s_ptr not in (actor_sl, full_arr_ptr, base_arr_ptr)
                    ):
                        is_primary_seed = s_off in (OFFSET_STATLIST_MYSTATS, OFFSET_STATLIST_MYLAST)
                        queue.append((s_ptr, is_primary_seed))

            visited: set[int] = {actor_sl}
            steps = 0
            while queue and steps < 64:
                curr_sl, is_direct_seed = queue.popleft()
                if curr_sl in visited or not self.is_heap_ptr(curr_sl):
                    continue
                visited.add(curr_sl)
                steps += 1

                child_raw = self._read_struct_prefix(curr_sl, max_size=SIZEOF_STATLIST_BASE, min_size=0x48)
                if not child_raw or len(child_raw) < 0x48:
                    continue

                cf18, cf1c = struct.unpack_from("<II", child_raw, 0x18) if len(child_raw) >= 0x20 else (0, 0)
                if ((cf18 | cf1c) & 0x80000000) != 0:
                    # Never cross into an equipped Item's or another Actor's 0x110-byte root StatListEx!
                    continue

                (u_backptr,) = struct.unpack_from("<Q", child_raw, 0x00)
                o_type, o_id = struct.unpack_from("<II", child_raw, 0x08)
                if o_type > 5:
                    o_type_10, o_id_10 = struct.unpack_from("<II", child_raw, 0x10)
                    if o_type_10 <= 5:
                        o_type, o_id = o_type_10, o_id_10
                    elif not is_direct_seed:
                        continue

                # Note: On buff/aura `D2StatListStrc` nodes (e.g. Warlock's `Bind Demon` or Tainted's `Resist Fire`),
                # `+0x08/+0x0C` holds the CASTER's `(o_type, o_id)` and `+0x00` may hold `pMemPool` or `pCasterUnit`!
                # Check ALL link slots `+0x40..+0x78` for `pParent == actor_sl` so caster-owned buffs on THIS actor
                # are 100% preserved while cross-actor caster links (`pParent == other_actor_sl`) are rejected!
                link_ptrs: list[tuple[int, int]] = []
                for l_off in range(0x40, min(len(child_raw) - 7, 0x79), 8):
                    (l_ptr,) = struct.unpack_from("<Q", child_raw, l_off)
                    if self.is_heap_ptr(l_ptr):
                        link_ptrs.append((l_off, l_ptr))

                has_actor_parent = any(l_ptr == actor_sl for (_loff, l_ptr) in link_ptrs)
                points_to_foreign_root_sl = False
                if not has_actor_parent:
                    for _loff, l_ptr in link_ptrs:
                        l_hdr = self.r.read_bytes(l_ptr, 0x20)
                        if l_hdr and len(l_hdr) >= 0x20:
                            lf18, lf1c = struct.unpack_from("<II", l_hdr, 0x18)
                            if ((lf18 | lf1c) & 0x80000000) != 0 and l_ptr != actor_sl:
                                points_to_foreign_root_sl = True
                                break

                if points_to_foreign_root_sl:
                    continue

                matches_target_unit = (
                    has_actor_parent
                    or u_backptr == unit_addr
                    or (o_type == unit_type and o_id == unit_id and unit_id != 0)
                    or is_direct_seed
                )
                if not matches_target_unit:
                    continue

                node_stats: dict[tuple[int, int], int] = {}
                (b_ptr,) = struct.unpack_from("<Q", child_raw, OFFSET_STATLIST_BASE_ARR)
                if b_ptr != 0 and self.is_heap_ptr(b_ptr):
                    self._read_stat_array_entries(
                        child_raw,
                        OFFSET_STATLIST_BASE_ARR,
                        node_stats,
                        require_strict_stat_id=True,
                    )

                hdr_dwords: tuple[int, ...] = ()
                if len(child_raw) >= 0x2C:
                    hdr_dwords = struct.unpack_from("<7I", child_raw, 0x10)
                elif len(child_raw) >= 0x20:
                    hdr_dwords = struct.unpack_from("<4I", child_raw, 0x10)

                state_id = self._infer_statlist_state_id(child_raw, node_stats)
                if state_id == 0 and not node_stats:
                    # Still traverse sibling links from a dummy head node if directly seeded from `actor_sl`
                    if is_direct_seed or has_actor_parent:
                        for l_off, nxt_ptr in link_ptrs:
                            if nxt_ptr != actor_sl and nxt_ptr not in visited:
                                queue.append((nxt_ptr, False))
                    continue

                state_nodes.append(
                    DecodedStateNode(
                        state_id=state_id,
                        owner_type=o_type if o_type <= 5 else 0xFFFFFFFF,
                        owner_id=o_id,
                        stats=node_stats,
                        header_dwords=hdr_dwords,
                    )
                )

                for l_off, nxt_ptr in link_ptrs:
                    if nxt_ptr != actor_sl and nxt_ptr not in visited:
                        queue.append((nxt_ptr, False))

        return merged_map, base_map, full_map, state_nodes

    def decode_monster_data(
        self,
        unit_addr: int,
    ) -> tuple[int, int | None, list[int], int, bool]:
        """Decode `(f_type_flags, superunique_id, enchants, shield_comp, has_body_comps)` from `UnitAny.pMonsterData`.

        Verified D2R x64 `D2MonsterDataStrc`:
          +0x00 (8B): `MonStatsTxt* pMonStatsTxt`
          +0x08 (16B): `uint8 bComponent[16]` (`bComponent[7]` @ `+0x0F` = `COMP_SHIELD`)
          +0x1A (1B): `uint8 fTypeFlags` (`0x02=SuperUnique`, `0x04=Champion`, `0x08=Unique`)
          +0x20 (9B): `uint8 anEnchants[9]` (`MonUMod` IDs `1..44`, 0-padded)
          +0x2A (2B): `uint16 wUniqueNo` (`superuniques.txt` index when `fTypeFlags & 0x02`)
        """
        mdata_ptr = self.read_u64(unit_addr + OFFSET_UNIT_DATA)
        if not mdata_ptr or not self.is_heap_ptr(mdata_ptr):
            return 0, None, [], 0, False

        mdata = self._read_struct_prefix(mdata_ptr, max_size=0x60, min_size=0x30)
        if not mdata or len(mdata) < 0x30:
            return 0, None, [], 0, False

        comps = mdata[0x08:0x18]
        shield_comp = comps[7] if len(comps) > 7 else 0
        has_body_comps = any(c != 0 for c in comps[:7])
        f_type_flags = mdata[0x1A]

        def _is_valid_enchant_slice(buf: bytes) -> bool:
            if len(buf) < 9:
                return False
            seen_zero = False
            non_zero = 0
            for b in buf[:9]:
                if b > 44:
                    return False
                if b == 0:
                    seen_zero = True
                else:
                    if seen_zero:
                        # Allow at most rare mid-zero if rest are valid, else reject pointer noise
                        pass
                    non_zero += 1
            return non_zero > 0 or all(b == 0 for b in buf[:9])

        ench_off = 0x20
        raw_ench = mdata[0x20:0x29]
        if any(b > 44 for b in raw_ench):
            for cand_off in (0x24, 0x28, 0x1C, 0x18, 0x30):
                if cand_off + 9 <= len(mdata):
                    sl = mdata[cand_off : cand_off + 9]
                    if _is_valid_enchant_slice(sl) and any(1 <= b <= 44 for b in sl):
                        ench_off = cand_off
                        raw_ench = sl
                        break

        enchants: list[int] = []
        for b in raw_ench:
            if 1 <= b <= 44 and b in MONUMOD_INFO and b not in enchants:
                enchants.append(int(b))

        superunique_id: int | None = None
        u_off = ench_off + 0x0A
        if (f_type_flags & 0x02) != 0 and u_off + 2 <= len(mdata):
            (w_uno,) = struct.unpack_from("<H", mdata, u_off)
            if w_uno in SUPERUNIQUE_NAMES_I18N:
                superunique_id = int(w_uno)

        return f_type_flags, superunique_id, enchants, shield_comp, has_body_comps

    def _try_parse_skill_chain(self, sk_list_ptr: int) -> list[DecodedSkill] | None:
        """Validate a candidate `D2SkillListStrc*` and decode its NULL-terminated `D2SkillStrc` chain.

        CRITICAL D2R FIX: In `D2SkillsTxt`, `+0x00` is `uint16 wSkillId` (`0..460`) immediately followed
        by `uint8 bFlags[...]` at `+0x02` (where aura/passive/town flags frequently set bits in byte `+0x03`,
        making `w_hi > 0x00FF`!). Validates `D2SkillsTxt` pointers via table stride consistency + `D2SkillListStrc`
        active-skill pointer membership rather than assuming `+0x02..+0x03` is zero padding!
        """
        if not self.is_heap_ptr(sk_list_ptr):
            return None
        hdr = self.r.read_bytes(sk_list_ptr, 0x28)
        if not hdr or len(hdr) < 0x18:
            return None

        # Primary: `+0x00 = pFirstSkill`; Fallback: `+0x08 = pFirstSkill` if a pool ptr sits at `+0x00`
        for first_off in (0x00, 0x08):
            if first_off + 16 > len(hdr):
                continue
            (first_sk,) = struct.unpack_from("<Q", hdr, first_off)
            if not self.is_heap_ptr(first_sk):
                continue

            # Check sibling pointers on `D2SkillListStrc` (`pLeftSkill`, `pRightSkill`, `pUsedSkill`):
            # in a genuine `D2SkillListStrc`, each slot is either NULL (0) or a valid heap `D2SkillStrc*`!
            aux_ptrs: list[int] = []
            aux_ok = True
            for aux_off in range(first_off + 8, min(len(hdr) - 7, first_off + 25), 8):
                (ap,) = struct.unpack_from("<Q", hdr, aux_off)
                if ap != 0:
                    if not self.is_heap_ptr(ap):
                        aux_ok = False
                        break
                    aux_ptrs.append(ap)
            if not aux_ok:
                continue

            skills: list[DecodedSkill] = []
            visited_nodes: set[int] = set()
            txt_pairs: list[tuple[int, int]] = []
            curr = first_sk
            valid_chain = True

            while curr and len(skills) < 40:
                if curr in visited_nodes or not self.is_heap_ptr(curr):
                    valid_chain = False
                    break
                visited_nodes.add(curr)

                sk_raw = self._read_struct_prefix(curr, max_size=0x58, min_size=0x30)
                if not sk_raw or len(sk_raw) < 0x30:
                    valid_chain = False
                    break

                p_txt, p_next = struct.unpack_from("<QQ", sk_raw, 0x00)
                if not is_valid_user_ptr(p_txt):
                    valid_chain = False
                    break
                if txt_pairs and abs(p_txt - txt_pairs[0][0]) > 0x400000:
                    # All `D2SkillsTxt` records reside in one contiguous `<4MB` global table!
                    valid_chain = False
                    break

                txt_hdr = self.r.read_bytes(p_txt, 16)
                if not txt_hdr or len(txt_hdr) < 4:
                    valid_chain = False
                    break

                # `D2SkillsTxt + 0x00` is `int16 nSkillId` (`0..460`); `+0x02` is `bFlags` (arbitrary bits!).
                # Also allow `+0x08` fallback if `+0x00` holds an 8-byte name pointer in a modded table layout.
                (w_skill_id,) = struct.unpack_from("<H", txt_hdr, 0x00)
                if w_skill_id > 460:
                    cand_p0 = struct.unpack_from("<Q", txt_hdr, 0x00)[0] if len(txt_hdr) >= 12 else 0
                    w_id_08 = struct.unpack_from("<H", txt_hdr, 0x08)[0] if len(txt_hdr) >= 10 else 9999
                    if is_valid_user_ptr(cand_p0) and w_id_08 <= 460:
                        w_skill_id = w_id_08
                    else:
                        valid_chain = False
                        break

                # Verify uniform `sizeof(D2SkillsTxt)` stride across distinct skills in the chain!
                if txt_pairs:
                    p0, id0 = txt_pairs[0]
                    dp = p_txt - p0
                    did = int(w_skill_id) - id0
                    if did == 0 and dp != 0:
                        valid_chain = False
                        break
                    if did != 0:
                        if (dp > 0) != (did > 0) or (dp % did) != 0:
                            valid_chain = False
                            break
                        stride = dp // did
                        if not (32 <= stride <= 4096):
                            valid_chain = False
                            break
                txt_pairs.append((p_txt, int(w_skill_id)))

                (sk_mode,) = struct.unpack_from("<I", sk_raw, 0x10)
                raw_dwords: list[int] = []
                for dw_off in range(0x18, min(len(sk_raw) - 3, 0x49), 4):
                    raw_dwords.append(struct.unpack_from("<I", sk_raw, dw_off)[0])

                # Extract `dwSkillLevel`: check `+0x28`, `+0x30`, `+0x38`, `+0x3C`, `+0x24`.
                # For Aura skills (`w_skill_id in AURA_SKILL_INFO`), prefer an offset holding `>= 2` if `+0x28`
                # holds `0` or a `1` flag/param while `+0x30`/`+0x38` holds the true rolled aura level (`2..60`)!
                cand_levels: list[tuple[int, int]] = []
                for lvl_off in (0x28, 0x30, 0x38, 0x3C, 0x24):
                    if lvl_off + 4 <= len(sk_raw):
                        (cand_lvl,) = struct.unpack_from("<I", sk_raw, lvl_off)
                        if 1 <= cand_lvl <= 99:
                            cand_levels.append((lvl_off, int(cand_lvl)))

                slvl = cand_levels[0][1] if cand_levels else 0
                if int(w_skill_id) in AURA_SKILL_INFO and slvl <= 1:
                    for _loff, clvl in cand_levels:
                        if 2 <= clvl <= 60:
                            slvl = clvl
                            break

                skills.append(
                    DecodedSkill(
                        skill_id=int(w_skill_id),
                        skill_level=slvl,
                        skill_mode=int(sk_mode),
                        raw_dwords=tuple(raw_dwords),
                    )
                )

                if p_next == 0:
                    # Single-node chain extra verification: ensure any non-null `pLeftSkill/pRightSkill`
                    # on `D2SkillListStrc` points into `visited_nodes` (or `sk_mode <= 64` & `slvl > 0`)!
                    if len(skills) == 1:
                        if aux_ptrs and not any(ap in visited_nodes for ap in aux_ptrs):
                            valid_chain = False
                            break
                        if sk_mode > 64 or slvl == 0:
                            valid_chain = False
                            break
                    return skills
                curr = p_next

            if valid_chain and skills and curr == 0:
                return skills

        return None

    def read_unit_skills(self, unit_addr: int) -> tuple[list[DecodedSkill], int]:
        """Locate `UnitAny.pSkills` (`+0x108` primary, self-probed across `+0x40..+0x218`) and decode all skills."""
        snap = self._read_struct_prefix(unit_addr, max_size=0x220, min_size=0xB8)
        if not snap:
            return [], 0

        skip_known = {OFFSET_UNIT_DATA, OFFSET_UNIT_STATS, OFFSET_UNIT_INVENTORY, OFFSET_CLIENT_NEXT, OFFSET_SERVER_NEXT}
        priority = [OFFSET_UNIT_SKILLS, 0x100, 0x110, 0xF8, 0xA8, 0xB0, 0x118, 0x120, 0x160, 0x168]
        probe_offsets = priority + [
            off
            for off in list(range(0x98, len(snap) - 7, 8)) + list(range(0x40, min(len(snap) - 7, 0x81), 8))
            if off not in priority and off not in skip_known
        ]
        for off in probe_offsets:
            if off + 8 > len(snap):
                continue
            (cand_ptr,) = struct.unpack_from("<Q", snap, off)
            if not self.is_heap_ptr(cand_ptr):
                continue
            parsed = self._try_parse_skill_chain(cand_ptr)
            if parsed is not None:
                return parsed, off

        return [], 0

    def dump_item_statlist_debug(self, item_addr: int) -> list[str]:
        """Full `0x240`-byte raw dump of `*(item_addr + 0x88)` (`StatListEx`) + `ItemUnit` pointers when affixes are missing."""
        out: list[str] = []
        unit_raw = self._read_struct_prefix(item_addr, max_size=0xC0, min_size=0x30)
        if unit_raw:
            u_ptrs: list[str] = []
            for uoff in range(0x10, len(unit_raw) - 7, 8):
                (uq,) = struct.unpack_from("<Q", unit_raw, uoff)
                if self.is_heap_ptr(uq):
                    u_ptrs.append(f"+0x{uoff:02X}=0x{uq:016X}")
            out.append(f"        [Debug] ItemUnit@0x{item_addr:016X} heap ptrs: {', '.join(u_ptrs)}")

        root_ptr = self.read_u64(item_addr + OFFSET_UNIT_STATS)
        if not root_ptr or not self.is_heap_ptr(root_ptr):
            out.append(f"        [Debug] item+0x88 = 0x{root_ptr or 0:016X} (null/non-heap)")
            return out
        raw = self._read_struct_prefix(root_ptr, max_size=0x240, min_size=0x48)
        if not raw:
            out.append(f"        [Debug] StatList@0x{root_ptr:016X} read failed")
            return out
        out.append(
            f"        [Debug] Root StatList@0x{root_ptr:016X} non-zero 64-bit slots (0x00..0x{len(raw) - 8:03X}):"
        )
        for off in range(0, len(raw) - 7, 8):
            (qval,) = struct.unpack_from("<Q", raw, off)
            if qval == 0:
                continue
            lo_dw, hi_dw = qval & 0xFFFFFFFF, (qval >> 32) & 0xFFFFFFFF
            note = ""
            if self.is_heap_ptr(qval):
                sub = self.r.read_bytes(qval, 0x40)
                if sub and len(sub) >= 0x10:
                    t08, id08 = struct.unpack_from("<II", sub, 0x08)
                    w0, w1, iv = struct.unpack_from("<HHi", sub, 0x00)
                    b_info = ""
                    if len(sub) >= 0x3C:
                        bp, bc, bcap = struct.unpack_from("<QHH", sub, 0x30)
                        if self.is_heap_ptr(bp) and 0 < bc <= 128:
                            b_info = f", base@+0x30=(ptr=0x{bp:X},cnt={bc},cap={bcap})"
                    note = f" -> heap(owner@+0x08=({t08},{id08}), stat0=(lay={w0},id={w1},val={iv}){b_info})"
                else:
                    note = " -> heap"
            out.append(f"          +0x{off:03X}: 0x{qval:016X} (dw0=0x{lo_dw:08X}, dw1=0x{hi_dw:08X}){note}")
        return out

    def decode_item_unit(self, item_addr: int) -> tuple[DecodedItem | None, int, int, list[int]]:
        """Decode an Item `UnitAny` (`dwType == 4`).

        Returns `(DecodedItem | None, owner_unit_id, owner_inv_ptr, next_item_candidates)`.
        """
        hdr = self.r.read_bytes(item_addr, 0x30)
        if not hdr or len(hdr) < 0x18:
            return None, 0xFFFFFFFF, 0, []

        u_type, txt_no, u_id, _ = struct.unpack_from("<IIII", hdr, 0x00)
        if u_type != UNIT_ITEM:
            return None, 0xFFFFFFFF, 0, []

        (item_data_ptr,) = struct.unpack_from("<Q", hdr, OFFSET_UNIT_DATA)
        quality = 0
        owner_id = 0xFFFFFFFF
        ilvl = 0
        body_loc = 0
        inv_page = 0xFF
        owner_inv_ptr = 0
        next_candidates: list[int] = []

        if self.is_heap_ptr(item_data_ptr):
            idata = self._read_struct_prefix(item_data_ptr, max_size=0xD0, min_size=0x78)
            if idata and len(idata) >= 0x78:
                (q_val,) = struct.unpack_from("<I", idata, 0x00)
                if 1 <= q_val <= 9:
                    quality = q_val
                (owner_id,) = struct.unpack_from("<I", idata, 0x0C)

                # ItemLevel is typically at +0x2C (classic/x64) or +0x34
                for ilvl_off in (0x2C, 0x30, 0x34):
                    (cand_lvl,) = struct.unpack_from("<I", idata, ilvl_off)
                    if 1 <= cand_lvl <= 99:
                        ilvl = cand_lvl
                        break

                # Verified in live D2R 3.4.29496.0:
                # ItemData + 0x54 = BodyLoc (1..12 when equipped, 0 when in grid)
                # ItemData + 0x55 = InvPage (0xFF when equipped, 0=Backpack, 3=Cube, 4=Stash)
                # Requiring `i_page == 0xFF` for `1 <= b_loc <= 12` prevents backpack charms' grid X/Y
                # bytes at +0x44/+0x48 from ever being mistaken for equipped armor/weapon slots!
                matched_loc = False
                for bloc_off in (0x54, 0x58, 0x50):
                    if bloc_off + 2 <= len(idata):
                        b_loc = idata[bloc_off]
                        i_page = idata[bloc_off + 1]
                        if 1 <= b_loc <= 12 and i_page == 0xFF:
                            body_loc = b_loc
                            inv_page = i_page
                            matched_loc = True
                            break
                        if b_loc == 0 and i_page in {0, 1, 2, 3, 4, 0xFF}:
                            body_loc = 0
                            inv_page = i_page
                            matched_loc = True
                            break
                if not matched_loc and 0x56 <= len(idata):
                    body_loc = 0
                    inv_page = idata[0x55]

                # Scan pointer slots +0x58..+0x98 in ItemData for pNodeInv and pNextItem (UnitType==4)
                for ptr_off in range(0x58, len(idata) - 7, 8):
                    (p_val,) = struct.unpack_from("<Q", idata, ptr_off)
                    if not self.is_heap_ptr(p_val) or p_val == item_addr:
                        continue
                    target_d0 = self.read_u32(p_val)
                    if target_d0 == INVENTORY_MAGIC_SIGNATURE and owner_inv_ptr == 0:
                        owner_inv_ptr = p_val
                    elif target_d0 == UNIT_ITEM:
                        next_candidates.append(p_val)

        stats, base_stats, affix_stats, full_stats = self.read_item_stat_layers(item_addr, unit_id=u_id)
        qty: int | None = None
        for st in stats:
            if st.stat_id == 70:
                qty = st.value
                break

        item = DecodedItem(
            unit_addr=item_addr,
            unit_id=u_id,
            txt_file_no=txt_no,
            quality=quality,
            quality_name=ITEM_QUALITY_NAMES.get(quality, f"Unknown({quality})"),
            body_loc=body_loc,
            body_loc_name=BODY_LOC_NAMES.get(body_loc, f"Slot#{body_loc}"),
            inv_page=inv_page,
            item_level=ilvl,
            quantity=qty,
            stats=stats,
            base_stats=base_stats,
            affix_stats=affix_stats,
            full_stats=full_stats,
        )
        return item, owner_id, owner_inv_ptr, next_candidates

    def collect_inventory_items(
        self,
        owner_unit_type: int,
        owner_unit_id: int,
        inv_addr: int,
        all_table_items: list[tuple[int, int, int, int]],
    ) -> list[DecodedItem]:
        """Collect all items belonging to `(owner_unit_type, owner_unit_id, inv_addr)`.

        NOTE: `ItemData.OwnerID` only references `UNIT_PLAYER (0)` UnitIDs! For Monsters
        (Mercenaries / Valkyries, which have their own independent `Monster UnitID` namespace
        starting at 1), matching `o_id == owner_unit_id` would collide `Mercenary#1` with `Player#1`.
        Therefore `OwnerID` matching is strictly restricted to `owner_unit_type == UNIT_PLAYER`.
        """
        discovered_addrs: list[int] = []
        seen: set[int] = set()

        # Path 1: Walk Inventory header pointers -> pFirstItem -> pNextItem
        if inv_addr and self.is_heap_ptr(inv_addr):
            inv_raw = self.r.read_bytes(inv_addr, 0x50)
            if inv_raw and len(inv_raw) >= 0x28:
                queue: list[int] = []
                for off in range(0x08, len(inv_raw) - 7, 8):
                    (ptr,) = struct.unpack_from("<Q", inv_raw, off)
                    if self.is_heap_ptr(ptr) and self.read_u32(ptr) == UNIT_ITEM:
                        queue.append(ptr)

                steps = 0
                while queue and steps < 200:
                    curr_item = queue.pop(0)
                    if curr_item in seen:
                        continue
                    seen.add(curr_item)
                    steps += 1
                    decoded, _, _, nxt_list = self.decode_item_unit(curr_item)
                    if decoded is not None:
                        discovered_addrs.append(curr_item)
                        for nxt in nxt_list:
                            if nxt not in seen:
                                queue.append(nxt)

        items_map: dict[int, DecodedItem] = {}
        for addr in discovered_addrs:
            dec, _, _, _ = self.decode_item_unit(addr)
            if dec is not None:
                items_map[dec.unit_id] = dec

        # Path 2: Sweep global UNIT_ITEM table for any items matching pNodeInv (or Player OwnerID)
        for item_addr, _, _, _ in all_table_items:
            if item_addr in seen:
                continue
            dec, o_id, o_inv, _ = self.decode_item_unit(item_addr)
            if dec is None:
                continue
            match_by_inv = inv_addr != 0 and o_inv == inv_addr
            match_by_player_id = (
                owner_unit_type == UNIT_PLAYER
                and owner_unit_id != 0xFFFFFFFF
                and o_id == owner_unit_id
            )
            if match_by_inv or match_by_player_id:
                items_map.setdefault(dec.unit_id, dec)

        return sorted(items_map.values(), key=lambda it: (it.body_loc == 0, it.body_loc, it.unit_id))


# ---------------------------------------------------------------------------
# Win32 Read-Only Implementation (`ctypes`)
# ---------------------------------------------------------------------------


class Win32ProcessMemoryReader:
    """Strictly read-only Win32 `ReadProcessMemory` + `VirtualQueryEx` reader."""

    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    MEM_COMMIT = 0x1000
    PAGE_NOACCESS = 0x01
    PAGE_GUARD = 0x100

    def __init__(self, pid: int, handle: int, base_address: int, image_size: int, exe_path: str) -> None:
        self._pid = pid
        self._handle = handle
        self._base_address = base_address
        self._image_size = image_size
        self._exe_path = exe_path
        self._rpm_fn = None
        self._ctypes = None
        self._wintypes = None
        if IS_WINDOWS:
            try:
                import ctypes
                from ctypes import wintypes

                k32 = ctypes.windll.kernel32
                k32.ReadProcessMemory.argtypes = [
                    wintypes.HANDLE,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_size_t,
                    ctypes.POINTER(ctypes.c_size_t),
                ]
                k32.ReadProcessMemory.restype = wintypes.BOOL
                self._rpm_fn = k32.ReadProcessMemory
                self._ctypes = ctypes
                self._wintypes = wintypes
            except Exception:
                pass

    @property
    def pid(self) -> int:
        return self._pid

    @property
    def base_address(self) -> int:
        return self._base_address

    @property
    def image_size(self) -> int:
        return self._image_size

    @property
    def exe_path(self) -> str:
        return self._exe_path

    @classmethod
    def attach_d2r(cls) -> Win32ProcessMemoryReader:
        """Locate running `D2R.exe` and open with `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION` ONLY."""
        if not IS_WINDOWS:
            raise RuntimeError("Win32ProcessMemoryReader is only supported on Windows.")

        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32

        TH32CS_SNAPPROCESS = 0x00000002
        TH32CS_SNAPMODULE = 0x00000008
        TH32CS_SNAPMODULE32 = 0x00000010
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        class MODULEENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("th32ModuleID", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("GlblcntUsage", wintypes.DWORD),
                ("ProccntUsage", wintypes.DWORD),
                ("modBaseAddr", ctypes.POINTER(ctypes.c_byte)),
                ("modBaseSize", wintypes.DWORD),
                ("hModule", wintypes.HMODULE),
                ("szModule", wintypes.WCHAR * 256),
                ("szExePath", wintypes.WCHAR * 260),
            ]

        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            raise RuntimeError("CreateToolhelp32Snapshot(PROCESS) failed")

        target_pid = 0
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    name_low = pe.szExeFile.lower()
                    if name_low in {"d2r.exe", "diablo ii resurrected.exe"}:
                        target_pid = int(pe.th32ProcessID)
                        break
                    if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                        break
        finally:
            kernel32.CloseHandle(snap)

        if target_pid == 0:
            raise LookupError("未检测到正在运行的 D2R.exe 进程（请先启动游戏并进入角色场景）")

        # STRICT READ-ONLY ACCESS FLAGS!
        access = cls.PROCESS_VM_READ | cls.PROCESS_QUERY_INFORMATION
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        proc_handle = kernel32.OpenProcess(access, False, target_pid)
        if not proc_handle:
            err_code = ctypes.GetLastError()
            raise PermissionError(
                f"OpenProcess(READ_ONLY) 失败 (PID={target_pid}, WinError={err_code}) —— 若 D2R 以管理员运行，请右键以管理员身份运行本工具"
            )

        # Locate D2R.exe main module base & SizeOfImage
        mod_base = 0
        mod_size = 0
        exe_path = ""
        mod_snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, target_pid)
        if mod_snap and mod_snap != INVALID_HANDLE_VALUE:
            try:
                me = MODULEENTRY32W()
                me.dwSize = ctypes.sizeof(MODULEENTRY32W)
                if kernel32.Module32FirstW(mod_snap, ctypes.byref(me)):
                    while True:
                        if me.szModule.lower() in {"d2r.exe", "diablo ii resurrected.exe"} or mod_base == 0:
                            mod_base = ctypes.cast(me.modBaseAddr, ctypes.c_void_p).value or 0
                            mod_size = int(me.modBaseSize)
                            exe_path = me.szExePath
                            if me.szModule.lower() == "d2r.exe":
                                break
                        if not kernel32.Module32NextW(mod_snap, ctypes.byref(me)):
                            break
            finally:
                kernel32.CloseHandle(mod_snap)

        # Query full disk image path if needed
        if not exe_path and hasattr(kernel32, "QueryFullProcessImageNameW"):
            buf = ctypes.create_unicode_buffer(4096)
            sz = wintypes.DWORD(4096)
            if kernel32.QueryFullProcessImageNameW(proc_handle, 0, buf, ctypes.byref(sz)):
                exe_path = buf.value

        if mod_base == 0 or mod_size == 0:
            kernel32.CloseHandle(proc_handle)
            raise RuntimeError(f"无法获取 D2R.exe 主模块基址 (PID={target_pid})")

        return cls(
            pid=target_pid,
            handle=int(proc_handle),
            base_address=mod_base,
            image_size=mod_size,
            exe_path=exe_path,
        )

    def read_bytes(self, address: int, size: int) -> bytes | None:
        if not self._handle or size <= 0 or not is_valid_user_ptr(address) or self._rpm_fn is None:
            return None
        try:
            ctypes = self._ctypes
            wintypes = self._wintypes
            buf = ctypes.create_string_buffer(size)
            bytes_read = ctypes.c_size_t(0)
            ok = self._rpm_fn(
                wintypes.HANDLE(self._handle),
                ctypes.c_void_p(address),
                buf,
                size,
                ctypes.byref(bytes_read),
            )
            if not ok or bytes_read.value == 0:
                return None
            return buf.raw[: bytes_read.value]
        except Exception:
            return None

    def read_module_image(self) -> tuple[bytes, int]:
        """Read readable committed pages of `D2R.exe` module image via `VirtualQueryEx`."""
        import ctypes
        from ctypes import wintypes

        class MEMORY_BASIC_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BaseAddress", ctypes.c_void_p),
                ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wintypes.DWORD),
                ("PartitionId", wintypes.WORD),
                ("RegionSize", ctypes.c_size_t),
                ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD),
                ("Type", wintypes.DWORD),
            ]

        kernel32 = ctypes.windll.kernel32
        kernel32.VirtualQueryEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            ctypes.POINTER(MEMORY_BASIC_INFORMATION),
            ctypes.c_size_t,
        ]
        kernel32.VirtualQueryEx.restype = ctypes.c_size_t

        image = bytearray(self._image_size)
        mod_start = self._base_address
        mod_end = mod_start + self._image_size
        curr = mod_start
        total_read = 0

        while curr < mod_end:
            mbi = MEMORY_BASIC_INFORMATION()
            q = kernel32.VirtualQueryEx(
                wintypes.HANDLE(self._handle),
                ctypes.c_void_p(curr),
                ctypes.byref(mbi),
                ctypes.sizeof(MEMORY_BASIC_INFORMATION),
            )
            if q == 0:
                curr += 0x1000
                continue

            reg_base = mbi.BaseAddress or curr
            reg_start = max(curr, reg_base)
            reg_end = min(mod_end, reg_base + int(mbi.RegionSize))
            protect = int(mbi.Protect)
            readable = (
                int(mbi.State) == self.MEM_COMMIT
                and (protect & self.PAGE_NOACCESS) == 0
                and (protect & self.PAGE_GUARD) == 0
                and (protect & 0xFF) != 0
            )
            if readable and reg_end > reg_start:
                # Read in proven 64KB chunks (with pre-bound _rpm_fn this scans 25MB in ~60ms!)
                chunk_size = 0x10000
                pos = reg_start
                while pos < reg_end:
                    step = min(chunk_size, reg_end - pos)
                    chunk = self.read_bytes(pos, step)
                    if chunk:
                        off = pos - mod_start
                        image[off : off + len(chunk)] = chunk
                        total_read += len(chunk)
                    elif step > 0x1000:
                        for page in range(pos, pos + step, 0x1000):
                            p_step = min(0x1000, reg_end - page)
                            p_chunk = self.read_bytes(page, p_step)
                            if p_chunk:
                                off = page - mod_start
                                image[off : off + len(p_chunk)] = p_chunk
                                total_read += len(p_chunk)
                    pos += step

            next_addr = reg_base + int(mbi.RegionSize)
            curr = next_addr if next_addr > curr else (curr + 0x1000)

        return bytes(image), total_read

    def is_process_alive(self) -> bool:
        """Verify the target `D2R.exe` process handle is still active (`STILL_ACTIVE == 259`) and readable."""
        if not self._handle:
            return False
        if IS_WINDOWS and self._ctypes is not None and self._wintypes is not None:
            try:
                k32 = self._ctypes.windll.kernel32
                exit_code = self._wintypes.DWORD(0)
                if k32.GetExitCodeProcess(self._wintypes.HANDLE(self._handle), self._ctypes.byref(exit_code)):
                    if int(exit_code.value) != 259:  # STILL_ACTIVE
                        return False
            except Exception:
                pass
        return self.read_bytes(self._base_address, 2) == b"MZ"

    def close(self) -> None:
        if self._handle and IS_WINDOWS:
            try:
                import ctypes

                ctypes.windll.kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = 0


def query_pe_file_fingerprint(exe_path: str) -> tuple[str, str]:
    """Return `(file_version_string, sha256_hex)` for `D2R.exe` on disk."""
    if not exe_path:
        return ("unknown", "unknown")
    p = Path(exe_path)
    if not p.is_file():
        return ("file_not_found", "unknown")

    # Stream SHA-256 in 1MB chunks so a ~45MB D2R.exe hashes in <80ms
    sha = hashlib.sha256()
    try:
        with p.open("rb") as fp:
            while True:
                blk = fp.read(1024 * 1024)
                if not blk:
                    break
                sha.update(blk)
        sha_hex = sha.hexdigest()
    except Exception as exc:
        sha_hex = f"hash_error({exc})"

    file_ver = "unknown"
    if IS_WINDOWS:
        try:
            import ctypes
            from ctypes import wintypes

            ver_dll = ctypes.windll.version
            sz = ver_dll.GetFileVersionInfoSizeW(str(p), None)
            if sz > 0:
                buf = ctypes.create_string_buffer(sz)
                if ver_dll.GetFileVersionInfoW(str(p), 0, sz, buf):
                    val_ptr = ctypes.c_void_p()
                    val_len = wintypes.UINT(0)
                    if ver_dll.VerQueryValueW(buf, "\\", ctypes.byref(val_ptr), ctypes.byref(val_len)):

                        class VS_FIXEDFILEINFO(ctypes.Structure):
                            _fields_ = [
                                ("dwSignature", wintypes.DWORD),
                                ("dwStrucVersion", wintypes.DWORD),
                                ("dwFileVersionMS", wintypes.DWORD),
                                ("dwFileVersionLS", wintypes.DWORD),
                            ]

                        ffi = ctypes.cast(val_ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
                        if ffi.dwSignature == 0xFEEF04BD:
                            v1 = (ffi.dwFileVersionMS >> 16) & 0xFFFF
                            v2 = ffi.dwFileVersionMS & 0xFFFF
                            v3 = (ffi.dwFileVersionLS >> 16) & 0xFFFF
                            v4 = ffi.dwFileVersionLS & 0xFFFF
                            file_ver = f"{v1}.{v2}.{v3}.{v4}"
        except Exception:
            pass

    return file_ver, sha_hex


# ---------------------------------------------------------------------------
# End-to-End 4-Stage Diagnostic Runner
# ---------------------------------------------------------------------------


def run_memory_probe_with_reader(
    reader: ProcessMemoryReader,
    log_path: Path,
    file_version: str = "unknown",
    sha256_hex: str = "unknown",
) -> ProbeSummary:
    """Execute the 4-stage read-only probe against `reader` and write `memory_probe.log`."""
    t0 = time.perf_counter()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = []
    analyzer = D2RMemoryAnalyzer(reader)

    lines.append("================================================================================")
    lines.append("  D2R ClownRadar — Phase 2A 离线只读内存探针报告 (Read-Only Memory Probe)")
    lines.append(f"  生成时间 (Timestamp) : {now_str}")
    lines.append("  访问模式 (Access)    : STRICT READ-ONLY (PROCESS_VM_READ | PROCESS_QUERY_INFORMATION)")
    lines.append("================================================================================")
    lines.append("")

    # --- STEP 1: Process & Module Fingerprint ---
    lines.append("[第 1 步：进程与模块指纹采集]")
    lines.append(f"  PID           : {reader.pid}")
    lines.append(f"  BaseAddress   : 0x{reader.base_address:016X}")
    lines.append(f"  SizeOfImage   : 0x{reader.image_size:08X} ({reader.image_size / (1024 * 1024):.2f} MB)")
    lines.append(f"  ExePath       : {reader.exe_path or '(unknown)'}")
    lines.append(f"  FileVersion   : {file_version}")
    lines.append(f"  SHA-256       : {sha256_hex}")

    cache_key = (reader.pid, reader.base_address)
    cached_addrs = _PATTERN_CACHE.get(cache_key)

    best_client_table = 0
    best_client_score = 0
    best_client_name = ""

    best_pgame_addr = 0
    best_pgame_players_off = OFFSET_PGAME_PLAYERS
    best_pgame_score = 0
    best_pgame_name = ""
    any_raw_signature_matched = False

    if cached_addrs is not None:
        c_tbl, c_name, ppgame_ptr, g_name = cached_addrs
        c_score, c_counts = analyzer.validate_client_unit_table(c_tbl) if c_tbl else (0, {t: 0 for t in range(5)})
        pg_val, pg_off, g_score, g_counts = (
            analyzer.validate_server_pgame(ppgame_ptr) if ppgame_ptr else (0, OFFSET_PGAME_PLAYERS, 0, {t: 0 for t in range(5)})
        )
        if c_score > 0 or g_score > 0:
            lines.append("  ScanMode      : FAST_CACHE_HIT (复用同进程已锁定特征码地址，跳过 28MB 全模块重扫!)")
            lines.append("")
            lines.append("[第 2 步：多候选特征码扫描定位 (FAST_CACHE_HIT)]")
            best_client_table, best_client_score, best_client_name = c_tbl, c_score, c_name
            best_pgame_addr, best_pgame_players_off, best_pgame_score, best_pgame_name = (
                pg_val,
                pg_off,
                g_score,
                g_name,
            )
            any_raw_signature_matched = True
            lines.append(
                f"  [CACHE] {c_name:<31} => ClientTable=0x{c_tbl:016X} | score={c_score} (P={c_counts[0]}, M={c_counts[1]}, I={c_counts[4]})"
            )
            lines.append(
                f"  [CACHE] {g_name:<31} => ppGame=0x{ppgame_ptr:016X} (*ppGame=0x{pg_val:016X}) | score={g_score} (P={g_counts[0]}, M={g_counts[1]}, I={g_counts[4]})"
            )
        else:
            cached_addrs = None

    if cached_addrs is None:
        image_bytes, readable_bytes = reader.read_module_image()
        sections = parse_pe_sections_from_image(image_bytes)
        lines.append(f"  ReadableBytes : 0x{readable_bytes:08X} ({readable_bytes / (1024 * 1024):.2f} MB)")
        if sections:
            lines.append("  PE 区段列表 (Sections):")
            for sec in sections[:8]:
                lines.append(
                    f"    - {sec.name:<8} RVA=0x{sec.virtual_address:08X}  VirtualSize=0x{sec.virtual_size:08X}  Chars=0x{sec.characteristics:08X}"
                )
        lines.append("")

        scan_buf = image_bytes
        scan_base_rva = 0
        for sec in sections:
            if sec.name == ".text" and sec.virtual_address + sec.virtual_size <= len(image_bytes):
                scan_buf = image_bytes[sec.virtual_address : sec.virtual_address + sec.virtual_size]
                scan_base_rva = sec.virtual_address
                break

        # --- STEP 2: Multi-Candidate AOB Pattern Scan ---
        lines.append("[第 2 步：多候选特征码扫描定位 (Client UnitHashTable + Offline Server pGame)]")
        winning_ppgame_ptr = 0

        for spec in CANDIDATE_PATTERNS:
            pat = parse_ida_pattern(spec.signature)
            rel_hits = scan_pattern_offsets(scan_buf, pat, max_matches=24)
            rva_hits = [scan_base_rva + h for h in rel_hits]

            if not rva_hits:
                lines.append(f"  [MISS] {spec.name:<32} ({spec.mode}) | sig='{spec.signature}'")
                continue

            any_raw_signature_matched = True
            lines.append(
                f"  [HIT ] {spec.name:<32} ({spec.mode}) | matches={len(rva_hits)} | first_RVA=0x{rva_hits[0]:08X}"
            )

            for rva in rva_hits[:12]:
                target = resolve_pattern_target(image_bytes, reader.base_address, rva, spec)
                if target is None:
                    continue

                if spec.category == "client_unit_table":
                    score, counts = analyzer.validate_client_unit_table(target)
                    lines.append(
                        f"         -> instr=0x{reader.base_address + rva:016X} => ClientTable=0x{target:016X} "
                        f"| valid_score={score} (P={counts[0]}, M={counts[1]}, O={counts[2]}, Mis={counts[3]}, I={counts[4]})"
                    )
                    if score > best_client_score or (best_client_table == 0 and len(rva_hits) == 1):
                        best_client_score = score
                        best_client_table = target
                        best_client_name = spec.name

                elif spec.category == "server_pgame":
                    pgame_val, p_off, score, counts = analyzer.validate_server_pgame(target)
                    lines.append(
                        f"         -> instr=0x{reader.base_address + rva:016X} => ppGame=0x{target:016X} (*ppGame=0x{pgame_val:016X}) "
                        f"| table_off=+0x{p_off:04X} | valid_score={score} (P={counts[0]}, M={counts[1]}, O={counts[2]}, I={counts[4]})"
                    )
                    if score > best_pgame_score:
                        best_pgame_score = score
                        best_pgame_addr = pgame_val
                        best_pgame_players_off = p_off
                        best_pgame_name = spec.name
                        winning_ppgame_ptr = target

        if best_client_table or winning_ppgame_ptr:
            _PATTERN_CACHE[cache_key] = (
                best_client_table,
                best_client_name,
                winning_ppgame_ptr,
                best_pgame_name,
            )

    pattern_hit = (best_client_table != 0) or (best_pgame_addr != 0 and best_pgame_score > 0)
    if not pattern_hit:
        lines.append("")
        lines.append("  >>> [PATTERN_MISS] 所有预设特征码均未定位到有效单位表！ <<<")
        if not any_raw_signature_matched:
            lines.append("  诊断建议：3.4.95032 编译器指令序列发生变化，请把上方 SHA-256 与 PE 区段信息发给碳哥更新特征码。")
        else:
            lines.append("  诊断建议：特征码指令本身已命中，但当前可能停留在角色选择大厅（尚未进入单机地图场景，故 pGame 为空）。")
    else:
        lines.append("")
        lines.append("  [锁定结果 Summary]")
        lines.append(
            f"    Client UnitHashTable : 0x{best_client_table:016X} (via {best_client_name or 'N/A'}, score={best_client_score})"
        )
        lines.append(
            f"    Server pGame         : 0x{best_pgame_addr:016X} (via {best_pgame_name or 'N/A'}, units_off=+0x{best_pgame_players_off:04X}, score={best_pgame_score})"
        )
    lines.append("")

    # --- STEP 3: Traverse Unit Tables for Target A (Bow Ammo) & Target B (Valkyrie Gear) ---
    arrow_quantities: list[tuple[str, int]] = []
    valkyrie_reports: list[ValkyrieReport] = []

    table_sources: list[tuple[str, int, int, int, int]] = []
    # Prefer Server pGame first (authoritative for Valkyrie & single-player quantities!), then Client table
    if best_pgame_addr and best_pgame_score > 0:
        table_sources.append(
            (
                "Server (pGame 单机权威服务端表)",
                best_pgame_addr + best_pgame_players_off + 0x000,
                best_pgame_addr + best_pgame_players_off + 0x400,
                best_pgame_addr + best_pgame_players_off + 0xC00,
                OFFSET_SERVER_NEXT,
            )
        )
    if best_client_table:
        table_sources.append(
            (
                "Client (UnitHashTable 客户端渲染表)",
                best_client_table + UNIT_PLAYER * 0x400,
                best_client_table + UNIT_MONSTER * 0x400,
                best_client_table + UNIT_ITEM * 0x400,
                OFFSET_CLIENT_NEXT,
            )
        )

    lines.append("[第 3 步：遍历单位表 — 目标 A（主角弓箭弹药） & 目标 B（八卦女武神装备）]")
    if not table_sources:
        lines.append("  (因第 2 步未锁定活跃游戏内单位表，跳过第 3 步遍历。请确认已进入单机游戏地图而非人物大厅！)")

    for src_label, players_tbl, monsters_tbl, items_tbl, next_off in table_sources:
        lines.append("")
        lines.append(f"  ==================== 数据源: {src_label} ====================")
        players = analyzer.enumerate_units_in_table(players_tbl, UNIT_PLAYER, next_off, max_total=32)
        monsters = analyzer.enumerate_units_in_table(monsters_tbl, UNIT_MONSTER, next_off, max_total=1024)
        all_items = analyzer.enumerate_units_in_table(items_tbl, UNIT_ITEM, next_off, max_total=2048)

        lines.append(
            f"  活跃单位统计: Players={len(players)} | Monsters={len(monsters)} | Items={len(all_items)}"
        )

        # --- Target A: Player Bow Ammo ---
        lines.append("")
        lines.append("  --- [目标 A：主角装备与弓箭弹药探测] ---")
        if not players:
            lines.append("  未在此表中找到 Player 单位（可能尚未进入游戏场景）。")
        for p_addr, p_class, p_uid, p_mode in players:
            p_name = analyzer.read_player_name(p_addr) or f"Player#{p_uid}"
            cls_label = PLAYER_CLASS_NAMES.get(p_class, f"Class#{p_class}")
            inv_addr, inv_off = analyzer.find_unit_inventory(p_addr)
            lines.append(
                f"  主角: {p_name} | 职业={cls_label} | UnitID={p_uid} | Addr=0x{p_addr:016X} | Mode={p_mode}"
            )
            if p_mode != 0:
                p_lvl_id, p_lvl_chain = resolve_actor_level_id(analyzer, p_addr)
                if p_lvl_id > 0 and p_lvl_chain is not None:
                    op, or1, or2, ol, oln = p_lvl_chain
                    lines.append(
                        f"  当前场景: LevelId={p_lvl_id} 【{get_level_name_i18n(p_lvl_id, 'zh-CN')} / "
                        f"{get_level_name_i18n(p_lvl_id, 'en')}】 (is_town={is_town_level_id(p_lvl_id)}) "
                        f"| 链路=Unit+0x{op:02X}->Path+0x{or1:02X}->Room1+0x{or2:02X}->Room2+0x{ol:02X}->Level+0x{oln:03X}"
                    )
                else:
                    lines.append("  当前场景: (未锁定 LevelId，可能处于切图帧或伪单位)")
            if inv_addr == 0:
                lines.append("  [!] 未在标准偏移找到合法 pInventory(0x01020304)，启动 +0x70..+0xD0 偏移自检扫描：")
                lines.extend(analyzer.dump_unit_pointer_neighborhood(p_addr))
                continue

            lines.append(f"  pInventory: 0x{inv_addr:016X} (命中偏移 UnitAny+0x{inv_off:02X})")
            p_items = analyzer.collect_inventory_items(UNIT_PLAYER, p_uid, inv_addr, all_items)
            equipped_items = [it for it in p_items if 1 <= it.body_loc <= 12]
            quiver_items = [it for it in p_items if it.quantity is not None]

            lines.append(
                f"  关联物品总数: {len(p_items)} 件（其中身上穿戴 {len(equipped_items)} 件，含数量 Stat#70 弹药/投掷物 {len(quiver_items)} 件）"
            )
            if quiver_items:
                for q_it in quiver_items:
                    loc_tag = q_it.body_loc_name
                    lines.append(
                        f"    >>> [弹药/数量命中] {loc_tag} | txtFileNo={q_it.txt_file_no} | 品质={q_it.quality_name} "
                        f"| 剩余数量 (Stat#70 Quantity) = 【 {q_it.quantity} 】"
                    )
                    if 1 <= q_it.body_loc <= 12:
                        rec = (f"{src_label.split()[0]}:{loc_tag.split()[0]}", int(q_it.quantity or 0))
                        if rec not in arrow_quantities:
                            arrow_quantities.append(rec)
            else:
                lines.append("    (当前未检出带 Stat#70 Quantity 的箭袋/投掷物；下面列出已穿戴武器槽辅助核对)")

            for eq in equipped_items:
                base_hint = KNOWN_ITEM_TXT_NAMES.get(eq.txt_file_no, f"txt#{eq.txt_file_no}")
                stat_preview = ", ".join(s.label for s in eq.stats[:8])
                lines.append(
                    f"    - [穿戴] {eq.body_loc_name:<26} | txt={eq.txt_file_no:<4} ({base_hint}) | {eq.quality_name:<16} | {stat_preview}"
                )

        # --- Target B: Valkyrie & Inventory-Bearing Summons ---
        lines.append("")
        lines.append("  --- [目标 B：八卦女武神 (Valkyrie) 与带装备召唤物/佣兵探测] ---")
        found_special_monsters = 0
        for m_addr, m_txt, m_uid, _ in monsters:
            inv_addr, inv_off = analyzer.find_unit_inventory(m_addr)
            is_valk_id = m_txt == TXT_VALKYRIE
            if not is_valk_id and inv_addr == 0:
                continue

            m_items = analyzer.collect_inventory_items(UNIT_MONSTER, m_uid, inv_addr, all_items)
            # Filter out regular monsters unless txtFileNo==357 or it genuinely owns items / known summon txt
            if not is_valk_id and not m_items and m_txt not in KNOWN_SUMMON_OR_MERC_TXT:
                continue

            found_special_monsters += 1
            m_label = KNOWN_SUMMON_OR_MERC_TXT.get(m_txt, f"SpecialMonster(txtFileNo={m_txt})")
            m_stats = analyzer.read_unit_stats(m_addr, unit_type=UNIT_MONSTER, unit_id=m_uid)
            hp_val = next((s.value >> 8 for s in m_stats if s.stat_id == 6), None)
            max_hp_val = next((s.value >> 8 for s in m_stats if s.stat_id == 7), None)

            rep = ValkyrieReport(
                source_table=src_label,
                unit_addr=m_addr,
                unit_id=m_uid,
                txt_file_no=m_txt,
                monster_label=m_label,
                inventory_addr=inv_addr,
                inventory_offset_used=inv_off,
                hp=hp_val,
                max_hp=max_hp_val,
                items=m_items,
            )
            if is_valk_id or "Valkyrie" in m_label or m_items:
                valkyrie_reports.append(rep)

            hp_str = f"{hp_val}/{max_hp_val}" if hp_val is not None and max_hp_val is not None else "N/A"
            lines.append(
                f"  ★ 命中特殊单位: 【{m_label}】 | txtFileNo={m_txt} | UnitID={m_uid} | Addr=0x{m_addr:016X} | HP={hp_str}"
            )
            lines.append(
                f"    pInventory=0x{inv_addr:016X} (offset=+0x{inv_off:02X}) | 检出挂载装备数={len(m_items)} 件"
            )
            if not m_items:
                if "Client" in src_label:
                    lines.append(
                        "    (注：Client 客户端表通常不同步女武神隐藏黄装实体，请以 Server pGame 表上方的完整装备清单为准！)"
                    )
                else:
                    lines.append("    (未遍历到装备节点，打印该单位 +0x70..+0xD0 指针邻域供核对：)")
                    lines.extend(analyzer.dump_unit_pointer_neighborhood(m_addr))
            else:
                debug_dumped_count = 0
                base_only_ids = {21, 22, 23, 24, 31, 67, 68, 70, 72, 73, 194}
                for idx, vit in enumerate(m_items, start=1):
                    base_hint = KNOWN_ITEM_TXT_NAMES.get(vit.txt_file_no, f"txt#{vit.txt_file_no}")
                    lines.append(
                        f"    [{idx}] 部位={vit.body_loc_name} | 底材={base_hint} (txtFileNo={vit.txt_file_no}) "
                        f"| 品质={vit.quality_name} | ItemUnit=0x{vit.unit_addr:016X}"
                    )
                    has_magic_affix = any(st.stat_id not in base_only_ids for st in vit.stats)
                    if not vit.stats:
                        lines.append("        (无可读 StatList 词缀)")
                    for st in vit.stats:
                        lines.append(
                            f"        • {st.label:<56} [raw: stat_id={st.stat_id}, layer={st.layer}, val={st.value}]"
                        )
                    if vit.quality >= 4 and not has_magic_affix and debug_dumped_count < 2:
                        debug_dumped_count += 1
                        lines.extend(analyzer.dump_item_statlist_debug(vit.unit_addr))

        if found_special_monsters == 0:
            lines.append("  (当前怪物列表中未发现女武神 txtFileNo=357 或携带 pInventory 的召唤物/佣兵；请确认已在城外或城内召唤出女武神！)")

        # --- Target C: Warlock Bound Demon & Summons Diagnostic ---
        if "Server" in src_label:
            lines.append("")
            lines.append("  --- [目标 C：术士绑定野外恶魔 (Warlock Bound Demon) 与召唤恶魔探测] ---")
            bd_snap = _extract_bound_demon_from_tables(
                analyzer=analyzer,
                players=players,
                monsters=monsters,
            )
            if bd_snap.found:
                sp_cn, _, sp_en = MONSTER_SPECIES_I18N.get(
                    bd_snap.txt_file_no,
                    (f"Monster#{bd_snap.txt_file_no}", f"Monster#{bd_snap.txt_file_no}", f"Monster#{bd_snap.txt_file_no}"),
                )
                aura_desc = (
                    ", ".join(
                        f"{AURA_SKILL_INFO.get(a.skill_id, ('Aura', 'Aura', 'Aura', 0, ''))[0]}"
                        f"(id={a.skill_id}, Lv.{a.skill_level}, src={a.level_source}"
                        + (
                            f", replaced_from={a.replaced_from_skill_id}@Lv.{a.replaced_from_level}"
                            if a.replaced_from_skill_id > 0
                            else ""
                        )
                        + ")"
                        for a in bd_snap.auras
                    )
                    or "无光环"
                )
                lines.append(
                    f"  ★ 命中绑定恶魔: 【{sp_cn} ({sp_en})】 | txtFileNo={bd_snap.txt_file_no} | UnitID={bd_snap.unit_id} "
                    f"| Addr=0x{bd_snap.unit_addr:016X} | mlvl={bd_snap.level} | bind_state_227={bd_snap.has_bind_state}"
                )
                lines.append(
                    f"    HP={bd_snap.hp}/{bd_snap.max_hp} | Def={bd_snap.defense} | Block={bd_snap.block_pct}%({bd_snap.block_source}) "
                    f"| ED=+{bd_snap.damage_percent}% | FlatDmg(Stat#111)=+{bd_snap.flat_normal_damage} | AR={bd_snap.attack_rating}"
                )
                lines.append(
                    f"    单锤物理伤害 ({bd_snap.damage_source}): A1={bd_snap.phys_a1_min}-{bd_snap.phys_a1_max} (base {bd_snap.base_a1_min}-{bd_snap.base_a1_max}) "
                    f"| A2={bd_snap.phys_a2_min}-{bd_snap.phys_a2_max} (base {bd_snap.base_a2_min}-{bd_snap.base_a2_max}) "
                    f"| CB={bd_snap.crushing_blow_pct}% | Crit={bd_snap.crit_pct}%"
                )
                lines.append(
                    f"    六维净抗性: 物={bd_snap.res_physical}% | 魔={bd_snap.res_magic}% | 火={bd_snap.res_fire}% "
                    f"(原始={bd_snap.res_fire_raw}%, 剥离魔污怪光环={bd_snap.tainted_fire_res_stripped}%) "
                    f"| 电={bd_snap.res_light}% | 冰={bd_snap.res_cold}% | 毒={bd_snap.res_poison}%"
                )
                lines.append(f"    隐藏词缀 ID: {bd_snap.enchants} | 光环: {aura_desc} | 活跃状态: {bd_snap.active_states}")
                if bd_snap.skills:
                    sk_dump = ", ".join(
                        f"id={s.skill_id}(Lv.{s.skill_level},mode={s.skill_mode},dw={list(s.raw_dwords[:6])})"
                        for s in bd_snap.skills
                    )
                    lines.append(f"    技能链表 ({len(bd_snap.skills)} 项): {sk_dump}")
                else:
                    lines.append("    [Debug] 未检出技能链表，打印绑定恶魔 UnitAny 指针槽 (+0x40..+0x200) 供偏移核对：")
                    u_dbg = analyzer._read_struct_prefix(bd_snap.unit_addr, max_size=0x208, min_size=0xC0)
                    if u_dbg:
                        ptr_notes: list[str] = []
                        for uoff in range(0x40, len(u_dbg) - 7, 8):
                            (uq,) = struct.unpack_from("<Q", u_dbg, uoff)
                            if analyzer.is_heap_ptr(uq):
                                peek_q = analyzer.read_u64(uq) or 0
                                ptr_notes.append(f"+0x{uoff:03X}=0x{uq:X}(*0x{peek_q:X})")
                        lines.append(f"      UnitAny ptrs: {', '.join(ptr_notes)}")
                dbg_merged, dbg_base, dbg_full, dbg_states = analyzer.read_actor_stat_details(
                    bd_snap.unit_addr, unit_type=UNIT_MONSTER, unit_id=bd_snap.unit_id
                )
                lines.append(
                    f"    [RawStats] BaseStats({len(dbg_base)}): "
                    + ", ".join(f"{sid}={val}" if lay == 0 else f"{sid}[{lay}]={val}" for (sid, lay), val in sorted(dbg_base.items()))
                )
                lines.append(
                    f"    [RawStats] FullStats({len(dbg_full)}): "
                    + ", ".join(f"{sid}={val}" if lay == 0 else f"{sid}[{lay}]={val}" for (sid, lay), val in sorted(dbg_full.items()))
                )
                if bd_snap.elem_fire_max > 0 or bd_snap.elem_light_max > 0 or bd_snap.elem_cold_max > 0 or bd_snap.spectral_hit_max > 0:
                    lines.append(
                        f"    附伤明细: 火=+{bd_snap.elem_fire_min}-{bd_snap.elem_fire_max} | 电=+{bd_snap.elem_light_min}-{bd_snap.elem_light_max} "
                        f"| 冰=+{bd_snap.elem_cold_min}-{bd_snap.elem_cold_max} | 魔法打击=+{bd_snap.spectral_hit_min}-{bd_snap.spectral_hit_max}"
                    )
                p_sel = _select_active_player_unit(analyzer, players)
                if p_sel is not None:
                    p_dbg_m, _, _, _ = analyzer.read_actor_stat_details(p_sel[0], unit_type=UNIT_PLAYER, unit_id=p_sel[2])
                    p_dbg_sk, _ = analyzer.read_unit_skills(p_sel[0])
                    sk382_b = next((s.skill_level for s in p_dbg_sk if s.skill_id == 382), 0)
                    sk376_b = next((s.skill_level for s in p_dbg_sk if s.skill_id == 376), 0)
                    sk382_e = _effective_warlock_demon_tab_slvl(sk382_b, 382, p_dbg_m)
                    sk376_e = _effective_warlock_demon_tab_slvl(sk376_b, 376, p_dbg_m)
                    lines.append(
                        f"    [PlayerSkillCheck] BindDemon(382): base={sk382_b}, eff={sk382_e} | "
                        f"SummonTainted(376): base={sk376_b}, eff={sk376_e}"
                    )
                _ = dbg_merged
                if dbg_states:
                    for sn in dbg_states:
                        lines.append(
                            f"      [StateNode] state={sn.state_id} owner=({sn.owner_type},{sn.owner_id}) "
                            f"hdr_10_28={list(sn.header_dwords)} stats={dict(sn.stats)}"
                        )
                else:
                    lines.append("    [Debug] 未检出 pMyStats 子状态节点，打印 StatListEx 非零槽位：")
                    lines.extend(analyzer.dump_item_statlist_debug(bd_snap.unit_addr))
            else:
                lines.append("  (当前未检出术士已绑定的野外恶魔单位。)")

    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # --- Prepend Quick Executive Summary Block at Top ---
    valk_only = [r for r in valkyrie_reports if r.txt_file_no == TXT_VALKYRIE and r.items]
    best_valk_items = max((len(r.items) for r in valk_only), default=0)
    if best_valk_items == 0:
        best_valk_items = max((len(r.items) for r in valkyrie_reports), default=0)
    any_bound_demon = any("★ 命中绑定恶魔:" in ln for ln in lines)

    ammo_summary = (
        ", ".join(f"{slot}={qty}" for slot, qty in arrow_quantities)
        if arrow_quantities
        else "未检出已装备箭袋数量"
    )

    summary_header = [
        "[探测快速摘要 Executive Summary]",
        f"  总耗时 (Elapsed)      : {elapsed_ms:.1f} ms",
        f"  特征码命中 (Patterns) : {'YES (成功锁定单位表!)' if pattern_hit else 'NO ([PATTERN_MISS])'}",
        f"  主角弓箭弹药 (Ammo)   : {ammo_summary}",
        f"  特殊召唤/女武神单位   : 检出 {len(valkyrie_reports)} 个记录（最高单只挂载装备 {best_valk_items} 件）",
        f"  术士绑定野外恶魔      : {'YES (已成功锁定并解析!)' if any_bound_demon else 'NO (当前未携带绑定恶魔)'}",
        "",
    ]

    final_output = "\n".join(lines[:6] + summary_header + lines[6:]) + "\n"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(final_output, encoding="utf-8")
    logger.info("Memory probe finished in %.1f ms -> %s", elapsed_ms, log_path)

    if not pattern_hit:
        short_msg = "特征码未命中或尚未进入单机地图，详情已写入 memory_probe.log"
    else:
        ammo_num = arrow_quantities[0][1] if arrow_quantities else None
        ammo_part = f"箭矢={ammo_num}支" if ammo_num is not None else "未穿箭袋"
        demon_part = " | 已锁定绑定恶魔" if any_bound_demon else ""
        short_msg = f"命中单位表！{ammo_part} | 召唤物装备={best_valk_items}件{demon_part}"

    return ProbeSummary(
        success=True,
        pattern_hit=pattern_hit,
        short_message=short_msg,
        log_path=log_path,
        arrow_quantities=arrow_quantities,
        valkyrie_count=len(valkyrie_reports),
        valkyrie_item_count=best_valk_items,
        bound_demon_found=any_bound_demon,
    )


def get_memory_probe_log_path(base_dir: Path | None = None) -> Path:
    return (base_dir or get_app_dir()) / "memory_probe.log"


def execute_live_d2r_memory_probe(base_dir: Path | None = None) -> ProbeSummary:
    """Attach to live `D2R.exe` on Windows in strict read-only mode and generate `memory_probe.log`."""
    log_path = get_memory_probe_log_path(base_dir)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if not IS_WINDOWS:
        msg = "当前为非 Windows 系统（macOS/Linux 开发环境），实机内存读取仅在 Windows 版 D2R.exe 下运行。"
        log_path.write_text(
            f"[{now_str}] [SKIP_NON_WINDOWS] {msg}\n",
            encoding="utf-8",
        )
        return ProbeSummary(
            success=False,
            pattern_hit=False,
            short_message=msg,
            log_path=log_path,
        )

    reader: Win32ProcessMemoryReader | None = None
    try:
        reader = Win32ProcessMemoryReader.attach_d2r()
        file_ver, sha_hex = query_pe_file_fingerprint(reader.exe_path)
        return run_memory_probe_with_reader(
            reader=reader,
            log_path=log_path,
            file_version=file_ver,
            sha256_hex=sha_hex,
        )
    except Exception as exc:
        logger.warning("D2R memory probe failed: %s", exc)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            "================================================================================\n"
            "  D2R ClownRadar — Phase 2A 离线只读内存探针 (未连接/出错)\n"
            f"  时间: {now_str}\n"
            "================================================================================\n\n"
            f"错误原因: {exc}\n\n"
            "排查提示:\n"
            "  1. 请确认《暗黑破坏神2：重制版》(D2R.exe) 已启动，且角色已进入单机游戏地图。\n"
            "  2. 若 D2R 以管理员权限运行，请右键 D2R-ClownRadar.exe 选择「以管理员身份运行」。\n",
            encoding="utf-8",
        )
        return ProbeSummary(
            success=False,
            pattern_hit=False,
            short_message=str(exc),
            log_path=log_path,
        )
    finally:
        if reader is not None:
            reader.close()


# ---------------------------------------------------------------------------
# Phase 2B Fast Live Snapshot Engine (500ms Bow Ammo HUD & F10 Valkyrie Gossip)
# ---------------------------------------------------------------------------


def resolve_or_cache_tables(
    reader: ProcessMemoryReader,
    *,
    force_rescan: bool = False,
) -> tuple[int, int]:
    """Return `(client_table_addr, ppgame_ptr_addr)` for `reader`, using `_PATTERN_CACHE` once `ppgame_ptr` is resolved.

    Guard against early-startup `.text` unpacking (when ClownRadar is launched BEFORE `D2R.exe`):
    - Never permanently caches a partial entry where `ppgame_ptr == 0` (which previously caused Bow Ammo
      to fall back to `ClientTable` forever while `F10` Valkyrie Gossip permanently failed to find `pGame`!).
    - Allows `force_rescan=True` self-healing if a startup-resolved `ppgame_ptr` fails once the player
      is confirmed inside a live map.
    """
    analyzer = D2RMemoryAnalyzer(reader)
    cache_key = (reader.pid, reader.base_address)
    now_mono = time.monotonic()

    if force_rescan:
        _PATTERN_CACHE.pop(cache_key, None)
        _VERIFIED_LIVE_PGAME_KEYS.discard(cache_key)
        _LAST_UNVERIFIED_SCAN_AT.pop(cache_key, None)
        _UNVERIFIED_SCAN_ATTEMPTS.pop(cache_key, None)
    else:
        attempts = _UNVERIFIED_SCAN_ATTEMPTS.get(cache_key, 0)
        retry_cooldown = 1.5 if attempts < 2 else 4.0
        cached = _PATTERN_CACHE.get(cache_key)
        if cached is not None:
            c_tbl, _, ppgame_ptr, _ = cached
            if ppgame_ptr:
                return c_tbl, ppgame_ptr
            # Legacy/synthetic client-only entry: retry after cooldown in case `.text` finished unpacking
            last_try = _LAST_UNVERIFIED_SCAN_AT.get(cache_key, 0.0)
            if (now_mono - last_try) < retry_cooldown:
                return c_tbl, ppgame_ptr
            _PATTERN_CACHE.pop(cache_key, None)
        else:
            # Throttle repeated full-module reads while D2R.exe sits at Title Screen before `.text` unpacks
            last_try = _LAST_UNVERIFIED_SCAN_AT.get(cache_key, -999.0)
            if (now_mono - last_try) < retry_cooldown:
                return 0, 0

    image_bytes, _ = reader.read_module_image()
    sections = parse_pe_sections_from_image(image_bytes)
    scan_buf = image_bytes
    scan_base_rva = 0
    for sec in sections:
        if sec.name == ".text" and sec.virtual_address + sec.virtual_size <= len(image_bytes):
            scan_buf = image_bytes[sec.virtual_address : sec.virtual_address + sec.virtual_size]
            scan_base_rva = sec.virtual_address
            break

    best_client_table = 0
    best_client_score = 0
    best_client_name = ""
    best_pgame_score = 0
    best_pgame_name = ""
    winning_ppgame_ptr = 0
    mod_start = reader.base_address
    mod_end = mod_start + reader.image_size

    for spec in CANDIDATE_PATTERNS:
        # Once a strict pattern already locked a live scored table, skip looser fallback patterns
        if spec.category == "server_pgame" and winning_ppgame_ptr != 0 and best_pgame_score > 0:
            continue
        if spec.category == "client_unit_table" and best_client_table != 0 and best_client_score > 0:
            continue

        pat = parse_ida_pattern(spec.signature)
        rel_hits = scan_pattern_offsets(scan_buf, pat, max_matches=16)
        rva_hits = [scan_base_rva + h for h in rel_hits]
        if not rva_hits:
            continue

        for rva in rva_hits[:12]:
            target = resolve_pattern_target(image_bytes, reader.base_address, rva, spec)
            if target is None or not (mod_start <= target < mod_end):
                continue
            if spec.category == "client_unit_table":
                score, _ = analyzer.validate_client_unit_table(target)
                if score > best_client_score or (best_client_table == 0 and len(rva_hits) == 1):
                    best_client_score = score
                    best_client_table = target
                    best_client_name = spec.name
            elif spec.category == "server_pgame":
                # Screen candidates strictly at known 0x2230 without 544-offset sweeps on non-pGame globals!
                # CRITICAL STARTUP RACE GUARD: While D2R.exe is unpacking `.text` during launch, loose patterns
                # `server-pgame-v2-branch` (24 total matches) or `server-pgame-v3-movtest` (23 total matches)
                # can temporarily see `len(rva_hits) == 1` on a non-game `.data` global before `server-pgame-v1-strict`
                # finishes decrypting! Only `server-pgame-v1-strict` (with `*target == 0` in Character Lobby) is
                # allowed to tentatively claim `winning_ppgame_ptr` when `score == 0`!
                _, _, score, _ = analyzer.validate_server_pgame(target, allow_offset_sweep=False)
                is_strict_lobby_null = (
                    spec.name == "server-pgame-v1-strict"
                    and len(rva_hits) == 1
                    and (analyzer.read_u64(target) or 0) == 0
                )
                if score > best_pgame_score or (winning_ppgame_ptr == 0 and is_strict_lobby_null):
                    best_pgame_score = score
                    best_pgame_name = spec.name
                    winning_ppgame_ptr = target

    # Self-healing fallback: if a future patch shifted `0x2230`, run the 1-time offset sweep ONLY on the
    # winning `ppGame` pointer (never on 24 false-positive globals!).
    if winning_ppgame_ptr and best_pgame_score == 0:
        cand_pg = analyzer.read_u64(winning_ppgame_ptr)
        if cand_pg and analyzer.is_heap_ptr(cand_pg) and (best_client_score > 0 or best_client_table == 0):
            _, _, swept_score, _ = analyzer.validate_server_pgame(winning_ppgame_ptr, allow_offset_sweep=True)
            if swept_score > 0:
                best_pgame_score = swept_score

    if best_pgame_score > 0:
        _VERIFIED_LIVE_PGAME_KEYS.add(cache_key)

    # CRITICAL: Only cache permanently once `winning_ppgame_ptr != 0`! If `D2R.exe` was caught mid-unpacking
    # (`winning_ppgame_ptr == 0`), record `_LAST_UNVERIFIED_SCAN_AT` so we retry cleanly 1.5s later!
    if winning_ppgame_ptr:
        _PATTERN_CACHE[cache_key] = (
            best_client_table,
            best_client_name,
            winning_ppgame_ptr,
            best_pgame_name,
        )
        _LAST_UNVERIFIED_SCAN_AT.pop(cache_key, None)
        _UNVERIFIED_SCAN_ATTEMPTS.pop(cache_key, None)
    else:
        _LAST_UNVERIFIED_SCAN_AT[cache_key] = now_mono
        _UNVERIFIED_SCAN_ATTEMPTS[cache_key] = _UNVERIFIED_SCAN_ATTEMPTS.get(cache_key, 0) + 1
        if best_client_table:
            _PATTERN_CACHE[cache_key] = (
                best_client_table,
                best_client_name,
                0,
                "",
            )
    return best_client_table, winning_ppgame_ptr


def _select_active_player_unit(
    analyzer: D2RMemoryAnalyzer,
    players: list[tuple[int, int, int, int]],
) -> tuple[int, int, int, str] | None:
    """Pick the real active player character (ignoring `Mode == 0` D2R stash tab pseudo-players)."""
    if not players:
        return None
    scored: list[tuple[int, int, int, int, str]] = []
    for p_addr, p_txt, p_uid, p_mode in players:
        p_name = analyzer.read_player_name(p_addr)
        inv_addr, _ = analyzer.find_unit_inventory(p_addr)
        rank = 0
        if p_mode != 0:
            rank += 100
        if p_uid == 1:
            rank += 40
        if inv_addr:
            rank += 20
        if p_name:
            rank += 10
        scored.append((rank, -p_uid, p_addr, p_txt, p_name))
    scored.sort(reverse=True)
    best = scored[0]
    return best[2], best[3], -best[1], best[4]


def extract_bow_ammo_snapshot_from_reader(reader: ProcessMemoryReader) -> BowAmmoSnapshot:
    """Fast `<1ms` read-only poll returning the active character's Bow/Crossbow ammo state."""
    analyzer = D2RMemoryAnalyzer(reader)
    client_table, ppgame_ptr = resolve_or_cache_tables(reader)

    players_table = 0
    next_off = OFFSET_SERVER_NEXT
    items_table = 0
    active_pgame = 0

    if ppgame_ptr:
        cand_pgame = analyzer.read_u64(ppgame_ptr) or 0
        if cand_pgame == 0:
            # `ppgame_ptr` is resolved and `*ppGame == 0` -> player is on Character Selection Lobby (NOT in an offline map)!
            # Never fall back to `ClientTable` here, because D2R renders the 3D lobby preview avatar in `ClientTable`!
            return BowAmmoSnapshot(attached=True, in_game=False, should_show=False)
        pgame, p_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)
        if pgame and g_score > 0:
            active_pgame = pgame
            players_table = pgame + p_off
            items_table = pgame + (p_off + 0xC00)
            next_off = OFFSET_SERVER_NEXT

    if not players_table and not ppgame_ptr and client_table:
        c_score, _ = analyzer.validate_client_unit_table(client_table)
        if c_score > 0:
            players_table = client_table + UNIT_PLAYER * 0x400
            items_table = client_table + UNIT_ITEM * 0x400
            next_off = OFFSET_CLIENT_NEXT

    if not players_table:
        return BowAmmoSnapshot(attached=True, in_game=False, should_show=False)

    players = analyzer.enumerate_units_in_table(players_table, UNIT_PLAYER, next_off, max_total=32)
    chosen = _select_active_player_unit(analyzer, players)
    if chosen is None:
        return BowAmmoSnapshot(attached=True, in_game=False, should_show=False)

    p_addr, _, p_uid, p_name = chosen
    inv_addr, _ = analyzer.find_unit_inventory(p_addr)
    if not inv_addr:
        return BowAmmoSnapshot(
            attached=True,
            in_game=True,
            should_show=False,
            character_name=p_name,
            game_session_id=active_pgame,
        )

    # CRITICAL FIX: In D2R 3.4, `Inventory.pFirstItem/pLastItem` only seeds 1-2 backpack grid nodes
    # (so `collect_inventory_items(..., [])` returns non-empty backpack potions/charms WITHOUT reaching
    # equipped `BodyLoc 4/5` slots!). Always pre-filter `items_table` to bow/crossbow/quiver `txtFileNo`s
    # (typically only 3-5 items out of ~600!) so equipped & backpack quivers are 100% discovered in ~3ms!
    filtered_raw_items: list[tuple[int, int, int, int]] = []
    if items_table:
        all_raw_items = analyzer.enumerate_units_in_table(items_table, UNIT_ITEM, next_off)
        filtered_raw_items = [
            entry for entry in all_raw_items if entry[1] in RELEVANT_AMMO_AND_BOW_TXT_IDS
        ]

    p_items = analyzer.collect_inventory_items(UNIT_PLAYER, p_uid, inv_addr, filtered_raw_items)

    equipped_quiver_kind: str | None = None
    equipped_qty = 0
    holding_bow_kind: str | None = None
    reserve_arrows = 0
    reserve_bolts = 0

    for it in p_items:
        # Active weapon hands: RightArm (4) & LeftArm (5) with InvPage == 0xFF
        if it.body_loc in (4, 5):
            if it.txt_file_no == TXT_ARROWS:
                equipped_quiver_kind = "arrows"
                equipped_qty += it.quantity or 0
            elif it.txt_file_no == TXT_BOLTS:
                equipped_quiver_kind = "bolts"
                equipped_qty += it.quantity or 0
            elif it.txt_file_no in BOW_TXT_IDS:
                holding_bow_kind = "arrows"
            elif it.txt_file_no in CROSSBOW_TXT_IDS:
                holding_bow_kind = "bolts"
        elif it.body_loc == 0 and it.inv_page == 0:
            # Strictly count only Player Backpack (inv_page == 0) spare quivers, never town Stash (4)!
            if it.txt_file_no == TXT_ARROWS and it.quantity:
                reserve_arrows += it.quantity
            elif it.txt_file_no == TXT_BOLTS and it.quantity:
                reserve_bolts += it.quantity

    active_kind = equipped_quiver_kind or holding_bow_kind
    if active_kind is None:
        return BowAmmoSnapshot(
            attached=True,
            in_game=True,
            should_show=False,
            character_name=p_name,
            game_session_id=active_pgame,
        )

    reserve_qty = reserve_arrows if active_kind == "arrows" else reserve_bolts
    return BowAmmoSnapshot(
        attached=True,
        in_game=True,
        should_show=True,
        ammo_kind=active_kind,
        equipped_qty=equipped_qty,
        reserve_qty=reserve_qty,
        character_name=p_name,
        game_session_id=active_pgame,
    )


def extract_valkyrie_snapshot_from_reader(reader: ProcessMemoryReader) -> ValkyrieSnapshot:
    """Read the currently alive summoned Valkyrie (`txtFileNo == 357`) and her 7 rolled items from Server `pGame`."""
    analyzer = D2RMemoryAnalyzer(reader)
    cache_key = (reader.pid, reader.base_address)
    _, ppgame_ptr = resolve_or_cache_tables(reader)

    pgame = 0
    p_off = OFFSET_PGAME_PLAYERS
    g_score = 0
    if ppgame_ptr:
        pgame, p_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)

    # Self-healing when ClownRadar started BEFORE D2R.exe (or cached a lobby/early-unpack ppGame):
    # `F10` is an explicit on-demand user action, so ALWAYS try one fresh `.text` rescan if `g_score <= 0`!
    if not ppgame_ptr or not pgame or g_score <= 0:
        logger.info(
            "Valkyrie snapshot: cached ppGame (0x%X, score=%d) inactive; forcing fresh AOB table rescan...",
            ppgame_ptr,
            g_score,
        )
        _, ppgame_ptr = resolve_or_cache_tables(reader, force_rescan=True)
        if ppgame_ptr:
            pgame, p_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)

    if not ppgame_ptr or not pgame or g_score <= 0:
        return ValkyrieSnapshot(attached=True, in_game=False, found=False)

    _VERIFIED_LIVE_PGAME_KEYS.add(cache_key)

    monsters_table = pgame + (p_off + 0x400)
    items_table = pgame + (p_off + 0xC00)
    monsters = analyzer.enumerate_units_in_table(monsters_table, UNIT_MONSTER, OFFSET_SERVER_NEXT)
    all_items: list[tuple[int, int, int, int]] | None = None

    # Evaluate all `txtFileNo == 357` Valkyrie records and pick the alive one (`mode != 12` & `len(items) > 0`)
    candidates: list[tuple[int, int, int, int | None, int | None, list[DecodedItem]]] = []
    for m_addr, m_txt, m_uid, m_mode in monsters:
        if m_txt != TXT_VALKYRIE:
            continue
        inv_addr, _ = analyzer.find_unit_inventory(m_addr)
        if not inv_addr:
            continue
        if all_items is None:
            all_items = analyzer.enumerate_units_in_table(items_table, UNIT_ITEM, OFFSET_SERVER_NEXT)
        v_items = analyzer.collect_inventory_items(UNIT_MONSTER, m_uid, inv_addr, all_items)
        equipped_items = [it for it in v_items if 1 <= it.body_loc <= 12]
        if not equipped_items and v_items:
            equipped_items = v_items
        if not equipped_items or m_mode == 12:  # MONMODE_DEAD == 12
            continue

        m_stats = analyzer.read_unit_stats(m_addr, unit_type=UNIT_MONSTER, unit_id=m_uid)
        hp_val = next((s.value >> 8 for s in m_stats if s.stat_id == 6), None)
        max_hp_val = next((s.value >> 8 for s in m_stats if s.stat_id == 7), None)
        if hp_val is not None and hp_val <= 0:
            continue

        rank = len(equipped_items) * 1000 + m_uid
        candidates.append((rank, m_uid, m_mode, hp_val, max_hp_val, equipped_items))

    if not candidates:
        return ValkyrieSnapshot(attached=True, in_game=True, found=False)

    candidates.sort(key=lambda x: x[0], reverse=True)
    _, best_uid, _, best_hp, best_max_hp, best_items = candidates[0]
    return ValkyrieSnapshot(
        attached=True,
        in_game=True,
        found=True,
        unit_id=best_uid,
        hp=best_hp,
        max_hp=best_max_hp,
        items=best_items,
    )


# ---------------------------------------------------------------------------
# Phase 2D Warlock Bound Demon (`Bind Demon`, Skill 382) & Class Dispatcher
# ---------------------------------------------------------------------------

# Reverse lookup from `states.txt` caster/target aura state ID -> canonical Paladin/Monster Aura Skill ID
_FRIENDLY_STATE_TO_AURA_SKILL: dict[int, int] = {
    33: 98,   # Might
    34: 99,   # Prayer
    35: 102,  # Holy Fire (`holyfire` caster state)
    36: 103,  # Thorns
    37: 104,  # Defiance
    40: 108,  # Blessed Aim
    41: 115,  # Vigor (`stamina`)
    42: 113,  # Concentration
    43: 114,  # Holy Freeze (`holywind` caster state)
    45: 109,  # Cleansing
    46: 118,  # Holy Shock (`holyshock` caster state)
    47: 119,  # Sanctuary
    48: 120,  # Meditation
    49: 122,  # Fanaticism
    28: 123,  # Conviction (caster)
    8: 125,   # Salvation (`resistall`)
}


def _infer_aura_level_from_state_stats(
    skill_id: int,
    stats: dict[int, int],
    *,
    is_caster_self: bool,
) -> int:
    """Infer exact aura `slvl` from linear `skills.txt` `ln34` / `ln56` state stats when available."""
    if skill_id == 115 and 162 in stats:
        # Vigor: skill_staminapercent (162) = 50 + 25 * (slvl - 1)
        val = stats[162]
        if val >= 50 and (val - 50) % 25 == 0:
            return (val - 50) // 25 + 1
    elif skill_id == 113 and 25 in stats:
        # Concentration: damagepercent (25) = 60 + 15 * (slvl - 1)
        val = stats[25]
        if val >= 60 and (val - 60) % 15 == 0:
            return (val - 60) // 15 + 1
    elif skill_id == 122 and is_caster_self and 25 in stats:
        # Fanaticism caster self-ED: damagepercent (25) = 50 + 17 * (slvl - 1)
        val = stats[25]
        if val >= 50 and (val - 50) % 17 == 0:
            return (val - 50) // 17 + 1
    elif skill_id == 98 and 25 in stats:
        # Might: damagepercent (25) = 40 + 10 * (slvl - 1)
        val = stats[25]
        if val >= 40 and (val - 40) % 10 == 0:
            return (val - 40) // 10 + 1
    elif skill_id in (103, 428) and 131 in stats:
        # Thorns: thorns_percent (131) = 250 + 40 * (slvl - 1)
        val = stats[131]
        if val >= 250 and (val - 250) % 40 == 0:
            return (val - 250) // 40 + 1
    elif skill_id == 108 and 119 in stats:
        # Blessed Aim: item_tohit_percent (119) = 75 + 15 * (slvl - 1)
        val = stats[119]
        if val >= 75 and (val - 75) % 15 == 0:
            return (val - 75) // 15 + 1
    elif skill_id == 104 and 16 in stats:
        # Defiance: item_armor_percent (16) = 70 + 10 * (slvl - 1)
        val = stats[16]
        if val >= 70 and (val - 70) % 10 == 0:
            return (val - 70) // 10 + 1
    return 0


def _resolve_monster_block(
    txt_file_no: int,
    mlvl: int,
    dynamic_block: int,
    shield_comp: int,
    has_body_comps: bool,
) -> tuple[int, str, int]:
    """Return `(effective_block_pct, block_source, static_shield_block_pct)` for a Bound Demon.

    CRITICAL LIVE D2R 3.4 VERIFICATION: `D2Game` populates `Stat ID 20 (toblock)` from `monstats.txt`
    on ALL monsters (e.g. Urdar `txt=189` gets `Stat#20 = 42`), but combat block checks gate `Stat#20`
    strictly on `ShieldBlockOverride || (mBL && SH && bComponent[COMP_SHIELD])`! Therefore species absent
    from `MONSTER_BLOCK_INFO` cannot block (`0%`, `'none'`).
    """
    blk_entry = MONSTER_BLOCK_INFO.get(txt_file_no)
    if blk_entry is None:
        return 0, "none", 0

    bn, bnm, bh, mode = blk_entry
    if mlvl >= 66:
        static_blk = bh
    elif mlvl >= 36:
        static_blk = bnm
    else:
        static_blk = bn

    eff_pct = dynamic_block if dynamic_block > 0 else static_blk
    if eff_pct <= 0:
        return 0, "none", 0

    if mode == 2:
        # ShieldBlockOverride == 1 (blocks unconditionally without shield)
        return eff_pct, "innate", static_blk
    if mode == 3:
        # `SHv` has no `nil` option -> every spawned unit holds a shield
        return eff_pct, "shield", static_blk

    # `mode == 1`: `SHv` includes `nil` (e.g. Dark Hunter `nil,buc,lrg,kit`)
    if has_body_comps and shield_comp == 0:
        return 0, "no_shield", static_blk
    return eff_pct, "shield", static_blk


def _resolve_bound_demon_auras(
    demon_uid: int,
    skills: list[DecodedSkill],
    demon_states: list[DecodedStateNode],
    player_states: list[DecodedStateNode],
    base_stats: dict[tuple[int, int], int] | None = None,
    full_stats: dict[tuple[int, int], int] | None = None,
) -> list[BoundDemonAuraInfo]:
    """Combine `UnitAny.pSkills` aura levels with live buff stats on the Bound Demon / Warlock Player.

    Strips dormant pre-bind `D2SkillStrc` corpse nodes left behind by D2R Patch 3.2+ `Bind Demon`
    aura conversions (`Blessed Aim -> Thorns`, `Might -> Concentration`, `Holy Fire/Shock -> Vigor`,
    `Conviction -> Fanaticism`).
    """
    auras: list[BoundDemonAuraInfo] = []
    seen_aura_states: set[int] = set()
    b_map = base_stats or {}
    f_map = full_stats or {}

    for sk in skills:
        info = AURA_SKILL_INFO.get(sk.skill_id)
        if info is None:
            continue
        _cn, _tw, _en, assoc_state, _tier = info

        # Look for active state node on demon (self) or player (party buff cast by demon_uid)
        self_node = next(
            (
                n
                for n in demon_states
                if assoc_state > 0
                and n.state_id == assoc_state
                and (n.owner_id in (0, demon_uid) or n.owner_type == UNIT_MONSTER)
            ),
            None,
        )
        player_node = next(
            (
                n
                for n in player_states
                if assoc_state > 0
                and n.state_id == assoc_state
                and (n.owner_type == UNIT_MONSTER and n.owner_id in (0, demon_uid))
            ),
            None,
        )
        if player_node is None and assoc_state > 0:
            player_node = next((n for n in player_states if n.state_id == assoc_state), None)

        chosen_node = player_node or self_node
        live_stats: dict[int, int] = {}
        if chosen_node is not None:
            for (sid, lay), val in chosen_node.stats.items():
                if lay == 0 and val != 0:
                    live_stats[sid] = val

        # Cross-verify linear skill level formula if self/player state node is present
        lvl = sk.skill_level
        lvl_src = "skill_list"
        inferred_lvl = 0
        if self_node is not None:
            self_flat = {sid: val for (sid, lay), val in self_node.stats.items() if lay == 0}
            inferred_lvl = _infer_aura_level_from_state_stats(sk.skill_id, self_flat, is_caster_self=True)
        if inferred_lvl <= 0 and player_node is not None:
            pl_flat = {sid: val for (sid, lay), val in player_node.stats.items() if lay == 0}
            inferred_lvl = _infer_aura_level_from_state_stats(sk.skill_id, pl_flat, is_caster_self=False)

        if inferred_lvl > 0 and (lvl <= 1 or (lvl != inferred_lvl and inferred_lvl in sk.raw_dwords)):
            lvl = inferred_lvl
            lvl_src = "state_formula"

        if assoc_state > 0:
            seen_aura_states.add(assoc_state)
        auras.append(
            BoundDemonAuraInfo(
                skill_id=sk.skill_id,
                skill_level=lvl,
                state_id=assoc_state,
                level_source=lvl_src,
                live_effect_stats=live_stats,
            )
        )

    # Fallback: recover friendly or caster-self aura (including Holy Freeze `43`, Holy Fire `35`, Holy Shock `46`)
    # directly from state nodes owned by `(UNIT_MONSTER, demon_uid)` in case `pSkills` was stripped or shifted!
    if not auras:
        for is_self, node_list in ((True, demon_states), (False, player_states)):
            for node in node_list:
                if node.state_id in seen_aura_states:
                    continue
                sk_id = _FRIENDLY_STATE_TO_AURA_SKILL.get(node.state_id)
                if sk_id is None:
                    continue
                if node.owner_type == UNIT_MONSTER and node.owner_id not in (0, demon_uid):
                    continue
                if not is_self and not (node.owner_type == UNIT_MONSTER and node.owner_id == demon_uid):
                    continue
                flat = {sid: val for (sid, lay), val in node.stats.items() if lay == 0 and val != 0}
                inferred = _infer_aura_level_from_state_stats(sk_id, flat, is_caster_self=is_self)
                # Also check if `D2StatListStrc` header carries `(dwSkillNo, dwSLvl)` directly!
                if inferred <= 0 and len(node.header_dwords) >= 5:
                    for idx_sk, dw_val in enumerate(node.header_dwords[:-1]):
                        if dw_val in (sk_id, 365, 368, 369, 428):
                            nxt_lvl = node.header_dwords[idx_sk + 1]
                            if 1 <= nxt_lvl <= 60:
                                inferred = int(nxt_lvl)
                                break
                seen_aura_states.add(node.state_id)
                auras.append(
                    BoundDemonAuraInfo(
                        skill_id=sk_id,
                        skill_level=inferred,
                        state_id=node.state_id,
                        level_source="state_formula" if inferred > 0 else "state_only",
                        live_effect_stats=flat,
                    )
                )

    # Filter dormant pre-bind banned auras left in `pSkills` by Patch 3.2+ `Bind Demon` conversions:
    # 1) Primary case (verified on live `Blood Clan` `pSkills=[108@Lv.19, 184@Lv.1, 103@Lv.9]`):
    #    `pSkills` holds BOTH the orphaned pre-bind banned aura AND the active post-bind replacement aura.
    allowed_post_bind = [a for a in auras if a.skill_id not in BIND_DEMON_REPLACED_AURA_MAP]
    dormant_pre_bind = [
        a for a in auras if a.skill_id in BIND_DEMON_REPLACED_AURA_MAP and not a.live_effect_stats
    ]
    if allowed_post_bind and dormant_pre_bind:
        for old_a in dormant_pre_bind:
            expected_rep = BIND_DEMON_REPLACED_AURA_MAP[old_a.skill_id]
            target_a = next(
                (
                    a
                    for a in allowed_post_bind
                    if a.skill_id == expected_rep or (expected_rep == 103 and a.skill_id == 428)
                ),
                allowed_post_bind[0],
            )
            if target_a.replaced_from_skill_id == 0:
                target_a.replaced_from_skill_id = old_a.skill_id
                target_a.replaced_from_level = old_a.skill_level
        dormant_ids = {id(a) for a in dormant_pre_bind}
        auras = [a for a in auras if id(a) not in dormant_ids]
    elif len(auras) == 1 and dormant_pre_bind and f_map:
        # 2) Safety net if `pSkills` only retained the banned skill while `FullStats` proves replacement is active
        old_a = dormant_pre_bind[0]
        expected_rep = BIND_DEMON_REPLACED_AURA_MAP[old_a.skill_id]
        if expected_rep == 103 and f_map.get((131, 0), 0) >= 250 and b_map.get((131, 0), 0) == 0:
            th_val = f_map[(131, 0)]
            rep_lvl = _infer_aura_level_from_state_stats(103, {131: th_val}, is_caster_self=True)
            auras = [
                BoundDemonAuraInfo(
                    skill_id=103,
                    skill_level=rep_lvl,
                    state_id=AURA_SKILL_INFO[103][3],
                    level_source="state_formula" if rep_lvl > 0 else "state_only",
                    live_effect_stats={131: th_val},
                    replaced_from_skill_id=old_a.skill_id,
                    replaced_from_level=old_a.skill_level,
                )
            ]
        elif expected_rep == 115 and f_map.get((162, 0), 0) >= 50 and b_map.get((162, 0), 0) == 0:
            st_val = f_map[(162, 0)]
            rep_lvl = _infer_aura_level_from_state_stats(115, {162: st_val}, is_caster_self=True)
            auras = [
                BoundDemonAuraInfo(
                    skill_id=115,
                    skill_level=rep_lvl,
                    state_id=AURA_SKILL_INFO[115][3],
                    level_source="state_formula" if rep_lvl > 0 else "state_only",
                    live_effect_stats={162: st_val},
                    replaced_from_skill_id=old_a.skill_id,
                    replaced_from_level=old_a.skill_level,
                )
            ]

    return auras


def _dm_curve_int(slvl: int, val_min: int, val_max: int) -> int:
    """Blizzard `dm` diminishing-returns skill curve: `((110*slvl)*(max-min))/(100*(slvl+6)) + min`."""
    if slvl <= 0:
        return 0
    return int(((110 * slvl) * (val_max - val_min)) // (100 * (slvl + 6)) + val_min)


def _effective_warlock_demon_tab_slvl(
    base_slvl: int,
    skill_id: int,
    player_merged: dict[tuple[int, int], int],
) -> int:
    """Compute effective Warlock Demons-tab (`SkillPage=1`, tab `21` / `56`) skill level from hard points + `+Skills`."""
    if base_slvl <= 0:
        return 0
    bonus = (
        max(0, player_merged.get((127, 0), 0))  # item_allskills (+Battle Command)
        + max(0, player_merged.get((83, CLASS_ID_WARLOCK), 0))  # item_addclassskills (Warlock=7)
        + max(
            0,
            player_merged.get((188, 21), 0),
            player_merged.get((188, (CLASS_ID_WARLOCK << 3) | 0), 0),
        )  # item_addskill_tab (Warlock Demons tab: linear 21 or packed 56)
        + max(0, player_merged.get((107, skill_id), 0))  # item_singleskill
        + max(0, player_merged.get((97, skill_id), 0))   # item_nonclassskill
    )
    return base_slvl + bonus


def _resolve_bound_demon_combat_damage(
    *,
    txt_file_no: int,
    mlvl: int,
    f_type_flags: int,
    enchants: list[int],
    merged_m: dict[tuple[int, int], int],
    base_m: dict[tuple[int, int], int] | None = None,
    bind_demon_slvl: int,
) -> dict[str, int | str]:
    """Compute exact single-hit physical (A1/A2), elemental/enchant, AR, Crushing Blow, and Crit stats.

    Combines live `FullStats` (`Stat#21..24`, `Stat#111 item_normaldamage` Grief-style flat +Dmg,
    `Stat#25 damagepercent`, `Stat#48..59`, `Stat#136`, `Stat#19`) with CASC `monstats.txt` × `monlvl.txt`
    and `monprop.txt` ground-truth fallbacks.
    """
    diff_idx = 2 if mlvl >= 66 else (1 if mlvl >= 36 else 0)
    clamped_lvl = max(1, min(110, mlvl if mlvl > 0 else 85))
    lvl_row = MONLVL_SCALE_TABLE.get(clamped_lvl, (100, 100, 100, 100, 100, 100))
    dm_scale = lvl_row[diff_idx]
    th_scale = lvl_row[3 + diff_idx]

    casc_a1_min = casc_a1_max = casc_a2_min = casc_a2_max = 0
    casc_ar = casc_crit = casc_cb = 0
    c_row = MONSTER_COMBAT_INFO.get(txt_file_no)
    if c_row is not None:
        off = diff_idx * 4
        raw_a1_mn, raw_a1_mx, raw_a2_mn, raw_a2_mx = c_row[off : off + 4]
        raw_th = c_row[12 + diff_idx]
        casc_crit = c_row[15]
        casc_cb = c_row[17] if diff_idx == 2 else (c_row[16] if diff_idx == 1 else 0)
        no_ratio = c_row[18]
        if no_ratio:
            casc_a1_min, casc_a1_max = raw_a1_mn, raw_a1_mx
            casc_a2_min, casc_a2_max = raw_a2_mn, raw_a2_mx
            casc_ar = raw_th
        else:
            casc_a1_min = (raw_a1_mn * dm_scale) // 100
            casc_a1_max = (raw_a1_mx * dm_scale) // 100
            casc_a2_min = (raw_a2_mn * dm_scale) // 100
            casc_a2_max = (raw_a2_mx * dm_scale) // 100
            casc_ar = (raw_th * th_scale) // 100

    mem_a1_min = merged_m.get((21, 0), 0)
    mem_a1_max = merged_m.get((22, 0), 0)
    mem_a2_min = merged_m.get((23, 0), 0)
    mem_a2_max = merged_m.get((24, 0), 0)

    # `Stat ID 111` (`item_normaldamage`): Bind Demon's Grief-style flat `+Damage` (`50 + 25*(slvl-1)`, e.g. +900 at Lv.35)
    flat_dmg = merged_m.get((111, 0), 0)
    if flat_dmg <= 0:
        mod_sk = merged_m.get((350, 0), 0)
        mod_lvl = merged_m.get((351, 0), 0)
        eff_bind_slvl = mod_lvl if (mod_lvl > 0 and mod_sk in (0, 382)) else bind_demon_slvl
        if eff_bind_slvl > 0:
            flat_dmg = 50 + 25 * (eff_bind_slvl - 1)

    dmg_pct = merged_m.get((25, 0), 0)
    ed_mult = max(10, 100 + dmg_pct)

    damage_source = "none"
    base_a1_min = base_a1_max = 0
    eff_a1_min = eff_a1_max = 0
    if mem_a1_max > 0:
        damage_source = "memory_stats"
        # Guard against double-adding `flat_dmg` if `D2Game` already folded `Stat#111` into `Stat#21..22`
        if flat_dmg > 0 and casc_a1_min > 0 and mem_a1_min >= casc_a1_min + int(flat_dmg * 0.8):
            base_a1_min = max(1, mem_a1_min - flat_dmg)
            base_a1_max = max(base_a1_min, mem_a1_max - flat_dmg)
            eff_a1_min, eff_a1_max = mem_a1_min, mem_a1_max
        else:
            base_a1_min, base_a1_max = mem_a1_min, mem_a1_max
            eff_a1_min, eff_a1_max = mem_a1_min + flat_dmg, mem_a1_max + flat_dmg
    elif casc_a1_max > 0:
        damage_source = "casc_table"
        base_a1_min, base_a1_max = casc_a1_min, casc_a1_max
        eff_a1_min, eff_a1_max = casc_a1_min + flat_dmg, casc_a1_max + flat_dmg

    base_a2_min = base_a2_max = 0
    eff_a2_min = eff_a2_max = 0
    if mem_a2_max > 0:
        if flat_dmg > 0 and casc_a2_min > 0 and mem_a2_min >= casc_a2_min + int(flat_dmg * 0.8):
            base_a2_min = max(1, mem_a2_min - flat_dmg)
            base_a2_max = max(base_a2_min, mem_a2_max - flat_dmg)
            eff_a2_min, eff_a2_max = mem_a2_min, mem_a2_max
        else:
            base_a2_min, base_a2_max = mem_a2_min, mem_a2_max
            eff_a2_min, eff_a2_max = mem_a2_min + flat_dmg, mem_a2_max + flat_dmg
    elif casc_a2_max > 0 and damage_source != "none":
        base_a2_min, base_a2_max = casc_a2_min, casc_a2_max
        eff_a2_min, eff_a2_max = casc_a2_min + flat_dmg, casc_a2_max + flat_dmg

    phys_a1_min = (eff_a1_min * ed_mult) // 100 if eff_a1_max > 0 else 0
    phys_a1_max = (eff_a1_max * ed_mult) // 100 if eff_a1_max > 0 else 0
    phys_a2_min = (eff_a2_min * ed_mult) // 100 if eff_a2_max > 0 else 0
    phys_a2_max = (eff_a2_max * ed_mult) // 100 if eff_a2_max > 0 else 0

    # Elemental & Poison stats (direct `Stat#48..59` + D2 1.10+/D2R `monlvl.txt L-DM` 66%..100% enchant scaling).
    # Verified from live D2R 3.4 `memory_probe.log`: `D2Game` scales Unique `Fire/Light/Cold Enchanted` & `Spectral Hit`
    # off `dm_scale` (`monlvl.txt L-DM`, e.g. `100` at `mlvl=88` -> `+66-100`), writes permanent enchants into `BaseStats`,
    # AND temporarily writes `Spectral Hit (27)`'s LAST-ROLLED swing element (`52/53` magic, `57/58/59` 40f poison, etc.)
    # into `FullStats`! We strip that transient last-swing roll so permanent enchants + Holy Freeze (`+85-90` cold)
    # display without double-counting `Spectral Hit`.
    b_map = base_m or {}
    f_min, f_max = merged_m.get((48, 0), 0), merged_m.get((49, 0), 0)
    l_min, l_max = merged_m.get((50, 0), 0), merged_m.get((51, 0), 0)
    m_min, m_max = merged_m.get((52, 0), 0), merged_m.get((53, 0), 0)
    c_min, c_max = merged_m.get((54, 0), 0), merged_m.get((55, 0), 0)
    p_rmin, p_rmax = merged_m.get((57, 0), 0), merged_m.get((58, 0), 0)
    p_frames = merged_m.get((59, 0), 0)

    is_champ_only = (f_type_flags & 0x04) != 0 and (f_type_flags & 0x0A) == 0
    e_lo, e_hi = (33, 50) if is_champ_only else (66, 100)
    ench_min = max(1, (dm_scale * e_lo) // 100)
    ench_max = max(1, (dm_scale * e_hi) // 100)

    spec_min = spec_max = 0
    if 27 in enchants and (base_a1_max > 0 or f_max > 0 or l_max > 0 or c_max > 0 or m_max > 0 or p_rmax > 0):
        spec_min, spec_max = ench_min, ench_max
        # Strip at most ONE transient last-swing Spectral Hit roll from `FullStats`
        if b_map.get((52, 0), 0) == 0 and abs(m_min - spec_min) <= 1 and abs(m_max - spec_max) <= 1:
            m_min = m_max = 0
        elif (
            b_map.get((57, 0), 0) == 0
            and p_frames == 40
            and abs(p_rmin - spec_min) <= 1
            and abs(p_rmax - spec_max) <= 1
        ):
            p_rmin = p_rmax = p_frames = 0
        elif (
            b_map
            and abs((f_min - b_map.get((48, 0), 0)) - spec_min) <= 1
            and abs((f_max - b_map.get((49, 0), 0)) - spec_max) <= 1
            and (9 not in enchants or b_map.get((48, 0), 0) >= spec_min)
        ):
            f_min = max(0, f_min - spec_min)
            f_max = max(0, f_max - spec_max)
        elif (
            b_map
            and abs((l_min - b_map.get((50, 0), 0)) - spec_min) <= 1
            and abs((l_max - b_map.get((51, 0), 0)) - spec_max) <= 1
            and (17 not in enchants or b_map.get((50, 0), 0) >= spec_min)
        ):
            l_min = max(0, l_min - spec_min)
            l_max = max(0, l_max - spec_max)
        elif (
            b_map
            and abs((c_min - b_map.get((54, 0), 0)) - spec_min) <= 1
            and abs((c_max - b_map.get((55, 0), 0)) - spec_max) <= 1
            and (18 not in enchants or b_map.get((54, 0), 0) >= spec_min)
        ):
            c_min = max(0, c_min - spec_min)
            c_max = max(0, c_max - spec_max)
        elif (
            18 not in enchants
            and b_map.get((56, 0), 0) == 0
            and merged_m.get((56, 0), 0) == 40
            and c_min > spec_min
            and c_max > spec_max
        ):
            # Spectral Hit Cold roll (40-frame coldlength, Stat#56=40) stacked onto Holy Freeze's melee cold in FullStats
            c_min = max(0, c_min - spec_min)
            c_max = max(0, c_max - spec_max)

    if base_a1_max > 0:
        if 9 in enchants and f_max <= 0:
            f_min, f_max = ench_min, ench_max
        if 17 in enchants and l_max <= 0:
            l_min, l_max = ench_min, ench_max
        if 18 in enchants and c_max <= 0:
            c_min, c_max = ench_min, ench_max

    p_total = p_sec = 0
    if (p_rmin > 0 or p_rmax > 0) and p_frames > 0:
        p_total = max(1, int(round(((p_rmin + p_rmax) / 2.0) * p_frames / 256.0)))
        p_sec = max(1, int(round(p_frames / 25.0)))

    mem_ar = merged_m.get((19, 0), 0)
    ar_pct = merged_m.get((119, 0), 0)
    final_ar = mem_ar if mem_ar > 0 else ((casc_ar * (100 + ar_pct)) // 100 if casc_ar > 0 else 0)

    cb_pct = max(merged_m.get((136, 0), 0), casc_cb)
    crit_pct = min(100, casc_crit + merged_m.get((141, 0), 0))

    return {
        "base_a1_min": base_a1_min,
        "base_a1_max": base_a1_max,
        "base_a2_min": base_a2_min,
        "base_a2_max": base_a2_max,
        "flat_normal_damage": flat_dmg,
        "phys_a1_min": phys_a1_min,
        "phys_a1_max": phys_a1_max,
        "phys_a2_min": phys_a2_min,
        "phys_a2_max": phys_a2_max,
        "damage_source": damage_source,
        "elem_fire_min": f_min,
        "elem_fire_max": f_max,
        "elem_light_min": l_min,
        "elem_light_max": l_max,
        "elem_cold_min": c_min,
        "elem_cold_max": c_max,
        "elem_magic_min": m_min,
        "elem_magic_max": m_max,
        "elem_poison_total": p_total,
        "elem_poison_sec": p_sec,
        "spectral_hit_min": spec_min,
        "spectral_hit_max": spec_max,
        "crushing_blow_pct": cb_pct,
        "crit_pct": crit_pct,
        "attack_rating": final_ar,
    }


def _extract_bound_demon_from_tables(
    analyzer: D2RMemoryAnalyzer,
    players: list[tuple[int, int, int, int]],
    monsters: list[tuple[int, int, int, int]],
    chosen_player: tuple[int, int, int, str] | None = None,
) -> BoundDemonSnapshot:
    """Locate and decode the Warlock's active Bound Demon from `Server pGame` unit lists."""
    if chosen_player is None:
        chosen_player = _select_active_player_unit(analyzer, players)
    if chosen_player is None:
        return BoundDemonSnapshot(attached=True, in_game=False, found=False)

    p_addr, p_class, p_uid, p_name = chosen_player
    player_merged, _, _, player_states = analyzer.read_actor_stat_details(
        p_addr, unit_type=UNIT_PLAYER, unit_id=p_uid
    )
    player_skills, _ = analyzer.read_unit_skills(p_addr)
    raw_bind_slvl = next((sk.skill_level for sk in player_skills if sk.skill_id == 382), 0)
    raw_tainted_slvl = next((sk.skill_level for sk in player_skills if sk.skill_id == 376), 0)
    bind_demon_slvl = _effective_warlock_demon_tab_slvl(raw_bind_slvl, 382, player_merged)
    summon_tainted_slvl = _effective_warlock_demon_tab_slvl(raw_tainted_slvl, 376, player_merged)

    # Identify any alive Tainted (`txt == 743`) units & read their `Skill 420 (Tainted Resist Fire)` level!
    tainted_uids: set[int] = set()
    expected_tainted_fres = 0
    for t_addr, m_txt, m_uid, m_mode in monsters:
        if m_txt == TXT_WARLOCK_TAINTED and m_mode not in (0, 12):
            tainted_uids.add(m_uid)
            t_skills, _ = analyzer.read_unit_skills(t_addr)
            t_rf_lvl = next((sk.skill_level for sk in t_skills if sk.skill_id == 420), 0)
            if t_rf_lvl <= 0:
                t_rf_lvl = summon_tainted_slvl
            if t_rf_lvl > 0:
                expected_tainted_fres = max(expected_tainted_fres, _dm_curve_int(t_rf_lvl, 15, 70))

    scored_candidates: list[tuple[int, BoundDemonSnapshot]] = []

    for m_addr, m_txt, m_uid, m_mode in monsters:
        # 1. Hard Exclusions: dead/dying monsters, Warlock's 3 fixed summons (742/743/744), mercs & class pets
        if m_mode in (0, 12):  # 0=MONMODE_DEATH, 12=MONMODE_DEAD
            continue
        if m_txt in WARLOCK_FIXED_DEMON_TXT_IDS or m_txt in NON_BINDABLE_PET_TXT_IDS:
            continue

        merged_m, base_m, full_m, m_states = analyzer.read_actor_stat_details(
            m_addr, unit_type=UNIT_MONSTER, unit_id=m_uid
        )
        if not merged_m:
            continue

        raw_hp = merged_m.get((6, 0))
        raw_max_hp = merged_m.get((7, 0))
        hp_val = (raw_hp >> 8) if raw_hp is not None else None
        max_hp_val = (raw_max_hp >> 8) if raw_max_hp is not None else None
        if hp_val is not None and hp_val <= 0:
            continue
        if max_hp_val is not None and max_hp_val <= 1:
            continue

        state_ids = [n.state_id for n in m_states if n.state_id > 0]
        has_bind_state = STATE_BIND_DEMON_UNDERLING in state_ids

        # Check secondary ownership & Bind Demon passive stat markers:
        # - Child buff StatList applied by `(UNIT_PLAYER, p_uid)` carrying combat buffs (`attackrate/ED/armor/DR/summon_resist`)
        # - `Stat ID 349 (passive_summon_resist)` from `Bind Demon` -> `Blood Oath` (never exists on wild hostile monsters!)
        # - Friendly `Tainted Resist Fire` (`State 3`) cast by Warlock's Tainted (`aurafilter=73731` hits allies only!)
        has_player_buff_node = any(
            n.owner_type == UNIT_PLAYER
            and n.owner_id == p_uid
            and (
                n.state_id == STATE_BIND_DEMON_UNDERLING
                or bool({25, 31, 36, 67, 68, 111, 349} & {sid for (sid, _) in n.stats})
            )
            for n in m_states
        )
        has_summon_resist_stat = merged_m.get((349, 0), 0) > 0
        has_tainted_ally_aura = any(
            n.state_id == STATE_RESIST_FIRE and (not tainted_uids or n.owner_id in tainted_uids)
            for n in m_states
        )
        is_friendly_aligned = merged_m.get((172, 0), 0) == 2

        if not (
            has_bind_state
            or has_player_buff_node
            or has_summon_resist_stat
            or (m_txt in DEMON_SPECIES_TXT_IDS and (has_tainted_ally_aura or is_friendly_aligned))
        ):
            continue

        f_flags, superunique_id, enchants, shield_comp, has_body_comps = analyzer.decode_monster_data(m_addr)
        m_skills, _ = analyzer.read_unit_skills(m_addr)

        mlvl = merged_m.get((12, 0), base_m.get((12, 0), 0))
        defense = merged_m.get((31, 0), 0)
        dmg_pct = merged_m.get((25, 0), 0)
        ar_val = merged_m.get((19, 0), 0)
        vel_pct = merged_m.get((67, 0), 0)
        atk_rate = merged_m.get((68, 0), 0)
        dyn_block = merged_m.get((20, 0), 0)

        eff_block, blk_src, static_sh_blk = _resolve_monster_block(
            txt_file_no=m_txt,
            mlvl=mlvl,
            dynamic_block=dyn_block,
            shield_comp=shield_comp,
            has_body_comps=has_body_comps,
        )

        # Six resistances + strict stripping of temporary `Tainted Resist Fire` (`StateID == 3`)!
        res_phys = merged_m.get((36, 0), 0)
        res_mag = merged_m.get((37, 0), 0)
        res_fire_raw = merged_m.get((39, 0), 0)
        res_light = merged_m.get((41, 0), 0)
        res_cold = merged_m.get((43, 0), 0)
        res_pois = merged_m.get((45, 0), 0)

        tainted_fire_bonus = 0
        for node in m_states:
            f_add = node.stats.get((39, 0), 0)
            if f_add <= 0:
                continue
            node_sids = {sid for (sid, _), v in node.stats.items() if v != 0}
            is_resist_fire_node = node.state_id == STATE_RESIST_FIRE or (
                node_sids <= {39, 40}
                and node.owner_type == UNIT_MONSTER
                and (not tainted_uids or node.owner_id in tainted_uids)
            )
            if is_resist_fire_node:
                tainted_fire_bonus += f_add

        # Double-insurance differential check when Tainted (`743`) is alive outside town:
        # In D2R 3.4, `Blood Oath` (`Stat#349`) adds equally to F/L/C/P in `FullStats`, whereas Tainted's
        # `Tainted Resist Fire (Skill 420)` adds `+15..+70%` ONLY to Fire (`FullStats[39]`) outside town
        # (and `0%` inside town, as verified on live Urdar: 223% in town vs 288% in field = +65%!).
        if (
            tainted_fire_bonus == 0
            and tainted_uids
            and (39, 0) in full_m
            and STATE_SHRINE_RES_FIRE not in state_ids
        ):
            diff_i = 2 if mlvl >= 66 else (1 if mlvl >= 36 else 0)
            innate_row = MONSTER_INNATE_RES_TABLE.get(m_txt, (0,) * 12)
            inn_f, inn_l, inn_c, inn_p = innate_row[diff_i * 4 : diff_i * 4 + 4]

            base_f = base_m[(39, 0)] if (39, 0) in base_m else inn_f
            base_l = base_m[(41, 0)] if (41, 0) in base_m else inn_l
            base_c = base_m[(43, 0)] if (43, 0) in base_m else inn_c
            base_p = base_m[(45, 0)] if (45, 0) in base_m else inn_p

            delta_f = full_m.get((39, 0), 0) - base_f
            delta_l = full_m.get((41, 0), 0) - base_l
            delta_c = full_m.get((43, 0), 0) - base_c
            delta_p = full_m.get((45, 0), 0) - base_p
            common_all_res = full_m.get((349, 0), delta_p)

            adj_df = delta_f
            adj_dl = delta_l
            adj_dc = delta_c
            # Subtract single-element Unique enchants (+75%) ONLY if not already baked into `BaseStats`
            if 9 in enchants and adj_df >= common_all_res + 75:
                adj_df -= 75
            if 17 in enchants and adj_dl >= common_all_res + 75:
                adj_dl -= 75
            if 18 in enchants and adj_dc >= common_all_res + 75:
                adj_dc -= 75

            peer_baselines: list[int] = []
            if (41, 0) in full_m:
                peer_baselines.append(adj_dl)
            if (43, 0) in full_m:
                peer_baselines.append(adj_dc)
            baseline_res_gain = min(peer_baselines) if peer_baselines else common_all_res

            fire_only_excess = adj_df - baseline_res_gain
            if expected_tainted_fres > 0 and abs(fire_only_excess - expected_tainted_fres) <= 3:
                tainted_fire_bonus = fire_only_excess
            elif 15 <= fire_only_excess <= 70 and abs(baseline_res_gain - common_all_res) <= 2:
                tainted_fire_bonus = fire_only_excess

        # Subtract `tainted_fire_bonus` when `FullStats (+0xE8)` aggregated it into `res_fire_raw`
        res_fire_net = (
            (res_fire_raw - tainted_fire_bonus)
            if ((39, 0) in full_m and tainted_fire_bonus > 0)
            else res_fire_raw
        )

        auras = _resolve_bound_demon_auras(
            demon_uid=m_uid,
            skills=m_skills,
            demon_states=m_states,
            player_states=player_states,
            base_stats=base_m,
            full_stats=full_m,
        )

        combat_dmg = _resolve_bound_demon_combat_damage(
            txt_file_no=m_txt,
            mlvl=mlvl,
            f_type_flags=f_flags,
            enchants=enchants,
            merged_m=merged_m,
            base_m=base_m,
            bind_demon_slvl=bind_demon_slvl,
        )
        final_ar_val = int(combat_dmg["attack_rating"]) or ar_val
        base_ed_pct = base_m.get((25, 0), 0)
        own_ed_pct = base_ed_pct if (0 < base_ed_pct < dmg_pct) else dmg_pct
        smite_slvl = next((sk.skill_level for sk in m_skills if sk.skill_id == 97 and sk.skill_level > 0), 0)
        smite_stun_f = min(250, 15 + 5 * (smite_slvl - 1)) if smite_slvl > 0 else 0

        rank = 0
        if has_bind_state:
            rank += 100_000
        if has_player_buff_node:
            rank += 40_000
        if has_summon_resist_stat:
            rank += 25_000
        if m_txt in DEMON_SPECIES_TXT_IDS:
            rank += 10_000
        if enchants:
            rank += 2_000 + len(enchants) * 100
        rank += m_uid

        snap = BoundDemonSnapshot(
            attached=True,
            in_game=True,
            found=True,
            player_class_id=p_class,
            player_name=p_name,
            unit_id=m_uid,
            unit_addr=m_addr,
            txt_file_no=m_txt,
            monster_type_flags=f_flags,
            superunique_id=superunique_id,
            has_bind_state=has_bind_state,
            level=mlvl,
            hp=hp_val,
            max_hp=max_hp_val,
            defense=defense,
            damage_percent=dmg_pct,
            attack_rating=final_ar_val,
            velocity_percent=vel_pct,
            attack_rate=atk_rate,
            block_pct=eff_block,
            block_source=blk_src,
            static_shield_block_pct=static_sh_blk,
            res_physical=res_phys,
            res_magic=res_mag,
            res_fire=res_fire_net,
            res_fire_raw=res_fire_raw,
            tainted_fire_res_stripped=tainted_fire_bonus if (39, 0) in full_m else 0,
            res_light=res_light,
            res_cold=res_cold,
            res_poison=res_pois,
            enchants=enchants,
            skills=m_skills,
            auras=auras,
            active_states=sorted(set(state_ids)),
            base_a1_min=int(combat_dmg["base_a1_min"]),
            base_a1_max=int(combat_dmg["base_a1_max"]),
            base_a2_min=int(combat_dmg["base_a2_min"]),
            base_a2_max=int(combat_dmg["base_a2_max"]),
            flat_normal_damage=int(combat_dmg["flat_normal_damage"]),
            phys_a1_min=int(combat_dmg["phys_a1_min"]),
            phys_a1_max=int(combat_dmg["phys_a1_max"]),
            phys_a2_min=int(combat_dmg["phys_a2_min"]),
            phys_a2_max=int(combat_dmg["phys_a2_max"]),
            damage_source=str(combat_dmg["damage_source"]),
            elem_fire_min=int(combat_dmg["elem_fire_min"]),
            elem_fire_max=int(combat_dmg["elem_fire_max"]),
            elem_light_min=int(combat_dmg["elem_light_min"]),
            elem_light_max=int(combat_dmg["elem_light_max"]),
            elem_cold_min=int(combat_dmg["elem_cold_min"]),
            elem_cold_max=int(combat_dmg["elem_cold_max"]),
            elem_magic_min=int(combat_dmg["elem_magic_min"]),
            elem_magic_max=int(combat_dmg["elem_magic_max"]),
            elem_poison_total=int(combat_dmg["elem_poison_total"]),
            elem_poison_sec=int(combat_dmg["elem_poison_sec"]),
            spectral_hit_min=int(combat_dmg["spectral_hit_min"]),
            spectral_hit_max=int(combat_dmg["spectral_hit_max"]),
            crushing_blow_pct=int(combat_dmg["crushing_blow_pct"]),
            crit_pct=int(combat_dmg["crit_pct"]),
            own_damage_percent=own_ed_pct,
            smite_stun_frames=smite_stun_f,
        )
        scored_candidates.append((rank, snap))

    if not scored_candidates:
        return BoundDemonSnapshot(
            attached=True,
            in_game=True,
            found=False,
            player_class_id=p_class,
            player_name=p_name,
        )

    scored_candidates.sort(key=lambda pair: pair[0], reverse=True)
    return scored_candidates[0][1]


def extract_bound_demon_snapshot_from_reader(reader: ProcessMemoryReader) -> BoundDemonSnapshot:
    """Read the Warlock's currently active wild Bound Demon from offline `Server pGame`."""
    analyzer = D2RMemoryAnalyzer(reader)
    cache_key = (reader.pid, reader.base_address)
    _, ppgame_ptr = resolve_or_cache_tables(reader)

    pgame = 0
    p_off = OFFSET_PGAME_PLAYERS
    g_score = 0
    if ppgame_ptr:
        pgame, p_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)

    if not ppgame_ptr or not pgame or g_score <= 0:
        logger.info(
            "Bound Demon snapshot: cached ppGame (0x%X, score=%d) inactive; forcing fresh AOB table rescan...",
            ppgame_ptr,
            g_score,
        )
        _, ppgame_ptr = resolve_or_cache_tables(reader, force_rescan=True)
        if ppgame_ptr:
            pgame, p_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)

    if not ppgame_ptr or not pgame or g_score <= 0:
        return BoundDemonSnapshot(attached=True, in_game=False, found=False)

    _VERIFIED_LIVE_PGAME_KEYS.add(cache_key)

    players_table = pgame + p_off
    monsters_table = pgame + (p_off + 0x400)
    players = analyzer.enumerate_units_in_table(players_table, UNIT_PLAYER, OFFSET_SERVER_NEXT, max_total=32)
    monsters = analyzer.enumerate_units_in_table(monsters_table, UNIT_MONSTER, OFFSET_SERVER_NEXT)
    return _extract_bound_demon_from_tables(analyzer=analyzer, players=players, monsters=monsters)


def extract_companion_gossip_from_reader(reader: ProcessMemoryReader) -> CompanionGossipResult:
    """Auto-dispatch `F10` companion inspection by active player class (`0=Amazon` -> Valkyrie, `7=Warlock` -> Bound Demon)."""
    analyzer = D2RMemoryAnalyzer(reader)
    cache_key = (reader.pid, reader.base_address)
    _, ppgame_ptr = resolve_or_cache_tables(reader)

    pgame = 0
    p_off = OFFSET_PGAME_PLAYERS
    g_score = 0
    if ppgame_ptr:
        pgame, p_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)

    if not ppgame_ptr or not pgame or g_score <= 0:
        logger.info(
            "Companion gossip: cached ppGame (0x%X, score=%d) inactive; forcing fresh AOB table rescan...",
            ppgame_ptr,
            g_score,
        )
        _, ppgame_ptr = resolve_or_cache_tables(reader, force_rescan=True)
        if ppgame_ptr:
            pgame, p_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)

    if not ppgame_ptr or not pgame or g_score <= 0:
        return CompanionGossipResult(attached=True, in_game=False, kind="none")

    _VERIFIED_LIVE_PGAME_KEYS.add(cache_key)

    players_table = pgame + p_off
    players = analyzer.enumerate_units_in_table(players_table, UNIT_PLAYER, OFFSET_SERVER_NEXT, max_total=32)
    chosen = _select_active_player_unit(analyzer, players)
    if chosen is None:
        return CompanionGossipResult(attached=True, in_game=False, kind="none")

    _p_addr, p_class, _p_uid, p_name = chosen

    if p_class == CLASS_ID_WARLOCK:
        monsters_table = pgame + (p_off + 0x400)
        monsters = analyzer.enumerate_units_in_table(monsters_table, UNIT_MONSTER, OFFSET_SERVER_NEXT)
        bd_snap = _extract_bound_demon_from_tables(
            analyzer=analyzer,
            players=players,
            monsters=monsters,
            chosen_player=chosen,
        )
        return CompanionGossipResult(
            attached=True,
            in_game=True,
            player_class_id=p_class,
            player_name=p_name,
            kind="bound_demon",
            bound_demon=bd_snap,
        )

    if p_class == CLASS_ID_AMAZON:
        valk_snap = extract_valkyrie_snapshot_from_reader(reader)
        return CompanionGossipResult(
            attached=True,
            in_game=True,
            player_class_id=p_class,
            player_name=p_name,
            kind="valkyrie",
            valkyrie=valk_snap,
        )

    # Off-class check: support `Peace` / `Harmony` oSkill/CTC Valkyrie if one is actively summoned!
    valk_snap = extract_valkyrie_snapshot_from_reader(reader)
    if valk_snap.found and valk_snap.items:
        return CompanionGossipResult(
            attached=True,
            in_game=True,
            player_class_id=p_class,
            player_name=p_name,
            kind="valkyrie",
            valkyrie=valk_snap,
        )

    return CompanionGossipResult(
        attached=True,
        in_game=True,
        player_class_id=p_class,
        player_name=p_name,
        kind="unsupported_class",
    )


# ---------------------------------------------------------------------------
# Phase 2C Three-Tier Bow Ammo Hot Cache & Optional Performance Telemetry
# ---------------------------------------------------------------------------

# Item UnitAny.dwMode values that mean the item is NOT equipped or stored in inventory
_ITEM_MODES_UNOWNED_OR_CURSOR: frozenset[int] = frozenset({3, 4, 5})  # 3=ONGROUND, 4=ONCURSOR, 5=DROPPING
# Player UnitAny.dwMode values corresponding to death / corpse state
_PLAYER_MODES_DEAD: frozenset[int] = frozenset({0, 17})  # 0=PLRMODE_DEATH, 17=PLRMODE_DEAD

# Soft / fallback TTLs (seconds) — guarantee eventual consistency across all edge cases
POSITIVE_CACHE_TTL_SEC = 3.0            # Refresh backpack reserve quivers (newly looted/purchased)
POSITIVE_EMPTY_QUIVER_TTL_SEC = 1.0     # Holding bow with 0 arrows -> faster check for auto-equipped quiver
NEGATIVE_ARMED_FALLBACK_TTL_SEC = 3.5   # Non-bow weapon in hand -> low-frequency safety fallback
NEGATIVE_UNARMED_OR_DEAD_TTL_SEC = 1.5  # Unarmed or dead/corpse -> short fallback for re-equip / corpse pickup
LOBBY_IDLE_FALLBACK_TTL_SEC = 2.0       # Character selection lobby (*ppGame == 0) fallback re-check

# Default sliding window size (1200 polls @ 500ms = exact 10-minute rolling percentile window) & slow-poll log threshold
RECENT_PERF_WINDOW_POLLS = 1200
SLOW_POLL_LOG_THRESHOLD_MS = 100.0


class _CountingReaderProxy:
    """Lightweight proxy counting `read_bytes` and `read_module_image` calls per poll."""

    __slots__ = ("_inner", "rpm_calls")

    def __init__(self, inner: ProcessMemoryReader) -> None:
        self._inner = inner
        self.rpm_calls: int = 0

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
        self.rpm_calls += 1
        return self._inner.read_bytes(address, size)

    def read_module_image(self) -> tuple[bytes, int]:
        self.rpm_calls += 1
        return self._inner.read_module_image()

    def close(self) -> None:
        self._inner.close()


@dataclass(slots=True, frozen=True)
class CachedItemRef:
    """Verified identity, ownership, and slot state fingerprint for a single cached `UNIT_ITEM`."""

    unit_addr: int
    unit_id: int
    txt_file_no: int
    unit_mode: int
    expected_body_loc: int
    expected_inv_page: int
    require_inv_backptr: bool


@dataclass(slots=True)
class AmmoFastCacheState:
    """Three-tier cached session + pointer state for low-syscall Bow/Crossbow ammo polling."""

    pid: int
    base_address: int
    source_kind: str            # "server_pgame" | "client_table"
    ppgame_ptr_addr: int
    pgame_addr: int
    players_off: int
    players_table_addr: int
    items_table_addr: int
    next_offset: int

    player_addr: int
    player_uid: int
    player_mode: int
    player_name: str
    player_inv_addr: int
    player_inv_offset: int
    inv_header_digest: bytes    # inv_raw[0x10:0x40] (pFirstItem/pLastItem/pCursorItem/count)

    is_negative: bool
    active_kind: str            # "arrows" | "bolts" | ""
    equipped_bows: tuple[CachedItemRef, ...]
    equipped_quivers: tuple[CachedItemRef, ...]
    reserve_quivers: tuple[CachedItemRef, ...]
    watched_nonbow_hands: tuple[CachedItemRef, ...]

    built_at: float
    expires_at: float


@dataclass(slots=True, frozen=True)
class AmmoPollPerfSnapshot:
    """Point-in-time telemetry distinguishing all-time lifetime maximums from the rolling recent window."""

    # All-time / lifetime cumulative metrics
    total_polls: int
    cache_hits: int
    positive_hits: int
    negative_hits: int
    cache_misses: int
    hit_rate_pct: float
    total_rpm_calls: int
    avg_rpm_per_poll: float
    avg_rpm_on_hit: float
    avg_rpm_on_miss: float
    lifetime_max_rpm: int
    lifetime_max_ms: float
    slow_polls_over_100ms: int

    # Explicit sliding recent window metrics (e.g. last 1,200 polls = 10 minutes @ 500ms)
    recent_window_size: int
    recent_samples: int
    recent_avg_ms: float
    recent_p50_ms: float
    recent_p95_ms: float
    recent_p99_ms: float
    recent_max_ms: float
    recent_avg_rpm: float
    recent_max_rpm: int

    invalidation_reasons: dict[str, int]

    # Backward-compatible aliases
    @property
    def max_rpm_per_poll(self) -> int:
        return self.lifetime_max_rpm

    @property
    def avg_ms(self) -> float:
        return self.recent_avg_ms

    @property
    def p50_ms(self) -> float:
        return self.recent_p50_ms

    @property
    def p95_ms(self) -> float:
        return self.recent_p95_ms

    @property
    def p99_ms(self) -> float:
        return self.recent_p99_ms

    @property
    def max_ms(self) -> float:
        return self.lifetime_max_ms

    def format_summary(self) -> str:
        return (
            f"lifetime: polls={self.total_polls} hits={self.cache_hits}/{self.total_polls} "
            f"({self.hit_rate_pct:.1f}%, pos={self.positive_hits}, neg={self.negative_hits}) "
            f"slow_100ms={self.slow_polls_over_100ms} max_ms={self.lifetime_max_ms:.3f} max_rpm={self.lifetime_max_rpm} | "
            f"RPM: total={self.total_rpm_calls} avg={self.avg_rpm_per_poll:.1f} "
            f"(hit={self.avg_rpm_on_hit:.1f}, miss={self.avg_rpm_on_miss:.1f}) | "
            f"recent(window={self.recent_samples}/{self.recent_window_size}): "
            f"avg_ms={self.recent_avg_ms:.3f} p50={self.recent_p50_ms:.3f} "
            f"p95={self.recent_p95_ms:.3f} p99={self.recent_p99_ms:.3f} "
            f"max_ms={self.recent_max_ms:.3f} avg_rpm={self.recent_avg_rpm:.1f} max_rpm={self.recent_max_rpm} | "
            f"misses={self.invalidation_reasons}"
        )


def _compute_percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    idx = min(n - 1, max(0, math.ceil((pct / 100.0) * n) - 1))
    return sorted_vals[idx]


class AmmoPollPerfTracker:
    """Collects lifetime maximums/totals alongside an explicit rolling window for P50/P95/P99/RecentMax."""

    def __init__(
        self,
        log_every_n_polls: int = 60,
        window_size: int = RECENT_PERF_WINDOW_POLLS,
        slow_threshold_ms: float = SLOW_POLL_LOG_THRESHOLD_MS,
    ) -> None:
        self._log_every_n_polls = max(1, log_every_n_polls)
        self._window_size = max(16, window_size)
        self._slow_threshold_ms = max(1.0, slow_threshold_ms)
        self._recent_latencies_ms: deque[float] = deque(maxlen=self._window_size)
        self._recent_rpms: deque[int] = deque(maxlen=self._window_size)
        self.reset()

    @property
    def window_size(self) -> int:
        return self._window_size

    @property
    def slow_threshold_ms(self) -> float:
        return self._slow_threshold_ms

    def reset(self) -> None:
        self._recent_latencies_ms.clear()
        self._recent_rpms.clear()
        self._total_polls: int = 0
        self._polls_since_last_log: int = 0
        self._positive_hits: int = 0
        self._negative_hits: int = 0
        self._cache_misses: int = 0
        self._total_rpm_calls: int = 0
        self._hit_rpm_calls: int = 0
        self._miss_rpm_calls: int = 0
        self._lifetime_max_rpm: int = 0
        self._lifetime_max_ms: float = 0.0
        self._slow_polls_over_threshold: int = 0
        self._invalidation_reasons: dict[str, int] = {}

    def record_poll(
        self,
        *,
        elapsed_ms: float,
        rpm_calls: int,
        outcome: str,
        miss_reason: str | None = None,
        emit_periodic_log: bool = False,
    ) -> None:
        self._total_polls += 1
        self._polls_since_last_log += 1
        self._recent_latencies_ms.append(elapsed_ms)
        self._recent_rpms.append(rpm_calls)

        if elapsed_ms > self._lifetime_max_ms:
            self._lifetime_max_ms = elapsed_ms
        if elapsed_ms >= self._slow_threshold_ms:
            self._slow_polls_over_threshold += 1

        self._total_rpm_calls += rpm_calls
        if rpm_calls > self._lifetime_max_rpm:
            self._lifetime_max_rpm = rpm_calls

        if outcome == "positive_hit":
            self._positive_hits += 1
            self._hit_rpm_calls += rpm_calls
        elif outcome == "negative_hit":
            self._negative_hits += 1
            self._hit_rpm_calls += rpm_calls
        else:
            self._cache_misses += 1
            self._miss_rpm_calls += rpm_calls
            reason_key = miss_reason or "unknown"
            self._invalidation_reasons[reason_key] = self._invalidation_reasons.get(reason_key, 0) + 1

        if emit_periodic_log and self._polls_since_last_log >= self._log_every_n_polls:
            self.flush_to_log("periodic")

    def record_external_invalidation(self, reason: str) -> None:
        self._invalidation_reasons[reason] = self._invalidation_reasons.get(reason, 0) + 1

    def snapshot(self) -> AmmoPollPerfSnapshot:
        hits = self._positive_hits + self._negative_hits
        total = self._total_polls
        hit_rate = (hits / total * 100.0) if total > 0 else 0.0
        avg_rpm = (self._total_rpm_calls / total) if total > 0 else 0.0
        avg_hit_rpm = (self._hit_rpm_calls / hits) if hits > 0 else 0.0
        avg_miss_rpm = (self._miss_rpm_calls / self._cache_misses) if self._cache_misses > 0 else 0.0

        sorted_lat = sorted(self._recent_latencies_ms)
        rec_samples = len(sorted_lat)
        rec_avg_ms = (sum(sorted_lat) / rec_samples) if rec_samples else 0.0
        rec_max_ms = sorted_lat[-1] if rec_samples else 0.0

        rec_rpms = list(self._recent_rpms)
        rec_avg_rpm = (sum(rec_rpms) / len(rec_rpms)) if rec_rpms else 0.0
        rec_max_rpm = max(rec_rpms) if rec_rpms else 0

        return AmmoPollPerfSnapshot(
            total_polls=total,
            cache_hits=hits,
            positive_hits=self._positive_hits,
            negative_hits=self._negative_hits,
            cache_misses=self._cache_misses,
            hit_rate_pct=hit_rate,
            total_rpm_calls=self._total_rpm_calls,
            avg_rpm_per_poll=avg_rpm,
            avg_rpm_on_hit=avg_hit_rpm,
            avg_rpm_on_miss=avg_miss_rpm,
            lifetime_max_rpm=self._lifetime_max_rpm,
            lifetime_max_ms=self._lifetime_max_ms,
            slow_polls_over_100ms=self._slow_polls_over_threshold,
            recent_window_size=self._window_size,
            recent_samples=rec_samples,
            recent_avg_ms=rec_avg_ms,
            recent_p50_ms=_compute_percentile(sorted_lat, 50.0),
            recent_p95_ms=_compute_percentile(sorted_lat, 95.0),
            recent_p99_ms=_compute_percentile(sorted_lat, 99.0),
            recent_max_ms=rec_max_ms,
            recent_avg_rpm=rec_avg_rpm,
            recent_max_rpm=rec_max_rpm,
            invalidation_reasons=dict(self._invalidation_reasons),
        )

    def flush_to_log(self, tag: str = "summary") -> None:
        if self._polls_since_last_log == 0 or self._total_polls == 0:
            return
        snap = self.snapshot()
        self._polls_since_last_log = 0
        logger.info("[AmmoPerf:%s] %s", tag, snap.format_summary())


def _extract_itemdata_slot_and_ownership(
    idata: bytes,
    player_uid: int,
    player_inv_addr: int,
) -> tuple[int, int, bool, bool]:
    """Parse `(body_loc, inv_page, matches_owner_id, has_inv_backptr)` from `ItemData` bytes (`>= 0x68`)."""
    (owner_id,) = struct.unpack_from("<I", idata, 0x0C)
    body_loc = 0
    inv_page = 0xFF
    matched_loc = False
    for bloc_off in (0x54, 0x58, 0x50):
        if bloc_off + 2 <= len(idata):
            b_loc = idata[bloc_off]
            i_page = idata[bloc_off + 1]
            if 1 <= b_loc <= 12 and i_page == 0xFF:
                body_loc = b_loc
                inv_page = i_page
                matched_loc = True
                break
            if b_loc == 0 and i_page in {0, 1, 2, 3, 4, 0xFF}:
                body_loc = 0
                inv_page = i_page
                matched_loc = True
                break
    if not matched_loc and 0x56 <= len(idata):
        body_loc = 0
        inv_page = idata[0x55]

    has_inv_backptr = False
    if player_inv_addr != 0:
        for ptr_off in range(0x58, len(idata) - 7, 8):
            (p_val,) = struct.unpack_from("<Q", idata, ptr_off)
            if p_val == player_inv_addr:
                has_inv_backptr = True
                break

    matches_owner_id = player_uid != 0xFFFFFFFF and owner_id == player_uid
    return body_loc, inv_page, matches_owner_id, has_inv_backptr


def _build_cached_item_ref(
    reader: ProcessMemoryReader,
    analyzer: D2RMemoryAnalyzer,
    item_addr: int,
    player_uid: int,
    player_inv_addr: int,
) -> CachedItemRef | None:
    """Capture a verified `CachedItemRef` from `item_addr` for subsequent fast-path validation."""
    u_raw = reader.read_bytes(item_addr, 0x30)
    if not u_raw or len(u_raw) < 0x18:
        return None
    u_type, txt_no, u_id, u_mode = struct.unpack_from("<IIII", u_raw, 0x00)
    if u_type != UNIT_ITEM or u_id == 0xFFFFFFFF or u_mode in _ITEM_MODES_UNOWNED_OR_CURSOR:
        return None
    (idata_ptr,) = struct.unpack_from("<Q", u_raw, OFFSET_UNIT_DATA)
    if not analyzer.is_heap_ptr(idata_ptr):
        return None
    idata = analyzer._read_struct_prefix(idata_ptr, max_size=0x98, min_size=0x68)
    if not idata or len(idata) < 0x68:
        return None
    body_loc, inv_page, matches_owner_id, has_inv_backptr = _extract_itemdata_slot_and_ownership(
        idata, player_uid, player_inv_addr
    )
    if not (matches_owner_id or has_inv_backptr):
        return None
    return CachedItemRef(
        unit_addr=item_addr,
        unit_id=u_id,
        txt_file_no=txt_no,
        unit_mode=u_mode,
        expected_body_loc=body_loc,
        expected_inv_page=inv_page,
        require_inv_backptr=has_inv_backptr,
    )


def _fast_read_quiver_quantity(
    analyzer: D2RMemoryAnalyzer,
    unit_addr: int,
    unit_id: int,
    u_raw: bytes,
) -> int | None:
    """Read `Stat#70 (Quantity)` from `u_raw` (`>= 0x90` bytes) in 2 RPMs, with full layer fallback."""
    if len(u_raw) >= OFFSET_UNIT_STATS + 8:
        (sl_ptr,) = struct.unpack_from("<Q", u_raw, OFFSET_UNIT_STATS)
        if analyzer.is_heap_ptr(sl_ptr):
            root_raw = analyzer._read_struct_prefix(sl_ptr, max_size=SIZEOF_STATLIST_EX, min_size=0x48)
            if root_raw and len(root_raw) >= 0x48 and analyzer._statlist_matches_owner(root_raw, UNIT_ITEM, unit_id):
                stat_map: dict[tuple[int, int], int] = {}
                analyzer._read_stat_array_entries(root_raw, OFFSET_STATLIST_BASE_ARR, stat_map)
                dw_f18, dw_f1c = struct.unpack_from("<II", root_raw, 0x18) if len(root_raw) >= 0x20 else (0, 0)
                if ((dw_f18 | dw_f1c) & 0x80000000) != 0 and len(root_raw) >= OFFSET_STATLIST_FULL_ARR + 16:
                    analyzer._read_stat_array_entries(
                        root_raw, OFFSET_STATLIST_FULL_ARR, stat_map, require_strict_stat_id=True
                    )
                for (sid, _lay), val in stat_map.items():
                    if sid == 70:
                        return val

    # Fallback for non-standard/child-affix quivers
    stats, _, _, _ = analyzer.read_item_stat_layers(unit_addr, unit_id=unit_id)
    for st in stats:
        if st.stat_id == 70:
            return st.value
    return None


def _verify_cached_item_ref(
    reader: ProcessMemoryReader,
    analyzer: D2RMemoryAnalyzer,
    ref: CachedItemRef,
    player_uid: int,
    player_inv_addr: int,
    *,
    read_qty: bool,
) -> tuple[bool, int]:
    """Validate identity, mode, ownership, and exact slot state of `ref`; optionally read `Stat#70`."""
    read_len = 0x98 if read_qty else 0x30
    min_len = 0x90 if read_qty else 0x18
    u_raw = reader.read_bytes(ref.unit_addr, read_len)
    if not u_raw or len(u_raw) < min_len:
        return False, 0

    u_type, txt_no, u_id, u_mode = struct.unpack_from("<IIII", u_raw, 0x00)
    if (
        u_type != UNIT_ITEM
        or u_id != ref.unit_id
        or txt_no != ref.txt_file_no
        or u_mode != ref.unit_mode
        or u_mode in _ITEM_MODES_UNOWNED_OR_CURSOR
    ):
        return False, 0

    (idata_ptr,) = struct.unpack_from("<Q", u_raw, OFFSET_UNIT_DATA)
    if not analyzer.is_heap_ptr(idata_ptr):
        return False, 0
    idata = analyzer._read_struct_prefix(idata_ptr, max_size=0x98, min_size=0x68)
    if not idata or len(idata) < 0x68:
        return False, 0

    body_loc, inv_page, matches_owner_id, has_inv_backptr = _extract_itemdata_slot_and_ownership(
        idata, player_uid, player_inv_addr
    )
    if body_loc != ref.expected_body_loc or inv_page != ref.expected_inv_page:
        return False, 0
    if ref.require_inv_backptr and not has_inv_backptr:
        return False, 0
    if not (matches_owner_id or has_inv_backptr):
        return False, 0

    if not read_qty:
        return True, 0

    qty = _fast_read_quiver_quantity(analyzer, ref.unit_addr, ref.unit_id, u_raw)
    if qty is None or qty <= 0:
        return False, 0
    return True, qty


class CachedAmmoPoller:
    """Three-tier cached Bow/Crossbow ammo poller with strict fail-closed validation, slow-poll logs, and A/B telemetry."""

    def __init__(
        self,
        *,
        window_size: int = RECENT_PERF_WINDOW_POLLS,
        slow_poll_threshold_ms: float = SLOW_POLL_LOG_THRESHOLD_MS,
    ) -> None:
        self._cache: AmmoFastCacheState | None = None
        self._verified_pgame: tuple[int, int, int] | None = None  # (pid, pgame_addr, players_off)
        self._slow_threshold_ms = max(1.0, slow_poll_threshold_ms)
        self.perf = AmmoPollPerfTracker(
            window_size=window_size,
            slow_threshold_ms=self._slow_threshold_ms,
        )

    @property
    def has_cache(self) -> bool:
        return self._cache is not None

    def invalidate(self, reason: str | None = None) -> None:
        was_cached = self._cache is not None
        self._cache = None
        self._verified_pgame = None
        if reason and was_cached:
            self.perf.record_external_invalidation(reason)

    def _emit_slow_poll_if_needed(
        self,
        *,
        elapsed_ms: float,
        path: str,
        reason: str,
        total_rpm: int,
        fast_rpm: int = 0,
        aob_rpm: int = 0,
        scan_rpm: int = 0,
        fast_ms: float = 0.0,
        aob_ms: float = 0.0,
        scan_ms: float = 0.0,
        snap: BowAmmoSnapshot | None = None,
    ) -> None:
        in_game = snap.in_game if snap is not None else False
        eff_threshold = (
            max(self._slow_threshold_ms, 250.0)
            if (not in_game and aob_ms > 0.0)
            else self._slow_threshold_ms
        )
        if elapsed_ms < eff_threshold:
            return
        show = snap.should_show if snap is not None else False
        logger.warning(
            "[AmmoSlowPoll] elapsed_ms=%.3f (>=%.0fms) | path=%s | reason=%s | "
            "rpm=%d (fast_verify=%d, aob=%d, scan=%d) | "
            "stages_ms=(fast=%.3f, aob=%.3f, scan=%.3f) | in_game=%s show=%s",
            elapsed_ms,
            eff_threshold,
            path,
            reason,
            total_rpm,
            fast_rpm,
            aob_rpm,
            scan_rpm,
            fast_ms,
            aob_ms,
            scan_ms,
            in_game,
            show,
        )

    def poll(
        self,
        reader: ProcessMemoryReader,
        *,
        fast_cache_enabled: bool = True,
        perf_stats_enabled: bool = False,
        now_monotonic: float | None = None,
    ) -> BowAmmoSnapshot:
        """Execute one 500ms ammo poll using 3-tier cache (or full scan when `fast_cache_enabled=False`)."""
        t0 = time.perf_counter()
        now = time.monotonic() if now_monotonic is None else now_monotonic
        proxy = _CountingReaderProxy(reader)

        if not fast_cache_enabled:
            self._cache = None
            try:
                snap = extract_bow_ammo_snapshot_from_reader(proxy)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.perf.record_poll(
                    elapsed_ms=elapsed_ms,
                    rpm_calls=proxy.rpm_calls,
                    outcome="miss",
                    miss_reason="cache_disabled_ab",
                    emit_periodic_log=perf_stats_enabled,
                )
                self._emit_slow_poll_if_needed(
                    elapsed_ms=elapsed_ms,
                    path="ab_unbuffered_full_scan",
                    reason="cache_disabled_ab",
                    total_rpm=proxy.rpm_calls,
                    scan_rpm=proxy.rpm_calls,
                    scan_ms=elapsed_ms,
                    snap=snap,
                )
                return snap
            except Exception:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.perf.record_poll(
                    elapsed_ms=elapsed_ms,
                    rpm_calls=proxy.rpm_calls,
                    outcome="miss",
                    miss_reason="read_error",
                    emit_periodic_log=perf_stats_enabled,
                )
                self._emit_slow_poll_if_needed(
                    elapsed_ms=elapsed_ms,
                    path="ab_unbuffered_full_scan_error",
                    reason="read_error",
                    total_rpm=proxy.rpm_calls,
                    scan_rpm=proxy.rpm_calls,
                    scan_ms=elapsed_ms,
                )
                raise

        miss_reason = "cold_start"
        fast_rpm = 0
        fast_ms = 0.0
        had_prior_cache = self._cache is not None

        if self._cache is not None:
            prior_ppgame_ptr = self._cache.ppgame_ptr_addr
            hit_snap, outcome_or_reason = self._try_fast_path(proxy, self._cache, now)
            fast_rpm = proxy.rpm_calls
            fast_ms = (time.perf_counter() - t0) * 1000.0
            if hit_snap is not None:
                self.perf.record_poll(
                    elapsed_ms=fast_ms,
                    rpm_calls=fast_rpm,
                    outcome=outcome_or_reason,
                    emit_periodic_log=perf_stats_enabled,
                )
                self._emit_slow_poll_if_needed(
                    elapsed_ms=fast_ms,
                    path=f"fast_hit_{outcome_or_reason}",
                    reason="none",
                    total_rpm=fast_rpm,
                    fast_rpm=fast_rpm,
                    fast_ms=fast_ms,
                    snap=hit_snap,
                )
                return hit_snap
            miss_reason = outcome_or_reason
            self._cache = None

            # If fast-path proved we exited to character lobby (*ppgame_ptr == 0), transition directly
            # into lightweight `lobby_idle` cache (1 RPM per tick!) instead of leaving `_cache = None`!
            if miss_reason == "left_game":
                self._verified_pgame = None
                if prior_ppgame_ptr:
                    self._cache = _build_lobby_idle_cache_state(reader, prior_ppgame_ptr, now)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                lobby_snap = BowAmmoSnapshot(attached=True, in_game=False, should_show=False)
                self.perf.record_poll(
                    elapsed_ms=elapsed_ms,
                    rpm_calls=proxy.rpm_calls,
                    outcome="miss",
                    miss_reason=miss_reason,
                    emit_periodic_log=perf_stats_enabled,
                )
                self._emit_slow_poll_if_needed(
                    elapsed_ms=elapsed_ms,
                    path="fast_miss->left_game",
                    reason=miss_reason,
                    total_rpm=proxy.rpm_calls,
                    fast_rpm=fast_rpm,
                    fast_ms=fast_ms,
                    snap=lobby_snap,
                )
                return lobby_snap

        aob_was_cached = (reader.pid, reader.base_address) in _PATTERN_CACHE
        try:
            snap, new_cache, aob_rpm, aob_ms, scan_ms = self._full_scan_and_build_cache(proxy, now)
            self._cache = new_cache
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            total_rpm = proxy.rpm_calls
            scan_rpm = max(0, total_rpm - fast_rpm - aob_rpm)
            path_label = (
                "fast_miss->full_scan"
                if had_prior_cache
                else ("cold_aob->full_scan" if not aob_was_cached else "uncached->full_scan")
            )
            self.perf.record_poll(
                elapsed_ms=elapsed_ms,
                rpm_calls=total_rpm,
                outcome="miss",
                miss_reason=miss_reason,
                emit_periodic_log=perf_stats_enabled,
            )
            self._emit_slow_poll_if_needed(
                elapsed_ms=elapsed_ms,
                path=path_label,
                reason=miss_reason,
                total_rpm=total_rpm,
                fast_rpm=fast_rpm,
                aob_rpm=aob_rpm,
                scan_rpm=scan_rpm,
                fast_ms=fast_ms,
                aob_ms=aob_ms,
                scan_ms=scan_ms,
                snap=snap,
            )
            return snap
        except Exception:
            self._cache = None
            self._verified_pgame = None
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            total_rpm = proxy.rpm_calls
            self.perf.record_poll(
                elapsed_ms=elapsed_ms,
                rpm_calls=total_rpm,
                outcome="miss",
                miss_reason="read_error",
                emit_periodic_log=perf_stats_enabled,
            )
            self._emit_slow_poll_if_needed(
                elapsed_ms=elapsed_ms,
                path="full_scan_error",
                reason="read_error",
                total_rpm=total_rpm,
                fast_rpm=fast_rpm,
                scan_rpm=max(0, total_rpm - fast_rpm),
                fast_ms=fast_ms,
                scan_ms=max(0.0, elapsed_ms - fast_ms),
            )
            raise

    def _try_fast_path(
        self,
        reader: ProcessMemoryReader,
        st: AmmoFastCacheState,
        now: float,
    ) -> tuple[BowAmmoSnapshot | None, str]:
        """Validate session, TTL, player/inventory, and cached item refs. Returns `(snapshot, outcome)` or `(None, reason)`."""
        if reader.pid != st.pid or reader.base_address != st.base_address:
            _prune_pattern_cache_except(reader.pid)
            self._verified_pgame = None
            return None, "process_changed"

        analyzer = D2RMemoryAnalyzer(reader)

        # 0. Character Selection Lobby Idle Cache (`*ppgame_ptr == 0`, 1 single 8-byte RPM!)
        if st.source_kind == "lobby_idle":
            if st.ppgame_ptr_addr:
                cur_pgame = analyzer.read_u64(st.ppgame_ptr_addr)
                if cur_pgame and analyzer.is_heap_ptr(cur_pgame):
                    return None, "enter_game"
            if now >= st.expires_at:
                return None, "ttl_lobby_fallback"
            return BowAmmoSnapshot(attached=True, in_game=False, should_show=False), "negative_hit"

        # 1. Session / pGame check MUST run BEFORE soft TTL expiry so `Save & Exit` (*ppGame == 0)
        #    or fast room recreation (*ppGame != st.pgame_addr) is ALWAYS classified immediately!
        if st.source_kind == "server_pgame":
            cur_pgame = analyzer.read_u64(st.ppgame_ptr_addr)
            if cur_pgame is None or cur_pgame == 0:
                return None, "left_game"
            if cur_pgame != st.pgame_addr or not analyzer.is_heap_ptr(cur_pgame):
                self._verified_pgame = None
                return None, "pgame_changed"

        if now >= st.expires_at:
            return None, ("ttl_negative_fallback" if st.is_negative else "ttl_positive_refresh")

        # 2. Player UnitAny + death/revive mode + pInventory pointer check
        p_read_len = max(0xA0, st.player_inv_offset + 8)
        p_raw = reader.read_bytes(st.player_addr, p_read_len)
        if not p_raw or len(p_raw) < st.player_inv_offset + 8:
            return None, "player_invalid"

        u_type, _p_txt, u_id, u_mode = struct.unpack_from("<IIII", p_raw, 0x00)
        if u_type != UNIT_PLAYER or u_id != st.player_uid:
            return None, "player_invalid"

        if (u_mode in _PLAYER_MODES_DEAD) != (st.player_mode in _PLAYER_MODES_DEAD):
            return None, "player_death_or_revive"

        (cur_inv_ptr,) = struct.unpack_from("<Q", p_raw, st.player_inv_offset)
        if cur_inv_ptr != st.player_inv_addr:
            return None, "inventory_changed"

        # 3. Inventory signature + header pointer digest check (catches cursor pickup / corpse recovery / grid head changes)
        inv_raw = reader.read_bytes(st.player_inv_addr, 0x48)
        if not inv_raw or len(inv_raw) < 0x40:
            return None, "inventory_changed"
        (inv_sig,) = struct.unpack_from("<I", inv_raw, 0x00)
        if inv_sig != INVENTORY_MAGIC_SIGNATURE:
            (o8, o10) = struct.unpack_from("<QQ", inv_raw, 0x08)
            if o8 != st.player_addr and o10 != st.player_addr:
                return None, "inventory_changed"
        if inv_raw[0x10:0x40] != st.inv_header_digest:
            return None, "inventory_changed"

        # 4. Negative Cache verification (non-bow weapon or unarmed)
        if st.is_negative:
            for hand_ref in st.watched_nonbow_hands:
                ok, _ = _verify_cached_item_ref(
                    reader,
                    analyzer,
                    hand_ref,
                    st.player_uid,
                    st.player_inv_addr,
                    read_qty=False,
                )
                if not ok:
                    return None, "weapon_changed"
            return (
                BowAmmoSnapshot(
                    attached=True,
                    in_game=True,
                    should_show=False,
                    character_name=st.player_name,
                    game_session_id=st.pgame_addr,
                ),
                "negative_hit",
            )

        # 5. Positive Cache verification (bow/crossbow + active quiver + backpack reserve quivers)
        for bow_ref in st.equipped_bows:
            ok, _ = _verify_cached_item_ref(
                reader,
                analyzer,
                bow_ref,
                st.player_uid,
                st.player_inv_addr,
                read_qty=False,
            )
            if not ok:
                return None, "weapon_changed"

        equipped_qty = 0
        for q_ref in st.equipped_quivers:
            ok, qty = _verify_cached_item_ref(
                reader,
                analyzer,
                q_ref,
                st.player_uid,
                st.player_inv_addr,
                read_qty=True,
            )
            if not ok or qty <= 0:
                return None, "quiver_invalid_or_empty"
            equipped_qty += qty

        reserve_qty = 0
        for r_ref in st.reserve_quivers:
            ok, r_qty = _verify_cached_item_ref(
                reader,
                analyzer,
                r_ref,
                st.player_uid,
                st.player_inv_addr,
                read_qty=True,
            )
            if not ok or r_qty <= 0:
                return None, "reserve_changed"
            reserve_qty += r_qty

        return (
            BowAmmoSnapshot(
                attached=True,
                in_game=True,
                should_show=True,
                ammo_kind=st.active_kind,
                equipped_qty=equipped_qty,
                reserve_qty=reserve_qty,
                character_name=st.player_name,
                game_session_id=st.pgame_addr,
            ),
            "positive_hit",
        )

    def _full_scan_and_build_cache(
        self,
        reader: ProcessMemoryReader,
        now: float,
    ) -> tuple[BowAmmoSnapshot, AmmoFastCacheState | None, int, float, float]:
        """Authoritative single-pass scan without decoding non-ammo `StatList` trees.

        Returns `(snapshot, cache_state, aob_rpm, aob_ms, scan_ms)`.
        """
        t_aob0 = time.perf_counter()
        rpm_before_aob = getattr(reader, "rpm_calls", 0)
        client_table, ppgame_ptr = resolve_or_cache_tables(reader)
        aob_rpm = max(0, getattr(reader, "rpm_calls", 0) - rpm_before_aob)
        aob_ms = (time.perf_counter() - t_aob0) * 1000.0

        t_scan0 = time.perf_counter()
        analyzer = D2RMemoryAnalyzer(reader)

        source_kind = ""
        pgame_addr = 0
        players_off = OFFSET_PGAME_PLAYERS
        players_table = 0
        items_table = 0
        next_off = OFFSET_SERVER_NEXT
        players: list[tuple[int, int, int, int]] = []
        cand_pgame = 0

        # Fast reuse of already-validated pGame players_off within the exact same `(pid, pgame_addr)` session
        if ppgame_ptr:
            cand_pgame = analyzer.read_u64(ppgame_ptr) or 0
            if (
                cand_pgame
                and analyzer.is_heap_ptr(cand_pgame)
                and self._verified_pgame is not None
                and self._verified_pgame[0] == reader.pid
                and self._verified_pgame[1] == cand_pgame
            ):
                cached_p_off = self._verified_pgame[2]
                cand_players_tbl = cand_pgame + cached_p_off
                cand_players = analyzer.enumerate_units_in_table(
                    cand_players_tbl, UNIT_PLAYER, OFFSET_SERVER_NEXT, max_total=32
                )
                if cand_players:
                    source_kind = "server_pgame"
                    pgame_addr = cand_pgame
                    players_off = cached_p_off
                    players_table = cand_players_tbl
                    items_table = cand_pgame + (cached_p_off + 0xC00)
                    next_off = OFFSET_SERVER_NEXT
                    players = cand_players

            # Check standard 0x2230 WITHOUT 544-offset blind sweep during town/map loading screens!
            if not players_table and cand_pgame and analyzer.is_heap_ptr(cand_pgame):
                pgame, p_off, g_score, _ = analyzer.validate_server_pgame(
                    ppgame_ptr, allow_offset_sweep=False
                )
                if pgame and g_score > 0:
                    source_kind = "server_pgame"
                    pgame_addr = pgame
                    players_off = p_off
                    players_table = pgame + p_off
                    items_table = pgame + (p_off + 0xC00)
                    next_off = OFFSET_SERVER_NEXT
                    self._verified_pgame = (reader.pid, pgame, p_off)
                    _VERIFIED_LIVE_PGAME_KEYS.add((reader.pid, reader.base_address))

        c_score = 0
        if not players_table and client_table:
            c_score, _ = analyzer.validate_client_unit_table(client_table)
            cache_key = (reader.pid, reader.base_address)

            # Self-heal startup unpacking race: ClientTable proves player IS in a map (`c_score > 0`),
            # yet `ppgame_ptr` was 0 or unverified from an early startup scan before `.text` finished unpacking!
            if (
                c_score > 0
                and cache_key not in _VERIFIED_LIVE_PGAME_KEYS
                and _INGAME_RESCAN_COUNTS.get(cache_key, 0) < 2
            ):
                _INGAME_RESCAN_COUNTS[cache_key] = _INGAME_RESCAN_COUNTS.get(cache_key, 0) + 1
                t_re0 = time.perf_counter()
                rpm_re0 = getattr(reader, "rpm_calls", 0)
                client_table, ppgame_ptr = resolve_or_cache_tables(reader, force_rescan=True)
                aob_rpm += max(0, getattr(reader, "rpm_calls", 0) - rpm_re0)
                aob_ms += (time.perf_counter() - t_re0) * 1000.0
                if ppgame_ptr:
                    cand_pgame = analyzer.read_u64(ppgame_ptr) or 0
                    if cand_pgame and analyzer.is_heap_ptr(cand_pgame):
                        pgame, p_off, g_score, _ = analyzer.validate_server_pgame(
                            ppgame_ptr, allow_offset_sweep=False
                        )
                        if pgame and g_score > 0:
                            source_kind = "server_pgame"
                            pgame_addr = pgame
                            players_off = p_off
                            players_table = pgame + p_off
                            items_table = pgame + (p_off + 0xC00)
                            next_off = OFFSET_SERVER_NEXT
                            self._verified_pgame = (reader.pid, pgame, p_off)
                            _VERIFIED_LIVE_PGAME_KEYS.add(cache_key)

            # Only if ClientTable confirms we ARE actively in a map while 0x2230 scored 0 on a brand-new
            # process not yet verified at 0x2230 (future patch shift!), run a one-time offset sweep on `ppgame_ptr`.
            if (
                not players_table
                and c_score > 0
                and cache_key not in _VERIFIED_LIVE_PGAME_KEYS
                and ppgame_ptr
                and cand_pgame
                and analyzer.is_heap_ptr(cand_pgame)
            ):
                pgame, p_off, g_score, _ = analyzer.validate_server_pgame(
                    ppgame_ptr, allow_offset_sweep=True
                )
                if pgame and g_score > 0:
                    source_kind = "server_pgame"
                    pgame_addr = pgame
                    players_off = p_off
                    players_table = pgame + p_off
                    items_table = pgame + (p_off + 0xC00)
                    next_off = OFFSET_SERVER_NEXT
                    self._verified_pgame = (reader.pid, pgame, p_off)
                    _VERIFIED_LIVE_PGAME_KEYS.add(cache_key)

            # CRITICAL REAL-MACHINE FIX (`memory_probe 2.log` / `统计.png`):
            # In D2R 3.4, the Character Selection Lobby renders the 3D character preview avatar inside
            # `Client UnitHashTable` (`c_score > 0`, equipped bow & arrows present!) while `*ppGame == 0`!
            # Therefore, whenever `ppgame_ptr != 0` and `cand_pgame == 0` (`*ppGame == 0`), the player is
            # in the Character Selection Lobby (NOT in an offline map) and we MUST NOT fall back to `ClientTable`!
            if not players_table and c_score > 0 and not (ppgame_ptr and cand_pgame == 0):
                source_kind = "client_table"
                players_table = client_table + UNIT_PLAYER * 0x400
                items_table = client_table + UNIT_ITEM * 0x400
                next_off = OFFSET_CLIENT_NEXT

        if not players_table:
            self._verified_pgame = None
            lobby_cache = (
                _build_lobby_idle_cache_state(reader, ppgame_ptr, now)
                if (ppgame_ptr and cand_pgame == 0)
                else None
            )
            scan_ms = (time.perf_counter() - t_scan0) * 1000.0
            return (
                BowAmmoSnapshot(attached=True, in_game=False, should_show=False),
                lobby_cache,
                aob_rpm,
                aob_ms,
                scan_ms,
            )

        if not players:
            players = analyzer.enumerate_units_in_table(players_table, UNIT_PLAYER, next_off, max_total=32)
        chosen = _select_active_player_unit(analyzer, players)
        if chosen is None:
            scan_ms = (time.perf_counter() - t_scan0) * 1000.0
            return (
                BowAmmoSnapshot(attached=True, in_game=False, should_show=False),
                None,
                aob_rpm,
                aob_ms,
                scan_ms,
            )

        p_addr, _, p_uid, p_name = chosen
        p_mode = next((m for (a, _t, u, m) in players if a == p_addr and u == p_uid), 1)
        inv_addr, inv_off = analyzer.find_unit_inventory(p_addr)
        if not inv_addr:
            scan_ms = (time.perf_counter() - t_scan0) * 1000.0
            return (
                BowAmmoSnapshot(
                    attached=True,
                    in_game=True,
                    should_show=False,
                    character_name=p_name,
                    game_session_id=pgame_addr,
                ),
                None,
                aob_rpm,
                aob_ms,
                scan_ms,
            )

        inv_raw = reader.read_bytes(inv_addr, 0x50)
        inv_digest = inv_raw[0x10:0x40] if (inv_raw and len(inv_raw) >= 0x40) else b""

        (
            equipped_quiver_kind,
            equipped_qty,
            holding_bow_kind,
            reserve_arrows,
            reserve_bolts,
            bow_refs,
            quiv_refs,
            res_arrow_refs,
            res_bolt_refs,
            watched_hands,
        ) = _scan_player_ammo_and_hands_fast(
            reader=reader,
            analyzer=analyzer,
            player_uid=p_uid,
            inv_addr=inv_addr,
            inv_raw=inv_raw,
            items_table=items_table,
            next_off=next_off,
        )

        active_kind = equipped_quiver_kind or holding_bow_kind
        scan_ms = (time.perf_counter() - t_scan0) * 1000.0

        if active_kind is None:
            neg_ttl = (
                NEGATIVE_UNARMED_OR_DEAD_TTL_SEC
                if (not watched_hands or p_mode in _PLAYER_MODES_DEAD)
                else NEGATIVE_ARMED_FALLBACK_TTL_SEC
            )
            cache_state = (
                AmmoFastCacheState(
                    pid=reader.pid,
                    base_address=reader.base_address,
                    source_kind=source_kind,
                    ppgame_ptr_addr=ppgame_ptr,
                    pgame_addr=pgame_addr,
                    players_off=players_off,
                    players_table_addr=players_table,
                    items_table_addr=items_table,
                    next_offset=next_off,
                    player_addr=p_addr,
                    player_uid=p_uid,
                    player_mode=p_mode,
                    player_name=p_name,
                    player_inv_addr=inv_addr,
                    player_inv_offset=inv_off,
                    inv_header_digest=inv_digest,
                    is_negative=True,
                    active_kind="",
                    equipped_bows=(),
                    equipped_quivers=(),
                    reserve_quivers=(),
                    watched_nonbow_hands=tuple(watched_hands),
                    built_at=now,
                    expires_at=now + neg_ttl,
                )
                if inv_digest
                else None
            )
            return (
                BowAmmoSnapshot(
                    attached=True,
                    in_game=True,
                    should_show=False,
                    character_name=p_name,
                    game_session_id=pgame_addr,
                ),
                cache_state,
                aob_rpm,
                aob_ms,
                scan_ms,
            )

        reserve_qty = reserve_arrows if active_kind == "arrows" else reserve_bolts
        res_refs = res_arrow_refs if active_kind == "arrows" else res_bolt_refs

        pos_ttl = POSITIVE_CACHE_TTL_SEC if quiv_refs else POSITIVE_EMPTY_QUIVER_TTL_SEC
        can_cache = bool(inv_digest) and bool(bow_refs or quiv_refs)

        cache_state = (
            AmmoFastCacheState(
                pid=reader.pid,
                base_address=reader.base_address,
                source_kind=source_kind,
                ppgame_ptr_addr=ppgame_ptr,
                pgame_addr=pgame_addr,
                players_off=players_off,
                players_table_addr=players_table,
                items_table_addr=items_table,
                next_offset=next_off,
                player_addr=p_addr,
                player_uid=p_uid,
                player_mode=p_mode,
                player_name=p_name,
                player_inv_addr=inv_addr,
                player_inv_offset=inv_off,
                inv_header_digest=inv_digest,
                is_negative=False,
                active_kind=active_kind,
                equipped_bows=tuple(bow_refs),
                equipped_quivers=tuple(quiv_refs),
                reserve_quivers=tuple(res_refs),
                watched_nonbow_hands=(),
                built_at=now,
                expires_at=now + pos_ttl,
            )
            if can_cache
            else None
        )

        return (
            BowAmmoSnapshot(
                attached=True,
                in_game=True,
                should_show=True,
                ammo_kind=active_kind,
                equipped_qty=equipped_qty,
                reserve_qty=reserve_qty,
                character_name=p_name,
                game_session_id=pgame_addr,
            ),
            cache_state,
            aob_rpm,
            aob_ms,
            scan_ms,
        )


def _build_lobby_idle_cache_state(
    reader: ProcessMemoryReader,
    ppgame_ptr: int,
    now: float,
) -> AmmoFastCacheState:
    """Lightweight lobby idle state (`*ppgame_ptr == 0`) polling 1 single 8-byte pointer per tick."""
    return AmmoFastCacheState(
        pid=reader.pid,
        base_address=reader.base_address,
        source_kind="lobby_idle",
        ppgame_ptr_addr=ppgame_ptr,
        pgame_addr=0,
        players_off=OFFSET_PGAME_PLAYERS,
        players_table_addr=0,
        items_table_addr=0,
        next_offset=OFFSET_SERVER_NEXT,
        player_addr=0,
        player_uid=0,
        player_mode=0,
        player_name="",
        player_inv_addr=0,
        player_inv_offset=0,
        inv_header_digest=b"lobby",
        is_negative=True,
        active_kind="",
        equipped_bows=(),
        equipped_quivers=(),
        reserve_quivers=(),
        watched_nonbow_hands=(),
        built_at=now,
        expires_at=now + LOBBY_IDLE_FALLBACK_TTL_SEC,
    )


def _scan_player_ammo_and_hands_fast(
    *,
    reader: ProcessMemoryReader,
    analyzer: D2RMemoryAnalyzer,
    player_uid: int,
    inv_addr: int,
    inv_raw: bytes | None,
    items_table: int,
    next_off: int,
) -> tuple[
    str | None,
    int,
    str | None,
    int,
    int,
    list[CachedItemRef],
    list[CachedItemRef],
    list[CachedItemRef],
    list[CachedItemRef],
    list[CachedItemRef],
]:
    """Single-pass Bow/Crossbow/Quiver collector that NEVER decodes `StatList` trees on charms/potions/stash gear!

    Eliminates the ~5,300 wasted `ReadProcessMemory` calls per `ttl_positive_refresh` caused by
    walking and double-decoding `StatListEx` affix trees across every backpack charm and stash item.
    """
    equipped_quiver_kind: str | None = None
    equipped_qty = 0
    holding_bow_kind: str | None = None
    reserve_arrows = 0
    reserve_bolts = 0

    bow_refs: list[CachedItemRef] = []
    quiv_refs: list[CachedItemRef] = []
    res_arrow_refs: list[CachedItemRef] = []
    res_bolt_refs: list[CachedItemRef] = []

    visited_addrs: set[int] = set()
    seen_unit_ids: set[int] = set()
    # Deferred non-bow candidates (`(unit_addr, txt_no, u_id, u_mode, idata_ptr)`) — inspected ONLY if `active_kind is None`
    non_ammo_all: list[tuple[int, int, int, int, int]] = []
    non_ammo_equipped: list[tuple[int, int, int, int, int]] = []

    def _consume_ammo_or_bow_unit(
        unit_addr: int,
        txt_no: int,
        u_id: int,
        u_mode: int,
        u_snap: bytes,
        idata_ptr: int,
    ) -> None:
        nonlocal equipped_quiver_kind, equipped_qty, holding_bow_kind, reserve_arrows, reserve_bolts
        if u_id in seen_unit_ids or u_mode in _ITEM_MODES_UNOWNED_OR_CURSOR:
            return
        if not analyzer.is_heap_ptr(idata_ptr):
            return
        idata = analyzer._read_struct_prefix(idata_ptr, max_size=0x98, min_size=0x68)
        if not idata or len(idata) < 0x68:
            return
        body_loc, inv_page, matches_owner_id, has_inv_backptr = _extract_itemdata_slot_and_ownership(
            idata, player_uid, inv_addr
        )
        if not (matches_owner_id or has_inv_backptr):
            return

        seen_unit_ids.add(u_id)
        ref = CachedItemRef(
            unit_addr=unit_addr,
            unit_id=u_id,
            txt_file_no=txt_no,
            unit_mode=u_mode,
            expected_body_loc=body_loc,
            expected_inv_page=inv_page,
            require_inv_backptr=has_inv_backptr,
        )

        if body_loc in (4, 5) and inv_page == 0xFF:
            if txt_no == TXT_ARROWS:
                equipped_quiver_kind = "arrows"
                qty = _fast_read_quiver_quantity(analyzer, unit_addr, u_id, u_snap) or 0
                equipped_qty += qty
                if qty > 0:
                    quiv_refs.append(ref)
            elif txt_no == TXT_BOLTS:
                equipped_quiver_kind = "bolts"
                qty = _fast_read_quiver_quantity(analyzer, unit_addr, u_id, u_snap) or 0
                equipped_qty += qty
                if qty > 0:
                    quiv_refs.append(ref)
            elif txt_no in BOW_TXT_IDS:
                holding_bow_kind = "arrows"
                bow_refs.append(ref)
            elif txt_no in CROSSBOW_TXT_IDS:
                holding_bow_kind = "bolts"
                bow_refs.append(ref)
        elif body_loc == 0 and inv_page == 0:
            # Strictly Player Backpack (`inv_page == 0`); town Stash (`inv_page == 4`) skips StatList entirely!
            if txt_no == TXT_ARROWS:
                qty = _fast_read_quiver_quantity(analyzer, unit_addr, u_id, u_snap) or 0
                if qty > 0:
                    reserve_arrows += qty
                    res_arrow_refs.append(ref)
            elif txt_no == TXT_BOLTS:
                qty = _fast_read_quiver_quantity(analyzer, unit_addr, u_id, u_snap) or 0
                if qty > 0:
                    reserve_bolts += qty
                    res_bolt_refs.append(ref)

    # 1. Primary single-pass sweep of `items_table` (reads ONLY 1 `UnitAny` block per world item!)
    total_table_units = 0
    if items_table:
        raw_buckets = reader.read_bytes(items_table, UNIT_HASH_BUCKETS * 8)
        if raw_buckets and len(raw_buckets) >= UNIT_HASH_BUCKETS * 8:
            unit_read_len = max(0x98, next_off + 16)
            for b_idx in range(UNIT_HASH_BUCKETS):
                (curr,) = struct.unpack_from("<Q", raw_buckets, b_idx * 8)
                steps = 0
                while (
                    curr
                    and analyzer.is_heap_ptr(curr)
                    and steps < MAX_CHAIN_STEPS
                    and total_table_units < 2048
                ):
                    if curr in visited_addrs:
                        break
                    visited_addrs.add(curr)
                    steps += 1

                    snap = reader.read_bytes(curr, unit_read_len)
                    if not snap or len(snap) < next_off + 8:
                        break

                    u_type, txt_no, u_id, u_mode = struct.unpack_from("<IIII", snap, 0x00)
                    if u_type == UNIT_ITEM and u_id != 0xFFFFFFFF:
                        total_table_units += 1
                        (idata_ptr,) = struct.unpack_from("<Q", snap, OFFSET_UNIT_DATA)
                        if txt_no in RELEVANT_AMMO_AND_BOW_TXT_IDS:
                            _consume_ammo_or_bow_unit(curr, txt_no, u_id, u_mode, snap, idata_ptr)
                        elif u_mode not in _ITEM_MODES_UNOWNED_OR_CURSOR:
                            if u_mode == 1:
                                non_ammo_equipped.append((curr, txt_no, u_id, u_mode, idata_ptr))
                            elif len(non_ammo_all) < 64:
                                non_ammo_all.append((curr, txt_no, u_id, u_mode, idata_ptr))

                    (nxt,) = struct.unpack_from("<Q", snap, next_off)
                    if nxt != 0 and not analyzer.is_heap_ptr(nxt):
                        alt_off = OFFSET_CLIENT_NEXT if next_off == OFFSET_SERVER_NEXT else OFFSET_SERVER_NEXT
                        if alt_off + 8 <= len(snap):
                            (alt_nxt,) = struct.unpack_from("<Q", snap, alt_off)
                            nxt = alt_nxt if analyzer.is_heap_ptr(alt_nxt) else 0
                    curr = nxt

    # 2. Fallback `pInventory` header walk ONLY for any seed node not already present in `items_table`
    #    (still strictly `txt_no`-filtered so charms/potions NEVER decode `StatList`!)
    if inv_raw and len(inv_raw) >= 0x28:
        queue: list[int] = []
        for off in range(0x08, len(inv_raw) - 7, 8):
            (ptr,) = struct.unpack_from("<Q", inv_raw, off)
            if analyzer.is_heap_ptr(ptr) and ptr not in visited_addrs:
                u_peek = reader.read_bytes(ptr, 0x98)
                if u_peek and len(u_peek) >= 0x20:
                    ut, _, _, _ = struct.unpack_from("<IIII", u_peek, 0x00)
                    if ut == UNIT_ITEM:
                        queue.append(ptr)

        steps = 0
        while queue and steps < 200:
            curr_item = queue.pop(0)
            if curr_item in visited_addrs:
                continue
            visited_addrs.add(curr_item)
            steps += 1
            u_snap = reader.read_bytes(curr_item, 0x98)
            if not u_snap or len(u_snap) < 0x20:
                continue
            u_type, txt_no, u_id, u_mode = struct.unpack_from("<IIII", u_snap, 0x00)
            if u_type != UNIT_ITEM or u_id == 0xFFFFFFFF:
                continue
            (idata_ptr,) = struct.unpack_from("<Q", u_snap, OFFSET_UNIT_DATA)
            if txt_no in RELEVANT_AMMO_AND_BOW_TXT_IDS:
                _consume_ammo_or_bow_unit(curr_item, txt_no, u_id, u_mode, u_snap, idata_ptr)

            # Follow pNextItem links inside ItemData only when `items_table == 0`
            if not items_table and analyzer.is_heap_ptr(idata_ptr):
                idata = analyzer._read_struct_prefix(idata_ptr, max_size=0x98, min_size=0x68)
                if idata and len(idata) >= 0x68:
                    for ptr_off in range(0x58, len(idata) - 7, 8):
                        (p_val,) = struct.unpack_from("<Q", idata, ptr_off)
                        if analyzer.is_heap_ptr(p_val) and p_val not in visited_addrs and p_val != inv_addr:
                            if analyzer.read_u32(p_val) == UNIT_ITEM:
                                queue.append(p_val)

    # 3. Only if neither bow nor quiver is active (Negative Cache), inspect equipped non-bow hand candidates (0 StatList reads!)
    watched_hands: list[CachedItemRef] = []
    if (equipped_quiver_kind or holding_bow_kind) is None:
        hand_pool = (non_ammo_equipped + non_ammo_all) if total_table_units <= 64 else non_ammo_equipped
        for item_addr, txt_no, u_id, u_mode, idata_ptr in hand_pool:
            if not analyzer.is_heap_ptr(idata_ptr):
                continue
            idata = analyzer._read_struct_prefix(idata_ptr, max_size=0x98, min_size=0x68)
            if not idata or len(idata) < 0x68:
                continue
            body_loc, inv_page, matches_owner_id, has_inv_backptr = _extract_itemdata_slot_and_ownership(
                idata, player_uid, inv_addr
            )
            if (matches_owner_id or has_inv_backptr) and body_loc in (4, 5) and inv_page == 0xFF:
                watched_hands.append(
                    CachedItemRef(
                        unit_addr=item_addr,
                        unit_id=u_id,
                        txt_file_no=txt_no,
                        unit_mode=u_mode,
                        expected_body_loc=body_loc,
                        expected_inv_page=inv_page,
                        require_inv_backptr=has_inv_backptr,
                    )
                )

    return (
        equipped_quiver_kind,
        equipped_qty,
        holding_bow_kind,
        reserve_arrows,
        reserve_bolts,
        bow_refs,
        quiv_refs,
        res_arrow_refs,
        res_bolt_refs,
        watched_hands,
    )


def _prune_pattern_cache_except(active_pid: int) -> None:
    for key in list(_PATTERN_CACHE.keys()):
        if key[0] != active_pid:
            _PATTERN_CACHE.pop(key, None)
    for key in list(_VERIFIED_LIVE_PGAME_KEYS):
        if key[0] != active_pid:
            _VERIFIED_LIVE_PGAME_KEYS.discard(key)
    for key in list(_LAST_UNVERIFIED_SCAN_AT.keys()):
        if key[0] != active_pid:
            _LAST_UNVERIFIED_SCAN_AT.pop(key, None)
    for key in list(_UNVERIFIED_SCAN_ATTEMPTS.keys()):
        if key[0] != active_pid:
            _UNVERIFIED_SCAN_ATTEMPTS.pop(key, None)
    for key in list(_INGAME_RESCAN_COUNTS.keys()):
        if key[0] != active_pid:
            _INGAME_RESCAN_COUNTS.pop(key, None)
    for key in list(_VERIFIED_LEVEL_OFFSETS.keys()):
        if key[0] != active_pid:
            _VERIFIED_LEVEL_OFFSETS.pop(key, None)


# ---------------------------------------------------------------------------
# Phase 1B / 2A Offline Read-Only Combat Efficiency, Area & Player Telemetry Poller (1.0s)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CombatTelemetryDelta:
    """Incremental 1.0s offline single-player combat efficiency, active LevelId & player telemetry delta."""

    attached: bool = False
    in_game: bool = False
    game_session_id: int = 0
    character_name: str = ""
    character_level: int = 0
    experience_u32: int | None = None
    magic_find_pct: int = 0
    level_id: int = 0
    new_total_kills: int = 0
    new_elite_kills: int = 0
    new_boss_kills: int = 0
    new_merc_deaths: int = 0


def resolve_actor_level_id(
    analyzer: D2RMemoryAnalyzer,
    unit_addr: int,
    unit_raw: bytes | None = None,
) -> tuple[int, tuple[int, int, int, int, int] | None]:
    """Resolve `(level_id 1..137, (off_path, off_room1, off_room2, off_level, off_level_no))` for an Actor `UnitAny`.

    Uses a 4-RPM cached fast path once verified for `(pid, base_address)`, backed by double 64-bit
    reciprocal pointer verification (`Room1 <-> Room2` and `Room2 <-> Level` / `pAct->pActMisc == pLevel->pMisc`),
    `LEVEL_ACT_MAP[dwLevelNo] == UnitAny.dwAct`, and `pNextLevel` sibling distinct-ID cross-checks.
    """
    u_raw = unit_raw if (unit_raw is not None and len(unit_raw) >= 0x58) else analyzer.r.read_bytes(unit_addr, 0x98)
    if not u_raw or len(u_raw) < 0x58:
        return 0, None

    (dw_act,) = struct.unpack_from("<I", u_raw, 0x18)
    act_valid = 0 <= dw_act <= 4
    cache_key = (analyzer.r.pid, analyzer.r.base_address)

    # 1. Fast 4-RPM cached offset path
    cached_offs = _VERIFIED_LEVEL_OFFSETS.get(cache_key)
    if cached_offs is not None:
        op, or1, or2, ol, oln = cached_offs
        if op + 8 <= len(u_raw):
            (path_ptr,) = struct.unpack_from("<Q", u_raw, op)
            if not path_ptr:
                return 0, cached_offs
            if analyzer.is_heap_ptr(path_ptr):
                r1_ptr = analyzer.read_u64(path_ptr + or1)
                if r1_ptr == 0:
                    # 1-frame mid-portal / waypoint teleport transition (`pRoom1 == NULL`)
                    return 0, cached_offs
                if r1_ptr and analyzer.is_heap_ptr(r1_ptr):
                    r2_ptr = analyzer.read_u64(r1_ptr + or2)
                    if r2_ptr and analyzer.is_heap_ptr(r2_ptr):
                        lvl_ptr = analyzer.read_u64(r2_ptr + ol)
                        if lvl_ptr and analyzer.is_heap_ptr(lvl_ptr):
                            lvl_no = analyzer.read_u32(lvl_ptr + oln)
                            if (
                                lvl_no is not None
                                and lvl_no in LEVEL_ACT_MAP
                                and (not act_valid or LEVEL_ACT_MAP[lvl_no] == dw_act)
                            ):
                                return int(lvl_no), cached_offs
        _VERIFIED_LEVEL_OFFSETS.pop(cache_key, None)

    # 2. Structural self-discovery path (runs once per D2R.exe process)
    pact_ptr = struct.unpack_from("<Q", u_raw, 0x20)[0] if len(u_raw) >= 0x28 else 0
    pact_child_ptrs: set[int] = set()
    if pact_ptr and analyzer.is_heap_ptr(pact_ptr):
        act_raw = analyzer._read_struct_prefix(pact_ptr, max_size=0xA8, min_size=0x30)
        if act_raw:
            for a_off in range(0x00, len(act_raw) - 7, 8):
                (ap,) = struct.unpack_from("<Q", act_raw, a_off)
                if analyzer.is_heap_ptr(ap) and ap != pact_ptr:
                    pact_child_ptrs.add(ap)

    excluded_unit_ptrs = {0, unit_addr}
    for ex_off in (0x10, 0x20, 0x88, 0x90):
        if ex_off + 8 <= len(u_raw):
            excluded_unit_ptrs.add(struct.unpack_from("<Q", u_raw, ex_off)[0])

    path_offs = (0x38, 0x30, 0x40, 0x48, 0x28)
    r1_offs = (0x20, 0x18, 0x28, 0x30, 0x10, 0x38, 0x40)
    r2_offs = (0x18, 0x10, 0x20, 0x08, 0x28, 0x30, 0x38, 0x40)
    lvl_offs = [0x90, 0x88, 0x98, 0xA0, 0x80, 0xA8, 0xB0, 0xB8, 0xC0, 0x78, 0x70, 0x68, 0x60, 0x58] + [
        off for off in range(0x40, 0x158, 8) if off not in {0x90, 0x88, 0x98, 0xA0, 0x80, 0xA8, 0xB0, 0xB8, 0xC0, 0x78, 0x70, 0x68, 0x60, 0x58}
    ]
    lvlno_offs = [0x1F8, 0x1FC, 0x1F4, 0x200, 0x1F0, 0x204, 0x208, 0x1EC, 0x1E8, 0x210, 0x218, 0x220] + [
        off
        for off in range(0x1B0, 0x2C4, 4)
        if off not in {0x1F8, 0x1FC, 0x1F4, 0x200, 0x1F0, 0x204, 0x208, 0x1EC, 0x1E8, 0x210, 0x218, 0x220}
    ]

    for op in path_offs:
        if op + 8 > len(u_raw):
            continue
        (path_ptr,) = struct.unpack_from("<Q", u_raw, op)
        if path_ptr in excluded_unit_ptrs or not analyzer.is_heap_ptr(path_ptr):
            continue
        path_raw = analyzer._read_struct_prefix(path_ptr, max_size=0x90, min_size=0x28)
        if not path_raw:
            continue

        for or1 in r1_offs:
            if or1 + 8 > len(path_raw):
                continue
            (r1_ptr,) = struct.unpack_from("<Q", path_raw, or1)
            if not r1_ptr or r1_ptr in (path_ptr, unit_addr) or not analyzer.is_heap_ptr(r1_ptr):
                continue
            r1_raw = analyzer._read_struct_prefix(r1_ptr, max_size=0x90, min_size=0x20)
            if not r1_raw:
                continue

            for or2 in r2_offs:
                if or2 + 8 > len(r1_raw):
                    continue
                (r2_ptr,) = struct.unpack_from("<Q", r1_raw, or2)
                if not r2_ptr or r2_ptr in (r1_ptr, path_ptr) or not analyzer.is_heap_ptr(r2_ptr):
                    continue
                r2_raw = analyzer._read_struct_prefix(r2_ptr, max_size=0x160, min_size=0x30)
                if not r2_raw:
                    continue

                # Reciprocal Loop #1: `D2Room2Strc` MUST hold a 64-bit back-pointer `== r1_ptr`!
                has_r1_backptr = any(
                    struct.unpack_from("<Q", r2_raw, b_off)[0] == r1_ptr
                    for b_off in range(0x00, min(len(r2_raw) - 7, 0x88), 8)
                )
                if not has_r1_backptr:
                    continue

                for ol in lvl_offs:
                    if ol + 8 > len(r2_raw):
                        continue
                    (lvl_ptr,) = struct.unpack_from("<Q", r2_raw, ol)
                    if not lvl_ptr or lvl_ptr in (r1_ptr, r2_ptr, path_ptr) or not analyzer.is_heap_ptr(lvl_ptr):
                        continue
                    lvl_raw = analyzer._read_struct_prefix(lvl_ptr, max_size=0x2D0, min_size=0x1D0)
                    if not lvl_raw:
                        continue

                    # Reciprocal Loop #2: `D2LevelStrc` MUST point to `pRoom2First` (whose `+ol == lvl_ptr`)
                    # OR share `D2ActMiscStrc*` with `UnitAny.pAct`!
                    level_verified = False
                    lvl_header_ptrs: set[int] = set()
                    r2first_probe = [0x10] + [off for off in range(0x00, min(len(lvl_raw) - 7, 0x60), 8) if off != 0x10]
                    for rf_off in r2first_probe:
                        (rf_ptr,) = struct.unpack_from("<Q", lvl_raw, rf_off)
                        if not rf_ptr or not analyzer.is_heap_ptr(rf_ptr):
                            continue
                        lvl_header_ptrs.add(rf_ptr)
                        if rf_ptr == r2_ptr:
                            level_verified = True
                            break
                        if rf_ptr in pact_child_ptrs:
                            level_verified = True
                            break
                        if analyzer.read_u64(rf_ptr + ol) == lvl_ptr:
                            level_verified = True
                            break
                    if not level_verified:
                        continue

                    # Optional sibling `D2LevelStrc` discovery via `pNextLevel` (`+0x1D0` or `+0x180..+0x260`)
                    sibling_raws: list[bytes] = []
                    next_probe = [0x1D0] + [
                        off for off in range(0x180, min(len(lvl_raw) - 7, 0x268), 8) if off != 0x1D0
                    ]
                    for nx_off in next_probe:
                        if nx_off + 8 > len(lvl_raw):
                            continue
                        (sib_ptr,) = struct.unpack_from("<Q", lvl_raw, nx_off)
                        if not sib_ptr or sib_ptr in (lvl_ptr, r2_ptr, r1_ptr) or not analyzer.is_heap_ptr(sib_ptr):
                            continue
                        sib_raw = analyzer._read_struct_prefix(sib_ptr, max_size=0x2D0, min_size=0x1D0)
                        if not sib_raw:
                            continue
                        # Sibling D2LevelStrc shares `pMisc` in header (`0x08..0x58`)
                        sib_hdr_ptrs = {
                            struct.unpack_from("<Q", sib_raw, h_off)[0]
                            for h_off in range(0x08, min(len(sib_raw) - 7, 0x60), 8)
                        }
                        if (sib_hdr_ptrs & pact_child_ptrs) or (
                            len(sib_hdr_ptrs & (lvl_header_ptrs - {r2_ptr})) > 0
                        ):
                            sibling_raws.append(sib_raw)
                            # Follow one more hop if available for an even stronger distinctness check
                            if nx_off + 8 <= len(sib_raw):
                                (sib2_ptr,) = struct.unpack_from("<Q", sib_raw, nx_off)
                                if sib2_ptr and sib2_ptr not in (lvl_ptr, sib_ptr) and analyzer.is_heap_ptr(sib2_ptr):
                                    sib2_raw = analyzer._read_struct_prefix(sib2_ptr, max_size=0x2D0, min_size=0x1D0)
                                    if sib2_raw:
                                        sibling_raws.append(sib2_raw)
                            break

                    fallback_candidate: tuple[int, tuple[int, int, int, int, int]] | None = None
                    for oln in lvlno_offs:
                        if oln + 4 > len(lvl_raw):
                            continue
                        # Never mistake the low 32 bits of a 64-bit heap pointer for `dwLevelNo`!
                        aligned_q_off = oln & ~0x7
                        if aligned_q_off + 8 <= len(lvl_raw):
                            (qw,) = struct.unpack_from("<Q", lvl_raw, aligned_q_off)
                            if is_valid_user_ptr(qw) and (qw >> 32) >= 0x100:
                                continue

                        (val,) = struct.unpack_from("<I", lvl_raw, oln)
                        if val not in LEVEL_ACT_MAP:
                            continue
                        if act_valid and LEVEL_ACT_MAP[val] != dw_act:
                            continue

                        chain = (op, or1, or2, ol, oln)
                        if sibling_raws:
                            seen_ids = {val}
                            sib_ok = True
                            for s_raw in sibling_raws:
                                if oln + 4 > len(s_raw):
                                    sib_ok = False
                                    break
                                (s_val,) = struct.unpack_from("<I", s_raw, oln)
                                if (
                                    s_val not in LEVEL_ACT_MAP
                                    or (act_valid and LEVEL_ACT_MAP[s_val] != dw_act)
                                    or s_val in seen_ids
                                ):
                                    sib_ok = False
                                    break
                                seen_ids.add(s_val)
                            if sib_ok:
                                _VERIFIED_LEVEL_OFFSETS[cache_key] = chain
                                return int(val), chain
                            if fallback_candidate is None:
                                fallback_candidate = (int(val), chain)
                        else:
                            _VERIFIED_LEVEL_OFFSETS[cache_key] = chain
                            return int(val), chain

                    if fallback_candidate is not None:
                        _VERIFIED_LEVEL_OFFSETS[cache_key] = fallback_candidate[1]
                        return fallback_candidate

    return 0, None


def _read_actor_flat_stats_from_sl_ptr(
    analyzer: D2RMemoryAnalyzer,
    actor_sl: int,
) -> dict[tuple[int, int], int]:
    """Fast 2-RPM flat stat reader (`BaseStats` + `FullStats`) without walking child buff trees."""
    if not actor_sl or not analyzer.is_heap_ptr(actor_sl):
        return {}
    root_raw = analyzer._read_struct_prefix(actor_sl, max_size=SIZEOF_STATLIST_EX, min_size=0x48)
    if not root_raw or len(root_raw) < 0x48:
        return {}

    merged: dict[tuple[int, int], int] = {}
    analyzer._read_stat_array_entries(root_raw, OFFSET_STATLIST_BASE_ARR, merged)

    dw_f18, dw_f1c = struct.unpack_from("<II", root_raw, 0x18) if len(root_raw) >= 0x20 else (0, 0)
    if ((dw_f18 | dw_f1c) & 0x80000000) != 0:
        for arr_off in (OFFSET_STATLIST_FULL_ARR, OFFSET_STATLIST_EXTRA_ARR):
            if arr_off + 12 <= len(root_raw):
                p_cand, c_cand = analyzer._looks_like_stat_array(root_raw, arr_off, allow_zero_cap=False)
                if p_cand and 0 < c_cand <= 160:
                    full_map: dict[tuple[int, int], int] = {}
                    if analyzer._read_stat_array_entries(
                        root_raw, arr_off, full_map, require_strict_stat_id=True
                    ) > 0:
                        merged.update(full_map)
                        break
    return merged


class CombatTelemetryPoller:
    """Stateful per-`pGame` monster kill, Mercenary RIP, unsigned uint32 XP, and MF% poller."""

    def __init__(self) -> None:
        self._active_session_key: tuple[int, int] | None = None
        self._has_observed_prior_state: bool = False
        self._initial_seed_done: bool = False
        self._last_valid_level_id: int = 0
        self._logged_level_id: int = 0
        self._monster_meta_cache: dict[int, tuple[int, int]] = {}
        self._friendly_spawn_uids: set[int] = set()
        self._inspected_alive_uids: set[int] = set()
        self._counted_dead_uids: set[int] = set()
        self._alive_merc_uids: set[int] = set()

    def reset(self, *, mark_lobby_seen: bool = False) -> None:
        self._active_session_key = None
        self._initial_seed_done = False
        self._last_valid_level_id = 0
        self._logged_level_id = 0
        if mark_lobby_seen:
            self._has_observed_prior_state = True
        self._monster_meta_cache.clear()
        self._friendly_spawn_uids.clear()
        self._inspected_alive_uids.clear()
        self._counted_dead_uids.clear()
        self._alive_merc_uids.clear()

    def _is_friendly_bound_or_revived(
        self,
        analyzer: D2RMemoryAnalyzer,
        unit_addr: int,
        txt_no: int,
        unit_id: int,
        actor_sl: int,
        player_uid: int,
    ) -> bool:
        flat = _read_actor_flat_stats_from_sl_ptr(analyzer, actor_sl)
        # Stat#172 (`alignment == 2` friendly/Revive/Convert) or Stat#349 (`passive_summon_resist` from Bind Demon)
        if flat.get((172, 0), 0) == 2 or flat.get((349, 0), 0) > 0:
            return True
        if txt_no in DEMON_SPECIES_TXT_IDS:
            _, _, _, m_states = analyzer.read_actor_stat_details(
                unit_addr, unit_type=UNIT_MONSTER, unit_id=unit_id
            )
            for n in m_states:
                if n.state_id == STATE_BIND_DEMON_UNDERLING:
                    return True
                if n.owner_type == UNIT_PLAYER and n.owner_id == player_uid and (
                    {25, 31, 36, 67, 68, 111, 349} & {sid for (sid, _) in n.stats}
                ):
                    return True
        return False

    def poll(
        self,
        reader: ProcessMemoryReader,
        *,
        verified_pgame_hint: tuple[int, int, int] | None = None,
    ) -> CombatTelemetryDelta:
        """Sweep authoritative `Server pGame` player stats & monster bucket delta in ~30 RPM calls."""
        analyzer = D2RMemoryAnalyzer(reader)
        _, ppgame_ptr = resolve_or_cache_tables(reader)
        if not ppgame_ptr:
            self.reset()
            return CombatTelemetryDelta(attached=True, in_game=False)

        cand_pgame = analyzer.read_u64(ppgame_ptr) or 0
        if not cand_pgame or not analyzer.is_heap_ptr(cand_pgame):
            self.reset(mark_lobby_seen=True)
            return CombatTelemetryDelta(attached=True, in_game=False)

        if (
            verified_pgame_hint is not None
            and verified_pgame_hint[0] == reader.pid
            and verified_pgame_hint[1] == cand_pgame
        ):
            pgame_addr = cand_pgame
            players_off = verified_pgame_hint[2]
        else:
            pgame_addr, players_off, g_score, _ = analyzer.validate_server_pgame(ppgame_ptr)
            if not pgame_addr or g_score <= 0:
                self.reset(mark_lobby_seen=True)
                return CombatTelemetryDelta(attached=True, in_game=False)

        players_table = pgame_addr + players_off
        players = analyzer.enumerate_units_in_table(players_table, UNIT_PLAYER, OFFSET_SERVER_NEXT, max_total=16)
        chosen = _select_active_player_unit(analyzer, players)
        if chosen is None:
            self.reset(mark_lobby_seen=True)
            return CombatTelemetryDelta(attached=True, in_game=False)

        p_addr, _p_class, p_uid, p_name = chosen
        p_unit_raw = reader.read_bytes(p_addr, 0x98)
        p_sl = struct.unpack_from("<Q", p_unit_raw, OFFSET_UNIT_STATS)[0] if (p_unit_raw and len(p_unit_raw) >= 0x90) else 0
        p_stats = _read_actor_flat_stats_from_sl_ptr(analyzer, p_sl)

        clvl = max(0, p_stats.get((12, 0), 0))
        if (13, 0) in p_stats:
            exp_u32: int | None = p_stats[(13, 0)] & 0xFFFFFFFF
        elif clvl == 1:
            exp_u32 = 0
        else:
            exp_u32 = None
        mf_pct = p_stats.get((80, 0), 0)

        session_key = (reader.pid, pgame_addr)
        if self._active_session_key != session_key:
            had_prior = self._has_observed_prior_state or (self._active_session_key is not None)
            self.reset(mark_lobby_seen=had_prior)
            self._active_session_key = session_key

        lvl_id, lvl_chain = resolve_actor_level_id(analyzer, p_addr, p_unit_raw)
        if lvl_id <= 0:
            # Fallback to Client UnitHashTable player if Server pRoom1 is mid-transition
            c_tbl, _ = resolve_or_cache_tables(reader)
            if c_tbl:
                c_players = analyzer.enumerate_units_in_table(
                    c_tbl + UNIT_PLAYER * 0x400, UNIT_PLAYER, OFFSET_CLIENT_NEXT, max_total=16
                )
                c_chosen = _select_active_player_unit(analyzer, c_players)
                if c_chosen is not None:
                    lvl_id, lvl_chain = resolve_actor_level_id(analyzer, c_chosen[0])
        if lvl_id > 0:
            self._last_valid_level_id = lvl_id
            if lvl_id != self._logged_level_id:
                self._logged_level_id = lvl_id
                chain_desc = (
                    f"Unit+0x{lvl_chain[0]:02X}->Path+0x{lvl_chain[1]:02X}->Room1+0x{lvl_chain[2]:02X}"
                    f"->Room2+0x{lvl_chain[3]:02X}->Level+0x{lvl_chain[4]:03X}"
                    if lvl_chain is not None
                    else "cached"
                )
                logger.info(
                    "[AreaTracker] Map -> LevelId=%d (%s | town=%s) [char='%s' via %s]",
                    lvl_id,
                    get_level_name_i18n(lvl_id, "zh-CN"),
                    is_town_level_id(lvl_id),
                    p_name,
                    chain_desc,
                )
        else:
            lvl_id = self._last_valid_level_id

        is_first_sweep = not self._initial_seed_done
        cold_midrun_attach = is_first_sweep and (not self._has_observed_prior_state)

        new_total = 0
        new_elite = 0
        new_boss = 0
        new_merc_rips = 0

        monsters_table = pgame_addr + (players_off + 0x400)
        raw_buckets = reader.read_bytes(monsters_table, UNIT_HASH_BUCKETS * 8)
        if raw_buckets and len(raw_buckets) >= UNIT_HASH_BUCKETS * 8:
            visited: set[int] = set()
            total_seen = 0
            unit_read_len = max(0x98, OFFSET_SERVER_NEXT + 16)

            for b_idx in range(UNIT_HASH_BUCKETS):
                (curr,) = struct.unpack_from("<Q", raw_buckets, b_idx * 8)
                steps = 0
                while curr and analyzer.is_heap_ptr(curr) and steps < MAX_CHAIN_STEPS and total_seen < 1024:
                    if curr in visited:
                        break
                    visited.add(curr)
                    steps += 1

                    snap = reader.read_bytes(curr, unit_read_len)
                    if not snap or len(snap) < OFFSET_SERVER_NEXT + 8:
                        break

                    u_type, txt_no, u_id, u_mode = struct.unpack_from("<IIII", snap, 0x00)
                    if u_type == UNIT_MONSTER and u_id != 0xFFFFFFFF:
                        total_seen += 1
                        (mdata_ptr,) = struct.unpack_from("<Q", snap, OFFSET_UNIT_DATA)
                        (actor_sl,) = struct.unpack_from("<Q", snap, OFFSET_UNIT_STATS)

                        # 1. Player/Party Mercenaries (`txt_no in MERCENARY_TXT_IDS`)
                        if txt_no in MERCENARY_TXT_IDS:
                            if u_mode not in (0, 12):
                                self._alive_merc_uids.add(u_id)
                            elif u_id in self._alive_merc_uids:
                                self._alive_merc_uids.discard(u_id)
                                new_merc_rips += 1

                        # 2. Killable Hostile Monsters (`txt_no in HOSTILE_EXP_MONSTER_IDS`)
                        elif txt_no in HOSTILE_EXP_MONSTER_IDS:
                            cached_meta = self._monster_meta_cache.get(u_id)
                            if cached_meta is None or cached_meta[0] != txt_no:
                                f_flags = 0
                                if mdata_ptr and analyzer.is_heap_ptr(mdata_ptr):
                                    m_hdr = reader.read_bytes(mdata_ptr, 0x20)
                                    if m_hdr and len(m_hdr) >= 0x1B:
                                        f_flags = m_hdr[0x1A]
                                self._monster_meta_cache[u_id] = (txt_no, f_flags)
                            else:
                                f_flags = cached_meta[1]

                            if u_mode not in (0, 12):
                                # First time seeing this monster alive: check if spawned as a Necro Revive / Bound pet
                                if u_id not in self._inspected_alive_uids:
                                    self._inspected_alive_uids.add(u_id)
                                    flat_alive = _read_actor_flat_stats_from_sl_ptr(analyzer, actor_sl)
                                    if flat_alive.get((172, 0), 0) == 2 or flat_alive.get((349, 0), 0) > 0:
                                        self._friendly_spawn_uids.add(u_id)
                            else:
                                # Monster is dying (`mode == 0`) or a stationary corpse (`mode == 12`)
                                if u_id not in self._counted_dead_uids:
                                    self._counted_dead_uids.add(u_id)
                                    # Seed pre-existing corpses (`mode == 12` on any initial map sweep, plus
                                    # `mode == 0` when cold-attaching mid-run) without counting a fake kill!
                                    if is_first_sweep and (u_mode == 12 or cold_midrun_attach):
                                        pass
                                    elif u_id in self._friendly_spawn_uids:
                                        pass
                                    elif self._is_friendly_bound_or_revived(
                                        analyzer, curr, txt_no, u_id, actor_sl, p_uid
                                    ):
                                        self._friendly_spawn_uids.add(u_id)
                                    else:
                                        new_total += 1
                                        if txt_no in ACT_AND_UBER_BOSS_IDS:
                                            new_boss += 1
                                        elif (f_flags & 0x0E) != 0:
                                            new_elite += 1

                    (nxt,) = struct.unpack_from("<Q", snap, OFFSET_SERVER_NEXT)
                    if nxt != 0 and not analyzer.is_heap_ptr(nxt):
                        (alt_nxt,) = struct.unpack_from("<Q", snap, OFFSET_CLIENT_NEXT)
                        nxt = alt_nxt if analyzer.is_heap_ptr(alt_nxt) else 0
                    curr = nxt

        self._initial_seed_done = True
        self._has_observed_prior_state = True

        return CombatTelemetryDelta(
            attached=True,
            in_game=True,
            game_session_id=pgame_addr,
            character_name=p_name,
            character_level=clvl,
            experience_u32=exp_u32,
            magic_find_pct=mf_pct,
            level_id=lvl_id,
            new_total_kills=new_total,
            new_elite_kills=new_elite,
            new_boss_kills=new_boss,
            new_merc_deaths=new_merc_rips,
        )


class D2RLiveMemorySession:
    """Thread-safe persistent read-only Win32 memory session for 500ms Bow Ammo, 1s Combat Telemetry & F10 Gossip."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reader: Win32ProcessMemoryReader | None = None
        self._ammo_poller = CachedAmmoPoller()
        self._combat_poller = CombatTelemetryPoller()

    def close(self, *, flush_perf_stats: bool = False) -> None:
        with self._lock:
            if flush_perf_stats:
                self._ammo_poller.perf.flush_to_log("close")
            self._ammo_poller.invalidate("session_closed")
            self._combat_poller.reset()
            if self._reader is not None:
                self._reader.close()
                self._reader = None

    def get_ammo_perf_snapshot(self) -> AmmoPollPerfSnapshot:
        with self._lock:
            return self._ammo_poller.perf.snapshot()

    def flush_ammo_perf_log(self, tag: str = "manual") -> None:
        with self._lock:
            self._ammo_poller.perf.flush_to_log(tag)

    def reset_ammo_perf_stats(self) -> None:
        with self._lock:
            self._ammo_poller.perf.reset()

    def invalidate_ammo_cache(self, reason: str = "config_reloaded") -> None:
        with self._lock:
            self._ammo_poller.invalidate(reason)

    def _ensure_reader_locked(self) -> Win32ProcessMemoryReader | None:
        if not IS_WINDOWS:
            return None
        if self._reader is not None:
            if self._reader.is_process_alive():
                return self._reader
            self._ammo_poller.invalidate("process_closed")
            self._combat_poller.reset()
            self._reader.close()
            self._reader = None

        try:
            self._reader = Win32ProcessMemoryReader.attach_d2r()
            _prune_pattern_cache_except(self._reader.pid)
            return self._reader
        except Exception:
            self._ammo_poller.invalidate("process_closed")
            self._combat_poller.reset()
            return None

    def poll_bow_ammo(
        self,
        *,
        fast_cache_enabled: bool = True,
        perf_stats_enabled: bool = False,
    ) -> BowAmmoSnapshot:
        """Thread-safe 500ms Bow/Crossbow ammo poll (returns `attached=False` quietly if D2R is closed)."""
        with self._lock:
            reader = self._ensure_reader_locked()
            if reader is None:
                return BowAmmoSnapshot(attached=False, in_game=False, should_show=False)
            try:
                snap = self._ammo_poller.poll(
                    reader,
                    fast_cache_enabled=fast_cache_enabled,
                    perf_stats_enabled=perf_stats_enabled,
                )
                if snap.attached and not snap.in_game:
                    self._combat_poller.reset(mark_lobby_seen=True)
                return snap
            except Exception as exc:
                logger.debug("Bow ammo poll transient read error: %s", exc)
                self._ammo_poller.invalidate("read_error")
                self._combat_poller.reset()
                self._reader.close()
                self._reader = None
                return BowAmmoSnapshot(attached=False, in_game=False, should_show=False)

    def poll_combat_telemetry(self) -> CombatTelemetryDelta:
        """Thread-safe 1.0s combat efficiency & player telemetry delta poll (offline read-only)."""
        with self._lock:
            reader = self._ensure_reader_locked()
            if reader is None:
                return CombatTelemetryDelta(attached=False, in_game=False)
            try:
                return self._combat_poller.poll(
                    reader,
                    verified_pgame_hint=self._ammo_poller._verified_pgame,
                )
            except Exception as exc:
                logger.debug("Combat telemetry poll transient read error: %s", exc)
                self._ammo_poller.invalidate("read_error")
                self._combat_poller.reset()
                self._reader.close()
                self._reader = None
                return CombatTelemetryDelta(attached=False, in_game=False)

    def read_valkyrie_snapshot(self) -> ValkyrieSnapshot:
        """Thread-safe on-demand Valkyrie rolled equipment snapshot (`F10` / tray menu)."""
        if not IS_WINDOWS:
            return ValkyrieSnapshot(
                attached=False,
                in_game=False,
                found=False,
                error_detail="non_windows",
            )
        with self._lock:
            reader = self._ensure_reader_locked()
            if reader is None:
                return ValkyrieSnapshot(
                    attached=False,
                    in_game=False,
                    found=False,
                    error_detail="d2r_not_running",
                )
            try:
                return extract_valkyrie_snapshot_from_reader(reader)
            except Exception as exc:
                logger.warning("Valkyrie snapshot read failed: %s", exc)
                self._reader.close()
                self._reader = None
                return ValkyrieSnapshot(
                    attached=False,
                    in_game=False,
                    found=False,
                    error_detail=str(exc),
                )

    def read_bound_demon_snapshot(self) -> BoundDemonSnapshot:
        """Thread-safe on-demand Warlock Bound Demon snapshot."""
        if not IS_WINDOWS:
            return BoundDemonSnapshot(
                attached=False,
                in_game=False,
                found=False,
                error_detail="non_windows",
            )
        with self._lock:
            reader = self._ensure_reader_locked()
            if reader is None:
                return BoundDemonSnapshot(
                    attached=False,
                    in_game=False,
                    found=False,
                    error_detail="d2r_not_running",
                )
            try:
                return extract_bound_demon_snapshot_from_reader(reader)
            except Exception as exc:
                logger.warning("Bound Demon snapshot read failed: %s", exc)
                self._reader.close()
                self._reader = None
                return BoundDemonSnapshot(
                    attached=False,
                    in_game=False,
                    found=False,
                    error_detail=str(exc),
                )

    def read_companion_gossip_snapshot(self) -> CompanionGossipResult:
        """Thread-safe class-aware `F10` companion inspection (Amazon Valkyrie / Warlock Bound Demon)."""
        if not IS_WINDOWS:
            return CompanionGossipResult(
                attached=False,
                in_game=False,
                kind="none",
                error_detail="non_windows",
            )
        with self._lock:
            reader = self._ensure_reader_locked()
            if reader is None:
                return CompanionGossipResult(
                    attached=False,
                    in_game=False,
                    kind="none",
                    error_detail="d2r_not_running",
                )
            try:
                return extract_companion_gossip_from_reader(reader)
            except Exception as exc:
                logger.warning("Companion gossip snapshot read failed: %s", exc)
                self._reader.close()
                self._reader = None
                return CompanionGossipResult(
                    attached=False,
                    in_game=False,
                    kind="none",
                    error_detail=str(exc),
                )
