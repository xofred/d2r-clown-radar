# Changelog & Engineering Pitfalls Postmortem

> 🌐 **Language / 语言**: [🇨🇳 简体中文](CHANGELOG.md) | [🇹🇼 繁體中文](CHANGELOG.zh-TW.md) | **🇺🇸 English**

This project adheres to Semantic Versioning.

---

## [v1.7.0] - 2026-12-28 — `Shift+F11` Cross-Session Career Loot & ROI Ledger, Hero/Zone Due-Diligence Rankings & Top 5 Trophy Hall of Fame

### ✨ Added & Improved
- **`Shift + F11` Sanctuary Career Loot & ROI Ledger (`src/session_stats.py`, `src/hotkey_listener.py`, `src/overlay_window.py`, `src/tray_app.py`, `src/i18n.py`)**:
  - Press **`Shift + F11`** (`career_hotkey: "shift+f11"`, `career_display_seconds: 16`, or click System Tray **`🏛️ Career Loot & ROI Ledger`**) to pop a `560px` royal-gold cross-session due-diligence card; press `Shift + F11` again (or `Esc`) to dismiss, or flip directly between `F11` Tonight's Session Report and `Shift + F11` Career Ledger via modifier-count hotkey specificity.
  - **Historical SQLite + Live Active-Run Hot Merge**: Aggregates every historical session persisted in `stats.db` (seamlessly backward-compatible with `v1.5` / `v1.6` databases and unaffected by in-memory `Reset Session Stats`) **plus any currently unfinished live run (`· incl. live`)** with zero appraisal or duration double-counting. Remains **100% Battle.net-safe (`0` `OpenProcess` calls)** when `memory_probe_enabled: false`, rendering a pure-screenshot Career Appraisal Ledger & Hall of Fame.
- **Multi-Zone `run_areas` Pure-Field Persistence, Hero Productivity Audit, Top 5 Farming Zones ROI & Trophy Hall of Fame (`src/session_stats.py`, `src/d2r_monster_dict.py`)**:
  - **Per-Zone Pure-Field Persistence (`run_areas` table)**: Automatically creates and populates `run_areas` in `stats.db` to track exact per-map field combat seconds across multi-zone single-game sweeps, unifying all **7 Tal Rasha's Tombs (`LevelId 66..72`)** into a single canonical **`Tal Rasha's Tomb`** ROI bucket (retroactively merging existing tomb rows at query time) and disambiguating Act 3 **`Kurast Sewers Level 1/2` (`92/93`)** from Act 2 Lut Gholein Sewers (`47/48`).
  - **🧙 Hero Productivity Audit (Top 4)**: Benchmarks each character's cumulative pure-field hours, field run count, kills/min, GG/Stash haul, and hourly yield (`items/h` gated on a `>= 5m` field sample threshold to prevent short-sample spikes), automatically excluding `0`-combat, `0`-appraisal pure-town mule logins.
  - **🗺️ Top Farming Zones ROI Leaderboard (Top 5)**: Audits your top maps by pure-field time invested, unique items appraised, GG/Stash hits, keepable rate %, and hourly yield—unifying legacy localized/English area text with `LevelId` records and dynamically translating map names across `en` / `zh-CN` / `zh-TW`.
  - **🏛️ Career Top 5 Trophy Hall of Fame**: Ranks your all-time Top 5 `UPGRADE` / `KEEP` / `STASH` drops by tier and `0–100` `loot_score` with cross-session `tooltip_fingerprint` deduplication (re-appraising a prized heirloom on another night never duplicates its Hall of Fame slot), complete with drop zone and character provenance.

---

## [v1.6.0] - 2026-12-27 — Town-Time Exclusion (Pure Field Combat Pace), Live `LevelId` Area & Drop Provenance Tracking, and Base-Item Dedup Hardening

### ✨ Added & Improved
- **Offline SSF Exclusive: Automatic Town-Time Pause & Self-Verifying `1..137` `LevelId` Area Tracking (`src/memory_probe.py`, `src/d2r_monster_dict.py`, `src/session_stats.py`, `src/tray_app.py`)**:
  - **Double-Reciprocal 64-Bit Pointer Verification**: Resolves the active player's live `dwLevelNo` via `UnitAny -> pPath -> pRoom1 <-> pRoom2 <-> pLevel -> dwLevelNo` with sibling-level distinctness checks (locking into a **4-RPM** per-process cached fast path and retaining last valid map across 1-frame `pRoom1 == 0` portal transitions). Embeds official D2R `3.4.29496.0` `levels.txt` tri-language names for all **137** areas (including `39 The Secret Cow Level`, `136 Uber Tristram`, and `137 Colossal Summit`), distinguishing the 5 Act Towns (`1 Rogue Encampment`, `40 Lut Gholein`, `75 Kurast Docktown`, `103 The Pandemonium Fortress`, `109 Harrogath`) from combat fields (also logged in `memory_probe.log`).
  - **Town-Excluded Pure Combat Efficiency Clock**: Splits in-game duration into **`⚔️ Field`** (pure combat time) and **`🏠 Town`** (paused town time, e.g., `(🏠Rogue Encampment·Paused 36:18)`). All efficiency denominators—**`XP/hour`**, **`Next-Level ETA`**, **`Kills/min`**, and **`Average Field Run Time`**—now use **pure town-excluded field combat seconds** so stashing loot, identifying with Cain, or gambling circlets at Gheed for 30 minutes never dilutes your true farming pace (pure-town `0s` field mule logins are also excluded from average run times).
  - **Combat-Zone Loot Provenance (Including Post-Boss `Save & Exit -> Cain ID in Next Game`)**: Appraising loot in the field, after portaling to town, or right at Cain in town after clicking `Save & Exit -> New Game` following a Mephisto/Diablo kill automatically attributes the drop to the actual combat zone farmed by that character (e.g., `[GG KEEP · Score 84 · Run #10 · WinnieOff · The Chaos Sanctuary]`, dynamically localized across `en` / `zh-CN` / `zh-TW` without bleeding across hero switches). `stats.db` seamlessly auto-migrates to persist `runs(primary_level_id, combat_sec, town_sec)` and `appraisals(level_id)`.

### 🐛 Bug Fixes & Polish
- **Multiset-Aware Base-Item Fingerprint Dedup & Horadric Cube Socket Guard (`src/session_stats.py`, `src/gemini_judge.py`)**:
  - Canonicalizes `ethereal -> eth`, damage ranges, and socket suffixes in `tooltip_fingerprint` and adds same-run/short-window **multiset (`Counter`) containment matching** so re-appraising an unrolled white/ethereal base (even if AI omits durability or ilvl on the second press) counts once, while strictly checking **socket signatures and explicit title roll tags** so Horadric-Cubed bases (`0os -> 4os Ethereal Giant Thresher`) and distinct-roll Uniques sharing identical defense (`27%` vs `39% MF` Chance Guards) always register as fresh drops.
- **5h+ Marathon Single-Line Layout Calibration & Zero-Slow-Poll Map Creation (`src/overlay_window.py`, `src/session_stats.py`, `src/memory_probe.py`)**:
  - Calibrated the Stats Report card minimum width to `520px` against real `1920x1080` Windows `Microsoft YaHei UI` pixel spans, compacted single-digit hours, and bound `🍀 MF XXX%` and run units with non-breaking `&nbsp;` spaces to prevent orphan wraps after `1h+` town time or double-digit runs; skipped redundant `544`-offset sweeps on new-map first frames once a process's live `pGame` is verified (`0` `[AmmoSlowPoll]` warnings across 5+ hour marathons).

---

## [v1.5.0] - 2026-12-25 — `F11` / Gamepad `Select+R3` Session Battle & Loot Report, Deduplicated SQLite Ledger & Live Combat Efficiency Telemetry

### ✨ Added & Improved
- **`F11` / Gamepad `Select + R3` Sanctuary Session Loot Report & Local `stats.db` Ledger (`src/session_stats.py`, `src/gemini_judge.py`, `src/hotkey_listener.py`, `src/gamepad_listener.py`, `src/overlay_window.py`, `src/tray_app.py`)**:
  - Press **`F11`** on keyboard (`stats_hotkey: "f11"`) or **`Select + R3`** on controller (`stats_gamepad_enabled: true`, supporting both relaxed "hold Select, then click R3" chords and simultaneous presses without colliding with `L3 + R3` appraisal or short-tap map toggles) to pop a **12-second auto-fading** dark-gold report card; pressing `F11` / `Select + R3` again while visible (or `Esc`) toggles it closed immediately.
  - **100% Battle.net-Safe Dual-Mode Design**: When `memory_probe_enabled: false` (default pure-screenshot mode), makes **zero `OpenProcess` memory calls** while tracking session duration, total appraisal triggers, **smart tooltip deduplication** (canonicalized `tooltip_fingerprint` + per-run short-window fallback so admiring a GG drop multiple times counts 1 unique item while distinct rolls on back-to-back gambled Nagelrings stay separate; empty-screen mispresses and network timeouts are isolated in `skipped/errors` without inflating Clown rates), 4-tier verdict distribution, GG Hit Rate / Keepable Rate, and the `0–100` `loot_score`-ranked **🏆 Best Drop of the Session**.
  - **Local SQLite WAL Persistence (`stats.db`)**: Automatically persists all completed runs and appraisals to `stats.db` (with seamless non-destructive column migration on existing DBs), plus new System Tray actions **`📊 Session Loot Report`** and **`🔄 Reset Session Stats`** (clears in-memory session counters while preserving historical SQLite records).
- **Offline SSF Exclusive: Zero-Cost Quick-Run Counter & 1.0s Live Combat Efficiency Telemetry (`src/memory_probe.py`, `src/d2r_monster_dict.py`, `src/session_stats.py`)**:
  - **Quick-Run Tracking & Multi-Hero Attribution**: When `memory_probe_enabled: true`, tracks **in-map farming time, run count (`Run #N live / M done / avg duration`)**, and multi-character session attribution (without falsely splitting runs on `W` weapon swaps to *Gull* / *Ali Baba* or quiver refills).
  - **Kill Classification, Density & Anti-Inflation Filtering**: Sweeps `Server pGame` every 1.0s against official D2R `3.4.29496.0` `monstats.txt` killable hostile species to track **total kills, kills/min (plus current-run kills), 👑 Elites (Champions, Uniques & SuperUniques), and 💀 Bosses (Act Bosses, Ubers, Diablo Clone & 3.4 Colossal Ancients)**—seeding pre-existing corpses on mid-run attach (`0` fake kills) and strictly excluding Warlock Bound Demons, Necromancer Revives, Shaman re-kills, Throne Baal / Baal Clone / Compelling Orb / Bone Prison / Barricade Dummies, and Mercenaries.
  - **Unsigned `uint32` `Lv.93+` Experience Decoding, Per-Hero Baseline Isolation & Next-Level ETA**: Solves signed 32-bit overflow above `2.147B` XP (`Lv.94–99`, verified live on `Lv.97` at `3.17B+` XP); isolates XP baselines and in-map farming seconds per character name so switching heroes mid-evening never causes fake XP spikes, computing live **level progress %, XP/hour pace, and Next-Level ETA** (including `Lv.99` Max Level cap and corpse-recovery negative XP states).
  - **Live `🍀 MF%` & Mercenary RIP Counter**: Displays live total Magic Find % (updating dynamically on `W` MF weapon swaps) and tracks hireling survival (`0 RIPs · Rock Solid` vs. `X RIP(s)` across town resurrections).

### 🐛 Bug Fixes & Polish
- **Fixed Character Selection Lobby 3D Preview Gluing Quick-Run Timers (`src/memory_probe.py`, `src/session_stats.py`)**: Blocked `Client UnitHashTable` fallback whenever `*ppGame == 0` (where D2R renders the 3D lobby preview avatar with equipped bow/arrows) and added `pGame` session-token tracking to split ultra-fast NVMe reloads cleanly.
- **Deduplicated 40-Frame Transient `Spectral Hit` Cold Rolls & Quieted Title-Screen Cold-AOB Logs**: Stripped transient 40-frame `Spectral Hit` cold rolls (`Stat#56=40`) stacked onto Holy Freeze melee cold damage on Warlock Bound Demons; tightened single-request Gemini timeout to `55s`; and added progressive `1.5s -> 4.0s` title-screen AOB backoff with cold-scan log noise suppression.

---

## [v1.4.0] - 2026-12-22 — Warlock `F10` Bound Demon Live Inspector, Exact Single-Hit Damage & Net Fire Resist Stripping

### ✨ Added & Improved
- **Class-Aware `F10` Companion Routing & Warlock Bound Demon Live Inspector (`src/warlock_demon_gossip.py`, `src/d2r_monster_dict.py`, `src/memory_probe.py`)**:
  - Pressing `F10` (or clicking **`Inspect Valkyrie / Bound Demon`** in the System Tray) now automatically dispatches by active character class: **Amazon (`0`)** inspects Valkyrie's 7 rolled items, while **Warlock (`7`)** inspects your active wild **Bound Demon (`Bind Demon`, Skill 382)** (non-Amazon/Warlock builds summoning a Valkyrie via *Peace* / *Harmony* automatically fall back to Valkyrie inspection).
  - Embedded official D2R `3.4.29496.0` CASC tri-language tables covering all **751** monster species, **66** SuperUniques, **44** `MonUMod` boss modifiers, Paladin & monster Aura skills, **479** combat-scaled monster damage/AR/Crushing Blow profiles, and **56** block-capable monster species.
  - **Exact Single-Hit Physical / Smite / Crushing Blow / Elemental Damage Breakdown**: Decodes `Bind Demon`'s hidden Grief-style flat `+Damage` stat (`Stat#111 item_normaldamage`, e.g., `+900` flat physical base damage at `Lv.35` scaled by total `%ED`!) alongside live `Stat#21..25` & CASC `monstats × monlvl` tables—displaying exact `A1` melee and `A2` heavy swing damage (automatically labeling `Skill 97` monsters like Urdars with **`Smite · 2.0s Stun`**), splitting self vs. external party aura `%ED` (e.g., **`+944% ED: 694% Self + 250% Aura`** with an Act 2 Might Mercenary), **`💥25% Crushing Blow`**, `5%` Crit, Holy Freeze melee cold damage, and `monlvl.txt L-DM`-accurate `Spectral Hit` bonus damage with transient last-swing roll deduplication.
  - **6-Way NET Resistances with Automatic `Tainted Resist Fire` Aura Stripping**: Displays Physical, Magic, Fire, Lightning, Cold, and Poison resistances (`>=100%` highlighted with **`IMM`** immunity badges) while stripping temporary `+15%..+70%` Fire Resistance inflation from your summoned **Tainted (`魔污怪`)**'s *Tainted Resist Fire* aura outside town (via both child state-node inspection and innate-resist / peer-element differential verification) so net Fire Immunity thresholds match town truth.
  - **Boss Affix & Exact Aura Level Inspector**: Distinguishes wild boss `MonUMod` rolls from baseline skill-granted mods, highlighting jackpot rolls (**`★ Cursed (5% Amp)`**, **`★ Fanaticism / Concentration / Holy Freeze / Conviction / Vigor`**) with exact skill levels and live buff/slow values.

### 🐛 Bug Fixes & Memory Engine Hardening
- **Eliminated Mid-Unpack Fallback AOB `ppGame` Cache Poisoning (`src/memory_probe.py`)**: Restricted `score == 0` lobby caching strictly to `server-pgame-v1-strict` with `*ppGame == 0`, required verified Player `pInventory` magic or ASCII character names on non-`0x2230` sweeps, and ensured `F10` always forces a fresh `.text` rescan whenever `g_score <= 0`.
- **D2R `3.4` `D2SkillsTxt` Flag Compatibility, MemPool Child `StatList` Links, True Monster Block Gating & `Lv.80+` Player Experience Threshold**: Validated `D2SkillsTxt` pointers via uniform table stride (preserving monster aura skills with flag bits at `+0x02`); traversed child `D2StatListStrc` nodes holding `pMemPool` at `+0x00` via `+0x58/+0x68` `pParent` links; gated `Stat#20` block strictly on `ShieldBlockOverride || (mBL && SH && shield_component)` (eliminating Urdar's phantom `42%` block); and exempted `Stat#13/30` experience fields from the `500M` sanity cap so `Lv.80–99` player `FullStats` decode cleanly.

---

## [v1.3.4] - 2026-12-14 — Fix Launch-Order Valkyrie Lookup Self-Healing & Total-Ammo Alert Thresholds

### 🐛 Bug Fixes & UX Improvements
- **Fixed `F10` Valkyrie Inspector failing when ClownRadar is launched BEFORE `D2R.exe` (`src/memory_probe.py`)**:
  - **Root Cause**: When ClownRadar was already polling in the tray before `D2R.exe` launched, it attached within the first 0.5–2 seconds of process creation while `D2R.exe`'s `.text` section was still unpacking in memory—permanently caching a partial `_PATTERN_CACHE` entry with `ClientTable` present but `ppGame == 0` (confirmed in the 7.5-hour live log where Bow Ammo ran on `ClientTable` with `left_game: 0 / player_invalid: 6` while `F10` lacked `Server pGame`).
  - **Fix**: Never permanently caches an incomplete `ppgame_ptr == 0` snapshot (retries with a 1.5s unpack throttle), and automatically triggers a one-time `force_rescan` self-heal both when `ClientTable` confirms the player entered a map and on-demand when `F10` is pressed before `ppGame` has been live-verified.
- **Total-Ammo (`Equipped + Backpack Reserve`) Warning Thresholds (`src/ammo_hud.py`, `src/tray_app.py`)**:
  - Because D2R seamlessly auto-equips spare backpack quivers when the active quiver hits 0, `ammo_low_warning (120)` and `ammo_critical_warning (40)` are now evaluated against **`equipped_qty + reserve_qty`** total carried ammo, eliminating false yellow/crimson alerts while carrying spare quivers.

---

## [v1.3.3] - 2026-12-14 — Cold-Start & TTL Refresh Slimming, `>100ms` Slow-Poll Diagnostics & Windowed Telemetry

### ⚡ Targeted Optimizations from 7.5-Hour (54,360-Poll) Live Production Telemetry
- **Eliminated the `4.56s / 38,451-RPM` Cold-Start Spike & Lobby/Loading Blind Sweeps (`src/memory_probe.py`)**:
  - Upgraded `scan_pattern_offsets` from a single-byte anchor (which matched x64 `0x48` `REX.W` prefixes millions of times in Python across D2R's ~30MB `.text` section) to a **longest-contiguous-concrete-substring** C-level `bytes.find()` anchor.
  - Prevented `resolve_or_cache_tables` and live loading-screen checks from running 544-offset blind sweeps across false-positive fallback `.data` globals, and introduced a **`lobby_idle` cache** (`1` single 8-byte `*ppGame` read per tick while waiting in the character selection lobby).
- **Eliminated Redundant Non-Ammo `StatList` Decoding on `ttl_positive_refresh` (~90% Miss-RPM Drop: `~6,037 -> ~600` RPMs)**:
  - Added a dedicated single-pass `txtFileNo`-pre-filtered Bow/Quiver scanner (`_scan_player_ammo_and_hands_fast`) that skips `ItemData` and `StatListEx` affix-tree decoding on all backpack charms, potions, and stash gear while preserving 100% identical 3.0s TTL ammo accuracy. *(The `F10` Valkyrie gear inspector path remains completely untouched).*
- **Single-Event `>=100ms` Slow-Poll Logger (`[AmmoSlowPoll]`)**: Automatically logs execution `path`, invalidation `reason`, per-stage `RPM` breakdown (`fast_verify / aob / scan`), and per-stage latency (`stages_ms`) whenever any poll takes `>=100ms`.
- **Explicit `lifetime` vs `recent(window=N/1200)` Telemetry Separation**: Clearly separates all-time cumulative counters & high-water marks (`lifetime: ... slow_100ms=... max_ms=... max_rpm=...`) from the rolling 10-minute / 1,200-poll recent window (`recent(window=N/1200): avg_ms=... p50=... p95=... p99=... max_ms=... avg_rpm=... max_rpm=...`).

---

## [v1.3.2] - 2026-12-11 — 3-Tier Bow Ammo Hot Cache, A/B Telemetry & Independent Window/Focus Tracking

### ⚡ Performance & Reliability
- **Three-Tier Bow Ammo Pointer Hot Cache (`src/memory_probe.py`, `ammo_fast_cache_enabled: true`)**:
  - Replaces every-tick full `UNIT_ITEM` hash-table sweeps with a 3-tier session + verified-pointer direct reader + bounded soft-TTL fallback, cutting hot-path `ReadProcessMemory` syscalls from hundreds/thousands per 500ms tick down to **`~9–13` calls** (**`3–7` calls** under non-bow negative cache). Retains `ammo_fast_cache_enabled: false` for direct A/B comparison on the exact same build.
  - **4-Dimensional Validation & Fail-Closed Guarantee**: Every cached read verifies session identity (`PID`, `pGame`, `Player UnitAny`, death/revive `Mode`, `pInventory` magic & header pointer digest), item identity (`dwType`, `dwUnitId`, `dwTxtFileNo`, `dwMode` excluding ground/cursor), ownership (`OwnerID` / `pNodeInv`), and actual slot state (`BodyLoc 4/5 + InvPage 0xFF` or backpack `BodyLoc 0 + InvPage 0`). Any mismatch falls back to a full scan within the same poll tick, and read failures/lobby exits hide the HUD immediately rather than displaying stale counts.
  - **Negative-Cache Boundary Coverage**: Handles non-bow characters, unarmed state, re-equipping from empty hands, death & corpse recovery, `W` weapon-set swaps, Save & Exit / new room, and `D2R.exe` process restarts with bounded low-frequency fallback refreshes (`1.5s` unarmed/dead, `3.5s` armed non-bow). *(The `F10` Valkyrie gear inspector path remains completely untouched).*
- **Decoupled UI Data Deduplication & Window Geometry/Focus Tracking (`src/ammo_hud.py`, `src/win32_helper.py`, `src/tray_app.py`)**:
  - Unchanged ammo counts skip cross-thread signal emission and Qt stylesheet/layout rebuilds, while an independent window tracker follows D2R window movement/resizing and automatically hides/restores the pill across minimization and `Alt+Tab` foreground focus changes.
- **Optional Poll Performance Telemetry (`ammo_perf_stats_enabled: false`)**: Logs `ReadProcessMemory` call counts, positive/negative cache hit rates, `Avg / P50 / P95 / P99 / Max` poll latency (ms), and invalidation reason breakdowns to `app.log` periodically and on hot-reload/shutdown.

---

## [v1.3.0] - 2026-12-10 — Live Google Search Grounding for Warlock DLC & Patch 3.3/3.4 Reworked Classic Items

### ✨ Added & Improved
- **On-Demand Google Search Grounding (`src/gemini_judge.py`, `web_search_grounding: true` by default)**:
  - Enabled Gemini's native `google_search` tool (with automatic resilient fallback if an endpoint restricts combining `tools` with strict `response_schema`). Ordinary bases, magic, and rare/crafted items appraise directly at full speed with 0 search calls; **unfamiliar / *Reign of the Warlock* DLC items** (Uniques, Sets, Grimoires, Colossal Ancient Jewels, new Runewords) and **Patch 3.3 / 3.4 reworked classic Uniques/Sets/Runewords** (whenever tooltip stats differ from classic 1.10 memory or Patch 3.4 roll ranges are uncertain) automatically cross-verify official roll ranges and meta/SSF utility online.
  - Displays a **`🌐`** indicator next to the latency timer on the overlay card and logs exact search queries to `app.log` whenever web grounding fires. *(Gemini 4 Paid Tier 1 includes **5,000 free Grounding Queries/month**).*
- **Iron Law #8 — Tooltip Ground-Truth Supremacy & Anti-20-Year-Old-Autopilot (`rules.md` & built-in tri-language prompts)**:
  - Accounts for both Patch 2.4 (12 buffed Sets + Set base upgrading) and **Patches 3.3 & 3.4 (27 reworked classic Uniques + Angelic/Isenhart's Sets + 5-socket Bow `Eternity`)**—such as *Manald Heal* (`+10% FCR`), *Isenhart's Case* (`+25% Magic Res` + set FRW/FHR), *Silks of the Victor* (`30% IAS + 50-100% off-weapon ED + 20% FRW`), *Veil of Steel* (`+2 All Skills + 15-25% DR + 20-40% Magic Res`), and *Lava Gout* (`Cannot Be Frozen`)—where pre-patch legacy drops and post-patch new drops coexist! Enforces **100% Tooltip Ground-Truth** alongside Warlock DLC rare multipliers (`+% Magic Skill Damage` *Entropy Locket*, `-% Enemy Magic/Fire Res` *Hellwarden's Will* / *Gheed's Wager*, dual `20 IAS + 20 FCR`) and SSF Chronicle Grail value.

---

## [v1.2.0] - 2026-12-10 — Offline Read-Only Memory HUD: Top-Right Bow Ammo Counter & Local Valkyrie Gear Inspector

### ✨ Added & Improved
- **Collision-Free Top-Right Bow/Crossbow Ammo Mini-HUD (`src/ammo_hud.py`)**:
  - Anchored by default to `(ammo_hud_margin_right: 140, ammo_hud_margin_top: 108)` inside the D2R window—cleanly below the top-right Area/Difficulty/Terror Zone text and just left of D2R's official yellow/red Low-Ammo & Low-Durability paperdoll icons.
  - Non-blocking 500ms background polling (`< 1ms` per poll, click-through, non-focus-stealing, `WDA_EXCLUDEFROMCAPTURE`) displaying **`🏹 500 (+438)`** (equipped quiver + backpack reserve quivers, automatically excluding town stash quivers).
  - Three-tier Diablo color alerts (antique ivory normal, `<=120` amber warning, `<=40` or `0` pulsing crimson); auto-hides on non-bow characters (Warlock, Sorceress, etc.) or in lobby, and steps aside automatically whenever a full top-right card opens.
- **Instant Zero-Cost `F10` Local Valkyrie Gear Gossip Card (`src/valkyrie_gossip.py`)**:
  - Press `F10` or use the System Tray menu to inspect the active summoned Valkyrie's real server HP (`3826 / 3784`), all 7 rolled Rare/Magic items in authentic Diablo quality colors, computed 2H damage/defense, converted poison damage over seconds, jackpot highlights (`★` Amplify Damage, Decrepify, Frost Nova, Cruel ED%, FRW, Res, MF), and a local archetype verdict.
- **D2R `3.4.29496.0` (Warlock DLC) Read-Only Memory Engine (`src/memory_probe.py`)**:
  - Strictly read-only `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION`, disabled by default (`memory_probe_enabled: false`) with a 1-click System Tray toggle for offline single-player users.
  - Decodes D2R 3.4's expanded `0x240`-byte `D2StatListExStrc` and 24-byte `<QQQ` `D2StatArrayStrc` (`BaseStats`, child `pMyLastList` affixes, and `+0xE8 FullStats`) with zero cross-item bleed.
- **UX Tuning**: Doubled default card display time to `24s` with a smoother `840ms` fade-out transition.

### 🐛 Bug Fixes
- **Fixed false-positive `config.json` syntax error on Hot-Reload (`tr() got multiple values for argument 'lang'`)**: Made `tr(lang, key, /, **kwargs)` positional-only (PEP 570) and renamed `reload_ok_b2`'s `{lang}` placeholder to `{ui_lang}`; narrowed reload exception handling so only `json.JSONDecodeError` blames `config.json` syntax while internal errors display an honest internal error card and write the full traceback to `app.log`.

---

## [v1.1.0] - 2026-12-07 — Tri-Language Localization (`en` / `zh-CN` / `zh-TW`) & Cost Guide

### ✨ Added & Improved
- **End-to-End Tri-Language Support (`en` / `zh-CN` / `zh-TW`)**:
  - Added `"language": "auto"` to `config.json` (auto-detects Windows/macOS UI language, or explicitly accepts `en`, `zh-CN`, `zh-TW`).
  - Added a live **`Language`** submenu in the System Tray context menu—instantly switches overlay badges (`[EQUIP NOW!]`, `[GG! KEEP]`, `[STASH IT]`, `[CHARSI FOOD]`), tray labels, status/error toasts, Cyber Deckard Cain's appraisal language, and unmodified default `account_profile` / `rules.md` templates (custom user edits are safely preserved).
  - Supports **cross-language screenshot appraisal** (e.g., appraise Chinese or Korean D2R tooltips in idiomatic English D2 slang, or vice versa).
  - Expanded font stack with `Segoe UI` and `Microsoft JhengHei UI` alongside `Microsoft YaHei UI` for crisp High-DPI rendering across all locales.
- **Multilingual Documentation**: Added complete English, Traditional Chinese, and Simplified Chinese `README` (with real-world per-appraisal token/cost benchmarks and $10 Google AI Pro monthly credit setup) and `CHANGELOG` files.

---

## [v1.0.0] - 2026-12-07 — Initial Release (Cyber Deckard Cain Live)

### ✨ Core Features
- **Zero-Focus, Click-Through Diablo II Overlay (`PySide6` + `Win32 API`)**:
  - `<50ms` instant corner mini-strip (`🔍 Appraising...`) expanding smoothly into a 4-tier verdict card with countdown bar and smooth opacity fade-out.
  - Native Win32 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW` + `WDA_EXCLUDEFROMCAPTURE` so the overlay never steals D2R focus, passes mouse clicks straight through, and hides itself from subsequent screenshots.
- **Dual Background Gamepad Triggers & Global Hotkeys**: Simultaneous **`L3 + R3` combo (200ms tolerance / 1.5s cooldown)** + native PlayStation **`Touchpad` 0.6s hold**, automatic hotplug reconnection, and `F9` / `Esc` keyboard shortcuts.
- **Full-Screen Live Stats Panel Fusion (`Gemini 4 Hydrogen` + `medium` thinking)**: Reads open Character & Advanced Stats panels (`IAS / FCR / FHR / Leech / Res / Absorb`) to compute exact frame breakpoint shifts, overriding static profile text, backed by 7 D2R SSF anti-hallucination iron laws.

---

## 🕳️ v1.0 Real-World Engineering Pitfalls & Postmortem

### Pitfall 1: `--windowed` `.exe` Failing CI Smoke Tests Due to Async PowerShell Detach
- **Root Cause**: PyInstaller `console=False` builds an `IMAGE_SUBSYSTEM_WINDOWS_GUI` binary. Invoking `./D2R-ClownRadar.exe` directly in Windows PowerShell detaches immediately in 0ms while the `--onefile` bootloader is still unpacking `_MEIxxxxxx` (~2s), causing file assertions to fail prematurely.
- **Fix**: Used `Start-Process -Wait -PassThru` in CI and added `pygame.quit()` on shutdown for deterministic exit codes.

### Pitfall 2: Downloaded ZIP Prompting for a Non-Existent "Password"
- **Root Cause**: (1) Uploading an already-zipped archive to `actions/upload-artifact@v4` produced a nested `.zip`-inside-`.zip` with quirky PowerShell `Compress-Archive` headers that confuse macOS Archive Utility / Windows Explorer; (2) `upx=True` on unsigned PyInstaller binaries triggered Windows Defender stream locks during extraction, misreported as "encrypted/password required."
- **Fix**: Uploaded raw directory contents to `upload-artifact@v4`, switched GitHub Release packaging to standard `7z a -tzip`, and set `upx=False`.

### Pitfall 3: `402 Prepayment Credits Depleted` Despite Having `$10 Eligible GCP Credits`
- **Root Cause**: Google AI Studio **Prepay** billing enforces a `$0.00` cash balance gate—even with `$10 eligible GCP credits` from Google AI Pro attached, requests return `402` while cash `Credit balance == $0.00`.
- **Fix**: Either hold a small `>$0` baseline balance (with Auto-reload OFF, after which promotional $10 monthly credits are consumed first), or generate a key inside an unbilled `Free tier` AI Studio project.

### Pitfall 4: `504 Deadline Expired` on High-Reasoning Models (Not a Firewall Block)
- **Root Cause**: `504 DEADLINE_EXCEEDED` came from Google's backend cutting off long default `HIGH` reasoning chains at our old `25s` `X-Server-Timeout` header, not proxy failure.
- **Fix**: Upgraded default model to **`gemini-4-hydrogen`** with tunable `thinking_level` (`"medium"` default), extended client timeout to `90s`, and auto-synced OS proxy settings via `urllib.request.getproxies()`.

### Pitfall 5: Trade-League Snobbery & "12-Slot Sharkskin Belt" Hallucinations
- **Fix**: Upgraded to Gemini 4 + codified Exceptional/Elite 16-slot belt mechanics, low-Str SSF leveling realism, and **Full-Screen Live Panel Fusion** so live character level, resistances, and IAS/FCR/FHR totals drive breakpoint math directly.

### Pitfall 6: Missing `CONTROLLER_BUTTON_TOUCHPAD` Constant in `pygame 2.6`
- **Fix**: `pygame 2.6.1` bundles SDL `2.28.4` (`CONTROLLER_BUTTON_MAX = 21`) without exposing Python's `CONTROLLER_BUTTON_TOUCHPAD` attribute; bridged directly to SDL enum value `20` across both event edges and 60Hz state polling.
