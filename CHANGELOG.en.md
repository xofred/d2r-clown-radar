# Changelog & Engineering Pitfalls Postmortem

> 🌐 **Language / 语言**: [🇨🇳 简体中文](CHANGELOG.md) | [🇹🇼 繁體中文](CHANGELOG.zh-TW.md) | **🇺🇸 English**

This project adheres to Semantic Versioning.

---

## [v1.2.0] - 2026-12-09 — Phase 2A Offline Read-Only Memory Probe (Bow Ammo & Valkyrie Gear Inspector)

### ✨ Added & Improved
- **Offline Read-Only Memory Probe (`src/memory_probe.py`, disabled by default via `memory_probe_enabled: false`)**:
  - Strictly uses `OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION)` and `ReadProcessMemory`—zero memory writes, zero hooks, zero DLL injection.
  - **Dual-Table Discovery (`Client UnitHashTable` + Single-Player Local `Server pGame`)**: Combines D2R 3.x module-base-relative (`[r14 + rax*8 + RVA]`) and RIP-relative AOB scanners with live bucket-chain scoring—crucial because summoned **Valkyrie** rolled Rare/Magic items reside only on the Server `UnitAny` rather than Client UI replicas.
  - Self-verifies `Inventory` magic signature (`0x01020304`), extracts Player quiver `Stat#70 Quantity` and full Valkyrie/Mercenary `StatList` affixes (including decoded Chance-to-Cast skill IDs like Amplify Damage & Decrepify) into `memory_probe.log`.
  - Added System Tray actions (`Probe D2R Memory`, `View Memory Log`) and optional `F10` hotkey.
- **UX Tuning**: Doubled default card display time to `24s` with a smoother `840ms` fade-out transition.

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
