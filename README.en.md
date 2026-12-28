# 🤡 D2R ClownRadar — AI Loot Appraisal Overlay for Diablo II: Resurrected

> 🌐 **Language / 语言**: [🇨🇳 简体中文](README.md) | [🇹🇼 繁體中文](README.zh-TW.md) | **🇺🇸 English**

A zero-focus-stealing, click-through Windows desktop overlay for **Diablo II: Resurrected (including the Warlock DLC)** powered by Google's multimodal Gemini 4 API.

Hover over any item in-game, press **`L3 + R3`** on your controller (or **`F9`** on keyboard), and a semi-transparent Diablo-styled card appears in the corner within **<50ms**—delivering a mechanically accurate, brutally honest "Cyber Deckard Cain" verdict (**`[EQUIP NOW!]`**, **`[GG! KEEP]`**, **`[STASH IT]`**, or **`[CHARSI FOOD]`**) without ever alt-tabbing or interrupting controller inputs.

---

## ✨ Key Features

- **🌐 Native Tri-Language Support (`English` / `简体中文` / `繁體中文`)**: Auto-detects OS language on startup, or switch live anytime from the System Tray **`Language`** menu or `config.json`. Even translates cross-language screenshots on the fly (e.g., appraise Chinese/Korean/English D2R tooltips in idiomatic English D2 slang!).
- **🛡️ Zero Focus Stealing, Click-Through & Screenshot-Invisible**: Built on `PySide6` + Win32 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED` so D2R never loses focus and mouse clicks pass straight through. Uses Win10 2004+ / Win11 `WDA_EXCLUDEFROMCAPTURE` so re-triggering never captures the previous overlay card.
- **🎮 Dual Background Gamepad Triggers (Simultaneous & Conflict-Free)**:
  - **Universal Mode**: Press **`L3 + R3`** together (200ms tolerance, 1.5s anti-mispress cooldown)—works across Xbox, Steam Input, DS4Windows XInput, and native PlayStation controllers while D2R is in the foreground.
  - **Native PlayStation Mode**: Long-press the **`Touchpad` button for `0.6s`** (DualShock 4 / DualSense via SDL2 HIDAPI), coexisting cleanly with short-tap map toggles.
  - Automatic USB / Bluetooth wake-up hotplug detection.
- **📊 Full-Screen Live Stats Panel Fusion**: Open your **Character Sheet** and **Advanced Stats Panel** alongside the item tooltip—Cyber Deckard Cain reads your live Level, Str/Dex, 4 Resistances, and total IAS / FCR / FHR / Leech / Absorb to calculate exact **frame breakpoint shifts** (live on-screen stats 100% override static profile text!).
- **📈 `F11` / `Shift + F11` / Gamepad `Select + R3` Session Report, Career ROI Ledger & Pure-Field Combat Overlay** *(New in v1.5–v1.7)*:
  - **Universal Session & Cross-Session Career Ledgers (100% Battle.net-Safe Zero-Memory Mode Supported)**: Press **`F11`** or **`Select + R3`** anytime for a 12-second **Tonight's Session Report**, or press **`Shift + F11`** for a 16-second **`🏛️ Career Loot & ROI Ledger`** (flip seamlessly between both cards anytime, or press again / `Esc` to dismiss). Features multiset-aware tooltip fingerprint deduplication (with Horadric Cube socketing pass-through), empty-screen/error isolation, 4-tier verdict breakdown, GG Hit Rate & Keepable Rate, **🏆 Best Drop of the Session**, and a cross-session deduplicated **🏛️ Career Top 5 Trophy Hall of Fame** persisted locally in `stats.db`.
  - **Offline SSF Pure-Field Combat Telemetry & Hero/Zone ROI Rankings (v1.6 Town Pause + v1.7 Due-Diligence Leaderboards)**: When read-only memory mode is enabled, tracks all **137** D2R `LevelId` maps in real time (unifying Tal Rasha's 7 Tombs automatically) to split **`⚔️ Field` combat time** from **`🏠 Town` paused time** (stashing loot or gambling at Gheed never dilutes your true pace!), unlocking **Quick-Run counter & average pure-field run time**, **total kills / field kills per minute / 👑 Elites / 💀 Bosses**, **unsigned `uint32` `Lv.93+` pure-field XP/hour pace & Next-Level ETA (isolated per character)**, **localized combat-map drop provenance**, **live `🍀 MF%` & Mercenary RIP tracking**, plus cross-session **🧙 Hero Productivity Audit** and **🗺️ Top 5 Farming Zones ROI** leaderboards!
- **🌐 Live Google Search Grounding for Warlock DLC & Patch 3.3/3.4 Reworked Classic Items** *(New in v1.3, enabled by default)*: Ordinary bases, magic, and rare/crafted items appraise instantaneously with 0 search calls, while **① *Reign of the Warlock* DLC Uniques/Sets/Grimoires/Colossal Jewels/Runewords** (e.g., *Entropy Locket*, *Hellwarden's Will*, *Gheed's Wager*) and **② Patch 3.3 / 3.4 reworked 20-year-old classic Uniques/Sets/Runewords** (e.g., *Manald Heal* `+10% FCR`, *Isenhart's Case* `+25% Magic Res`, *Silks of the Victor* `30% IAS + 50-100% ED`, *Veil of Steel* `+2 Skills/DR/Magic Res`, *Lava Gout* `CBF`, 5os Bow *Eternity*, respecting pre-patch vs post-patch tooltip ground-truth!) trigger **live Google Search cross-verification** (`🌐` badge on card) so reworked gems are never dismissed by 20-year-old LoD autopilot!
- **🏹 Offline SSF Exclusive: Top-Right Bow Ammo Mini-HUD & `F10` Valkyrie / Warlock Bound Demon Inspector** *(New in v1.2 & v1.4, disabled by default, strictly for Offline Single-Player)*:
  - **Collision-Free Bow/Crossbow Ammo Counter**: Live **`🏹 488 (+80)`** pill (equipped quiver + backpack reserve quivers) anchored neatly in the top-right safe zone—clear of Area/Difficulty text, clear of official low-ammo/low-durability icons, and clear of the controller inventory border. Features total-ammo `<=120` amber and `<=40` (or `0` empty!) pulsing crimson alerts, and auto-hides on non-bow characters.
  - **Zero-Cost Class-Aware `F10` Companion Inspector**:
    - **Amazon (`Valkyrie Gear Gossip`)**: Instantly pops your living summoned Valkyrie's real server HP, all 7 hidden rolled Rare/Magic items in authentic Diablo quality colors, computed 2H damage/defense, and highlighted jackpot affixes (`★` Amplify Damage, Decrepify, Frost Nova, Fool's Mod, Cruel ED%, Charged Skills, Res, FRW, MF).
    - **Warlock (`Bound Demon Live Inspector`)**: Instantly reveals your wild Bound Demon's true species & `mlvl`, effective HP (`3.2+` cap callout) / Defense / true Block %, **exact single-hit melee & Smite stun damage** (incorporating `Bind Demon`'s Grief-style flat `+Damage` `Stat#111`, self vs. external Merc Might aura `%ED` split, **`💥25% Crushing Blow`**, Crit, Holy Freeze cold damage, and deduplicated `Spectral Hit` bonus damage), **6-way NET resistances stripping temporary Tainted Fire Resist aura inflation**, hidden boss `MonUMod` rolls (`★ Cursed 5% Amp`), and exact Aura skill levels!
- **⚙️ External Hot-Reloadable Config & Anti-Hallucination Rules**: Edit `config.json` (model, hotkeys, SSF roster profile) and `rules.md` (7 D2R mechanical iron laws: dagger 3os caps, `-30` WSM Mosaic claws, eth caster weapons, 16-slot exceptional belts, SSF realism) and reload live from the tray without recompiling.

> [!WARNING]
> **⚠️ Battle.net Online Safety Notice (Do NOT Enable Memory Probe Online!)**
> - **By default (`memory_probe_enabled: false`), D2R ClownRadar is 100% a pure desktop screenshot tool** (including `F9` appraisals, the `F11` / `Select+R3` Session Report, and the `Shift+F11` Career Loot & ROI Ledger)—it never calls `OpenProcess` and never touches `D2R.exe` process memory.
> - **The Bow Ammo HUD, `F10` Valkyrie / Warlock Bound Demon Inspector, and Quick-Run / Combat Efficiency Telemetry read local game memory**: Even though they strictly use `PROCESS_VM_READ` read-only access (zero memory writes, zero hooks, zero DLL injection), online anti-cheat (Battle.net Warden) may flag any third-party process reading game memory. **Keep `memory_probe_enabled: false` whenever playing on Battle.net Online—enable it strictly for Offline Single-Player (SSF) fun!**

---

## 🚀 30-Second Quick Start on Windows (No Python Needed)

1. Download the latest `D2R-ClownRadar-Win64.zip` from [**GitHub Releases**](../../releases) and extract it anywhere.
2. Launch `D2R-ClownRadar.exe`, right-click the system tray icon -> **`Open Config (config.json)`**.
3. Paste your [Google AI Studio Gemini API Key](https://aistudio.google.com/apikey) into `"api_key"` and save:
   ```json
   {
     "api_key": "AIzaSy...",
     "language": "en",
     "model": "gemini-4-hydrogen",
     "thinking_level": "medium",
     "hotkey_keyboard": "f9",
     "gamepad_combo_enabled": true,
     "gamepad_touchpad_long_press_sec": 0.6,
     "overlay_position": "top_right",
     "overlay_width": 440,
     "display_seconds": 24,
     "account_profile": "..."
   }
   ```
4. Right-click the tray icon -> **`Reload Config`** (or switch languages directly via **`Language -> English (en)`**).
5. Hover over an item in D2R (pro tip: open Character + Advanced Stats panels too!) and press **`L3 + R3`**, **hold PS Touchpad `0.6s`**, or press **`F9`**. Press **`Esc`** anytime to dismiss the card immediately.

> **💡 Display Mode Tip**: Run D2R in **Windowed** or **Borderless Windowed (Windowed Fullscreen)** mode so Windows DWM renders the topmost overlay cleanly above the game.

---

## ⚙️ `config.json` Reference

| Key | Default | Description |
| :--- | :--- | :--- |
| `api_key` | `"YOUR_GEMINI_API_KEY_HERE"` | Your Gemini API Key (falls back to `GEMINI_API_KEY` env var if unchanged) |
| `language` | `"auto"` | UI & Cain output language: `auto` / `en` / `zh-CN` / `zh-TW` |
| `model` | `"gemini-4-hydrogen"` | Fast Gemini 4 flagship (`"gemini-4-carbon"` for heavy reasoning, `"gemini-3.5-flash-lite"` for ultra-budget) |
| `thinking_level` | `"medium"` | Reasoning depth: `low` (fastest) / `medium` (recommended for breakpoint math) / `high` |
| `web_search_grounding` | `true` | Enable automatic Google Search grounding when appraising *Reign of the Warlock* DLC or Patch 3.3/3.4 reworked Uniques/Sets/Grimoires/Colossal Jewels/Runewords (Gemini 4 Paid Tier includes **5,000 free Grounding Queries/month**; ordinary blues/rares/bases consume 0 queries) |
| `hotkey_keyboard` | `"f9"` | Global keyboard trigger (`f1`–`f12` or combos like `ctrl+f9`, `alt+f9`) |
| `gamepad_combo_enabled` | `true` | Enable `L3 + R3` simultaneous stick-click trigger |
| `gamepad_touchpad_long_press_sec` | `0.6` | Hold duration (seconds) for PS Touchpad button (`0` disables touchpad trigger) |
| `overlay_position` | `"top_right"` | Screen corner: `top_right` / `top_left` / `bottom_right` / `bottom_left` |
| `overlay_width` | `440` | Overlay card width in logical pixels (`320`–`820`) |
| `display_seconds` | `24` | Auto-fade display duration in seconds |
| `stats_hotkey` | `"f11"` | Keyboard hotkey to pop / toggle closed the Sanctuary Session Battle & Loot Report (`""` disables keyboard hotkey) |
| `stats_gamepad_enabled` | `true` | Enable controller **`Select + R3`** chord/simultaneous press to pop / toggle closed the Session Report |
| `stats_display_seconds` | `12` | Auto-fade display duration in seconds for the Session Report card (`3`–`60`) |
| `career_hotkey` | `"shift+f11"` | Keyboard hotkey to pop / toggle closed the **`🏛️ Career Loot & ROI Ledger`** (cross-session Hero Productivity, Top 5 Farming Zones ROI & Trophy Hall of Fame; `""` disables) |
| `career_display_seconds` | `16` | Auto-fade display duration in seconds for the Career Ledger card (`3`–`60`) |
| `memory_probe_enabled` | `false` | **(⚠️ Offline Single-Player ONLY! Never enable on Battle.net Online)** Enable strict read-only memory features (top-right Bow Ammo counter, `F10` Valkyrie / Warlock Bound Demon Inspector, and Quick-Run / Kills / XP / MF / Mercenary telemetry in `F11` report; also toggleable via System Tray checkbox) |
| `memory_probe_hotkey` | `"f10"` | Hotkey to pop the instant class-aware local Valkyrie Rolled Gear / Warlock Bound Demon card (zero AI cost) when memory mode is enabled |
| `ammo_hud_enabled` | `true` | Automatically display the top-right Bow/Crossbow Ammo mini-HUD when `memory_probe_enabled` is `true` |
| `ammo_hud_poll_ms` | `500` | Background read-only ammo polling interval in ms (`200`–`5000`) |
| `ammo_fast_cache_enabled` | `true` | Enable 3-tier pointer hot cache (`~9–13` `ReadProcessMemory` calls/poll on cache hits; set `false` to run legacy full-table scans on the same binary for A/B benchmarking) |
| `ammo_perf_stats_enabled` | `false` | Optional telemetry toggle: when `true`, logs separated `lifetime` high-water marks and `recent(window=N/1200)` (10-min rolling window) `ReadProcessMemory` counts, hit rates, P50/P95/P99/Max latency, and invalidation reasons to `app.log` (plus single-event `[AmmoSlowPoll]` stage breakdowns for any poll `>=100ms`) |
| `ammo_hud_margin_right` | `140` | Right margin offset in logical px (clears D2R's official low-ammo/low-durability icon column) |
| `ammo_hud_margin_top` | `108` | Top margin offset in logical px (clears D2R's top-right Area/Difficulty text) |
| `ammo_low_warning` | `120` | Amber-yellow warning threshold evaluated against **total carried ammo (`equipped + backpack reserve`)**—D2R seamlessly auto-equips backpack quivers when your active quiver runs out, eliminating false alarms |
| `ammo_critical_warning` | `40` | Pulsing crimson alert threshold evaluated against **total carried ammo (`equipped + backpack reserve`)** (including `0` when completely out) |
| `account_profile` | *(SSF roster profile)* | Your main characters, merc setups, and planned alts for tailored advice |

---

## 💰 Per-Appraisal Cost Breakdown & $10 Monthly Pro Credit Guide

A typical full-screen appraisal consumes **~2,900 input tokens** (`<300KB` 1080p JPEG ≈ 1,100 tokens + `rules.md` & profile ≈ 1,800 tokens) and **~1,000 output tokens** (`medium` breakpoint reasoning + structured JSON).

| Model (`model`) | Best For | Standard Rate (Input / Output) | Real Cost per Appraisal | **Appraisals per $10 USD** |
| :--- | :--- | :--- | :--- | :--- |
| **`gemini-4-hydrogen`** *(Recommended)* | Fast flagship + accurate breakpoint math | `$1.50` / `$7.50` per 1M tokens | **~$0.011** (~1.1 cents) | **~850 – 1,000 appraisals** |
| **`gemini-3.5-flash-lite`** | Ultra-cheap speed-farming filter | `$0.30` / `$2.50` per 1M tokens | **~$0.002** (~0.2 cents) | **~4,500 – 5,000 appraisals** |
| **`gemini-4-carbon`** | Max IQ heavy reasoning for complex crafts | `$4.00` / `$20.00` per 1M tokens | **~$0.028** (~2.8 cents) | **~300 – 400 appraisals** |

### 🎁 How to Run It for $0 Extra Using Google AI Pro:
1. **Claim $10/month Free API Credits**: **Google AI Pro** subscribers receive **$10 USD/month** in GCP / Gemini API credits via the Google Developer Program inside [Google AI Studio Billing](https://aistudio.google.com/billing). *(Note: On Prepay billing accounts, Google requires a positive cash `Credit balance > $0`—e.g., a one-time $5 deposit with Auto-reload OFF—to unlock the gate; once above $0, your monthly $10 promotional credits are consumed first!)*
2. **Lock a Hard Monthly Spend Cap**: On [AI Studio -> Spend](https://aistudio.google.com/spend), click **`Set spend cap`** (e.g., `$10`) so billing automatically halts before touching your deposit.
3. **100% Cardless Free Tier**: Create a brand-new project in AI Studio **without** linking a Billing Account to generate a `Free tier` API key—physically impossible to incur charges.

---

## 🛠️ Local Development & Testing

```bash
python3.11 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m src.main          # Launch tray app
pytest -v                   # Run unit test suite
```

---

## 🔍 Troubleshooting (See [CHANGELOG.en.md](CHANGELOG.en.md) for Engineering Deep-Dives)

- **Inspect Logs**: Right-click tray icon -> **`View Log (app.log)`** for real-time controller detection, screenshot size/timing, proxy sync, and error tracebacks.
- **`402 Your prepayment credits are depleted`**: Prepay billing accounts block requests when `Credit balance == $0.00` even with `$10 eligible GCP credits`; add a small >$0 baseline balance or use an unbilled `Free tier` project key.
- **`504 Deadline expired`**: Usually server-side reasoning timeout rather than network blocking; v1.1+ extends the timeout to 90s and syncs OS system proxies automatically.
- **Hotkeys Ignored In-Game**: If D2R / Battle.net runs as Administrator, launch `D2R-ClownRadar.exe` as **Administrator** too (Windows UIPI).
- **PS Touchpad Not Firing**: If Steam Input or DS4Windows emulates an Xbox 360 controller, Windows hides the PS Touchpad button—use the universal **`L3 + R3`** combo instead.
