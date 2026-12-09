"""Pure-local tri-language (`zh-CN`, `zh-TW`, `en`) Valkyrie rolled gear formatter & jackpot evaluator.

Zero API calls, zero latency: turns a read-only `ValkyrieSnapshot` from offline `Server pGame`
into a rich Diablo II-colored HTML equipment breakdown with computed weapon damage, armor defense,
paired elemental/poison damage tooltips, jackpot affix highlights, and a veteran archetype summary.
"""

from __future__ import annotations

from dataclasses import dataclass
import html

from src.memory_probe import DecodedItem, DecodedStat, ValkyrieSnapshot


@dataclass(frozen=True, slots=True)
class ValkyrieGossipView:
    """Rendered local Valkyrie overlay payload ready for `ClownRadarOverlay`."""

    title: str
    one_liner: str
    html_body: str
    has_jackpot: bool = False


# Display order puts Weapon first (most impactful roll on Valkyrie), followed by Head -> Boots
SLOT_SORT_ORDER: dict[int, int] = {
    4: 1,   # RightArm (Weapon)
    5: 2,   # LeftArm
    1: 3,   # Head
    2: 4,   # Neck
    3: 5,   # Torso
    10: 6,  # Gloves
    8: 7,   # Belt
    9: 8,   # Feet
    6: 9,   # RightRing
    7: 10,  # LeftRing
}

SLOT_LABELS: dict[str, dict[int, str]] = {
    "zh-CN": {
        1: "头盔",
        2: "项链",
        3: "盔甲",
        4: "武器",
        5: "副手",
        6: "右戒",
        7: "左戒",
        8: "腰带",
        9: "鞋子",
        10: "手套",
    },
    "zh-TW": {
        1: "頭盔",
        2: "項鍊",
        3: "盔甲",
        4: "武器",
        5: "副手",
        6: "右戒",
        7: "左戒",
        8: "腰帶",
        9: "鞋子",
        10: "手套",
    },
    "en": {
        1: "Helm",
        2: "Amulet",
        3: "Armor",
        4: "Weapon",
        5: "Offhand",
        6: "R-Ring",
        7: "L-Ring",
        8: "Belt",
        9: "Boots",
        10: "Gloves",
    },
}

# Authentic Diablo II item quality hex colors
QUALITY_HEX: dict[int, str] = {
    1: "#A8A8A8",  # Inferior
    2: "#E8E2D5",  # Normal
    3: "#F2EDE2",  # Superior
    4: "#72A0FF",  # Magic Blue
    5: "#40E852",  # Set Green
    6: "#F5D962",  # Rare Yellow
    7: "#D2B478",  # Unique Gold
    8: "#FF9B42",  # Crafted Orange
    9: "#7EE8FA",  # Tempered
}

QUALITY_SHORT: dict[str, dict[int, str]] = {
    "zh-CN": {4: "蓝", 5: "绿", 6: "黄", 7: "暗金", 8: "橙"},
    "zh-TW": {4: "藍", 5: "綠", 6: "黃", 7: "暗金", 8: "橙"},
    "en": {4: "Magic", 5: "Set", 6: "Rare", 7: "Unique", 8: "Craft"},
}

# Complete Valkyrie `monequip.txt` base items across slvl 1..99 + common Merc/Summon items
ITEM_BASE_NAMES: dict[int, tuple[str, str, str]] = {
    48: ("长矛", "長矛", "Spear"),
    52: ("长柄矛", "長柄矛", "Pike"),
    145: ("巨战之矛", "巨戰之矛", "War Spear"),
    149: ("长枪", "長槍", "Lance"),
    182: ("长枪", "長槍", "Lance"),
    248: ("亥伯龙之矛", "亥伯龍之矛", "Hyperion Spear"),
    249: ("冥河之枪", "冥河之槍", "Stygian Pike"),
    250: ("捕人叉", "捕人叉", "Mancatcher"),
    251: ("鬼魂之矛", "鬼魂之矛", "Ghost Spear"),
    252: ("战枪", "戰槍", "War Pike"),
    254: ("巨神之斧", "巨神之斧", "Colossus Voulge"),
    268: ("钻石弓", "鑽石弓", "Diamond Bow"),
    302: ("大院长之弓", "大院長之弓", "Matriarchal Bow"),
    303: ("主母之弓", "主母之弓", "Grand Matron Bow"),
    326: ("全身铠甲", "全身鎧甲", "Full Plate Mail"),
    327: ("古代装甲", "古代裝甲", "Ancient Armor"),
    337: ("铁手套", "鐵手套", "Gauntlets"),
    343: ("护胫", "護脛", "Greaves"),
    348: ("金属扣带", "金屬扣帶", "Plated Belt"),
    354: ("巨皇冠", "巨皇冠", "Grand Crown"),
    372: ("混沌战甲", "混沌戰甲", "Chaos Armor"),
    373: ("华丽战甲", "華麗戰甲", "Ornate Plate"),
    383: ("巨战手套", "巨戰手套", "War Gauntlets"),
    389: ("巨战靴", "巨戰靴", "War Boots"),
    394: ("巨战腰带", "巨戰腰帶", "War Belt"),
    416: ("头环", "頭環", "Circlet"),
    417: ("宝冠", "寶冠", "Coronet"),
    418: ("三重冠", "三重冠", "Tiara"),
    419: ("权冠", "權冠", "Diadem"),
    428: ("头冠", "頭冠", "Corona"),
    442: ("神圣盔甲", "神聖盔甲", "Sacred Armor"),
    450: ("荆棘连指手套", "荊棘連指手套", "Bramble Mitts"),
    453: ("十字军铁手套", "十字軍鐵手套", "Crusader Gauntlets"),
    454: ("食人魔铁手套", "食人魔鐵手套", "Ogre Gauntlets"),
    459: ("急速靴", "急速靴", "Myrmidon Greaves"),
    464: ("巨神腰带", "巨神腰帶", "Colossus Girdle"),
    535: ("项链", "項鍊", "Amulet"),
    537: ("戒指", "戒指", "Ring"),
}

CLASS_NAMES_I18N: dict[int, tuple[str, str, str]] = {
    0: ("亚马逊", "亞馬遜", "Amazon"),
    1: ("法师", "法師", "Sorceress"),
    2: ("死灵", "死靈", "Necromancer"),
    3: ("圣骑", "聖騎", "Paladin"),
    4: ("野蛮人", "野蠻人", "Barbarian"),
    5: ("德鲁伊", "德魯伊", "Druid"),
    6: ("刺客", "刺客", "Assassin"),
    7: ("术士", "術士", "Warlock"),
}

SKILL_TAB_NAMES_I18N: dict[tuple[int, int], tuple[str, str, str]] = {
    (0, 0): ("弓弩系", "弓弩系", "Bow/Xbow"),
    (0, 1): ("亚马逊被动系", "亞馬遜被動系", "Ama Passive"),
    (0, 2): ("标枪长矛系", "標槍長矛系", "Jav/Spear"),
    (1, 0): ("火焰系", "火焰系", "Fire Skills"),
    (1, 1): ("闪电系", "閃電系", "Light Skills"),
    (1, 2): ("冰冷系", "冰冷系", "Cold Skills"),
    (2, 0): ("诅咒系", "詛咒系", "Curses"),
    (2, 1): ("毒骨系", "毒骨系", "PnB"),
    (2, 2): ("死灵召唤系", "死靈召喚系", "Nec Summon"),
    (3, 0): ("圣骑战斗系", "聖騎戰鬥系", "Pala Combat"),
    (3, 1): ("攻击灵气系", "攻擊靈氣系", "Off Auras"),
    (3, 2): ("防御灵气系", "防禦靈氣系", "Def Auras"),
    (4, 0): ("野蛮人战斗系", "野蠻人戰鬥系", "Barb Combat"),
    (4, 1): ("战斗专精系", "戰鬥專精系", "Masteries"),
    (4, 2): ("呐喊系", "吶喊系", "Warcries"),
    (5, 0): ("德鲁伊召唤系", "德魯伊召喚系", "Dru Summon"),
    (5, 1): ("德鲁伊变形系", "德魯伊變形系", "Shape Shift"),
    (5, 2): ("德鲁伊元素系", "德魯伊元素系", "Elemental"),
    (6, 0): ("陷阱系", "陷阱系", "Traps"),
    (6, 1): ("暗影修行系", "暗影修行系", "Shadow Disc"),
    (6, 2): ("武学艺术系", "武學藝術系", "Martial Arts"),
    (7, 0): ("术士混沌系", "術士混沌系", "Warlock Chaos"),
    (7, 1): ("术士恶魔系", "術士惡魔系", "Warlock Demon"),
    (7, 2): ("术士邪术系", "術士邪術系", "Warlock Eldritch"),
}

CTC_SKILLS_I18N: dict[int, tuple[str, str, str]] = {
    7: ("火焰箭", "火焰箭", "Fire Arrow"),
    9: ("致命攻击", "致命攻擊", "Critical Strike"),
    10: ("戳刺", "戳刺", "Jab"),
    11: ("冰冷箭", "冰冷箭", "Cold Arrow"),
    12: ("多重箭", "多重箭", "Multiple Shot"),
    14: ("威力一击", "威力一擊", "Power Strike"),
    15: ("剧毒标枪", "劇毒標槍", "Poison Javelin"),
    16: ("爆裂箭", "爆裂箭", "Exploding Arrow"),
    17: ("内视", "內視", "Inner Sight"),
    20: ("闪电球", "閃電球", "Lightning Bolt"),
    21: ("急冻箭", "急凍箭", "Ice Arrow"),
    22: ("导引箭", "導引箭", "Guided Arrow"),
    24: ("充能一击", "充能一擊", "Charged Strike"),
    25: ("瘟疫标枪", "瘟疫標槍", "Plague Javelin"),
    26: ("炮轰", "砲轟", "Strafe"),
    27: ("献祭之箭", "獻祭之箭", "Immolation Arrow"),
    28: ("诱饵", "誘餌", "Decoy"),
    31: ("冻结之箭", "凍結之箭", "Freezing Arrow"),
    34: ("闪电强击", "閃電強擊", "Lightning Strike"),
    38: ("充能弹", "充能彈", "Charged Bolt"),
    42: ("静态力场", "靜態力場", "Static Field"),
    43: ("心灵传动", "心靈傳動", "Telekinesis"),
    44: ("霜之新星", "霜之新星", "Frost Nova"),
    48: ("新星", "新星", "Nova"),
    49: ("闪电", "閃電", "Lightning"),
    52: ("火焰强化", "火焰強化", "Enchant"),
    53: ("连锁闪电", "連鎖閃電", "Chain Lightning"),
    54: ("传送", "傳送", "Teleport"),
    59: ("暴风雪", "暴風雪", "Blizzard"),
    64: ("冰封球", "冰封球", "Frozen Orb"),
    66: ("伤害加深", "傷害加深", "Amplify Damage"),
    67: ("牙齿", "牙齒", "Teeth"),
    68: ("白骨装甲", "白骨裝甲", "Bone Armor"),
    71: ("微暗灵视", "微暗靈視", "Dim Vision"),
    72: ("削弱", "削弱", "Weaken"),
    74: ("尸体爆炸", "屍體爆炸", "Corpse Explosion"),
    77: ("恐惧", "恐懼", "Terror"),
    78: ("骨墙", "骨牆", "Bone Wall"),
    82: ("偷取生命", "偷取生命", "Life Tap"),
    84: ("骨矛", "骨矛", "Bone Spear"),
    87: ("衰老", "衰老", "Decrepify"),
    88: ("骨牢", "骨牢", "Bone Prison"),
    91: ("降低抵抗", "降低抵抗", "Lower Resist"),
    93: ("白骨之魂", "白骨之魂", "Bone Spirit"),
    96: ("牺牲", "犧牲", "Sacrifice"),
    106: ("白热", "白熱", "Zeal"),
    111: ("复仇", "復仇", "Vengeance"),
    126: ("重击", "重擊", "Bash"),
    139: ("击晕", "擊暈", "Stun"),
    144: ("专心", "專心", "Concentrate"),
    225: ("火焰风暴", "火焰風暴", "Firestorm"),
    240: ("小旋风", "小旋風", "Twister"),
    245: ("龙卷风", "龍捲風", "Tornado"),
    273: ("心灵爆震", "心靈爆震", "Mind Blast"),
    278: ("淬毒", "淬毒", "Venom"),
}

SIMPLE_AFFIX_LABELS: dict[int, tuple[str, str, str]] = {
    0: ("+{v}力量", "+{v}力量", "+{v} Str"),
    1: ("+{v}精力", "+{v}精力", "+{v} Ene"),
    2: ("+{v}敏捷", "+{v}敏捷", "+{v} Dex"),
    3: ("+{v}体能", "+{v}體能", "+{v} Vit"),
    7: ("+{v}生命", "+{v}生命", "+{v} Life"),
    9: ("+{v}法力", "+{v}法力", "+{v} Mana"),
    11: ("+{v}耐力", "+{v}耐力", "+{v} Stamina"),
    16: ("+{v}%防御", "+{v}%防禦", "+{v}% ED"),
    19: ("+{v}准确率", "+{v}準確率", "+{v} AR"),
    20: ("+{v}%格挡", "+{v}%格擋", "+{v}% Block"),
    21: ("+{v}最小伤", "+{v}最小傷", "+{v} Min"),
    22: ("+{v}最大伤", "+{v}最大傷", "+{v} Max"),
    23: ("+{v}最小伤", "+{v}最小傷", "+{v} Min"),
    24: ("+{v}最大伤", "+{v}最大傷", "+{v} Max"),
    25: ("+{v}%增伤", "+{v}%增傷", "+{v}% Dmg"),
    27: ("法力回复+{v}%", "法力回復+{v}%", "Regen Mana +{v}%"),
    28: ("耐力恢复+{v}%", "耐力恢復+{v}%", "Heal Stam +{v}%"),
    34: ("物伤减免{v}", "物傷減免{v}", "DR {v}"),
    35: ("魔伤减免{v}", "魔傷減免{v}", "MDR {v}"),
    36: ("物免+{v}%", "物免+{v}%", "DR +{v}%"),
    39: ("火抗+{v}%", "火抗+{v}%", "FRes +{v}%"),
    41: ("电抗+{v}%", "電抗+{v}%", "LRes +{v}%"),
    43: ("冰抗+{v}%", "冰抗+{v}%", "CRes +{v}%"),
    45: ("毒抗+{v}%", "毒抗+{v}%", "PRes +{v}%"),
    60: ("{v}%吸血", "{v}%吸血", "{v}% LL"),
    62: ("{v}%吸蓝", "{v}%吸藍", "{v}% ML"),
    74: ("回血+{v}", "回血+{v}", "RepLife +{v}"),
    78: ("反伤{v}", "反傷{v}", "Thorns {v}"),
    79: ("+{v}%金币", "+{v}%金幣", "+{v}% GF"),
    80: ("+{v}%MF", "+{v}%MF", "+{v}% MF"),
    81: ("击退", "擊退", "Knockback"),
    86: ("击杀+{v}血", "擊殺+{v}血", "+{v} LAEK"),
    89: ("+{v}照亮", "+{v}照亮", "+{v} Light"),
    91: ("需求{v}%", "需求{v}%", "Req {v}%"),
    93: ("+{v}%攻速", "+{v}%攻速", "+{v}% IAS"),
    96: ("+{v}%高跑", "+{v}%高跑", "+{v}% FRW"),
    99: ("+{v}%快恢", "+{v}%快恢", "+{v}% FHR"),
    102: ("+{v}%快挡", "+{v}%快擋", "+{v}% FBR"),
    105: ("+{v}%施法", "+{v}%施法", "+{v}% FCR"),
    110: ("毒缩+{v}%", "毒縮+{v}%", "PLR +{v}%"),
    112: ("恐惧逃跑{v}%", "恐懼逃跑{v}%", "Flee {v}%"),
    113: ("致盲目标", "致盲目標", "Blinds"),
    114: ("{v}%受损回蓝", "{v}%受損回藍", "{v}% DTM"),
    115: ("无视目标防御", "無視目標防禦", "ITD"),
    116: ("-{v}%目标防御", "-{v}%目標防禦", "-{v}% Def"),
    117: ("防止怪物自疗", "防止怪物自療", "PMH"),
    118: ("冰冻减半", "冰凍減半", "HFD"),
    119: ("+{v}%准确率", "+{v}%準確率", "+{v}% AR"),
    121: ("对恶魔+{v}%伤", "對惡魔+{v}%傷", "+{v}% Demon"),
    122: ("对不死+{v}%伤", "對不死+{v}%傷", "+{v}% Undead"),
    127: ("+{v}全技能", "+{v}全技能", "+{v} Skills"),
    134: ("冻结目标", "凍結目標", "Freezes"),
    135: ("{v}%撕开伤口", "{v}%撕開傷口", "{v}% OW"),
    136: ("{v}%压碎打击", "{v}%壓碎打擊", "{v}% CB"),
    138: ("击杀+{v}蓝", "擊殺+{v}藍", "+{v} MAEK"),
    141: ("{v}%致命攻击", "{v}%致命攻擊", "{v}% DS"),
    150: ("减速{v}%", "減速{v}%", "Slow {v}%"),
    152: ("无法破坏", "無法破壞", "Indestructible"),
    153: ("无法冰冻", "無法冰凍", "CBF"),
    154: ("耐力消耗-{v}%", "耐力消耗-{v}%", "Slow Stam -{v}%"),
    156: ("+{v}%穿刺", "+{v}%穿刺", "+{v}% Pierce"),
    157: ("Lv{v}魔法箭", "Lv{v}魔法箭", "L{v} Magic Arrow"),
    158: ("Lv{v}爆裂箭", "Lv{v}爆裂箭", "L{v} Exploding Arrow"),
    159: ("+{v}最小投掷伤", "+{v}最小投擲傷", "+{v} Throw Min"),
    160: ("+{v}最大投掷伤", "+{v}最大投擲傷", "+{v} Throw Max"),
    194: ("{v}孔", "{v}孔", "{v}os"),
    252: ("自动修耐久", "自動修耐久", "Self-Repair"),
    253: ("自动回数量", "自動回數量", "Replenish Qty"),
}


def _lang_idx(lang: str) -> int:
    if lang == "zh-TW":
        return 1
    if lang == "en":
        return 2
    return 0


def _pick_i18n(triple: tuple[str, str, str], lang: str) -> str:
    return triple[_lang_idx(lang)]


def _stat_map(stats: list[DecodedStat]) -> dict[tuple[int, int], int]:
    return {(s.stat_id, s.layer): s.value for s in stats}


def _compute_item_combat_tag(item: DecodedItem, lang: str) -> str:
    """Compute final white/modified Defense (`防 764`) or 2H Weapon Damage (`伤 55-286`)."""
    base_m = _stat_map(item.base_stats)
    affix_m = _stat_map(item.affix_stats)
    full_m = _stat_map(item.full_stats)
    merged_m = _stat_map(item.stats)

    # 1. Check 2H or 1H weapon damage
    min_2h = full_m.get((23, 0))
    max_2h = full_m.get((24, 0))
    if min_2h is None or max_2h is None:
        b_min = base_m.get((23, 0), base_m.get((21, 0), 0))
        b_max = base_m.get((24, 0), base_m.get((22, 0), 0))
        if b_max > 0:
            ed_max = affix_m.get((17, 0), merged_m.get((17, 0), 0))
            ed_min = affix_m.get((18, 0), ed_max)
            add_min = affix_m.get((23, 0), 0) + affix_m.get((21, 0), 0)
            add_max = affix_m.get((24, 0), 0) + affix_m.get((22, 0), 0)
            min_2h = int(b_min * (100 + ed_min) // 100) + add_min
            max_2h = int(b_max * (100 + ed_max) // 100) + add_max

    if min_2h is not None and max_2h is not None and max_2h > 0:
        prefix = ("伤 ", "傷 ", "Dmg ")[_lang_idx(lang)]
        return f"{prefix}{min_2h}-{max_2h}"

    # 2. Check Armor Defense
    fin_def = full_m.get((31, 0))
    if fin_def is None:
        b_def = base_m.get((31, 0), merged_m.get((31, 0), 0))
        if b_def > 0:
            ed_def = affix_m.get((16, 0), merged_m.get((16, 0), 0))
            fin_def = int(b_def * (100 + ed_def) // 100)
    if fin_def and fin_def > 0:
        prefix = ("防 ", "防 ", "Def ")[_lang_idx(lang)]
        return f"{prefix}{fin_def}"

    return ""


def _format_item_affixes(item: DecodedItem, lang: str) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """Return `(list_of_(text, tier_style), summary_metrics)` for one Valkyrie item.

    `tier_style` is `'mega'` (Amplify/Decrepify/Cruel), `'good'` (highlight), or `'normal'`.
    """
    li = _lang_idx(lang)
    source_stats = item.affix_stats if item.affix_stats else item.stats
    has_distinct_affixes = bool(item.affix_stats)
    base_m = _stat_map(item.base_stats)

    by_id: dict[int, list[tuple[int, int]]] = {}
    for st in source_stats:
        # Skip white base-only & hidden engine-internal non-tooltip stats:
        # 31=base_def, 67=armor_vel, 68=wpn_ias, 70=qty, 71=value, 72/73/75=dur,
        # 172=alignment (server-only faction flag, blank descstrpos), 326=poison_count
        if st.stat_id in {31, 67, 68, 70, 71, 72, 73, 75, 172, 326}:
            continue
        if not has_distinct_affixes and st.stat_id in {21, 22, 23, 24}:
            if base_m.get((st.stat_id, st.layer)) == st.value:
                continue
        by_id.setdefault(st.stat_id, []).append((st.layer, st.value))

    chips: list[tuple[str, str]] = []
    metrics: dict[str, int] = {
        "fres": 0,
        "lres": 0,
        "cres": 0,
        "pres": 0,
        "frw": 0,
        "ias": 0,
        "mf": 0,
        "dr": 0,
        "weapon_ed": 0,
        "amp_or_decrep": 0,
        "frost_nova": 0,
    }

    # 1. Weapon Enhanced Damage (pair 17 & 18)
    ed_val = 0
    if 17 in by_id or 18 in by_id:
        v17 = by_id.pop(17, [(0, 0)])[0][1]
        v18 = by_id.pop(18, [(0, v17)])[0][1]
        ed_val = max(v17, v18)
        if item.body_loc in (4, 5):
            metrics["weapon_ed"] = ed_val
        lbl = (f"+{ed_val}%增伤", f"+{ed_val}%增傷", f"+{ed_val}% ED")[li]
        tier = "mega" if ed_val >= 180 else ("good" if ed_val >= 100 else "normal")
        chips.append((lbl, tier))

    # 2. CTC Procs (195..201) — Put right at the front so procs shine!
    for ctc_id in (198, 195, 201, 196, 197, 199):
        for layer, chance in by_id.pop(ctc_id, []):
            if layer <= 0:
                continue
            slvl = layer & 0x3F
            skill_id = layer >> 6
            sk_name = _pick_i18n(
                CTC_SKILLS_I18N.get(skill_id, (f"技能#{skill_id}", f"技能#{skill_id}", f"Skill#{skill_id}")),
                lang,
            )
            trig_prefix = {
                198: ("击中", "擊中", "Strike"),
                195: ("攻击", "攻擊", "Atk"),
                201: ("受击", "受擊", "Struck"),
                196: ("击杀", "擊殺", "Kill"),
                197: ("阵亡", "陣亡", "Death"),
                199: ("升级", "升級", "LvlUp"),
            }.get(ctc_id, ("触发", "觸發", "CTC"))[li]

            if lang == "en":
                txt = f"{chance}% L{slvl} {sk_name} ({trig_prefix})"
            else:
                txt = f"{trig_prefix}{chance}%Lv{slvl}{sk_name}"

            if skill_id in (66, 87):
                metrics["amp_or_decrep"] = 1
                chips.insert(0, (txt, "mega"))
            elif skill_id in (44, 42, 82, 91):
                if skill_id == 44:
                    metrics["frost_nova"] = 1
                chips.insert(0, (txt, "good"))
            else:
                chips.append((txt, "normal"))

    # 3. Per-Level Fool's / MaxDmg / AR / Def / Life (214..225) — Real combat stats on Valkyrie!
    for per_id, per_names in (
        (225, ("愚人词缀(最大伤+准确率/级)", "愚人詞綴(最大傷+準確率/級)", "Fool's Mod (Max+AR/lvl)")),
        (218, ("最大伤/级", "最大傷/級", "+Max/lvl")),
        (224, ("准确率/级", "準確率/級", "+AR/lvl")),
        (214, ("防御/级", "防禦/級", "+Def/lvl")),
        (216, ("生命/级", "生命/級", "+Life/lvl")),
    ):
        for _, val in by_id.pop(per_id, []):
            tier = "mega" if per_id in (225, 224, 218) else "good"
            chips.append((_pick_i18n(per_names, lang), tier))

    # 3b. Class Skills (83) & Skill Tabs (188):
    # Valkyrie is a `UNIT_MONSTER` using Normal Attack only (no Jab, no spells, no PlayerClass struct),
    # so `+2 Barbarian`, `+2 Warlock`, `+2 Jav/Spear`, etc. are hilarious 0-effect cosmetic rolls -> `useless`!
    for layer, val in by_id.pop(83, []):
        cls_txt = _pick_i18n(CLASS_NAMES_I18N.get(layer, (f"职业#{layer}", f"職業#{layer}", f"Class#{layer}")), lang)
        chips.append((f"+{val}{cls_txt}" if lang != "en" else f"+{val} {cls_txt}", "useless"))

    for layer, val in by_id.pop(188, []):
        cls_id, tab_idx = layer // 8, layer % 8
        tab_triple = SKILL_TAB_NAMES_I18N.get((cls_id, tab_idx))
        if tab_triple is not None:
            tab_txt = _pick_i18n(tab_triple, lang)
        else:
            cls_txt = _pick_i18n(CLASS_NAMES_I18N.get(cls_id, (f"职业{cls_id}", f"職業{cls_id}", f"Cls{cls_id}")), lang)
            tab_txt = f"{cls_txt}系#{tab_idx}" if lang != "en" else f"{cls_txt} Tab#{tab_idx}"
        chips.append((f"+{val}{tab_txt}" if lang != "en" else f"+{val} {tab_txt}", "useless"))

    # 4. Resistances (combine into All Res if 39==41==43==45 > 0)
    fr = by_id.get(39, [(0, 0)])[0][1] if 39 in by_id else 0
    lr = by_id.get(41, [(0, 0)])[0][1] if 41 in by_id else 0
    cr = by_id.get(43, [(0, 0)])[0][1] if 43 in by_id else 0
    pr = by_id.get(45, [(0, 0)])[0][1] if 45 in by_id else 0
    metrics["fres"] += fr
    metrics["lres"] += lr
    metrics["cres"] += cr
    metrics["pres"] += pr

    if fr > 0 and fr == lr == cr == pr:
        for r_id in (39, 41, 43, 45):
            by_id.pop(r_id, None)
        all_lbl = (f"全抗+{fr}%", f"全抗+{fr}%", f"AllRes +{fr}%")[li]
        chips.append((all_lbl, "mega" if fr >= 18 else "good"))

    # 5. Paired Elemental Damage Ranges (Fire 48/49, Light 50/51, Magic 52/53, Cold 54/55)
    for lo_id, hi_id, elem_names in (
        (48, 49, ("火伤", "火傷", "Fire")),
        (50, 51, ("电伤", "電傷", "Light")),
        (52, 53, ("魔伤", "魔傷", "Magic")),
        (54, 55, ("冰伤", "冰傷", "Cold")),
    ):
        if lo_id in by_id or hi_id in by_id:
            v_lo = by_id.pop(lo_id, [(0, 0)])[0][1]
            v_hi = by_id.pop(hi_id, [(0, v_lo)])[0][1]
            by_id.pop(56, None)  # cold length frames
            enm = elem_names[li]
            txt = f"+{v_lo}-{v_hi}{enm}" if lang != "en" else f"+{v_lo}-{v_hi} {enm}"
            chips.append((txt, "good" if v_hi >= 120 else "normal"))

    # 6. Poison Damage Conversion (57 min/frame, 58 max/frame, 59 frames -> real tooltip damage over seconds!)
    if 57 in by_id or 58 in by_id:
        p_min = by_id.pop(57, [(0, 0)])[0][1]
        p_max = by_id.pop(58, [(0, p_min)])[0][1]
        p_len = by_id.pop(59, [(0, 25)])[0][1]
        avg_rate = (p_min + p_max) / 2.0
        total_psn = max(1, int(round(avg_rate * max(1, p_len) / 256.0)))
        secs = max(1, int(round(max(1, p_len) / 25.0)))
        txt = (f"+{total_psn}毒伤/{secs}s", f"+{total_psn}毒傷/{secs}s", f"+{total_psn} Psn/{secs}s")[li]
        chips.append((txt, "normal"))
    else:
        by_id.pop(59, None)

    # 7. Deduplicate simultaneous 1H / 2H / Throw flat min/max damage on jewelry & weapons (21/23/159 & 22/24/160)
    if 21 in by_id or 23 in by_id:
        min_ref = by_id[21][0][1] if 21 in by_id else by_id[23][0][1]
        if 21 in by_id and 23 in by_id and by_id[21][0][1] == by_id[23][0][1]:
            by_id.pop(23, None)
        if 159 in by_id and by_id[159][0][1] == min_ref:
            by_id.pop(159, None)
    if 22 in by_id or 24 in by_id:
        max_ref = by_id[22][0][1] if 22 in by_id else by_id[24][0][1]
        if 22 in by_id and 24 in by_id and by_id[22][0][1] == by_id[24][0][1]:
            by_id.pop(24, None)
        if 160 in by_id and by_id[160][0][1] == max_ref:
            by_id.pop(160, None)

    # 7b. Charged Skills (204): Valkyrie AI never casts item charges -> dimmed `useless` tier!
    for layer, raw_val in by_id.pop(204, []):
        if layer <= 0:
            continue
        slvl = layer & 0x3F
        sk_id = layer >> 6
        cur_c = raw_val & 0xFF
        max_c = (raw_val >> 8) & 0xFF
        if sk_id in CTC_SKILLS_I18N:
            sk_name = _pick_i18n(CTC_SKILLS_I18N[sk_id], lang)
        elif sk_id >= 360:
            sk_name = (f"术士技#{sk_id}", f"術士技#{sk_id}", f"Warlock#{sk_id}")[li]
        else:
            sk_name = (f"技能#{sk_id}", f"技能#{sk_id}", f"Skill#{sk_id}")[li]
        c_str = f"{cur_c}/{max_c}" if max_c > 0 else str(cur_c)
        if lang == "en":
            chips.append((f"L{slvl} {sk_name} ({c_str}chg)", "useless"))
        else:
            chg_word = "聚气" if lang == "zh-CN" else "聚氣"
            chips.append((f"Lv{slvl}{sk_name}({c_str}{chg_word})", "useless"))

    # 0-effect stats on Valkyrie (no mana pool, no spells, no stamina bar, no item durability loss)
    useless_valk_stats = {1, 9, 11, 27, 28, 62, 79, 89, 105, 114, 138, 152, 154, 252, 253}

    # 8. Remaining simple stats
    for stat_id in sorted(by_id.keys()):
        for layer, raw_val in by_id[stat_id]:
            val = (raw_val >> 8) if stat_id in {6, 7, 8, 9, 10, 11} else raw_val
            if stat_id == 96:
                metrics["frw"] += val
            elif stat_id == 93:
                metrics["ias"] += val
            elif stat_id == 80:
                metrics["mf"] += val
            elif stat_id == 34:
                metrics["dr"] += val

            tpl_triple = SIMPLE_AFFIX_LABELS.get(stat_id)
            if tpl_triple is not None:
                txt = _pick_i18n(tpl_triple, lang).format(v=val)
            else:
                txt = f"Stat#{stat_id}:{val}" if layer == 0 else f"Stat#{stat_id}[{layer}]:{val}"

            tier = "normal"
            if stat_id in useless_valk_stats:
                tier = "useless"
            elif stat_id == 93 and val >= 20:
                # +20% IAS jumps War Pike normal attack from 22f -> 18f (+16.7% attack frequency!)
                tier = "mega"
            elif stat_id == 93 and val >= 9:
                # +9% IAS hits first War Pike breakpoint (22f -> 20f)
                tier = "good"
            elif stat_id in {60, 127, 153}:
                # Life Leech, +All Skills (boosts inherited CS/D/A/E), Cannot Be Frozen
                tier = "good"
            elif (stat_id == 96 and val >= 20) or (stat_id == 99 and val >= 17):
                tier = "good"
            elif stat_id in {39, 41, 43, 45} and val >= 25:
                tier = "good"
            elif (stat_id == 7 and val >= 25) or (stat_id == 34 and val >= 10):
                tier = "good"
            elif stat_id == 80 and val >= 18:
                tier = "good"
            elif stat_id in {135, 136, 141} and val >= 10:
                tier = "good"
            chips.append((txt, tier))

    return chips, metrics


def format_valkyrie_gossip_card(snap: ValkyrieSnapshot, lang: str = "zh-CN") -> ValkyrieGossipView:
    """Render a `ValkyrieSnapshot` into a tri-language local Diablo II overlay card."""
    li = _lang_idx(lang)
    hp_cur = snap.hp or 0
    hp_max = snap.max_hp or hp_cur
    hp_display = f"{hp_cur} / {hp_max}" if hp_cur > 0 else "N/A"

    title = (
        f"女武神 (Valkyrie)  ·  ❤️ {hp_display}",
        f"女武神 (Valkyrie)  ·  ❤️ {hp_display}",
        f"Valkyrie  ·  ❤️ {hp_display}",
    )[li]

    sorted_items = sorted(
        snap.items,
        key=lambda it: (SLOT_SORT_ORDER.get(it.body_loc, 99), it.unit_id),
    )

    totals = {
        "fres": 0,
        "lres": 0,
        "cres": 0,
        "pres": 0,
        "frw": 0,
        "ias": 0,
        "mf": 0,
        "dr": 0,
        "weapon_ed": 0,
        "amp_or_decrep": 0,
        "frost_nova": 0,
    }

    rows_html: list[str] = []
    has_jackpot = False

    for it in sorted_items:
        slot_name = SLOT_LABELS.get(lang, SLOT_LABELS["zh-CN"]).get(it.body_loc, f"Slot#{it.body_loc}")
        base_triple = ITEM_BASE_NAMES.get(
            it.txt_file_no,
            (f"底材#{it.txt_file_no}", f"底材#{it.txt_file_no}", f"Base#{it.txt_file_no}"),
        )
        base_name = _pick_i18n(base_triple, lang)
        q_color = QUALITY_HEX.get(it.quality, "#E8E2D5")
        q_tag = QUALITY_SHORT.get(lang, QUALITY_SHORT["zh-CN"]).get(it.quality, "")
        combat_tag = _compute_item_combat_tag(it, lang)

        chips, m = _format_item_affixes(it, lang)
        for k, v in m.items():
            totals[k] += v

        chip_spans: list[str] = []
        for c_text, c_tier in chips:
            esc = html.escape(c_text)
            if c_tier == "mega":
                has_jackpot = True
                chip_spans.append(
                    f'<span style="color:#FFE066; background-color:rgba(210,140,20,55); '
                    f'border:1px solid #F5B841; border-radius:3px; padding:0px 4px; font-weight:700;">★ {esc}</span>'
                )
            elif c_tier == "good":
                chip_spans.append(
                    f'<span style="color:#7EE8FA; font-weight:600;">★ {esc}</span>'
                )
            elif c_tier == "useless":
                chip_spans.append(f'<span style="color:#7A7267;">{esc}</span>')
            else:
                chip_spans.append(f'<span style="color:#D8D0C2;">{esc}</span>')

        if not chip_spans:
            no_affix = ("(白板无词缀)", "(白板無詞綴)", "(No affixes)")[li]
            chip_spans.append(f'<span style="color:#8E8578;">{no_affix}</span>')

        combat_html = (
            f' <span style="color:#ABA192; font-size:11.5px;">({html.escape(combat_tag)})</span>'
            if combat_tag
            else ""
        )
        q_prefix = f"[{html.escape(q_tag)}]" if q_tag else ""

        affix_join = ' <span style="color:#6E6559;">·</span> '.join(chip_spans)
        rows_html.append(
            f'<div style="margin-bottom:5px; line-height:1.38;">'
            f'<span style="color:#A89B87; font-weight:600;">[{html.escape(slot_name)}]</span> '
            f'<span style="color:{q_color}; font-weight:700;">{q_prefix}{html.escape(base_name)}</span>'
            f"{combat_html}<br/>"
            f'<span style="padding-left:6px;">{affix_join}</span>'
            f"</div>"
        )

    # Build aggregated gear stat bar + witty local veteran verdict
    stat_bits: list[str] = []
    if totals["lres"]:
        stat_bits.append((f"⚡电+{totals['lres']}%", f"⚡電+{totals['lres']}%", f"⚡LR+{totals['lres']}%")[li])
    if totals["fres"]:
        stat_bits.append((f"🔥火+{totals['fres']}%", f"🔥火+{totals['fres']}%", f"🔥FR+{totals['fres']}%")[li])
    if totals["cres"]:
        stat_bits.append((f"❄️冰+{totals['cres']}%", f"❄️冰+{totals['cres']}%", f"❄️CR+{totals['cres']}%")[li])
    if totals["pres"]:
        stat_bits.append((f"🧪毒+{totals['pres']}%", f"🧪毒+{totals['pres']}%", f"🧪PR+{totals['pres']}%")[li])
    if totals["ias"]:
        stat_bits.append((f"⚔️攻速+{totals['ias']}%", f"⚔️攻速+{totals['ias']}%", f"⚔️IAS+{totals['ias']}%")[li])
    if totals["frw"]:
        stat_bits.append((f"🏃高跑+{totals['frw']}%", f"🏃高跑+{totals['frw']}%", f"🏃FRW+{totals['frw']}%")[li])
    if totals["mf"]:
        stat_bits.append(f"🍀MF+{totals['mf']}%")
    if totals["dr"]:
        stat_bits.append((f"🛡️物减{totals['dr']}", f"🛡️物減{totals['dr']}", f"🛡️DR {totals['dr']}")[li])

    w_ed = totals["weapon_ed"]
    if totals["amp_or_decrep"]:
        verdict_tag = (
            "🔥 破免诅咒神武大姐头！千万别手贱重招！",
            "🔥 破免詛咒神武大姊頭！千萬別手滑重招！",
            "🔥 GG Curse Proc Valkyrie! Do NOT resummon!",
        )[li]
        has_jackpot = True
    elif w_ed >= 200:
        verdict_tag = (
            f"⚔️ 残忍级重武大姐（+{w_ed}% ED），能抗又能戳！",
            f"⚔️ 殘忍級重武大姊（+{w_ed}% ED），能抗又能戳！",
            f"⚔️ Cruel-tier Spear (+{w_ed}% ED)—hits like a truck!",
        )[li]
        has_jackpot = True
    elif totals["frost_nova"] and w_ed < 110:
        verdict_tag = (
            f"❄️ 冰环控场铁桶桩（武器+{w_ed}% ED 偏刮痧）",
            f"❄️ 冰環控場鐵桶樁（武器+{w_ed}% ED 偏刮痧）",
            f"❄️ Frost Nova crowd-control tank (Weapon +{w_ed}% ED tickles)",
        )[li]
    elif w_ed < 100:
        verdict_tag = (
            f"🛡️ 铁桶抗揍桩子，武器仅 +{w_ed}% ED 纯靠眼神输出",
            f"🛡️ 鐵桶抗揍樁子，武器僅 +{w_ed}% ED 純靠眼神輸出",
            f"🛡️ Meatshield tank—weapon only rolled +{w_ed}% ED",
        )[li]
    else:
        verdict_tag = (
            f"⚖️ 攻守均衡打工姐（武器 +{w_ed}% ED）",
            f"⚖️ 攻守均衡打工姊（武器 +{w_ed}% ED）",
            f"⚖️ Balanced bruiser Valkyrie (Weapon +{w_ed}% ED)",
        )[li]

    one_liner = f"{verdict_tag}  |  {' · '.join(stat_bits)}" if stat_bits else verdict_tag
    return ValkyrieGossipView(
        title=title,
        one_liner=one_liner,
        html_body="".join(rows_html),
        has_jackpot=has_jackpot,
    )
