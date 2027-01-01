"""Pure-local tri-language (`zh-CN`, `zh-TW`, `en`) Warlock Bound Demon overlay formatter.

Zero API calls, zero latency: turns a read-only `BoundDemonSnapshot` from offline `Server pGame`
into a compact, high-contrast Diablo II HTML card exposing the bound demon's true species, monster
level (`mlvl`), effective HP (with 3.2+ cap callout), defense/block, 6-way NET resistances (stripping
temporary `Tainted Resist Fire` aura inflation!), hidden `MonUMod` affixes, and exact Aura skill level.
"""

from __future__ import annotations

from dataclasses import dataclass
import html

from src.d2r_monster_dict import (
    AURA_SKILL_INFO,
    BIND_DEMON_GRANTED_UMODS,
    MONSTER_SPECIES_I18N,
    MONUMOD_INFO,
    STATE_AMPLIFY_DAMAGE,
    STATE_CONVICTED,
    STATE_DECREPIFY,
    STATE_LOWER_RESIST,
    SUPERUNIQUE_NAMES_I18N,
)
from src.memory_probe import BoundDemonAuraInfo, BoundDemonSnapshot


@dataclass(frozen=True, slots=True)
class BoundDemonGossipView:
    """Rendered local Warlock Bound Demon overlay payload ready for `ClownRadarOverlay`."""

    title: str
    one_liner: str
    html_body: str
    has_jackpot: bool = False


def _lang_idx(lang: str) -> int:
    if lang == "zh-TW":
        return 1
    if lang == "en":
        return 2
    return 0


def _dm_formula(slvl: int, val_min: int, val_max: int) -> int:
    """Blizzard D2 diminishing-returns `dm` curve: `((110*slvl)*(max-min))/(100*(slvl+6)) + min`."""
    if slvl <= 0:
        return 0
    return int(((110 * slvl) * (val_max - val_min)) // (100 * (slvl + 6)) + val_min)


def _format_aura_effect_subline(aura: BoundDemonAuraInfo, lang: str) -> str:
    """Format live buff stats (or exact `skills.txt` enemy-debuff curve when in town) for `aura`."""
    li = _lang_idx(lang)
    st = aura.live_effect_stats
    bits: list[str] = []

    replaced_note = ""
    if aura.replaced_from_skill_id > 0:
        old_info = AURA_SKILL_INFO.get(aura.replaced_from_skill_id)
        cur_info = AURA_SKILL_INFO.get(aura.skill_id)
        if old_info is not None and cur_info is not None:
            old_nm = old_info[li]
            cur_nm = cur_info[li]
            old_lv = f" Lv.{aura.replaced_from_level}" if aura.replaced_from_level > 0 else ""
            replaced_note = (
                f" (野生{old_nm}{old_lv} → 3.2+绑定转{cur_nm})",
                f" (野生{old_nm}{old_lv} → 3.2+綁定轉{cur_nm})",
                f" (wild {old_nm}{old_lv} → 3.2+ {cur_nm})",
            )[li]

    if 68 in st and st[68] != 0:
        bits.append((f"+{st[68]}% 攻速", f"+{st[68]}% 攻速", f"+{st[68]}% IAS")[li])
    if 67 in st and st[67] != 0:
        bits.append((f"+{st[67]}% 高跑", f"+{st[67]}% 高跑", f"+{st[67]}% FRW")[li])
    if 25 in st and st[25] != 0:
        bits.append((f"+{st[25]}% 增伤", f"+{st[25]}% 增傷", f"+{st[25]}% ED")[li])
    if 119 in st and st[119] != 0:
        bits.append((f"+{st[119]}% 准确率", f"+{st[119]}% 準確率", f"+{st[119]}% AR")[li])
    if 164 in st and st[164] > 0:
        bits.append((f"{st[164]}% 防打断", f"{st[164]}% 防中斷", f"{st[164]}% Uninterruptible")[li])
    if 162 in st and st[162] > 0:
        bits.append((f"+{st[162]}% 耐力上限", f"+{st[162]}% 精力上限", f"+{st[162]}% Max Stamina")[li])
    if 16 in st and st[16] > 0:
        bits.append((f"+{st[16]}% 防御", f"+{st[16]}% 防禦", f"+{st[16]}% Defense")[li])
    if 131 in st and st[131] > 0:
        bits.append((f"反伤 {st[131]}%", f"反傷 {st[131]}%", f"{st[131]}% Thorns")[li])

    if bits:
        prefix = ("当前光环实效: ", "目前靈氣實效: ", "Active Bonus: ")[li]
        return prefix + " · ".join(bits) + replaced_note

    # Fallback curve descriptions for offensive enemy-debuff auras (or out-of-range / town state)
    slvl = aura.skill_level
    if slvl <= 0:
        return replaced_note.strip()

    base_desc = ""
    if aura.skill_id in (114, 365):
        # Holy Freeze / MonHolyFreeze (`skills.txt` Param3=25, Param4=60)
        slow_pct = _dm_formula(slvl, 25, 60)
        base_desc = (
            f"光环控场效果: 全场敌军减速 -{slow_pct}%",
            f"靈氣控場效果: 全場敵軍減速 -{slow_pct}%",
            f"Aura Effect: Slows nearby enemies by -{slow_pct}%",
        )[li]
    elif aura.skill_id == 123:
        # Conviction (`skills.txt`: -30 - 5*(slvl-1) enemy res capped at -150%)
        res_pen = min(150, 30 + 5 * (slvl - 1))
        def_pen = _dm_formula(slvl, 40, 95)
        base_desc = (
            f"光环破抗效果: 敌方火/电/冰抗 -{res_pen}% · 防御 -{def_pen}%",
            f"靈氣破抗效果: 敵方火/電/冰抗 -{res_pen}% · 防禦 -{def_pen}%",
            f"Aura Effect: Enemy F/L/C Res -{res_pen}% · Defense -{def_pen}%",
        )[li]
    elif aura.skill_id == 122:
        ias = _dm_formula(slvl, 10, 40)
        self_ed = 50 + 17 * (slvl - 1)
        ally_ed = self_ed // 2
        ar = 40 + 5 * (slvl - 1)
        base_desc = (
            f"光环面板效果: +{ias}% 攻速 · 自身+{self_ed}%/友军+{ally_ed}% 增伤 · +{ar}% 准确率",
            f"靈氣面板效果: +{ias}% 攻速 · 自身+{self_ed}%/友軍+{ally_ed}% 增傷 · +{ar}% 準確率",
            f"Aura Effect: +{ias}% IAS · +{self_ed}% Self / +{ally_ed}% Party ED · +{ar}% AR",
        )[li]
    elif aura.skill_id == 113:
        ed = 60 + 15 * (slvl - 1)
        base_desc = (
            f"光环面板效果: +{ed}% 增伤 · 20% 攻击不被打断",
            f"靈氣面板效果: +{ed}% 增傷 · 20% 攻擊不被中斷",
            f"Aura Effect: +{ed}% ED · 20% Uninterruptible Attack",
        )[li]
    elif aura.skill_id == 115:
        frw = _dm_formula(slvl, 7, 50)
        stam = 50 + 25 * (slvl - 1)
        base_desc = (
            f"光环面板效果: +{frw}% 高跑 · +{stam}% 耐力上限与恢复",
            f"靈氣面板效果: +{frw}% 高跑 · +{stam}% 精力上限與恢復",
            f"Aura Effect: +{frw}% FRW · +{stam}% Max Stamina & Regen",
        )[li]
    elif aura.skill_id in (103, 428):
        th = 250 + 40 * (slvl - 1)
        base_desc = (
            f"光环面板效果: 近战受击反伤 {th}%",
            f"靈氣面板效果: 近戰受擊反傷 {th}%",
            f"Aura Effect: {th}% Damage Returned",
        )[li]
    elif aura.skill_id == 98:
        ed = 40 + 10 * (slvl - 1)
        base_desc = (
            f"光环面板效果: 全队 +{ed}% 物理增伤",
            f"靈氣面板效果: 全隊 +{ed}% 物理增傷",
            f"Aura Effect: +{ed}% Party Physical Damage",
        )[li]
    elif aura.skill_id == 108:
        ar = 75 + 15 * (slvl - 1)
        base_desc = (
            f"光环面板效果: 全队 +{ar}% 攻击准确率",
            f"靈氣面板效果: 全隊 +{ar}% 攻擊準確率",
            f"Aura Effect: +{ar}% Party Attack Rating",
        )[li]

    if base_desc:
        return base_desc + replaced_note
    return replaced_note.strip()


def _format_res_cell(
    label: str,
    icon: str,
    label_color: str,
    val: int,
    immune_word: str,
) -> str:
    """Format one resistance cell with automatic `>= 100%` IMMUNE badge & `< 0%` vulnerability tint."""
    if val >= 100:
        val_html = (
            f'<span style="color:#FFE066; font-weight:800;">{val}%</span> '
            f'<span style="color:#1A1408; background-color:#F5C451; border-radius:3px; '
            f'padding:0px 3px; font-size:10.5px; font-weight:800;">{html.escape(immune_word)}</span>'
        )
    elif val < 0:
        val_html = f'<span style="color:#FF6B63; font-weight:700;">{val}%</span>'
    elif val >= 75:
        val_html = f'<span style="color:#72F29C; font-weight:700;">{val}%</span>'
    else:
        val_html = f'<span style="color:#EAE2D3; font-weight:600;">{val}%</span>'

    return (
        f'<span style="color:{label_color}; font-weight:700;">{icon}{html.escape(label)}</span> {val_html}'
    )


def format_bound_demon_gossip_card(
    snap: BoundDemonSnapshot,
    lang: str = "zh-CN",
) -> BoundDemonGossipView:
    """Render a `BoundDemonSnapshot` into a tri-language Diablo II dark-gold HTML card."""
    li = _lang_idx(lang)

    sp_triple = MONSTER_SPECIES_I18N.get(
        snap.txt_file_no,
        (f"恶魔#{snap.txt_file_no}", f"惡魔#{snap.txt_file_no}", f"Demon#{snap.txt_file_no}"),
    )
    sp_local = sp_triple[li]
    sp_en = sp_triple[2]

    if snap.superunique_id is not None and snap.superunique_id in SUPERUNIQUE_NAMES_I18N:
        su_local = SUPERUNIQUE_NAMES_I18N[snap.superunique_id][li]
        name_part = f"★ {su_local} [{sp_local}]"
    elif lang == "en" or sp_local == sp_en:
        name_part = sp_local
    else:
        name_part = f"{sp_local} ({sp_en})"

    if snap.level > 0:
        tz_prefix = "🔥TZ " if snap.level >= 90 else ""
        title = f"{name_part}  ·  {tz_prefix}Lv.{snap.level}"
    else:
        title = name_part

    # --- Section 1: Vitals, Defense, Block & Bonus ED ---
    hp_cur = snap.hp if snap.hp is not None else 0
    hp_max = snap.max_hp if snap.max_hp is not None else hp_cur
    hp_str = f"{hp_cur:,} / {hp_max:,}" if hp_max > 0 else "N/A"
    cap_tag = ""
    if hp_max >= 13200:
        cap_word = ("3.2+封顶", "3.2+封頂", "3.2+ Cap")[li]
        cap_tag = (
            f' <span style="color:#F5C451; font-size:11px;">({html.escape(cap_word)})</span>'
        )

    if snap.block_source == "dynamic":
        blk_str = f"{snap.block_pct}%"
    elif snap.block_source == "shield":
        blk_note = ("持盾生效", "持盾生效", "Shield")[li]
        blk_str = f"{snap.block_pct}% ({blk_note})"
    elif snap.block_source == "innate":
        blk_note = ("原生格挡", "原生格擋", "Innate")[li]
        blk_str = f"{snap.block_pct}% ({blk_note})"
    elif snap.block_source == "no_shield":
        blk_note = (
            f"无盾个体/持盾种{snap.static_shield_block_pct}%",
            f"無盾個體/持盾種{snap.static_shield_block_pct}%",
            f"Unshielded / {snap.static_shield_block_pct}% w/ Shield",
        )[li]
        blk_str = f"0% ({blk_note})"
    else:
        blk_str = "0%"

    lbl_hp = ("生命", "生命", "Life")[li]
    lbl_def = ("防御", "防禦", "Def")[li]
    lbl_blk = ("格挡", "格擋", "Block")[li]
    lbl_ed = ("额外ED", "額外ED", "Bonus ED")[li]

    ed_sign = "+" if snap.damage_percent >= 0 else ""

    # Format single-swing physical + heavy A2 + flat Grief-style bonus + Crushing Blow / Elemental Enchants!
    dmg_block_html = ""
    if snap.phys_a1_max > 0:
        lbl_atk = ("单次普攻", "單次普攻", "Melee Hit")[li]
        phys_word = ("物理", "物理", "Phys")[li]
        a1_str = f"{snap.phys_a1_min:,} - {snap.phys_a1_max:,} {phys_word}"
        a2_html = ""
        if snap.phys_a2_max > 0 and (snap.phys_a2_min, snap.phys_a2_max) != (snap.phys_a1_min, snap.phys_a1_max):
            if snap.smite_stun_frames > 0:
                stun_sec = snap.smite_stun_frames / 25.0
                a2_txt = (
                    f"盾击重锤 {snap.phys_a2_min:,} - {snap.phys_a2_max:,} · {stun_sec:.1f}s眩晕",
                    f"盾擊重錘 {snap.phys_a2_min:,} - {snap.phys_a2_max:,} · {stun_sec:.1f}s眩暈",
                    f"Smite {snap.phys_a2_min:,} - {snap.phys_a2_max:,} · {stun_sec:.1f}s Stun",
                )[li]
            else:
                a2_lbl = ("重击", "重擊", "Heavy")[li]
                a2_txt = f"{a2_lbl} {snap.phys_a2_min:,} - {snap.phys_a2_max:,}"
            a2_html = (
                f' <span style="color:#E5C278; font-size:12px;">'
                f"({html.escape(a2_txt)})</span>"
            )

        # Sub-line 1: Formula breakdown (`基础 90-140 + 束缚点伤 +900 × (+694% ED) · 命中 8,149 · 💥25%粉碎 · 5%暴击`)
        formula_bits: list[str] = []
        base_lbl = ("基础", "基礎", "Base")[li]
        if snap.flat_normal_damage > 0:
            flat_lbl = ("束缚点伤", "束縛點傷", "Bind Flat")[li]
            formula_bits.append(
                f"{base_lbl} {snap.base_a1_min}-{snap.base_a1_max} + {flat_lbl} +{snap.flat_normal_damage}"
            )
        else:
            formula_bits.append(f"{base_lbl} {snap.base_a1_min}-{snap.base_a1_max}")

        if snap.damage_percent != 0:
            if 0 < snap.own_damage_percent < snap.damage_percent:
                aura_ed = snap.damage_percent - snap.own_damage_percent
                ed_detail = (
                    f"× ({ed_sign}{snap.damage_percent}% ED: 自身{snap.own_damage_percent}%+光环{aura_ed}%)",
                    f"× ({ed_sign}{snap.damage_percent}% ED: 自身{snap.own_damage_percent}%+靈氣{aura_ed}%)",
                    f"× ({ed_sign}{snap.damage_percent}% ED: {snap.own_damage_percent}% Self+{aura_ed}% Aura)",
                )[li]
                formula_bits.append(ed_detail)
            else:
                formula_bits.append(f"× ({ed_sign}{snap.damage_percent}% ED)")

        if snap.attack_rating > 0:
            ar_lbl = ("命中", "命中", "AR")[li]
            formula_bits.append(f"{ar_lbl} {snap.attack_rating:,}")

        extra_combat_spans: list[str] = []
        if snap.crushing_blow_pct > 0:
            cb_txt = (
                f"💥{snap.crushing_blow_pct}%粉碎打击",
                f"💥{snap.crushing_blow_pct}%粉碎打擊",
                f"💥{snap.crushing_blow_pct}% CB",
            )[li]
            extra_combat_spans.append(f'<span style="color:#FFB866; font-weight:700;">{html.escape(cb_txt)}</span>')
        if snap.crit_pct > 0:
            crit_txt = (f"{snap.crit_pct}%暴击", f"{snap.crit_pct}%暴擊", f"{snap.crit_pct}% Crit")[li]
            extra_combat_spans.append(f'<span style="color:#CFC6B8;">{html.escape(crit_txt)}</span>')

        formula_str = html.escape(" ".join(formula_bits[:2]))
        if len(formula_bits) > 2:
            formula_str += ' <span style="color:#6E6559;">·</span> ' + html.escape(" · ".join(formula_bits[2:]))
        if extra_combat_spans:
            formula_str += ' <span style="color:#6E6559;">·</span> ' + ' <span style="color:#6E6559;">·</span> '.join(
                extra_combat_spans
            )

        # Sub-line 2: Attached Elemental / Spectral Hit bonus damage per swing
        elem_spans: list[str] = []
        if snap.elem_fire_max > 0:
            f_lbl = ("火", "火", "Fire")[li]
            elem_spans.append(
                f'<span style="color:#FF8566;">🔥+{snap.elem_fire_min}-{snap.elem_fire_max}{f_lbl}</span>'
            )
        if snap.elem_light_max > 0:
            l_lbl = ("电", "電", "Light")[li]
            elem_spans.append(
                f'<span style="color:#FFE066;">⚡+{snap.elem_light_min}-{snap.elem_light_max}{l_lbl}</span>'
            )
        if snap.elem_cold_max > 0:
            c_lbl = ("冰", "冰", "Cold")[li]
            elem_spans.append(
                f'<span style="color:#72C8FF;">❄️+{snap.elem_cold_min}-{snap.elem_cold_max}{c_lbl}</span>'
            )
        if snap.elem_magic_max > 0:
            m_lbl = ("魔", "魔", "Mag")[li]
            elem_spans.append(
                f'<span style="color:#B695FF;">✨+{snap.elem_magic_min}-{snap.elem_magic_max}{m_lbl}</span>'
            )
        if snap.elem_poison_total > 0:
            p_txt = (
                f"+{snap.elem_poison_total}毒/{snap.elem_poison_sec}s",
                f"+{snap.elem_poison_total}毒/{snap.elem_poison_sec}s",
                f"+{snap.elem_poison_total} Psn/{snap.elem_poison_sec}s",
            )[li]
            elem_spans.append(f'<span style="color:#5CE878;">🧪{html.escape(p_txt)}</span>')
        if snap.spectral_hit_max > 0:
            sp_txt = (
                f"🌈魔法打击 +{snap.spectral_hit_min}-{snap.spectral_hit_max}随机元素",
                f"🌈灌能打擊 +{snap.spectral_hit_min}-{snap.spectral_hit_max}隨機元素",
                f"🌈Spectral +{snap.spectral_hit_min}-{snap.spectral_hit_max} Rand Elem",
            )[li]
            elem_spans.append(f'<span style="color:#9FD8E5;">{html.escape(sp_txt)}</span>')

        elem_line_html = ""
        if elem_spans:
            elem_hdr = ("附伤: ", "附傷: ", "Add: ")[li]
            elem_line_html = (
                f'<br/><span style="color:#ABA192; font-size:11.5px; padding-left:14px;">'
                f"└ {html.escape(elem_hdr)}"
                + ' <span style="color:#5E564B;">·</span> '.join(elem_spans)
                + "</span>"
            )

        dmg_block_html = (
            f'<br/><span style="color:#A89B87; font-weight:600;">⚔️ {lbl_atk}:</span> '
            f'<span style="color:#FFE066; font-weight:800;">{html.escape(a1_str)}</span>{a2_html}'
            f'<br/><span style="color:#ABA192; font-size:11.5px; padding-left:14px;">└ {formula_str}</span>'
            f"{elem_line_html}"
        )
    elif snap.damage_percent != 0:
        dmg_block_html = (
            f'&nbsp;&nbsp;<span style="color:#6E6559;">|</span>&nbsp;&nbsp;'
            f'<span style="color:#A89B87; font-weight:600;">⚔️ {lbl_ed}:</span> '
            f'<span style="color:#F5D962; font-weight:700;">{ed_sign}{snap.damage_percent}%</span>'
        )

    vitals_html = (
        f'<div style="margin-bottom:6px; line-height:1.45;">'
        f'<span style="color:#A89B87; font-weight:600;">❤️ {lbl_hp}:</span> '
        f'<span style="color:#FF857D; font-weight:700;">{html.escape(hp_str)}</span>{cap_tag}'
        f'&nbsp;&nbsp;<span style="color:#6E6559;">|</span>&nbsp;&nbsp;'
        f'<span style="color:#A89B87; font-weight:600;">🛡️ {lbl_def}:</span> '
        f'<span style="color:#E8E2D5; font-weight:700;">{snap.defense:,}</span>'
        f'<br/><span style="color:#A89B87; font-weight:600;">🔰 {lbl_blk}:</span> '
        f'<span style="color:#D8D0C2; font-weight:600;">{html.escape(blk_str)}</span>'
        f"{dmg_block_html}"
        f"</div>"
    )

    # --- Section 2: 6-Way Net Resistances (Tainted Fire Aura Stripped!) ---
    imm_word = ("免", "免", "IMM")[li]
    res_lbls = (
        ("物", "魔", "火", "电", "冰", "毒"),
        ("物", "魔", "火", "電", "冰", "毒"),
        ("Phys", "Mag", "Fire", "Light", "Cold", "Pois"),
    )[li]
    sep = ' &nbsp;<span style="color:#5E564B;">|</span>&nbsp; '
    res_row1 = sep.join(
        [
            _format_res_cell(res_lbls[0], "🛡️", "#C8BFA8", snap.res_physical, imm_word),
            _format_res_cell(res_lbls[1], "✨", "#B695FF", snap.res_magic, imm_word),
            _format_res_cell(res_lbls[2], "🔥", "#FF785A", snap.res_fire, imm_word),
        ]
    )
    res_row2 = sep.join(
        [
            _format_res_cell(res_lbls[3], "⚡", "#FFE066", snap.res_light, imm_word),
            _format_res_cell(res_lbls[4], "❄️", "#72C8FF", snap.res_cold, imm_word),
            _format_res_cell(res_lbls[5], "🧪", "#5CE878", snap.res_poison, imm_word),
        ]
    )

    extra_res_notes: list[str] = []
    if snap.tainted_fire_res_stripped > 0:
        tainted_note = (
            f"💡 火抗已剥离魔污怪临时光环 (+{snap.tainted_fire_res_stripped}%，叠光环后 {snap.res_fire_raw}%)",
            f"💡 火抗已剝離魔汙怪臨時靈氣 (+{snap.tainted_fire_res_stripped}%，疊靈氣後 {snap.res_fire_raw}%)",
            f"💡 Net Fire Res strips Tainted aura (+{snap.tainted_fire_res_stripped}%; {snap.res_fire_raw}% w/ aura)",
        )[li]
        extra_res_notes.append(
            f'<div style="color:#9FD8E5; font-size:11.5px; margin-top:2px;">{html.escape(tainted_note)}</div>'
        )

    active_debuffs = set(snap.active_states) & {
        STATE_AMPLIFY_DAMAGE,
        STATE_DECREPIFY,
        STATE_LOWER_RESIST,
        STATE_CONVICTED,
    }
    if active_debuffs:
        debuff_note = (
            "⚠️ 当前受敌方诅咒/信念减抗影响，显示的为减抗后实时值",
            "⚠️ 目前受敵方詛咒/信念減抗影響，顯示為減抗後即時值",
            "⚠️ Currently afflicted by enemy Curse/Conviction debuff",
        )[li]
        extra_res_notes.append(
            f'<div style="color:#FF9B73; font-size:11.5px; margin-top:2px;">{html.escape(debuff_note)}</div>'
        )

    res_header = ("净抗性", "淨抗性", "Net Res")[li]
    res_html = (
        f'<div style="margin-bottom:6px; padding:5px 7px; background-color:rgba(255,255,255,10); '
        f'border-radius:4px; line-height:1.45;">'
        f'<span style="color:#A89B87; font-weight:600;">{res_header}:</span> {res_row1}<br/>'
        f'<span style="padding-left:46px;">{res_row2}</span>'
        f'{"".join(extra_res_notes)}'
        f"</div>"
    )

    # --- Section 3: Hidden Monster Enchants & Exact Aura Level ---
    has_jackpot = False
    wild_enchants = [e for e in snap.enchants if e not in BIND_DEMON_GRANTED_UMODS]
    granted_enchants = [e for e in snap.enchants if e in BIND_DEMON_GRANTED_UMODS]
    ordered_enchants = wild_enchants + granted_enchants

    enchant_chips: list[str] = []
    for umod_id in ordered_enchants:
        info = MONUMOD_INFO.get(umod_id)
        if info is None:
            enchant_chips.append(f'<span style="color:#D8D0C2;">[Mod#{umod_id}]</span>')
            continue
        cn, tw, en, tier = info
        if tier == "internal":
            continue
        label = (cn, tw, en)[li]
        if umod_id == 7:
            label = ("诅咒(5%破免)", "施加詛咒(5%破免)", "Cursed (5% Amp)")[li]

        esc = html.escape(label)
        if tier == "mega":
            has_jackpot = True
            enchant_chips.append(
                f'<span style="color:#FFE066; background-color:rgba(210,140,20,55); '
                f'border:1px solid #F5B841; border-radius:3px; padding:0px 4px; font-weight:700;">★ {esc}</span>'
            )
        elif umod_id in BIND_DEMON_GRANTED_UMODS and umod_id != 30:
            # Bind Demon baseline skill-granted mods (5, 6, 27)
            enchant_chips.append(f'<span style="color:#BFB6A6;">[{esc}]</span>')
        elif tier == "good":
            enchant_chips.append(f'<span style="color:#7EE8FA; font-weight:600;">★ {esc}</span>')
        else:
            enchant_chips.append(f'<span style="color:#E5DEC9;">[{esc}]</span>')

    if not enchant_chips:
        no_mod = ("(普通白板恶魔，无额外头目词缀)", "(普通白板惡魔，無額外頭目詞綴)", "(Normal Demon — no boss affixes)")[li]
        enchant_chips.append(f'<span style="color:#8E8578;">{no_mod}</span>')

    lbl_affix = ("词缀", "詞綴", "Affixes")[li]
    affix_html = (
        f'<div style="margin-bottom:5px; line-height:1.45;">'
        f'<span style="color:#A89B87; font-weight:600;">🏷️ {lbl_affix}:</span> '
        f'{" ".join(enchant_chips)}'
        f"</div>"
    )

    # Aura Lines
    lbl_aura = ("光环", "靈氣", "Aura")[li]
    aura_lines: list[str] = []
    top_aura_id = 0
    top_aura_name = ""
    top_aura_tier = ""
    top_aura_prio = -1
    top_aura_replaced_from = 0
    tier_prio_map = {"mega": 4, "good": 3, "normal": 2, "clown": 1}

    for aura in snap.auras:
        a_info = AURA_SKILL_INFO.get(
            aura.skill_id,
            (f"光环#{aura.skill_id}", f"靈氣#{aura.skill_id}", f"Aura#{aura.skill_id}", 0, "normal"),
        )
        a_local = a_info[li]
        a_en = a_info[2]
        a_tier = a_info[4]
        a_prio = tier_prio_map.get(a_tier, 2)
        if a_prio > top_aura_prio:
            top_aura_prio = a_prio
            top_aura_id = aura.skill_id
            top_aura_name = a_local
            top_aura_tier = a_tier
            top_aura_replaced_from = aura.replaced_from_skill_id

        disp_name = a_local if (lang == "en" or a_local == a_en) else f"{a_local} ({a_en})"
        lvl_txt = f"Lv.{aura.skill_level}" if aura.skill_level > 0 else ("等级未知", "等級未知", "Lv.?")[li]

        if a_tier == "mega":
            has_jackpot = True
            aura_badge = (
                f'<span style="color:#FFE066; background-color:rgba(210,140,20,55); '
                f'border:1px solid #F5B841; border-radius:3px; padding:0px 5px; font-weight:700;">'
                f"★ {html.escape(disp_name)} {html.escape(lvl_txt)}</span>"
            )
        elif a_tier == "good":
            aura_badge = (
                f'<span style="color:#7EE8FA; font-weight:700;">'
                f"★ {html.escape(disp_name)} {html.escape(lvl_txt)}</span>"
            )
        elif a_tier == "clown":
            aura_badge = (
                f'<span style="color:#C99E8E; background-color:rgba(160,85,65,30); '
                f'border:1px solid rgba(185,115,95,95); border-radius:3px; padding:0px 5px; font-weight:600;">'
                f"🤡 {html.escape(disp_name)} {html.escape(lvl_txt)}</span>"
            )
        else:
            aura_badge = (
                f'<span style="color:#E5DEC9; font-weight:600;">'
                f"{html.escape(disp_name)} {html.escape(lvl_txt)}</span>"
            )

        subline = _format_aura_effect_subline(aura, lang)
        sub_html = (
            f'<br/><span style="color:#ABA192; font-size:11.5px; padding-left:14px;">'
            f"└ {html.escape(subline)}</span>"
            if subline
            else ""
        )
        aura_lines.append(
            f'<div style="line-height:1.42;">'
            f'<span style="color:#A89B87; font-weight:600;">🌀 {lbl_aura}:</span> '
            f"{aura_badge}{sub_html}</div>"
        )

    if not aura_lines:
        no_aura = ("无灵气强化", "無靈氣強化", "None")[li]
        aura_lines.append(
            f'<div style="line-height:1.42;">'
            f'<span style="color:#A89B87; font-weight:600;">🌀 {lbl_aura}:</span> '
            f'<span style="color:#8E8578;">{no_aura}</span></div>'
        )

    # --- Veteran Archetype One-Liner ---
    has_cursed = 7 in snap.enchants
    has_stoneskin = 28 in snap.enchants
    has_possessed = 38 in snap.enchants

    if has_cursed and top_aura_id in {122, 113, 114, 365, 115, 123, 98, 423, 424, 425}:
        one_liner = (
            f"🔥 诅咒破免 + {top_aura_name}光环毕业神宠！千万别手滑解绑！",
            f"🔥 詛咒破免 + {top_aura_name}靈氣畢業神寵！千萬別手滑解綁！",
            f"🔥 GG Cursed + {top_aura_name} Trophy Demon! Do NOT unbind!",
        )[li]
        has_jackpot = True
    elif has_cursed:
        if top_aura_tier == "clown":
            one_liner = (
                "🔥 自带诅咒（5%伤害加深破物免）物理好打手，可惜光环歪成了小丑荆棘！",
                "🔥 自帶施加詛咒（5%傷害加深破物免）物理好打手，可惜靈氣歪成了小丑荊棘！",
                "🔥 Cursed Demon (5% Amp breaks Phys Immune)—great striker despite clown Thorns aura!",
            )[li]
        else:
            one_liner = (
                "🔥 自带诅咒（击中触发伤害加深破物免），物理与恶魔系极品打手！",
                "🔥 自帶施加詛咒（擊中觸發傷害加深破物免），物理與惡魔系極品打手！",
                "🔥 Cursed Demon (5% Amplify Damage on hit)—melts Physical Immunes!",
            )[li]
        has_jackpot = True
    elif top_aura_id in {122, 113, 114, 365, 123, 423, 424, 425}:
        one_liner = (
            f"⚡ 顶级【{top_aura_name}】光环工具宠，全队白嫖强力光环！",
            f"⚡ 頂級【{top_aura_name}】靈氣工具寵，全隊白嫖強力靈氣！",
            f"⚡ S-Tier {top_aura_name} Aura Demon—massive party force multiplier!",
        )[li]
        has_jackpot = True
    elif top_aura_tier == "good":
        one_liner = (
            f"🌀 携带【{top_aura_name}】实用光环，刷图跑图省心好帮手",
            f"🌀 攜帶【{top_aura_name}】實用靈氣，刷圖跑圖省心好幫手",
            f"🌀 Solid {top_aura_name} Aura companion for smooth farming",
        )[li]
    elif top_aura_tier == "clown":
        if not has_possessed:
            has_jackpot = False
        if top_aura_replaced_from == 108:
            one_liner = (
                "🤡 野生祝福瞄准绑定后已被官方削成小丑【荆棘】光环，跑图零作用，遇到狂热/专注/冰冻/活力速换！",
                "🤡 野生精準祝福綁定後已被官方削成小丑【荊棘】靈氣，跑圖零作用，遇到狂熱/專注/冰凍/活力速換！",
                "🤡 Wild Blessed Aim nerfed into clown Thorns aura on bind—useless for farming, swap ASAP!",
            )[li]
        else:
            one_liner = (
                "🤡 灵气强化摇出全暗黑最小丑【荆棘】光环，地狱跑图纯摆设，遇到狂热/专注/冰冻/活力速换！",
                "🤡 靈氣強化骰出全暗黑最小丑【荊棘】靈氣，地獄跑圖純擺設，遇到狂熱/專注/冰凍/活力速換！",
                "🤡 Rolled F-tier clown Thorns aura—useless in Hell farming, swap for Fanaticism/Conc/Freeze/Vigor!",
            )[li]
    elif top_aura_id != 0:
        one_liner = (
            f"🌀 携带【{top_aura_name}】常规光环，高TZ遇到狂热/专注/神圣冰冻/活力可换血",
            f"🌀 攜帶【{top_aura_name}】常規靈氣，高TZ遇到狂熱/專注/神聖冰凍/活力可換血",
            f"🌀 Standard {top_aura_name} Aura demon—upgrade to Fanaticism/Conc/Holy Freeze/Vigor in TZ!",
        )[li]
    elif has_stoneskin:
        one_liner = (
            "🛡️ 硬化外皮重甲肉盾胚子，前排抗揍稳如泰山",
            "🛡️ 硬化外皮重甲肉盾胚子，前排抗揍穩如泰山",
            "🛡️ Stone Skin tank demon—rock-solid frontline meatshield",
        )[li]
    else:
        one_liner = (
            "⚖️ 常规过渡绑定恶魔，高TZ遇到「诅咒 + 狂热/专注/神圣冰冻/活力」可换血",
            "⚖️ 常規過渡束縛惡魔，高TZ遇到「施加詛咒 + 狂熱/專注/神聖冰凍/活力」可換血",
            "⚖️ Standard Bound Demon—upgrade to Cursed + Fanaticism/Conc/Holy Freeze/Vigor in TZ!",
        )[li]

    html_body = vitals_html + res_html + affix_html + "".join(aura_lines)
    return BoundDemonGossipView(
        title=title,
        one_liner=one_liner,
        html_body=html_body,
        has_jackpot=has_jackpot,
    )
