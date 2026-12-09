# Changelog & 實戰踩坑實錄

> 🌐 **語言 / Language**：[🇨🇳 简体中文](CHANGELOG.md) | **🇹🇼 繁體中文** | [🇺🇸 English](CHANGELOG.en.md)

本專案遵循語意化版本規範（Semantic Versioning）。

---

## [v1.2.0] - 2026-12-10 — 單機唯讀記憶體增強：右上角弓箭彈藥 HUD & 本地八卦女武神裝備

### ✨ 新增與改進
- **右上角防撞車弓箭/弩箭彈藥即時微縮 HUD（`src/ammo_hud.py`）**：
  - 預設錨定於遊戲視窗右上角（`ammo_hud_margin_right: 140`, `ammo_hud_margin_top: 108`，支援 `config.json` 即時微調），恰位於地區/難度文字下方、官方低耐久度小人與黃/紅缺箭圖示左側——視線自然順手且絕不與官方圖示重疊。
  - 500ms 背景無阻塞極速輪詢（`< 1ms`，不搶焦點、滑鼠穿透、`WDA_EXCLUDEFROMCAPTURE` 截圖隱身），即時顯示 **`🏹 500 (+438)`**（目前裝備箭矢 + 背包備用箭矢，自動排除城鎮儲物箱）。
  - 三段暗黑配色預警（正常暗金象牙白、`≤120` 琥珀黃、`≤40` 或射空 `0` 支時猩紅呼吸閃爍）；切換至術士/法師等非弓弩角色或返回大廳時自動隱藏，大卡片彈出時自動禮讓避開。
- **`F10` 本地零費用「八卦女武神裝備」暗黑風懸浮面板（`src/valkyrie_gossip.py`）**：
  - 按 `F10` 或系統匣選單一鍵彈出目前存活女武神的真實伺服器端血量（如 `3826 / 3784`）、全身 7 件隨機藍/黃裝底材、折算後面板傷害/防禦、毒素秒傷換算，以及大獎詞條高亮（`★` 傷害加深 / 衰老 / 霜之新星 / 殘忍高 ED% / 高跑 / 高抗 / MF）與本地老鳥一句話總評。
- **底層 D2R `3.4.29496.0`（術士 DLC）唯讀記憶體引擎突破（`src/memory_probe.py`）**：
  - 嚴格唯讀 `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION`，預設關閉（`memory_probe_enabled: false`），並於系統匣右鍵選單提供一鍵勾選開關。
  - 完整逆向適配 D2R 3.4 擴容後的 `0x240` 位元組 `D2StatListExStrc` 與 24 位元組 `<QQQ` `D2StatArrayStrc`，徹底杜絕穿戴裝備詞綴串台與背包護身符槽位誤判。
- **體驗優化**：預設卡片停留時間加倍至 `24 秒`，漸隱動畫延長至 `840ms`。

### 🐛 Bug 修復
- **修復熱重載設定誤報格式錯誤（`tr() got multiple values for argument 'lang'`）**：將 `tr(lang, key, /, **kwargs)` 升級為 PEP 570 僅限位置參數簽章並將 `reload_ok_b2` 佔位符更名為 `{ui_lang}`；同時收窄例外捕捉範圍，僅於 `json.JSONDecodeError` 時提示 `config.json` 語法有誤，其餘非 JSON 例外如實顯示「程式內部錯誤」並將完整 Traceback 寫入 `app.log`。

---

## [v1.1.0] - 2026-12-07 — 原生多語言支援（繁中 / 簡中 / 英文）與費用指南

### ✨ 新增與改進
- **全鏈路三語國際化（`zh-TW` / `zh-CN` / `en`）**：
  - `config.json` 新增 `"language": "auto"`（支援 `auto` 自動偵測 Windows/macOS 系統語言，或明確指定 `zh-TW`、`zh-CN`、`en`）。
  - 系統匣右鍵選單新增 **「語言 / Language」** 子選單，一鍵即時切換懸浮窗徽章、選單文字、錯誤提示、賽博迪卡·凱恩道地繁中術語（高施/高跑/打擊恢復/粉碎打擊/鑲材/賣恰西），以及未修改過的預設 `account_profile` 與 `rules.md` 範本（玩家自訂內容會安全保留）。
  - 支援**跨語種看圖鑑寶**（不論遊戲畫面是繁中、簡中或英文，皆可強制以指定語言輸出）。
  - 懸浮窗字體棧加入 `Microsoft JhengHei UI`（微軟正黑體）與 `Segoe UI`，高解析度螢幕渲染清晰銳利。
- **文件體系升級**：新增繁中、簡中、英文三套完整 `README`（含單次鑑寶實測成本與 $10 Pro 贈金試算表）及三語 `CHANGELOG`。

---

## [v1.0.0] - 2026-12-07 — 初代正式版（賽博迪卡·凱恩滿血上線）

### ✨ 核心功能特色
- **暗黑2原生風無焦點懸浮窗（`PySide6` + `Win32 API`）**：`<50ms` 秒彈 `🔍 正在鑑寶...` 迷你條，平滑展開四檔配色判決卡片並倒數淡出；注入 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW` 確保 **100% 不搶遊戲焦點、滑鼠穿透、不斷手把連招**，並透過 `WDA_EXCLUDEFROMCAPTURE` 實現後續截圖自隱身。
- **手把背景雙保險 + 鍵盤全域熱鍵**：支援 **`L3 + R3` 同按（200ms 容差 / 1.5s 冷卻）**、PS 原生手把 **`Touchpad` 長按 `0.6s`**、藍牙/USB 熱插拔重連及鍵盤 `F9` / `Esc`。
- **全螢幕實機面板聯動精算（`Gemini 4 Hydrogen` + `medium` 深度思考）**：聯動辨識同畫面角色面板與「檢視進階屬性」精算檔位斷點與抗性缺口，實機畫面數值 100% 優先於靜態文字檔案；內建 7 大暗黑2底層防幻覺與單機自強（SSF）鐵律。

---

## 🕳️ v1.0 開發與實機聯調踩坑實錄（後來者避坑指南）

### 坑 1：Windows `--windowed` 單檔 `.exe` 在 PowerShell CI 冒煙測試中「秒退假掛」
- **根因**：`console=False` 產生 `SUBSYSTEM:WINDOWS` GUI 程式，PowerShell 直接執行 `./GuiApp.exe` 不會同步等待，0ms 立即往下檢查檔案，而此時單檔包還在背景解壓縮（約 2 秒）。
- **解法**：改用 `Start-Process -Wait -PassThru` 同步等待結束碼，並在結束時補齊 `pygame.quit()`。

### 坑 2：下載的建置包解壓縮彈窗提示「需要密碼」
- **根因**：① `actions/upload-artifact@v4` 會自動打包 `.zip`，先前已執行 `Compress-Archive` 導致「雙層套娃 zip」與標頭相容問題；② `upx=True` 壓縮未簽章 `.exe` 易觸發 Windows Defender 鎖死檔案流，內建解壓縮器讀不到流即誤報需要密碼。
- **解法**：Artifact 直接上傳裸資料夾消除套娃；Release 改用標準 `7z a -tzip`；Spec 關閉 `upx=False`。

### 坑 3：Google AI Pro 明明送了 `$10 eligible GCP credits`，呼叫 API 卻報 `402`
- **根因**：AI Studio 的 **Prepay（預儲值）** 帳單存在 `$0` 餘額鎖死牆——現金 `Credit balance` 為 `$0.00` 時閘道直接拒單報 `402`。
- **解法**：預儲最低檔（如 $5，關閉 Auto-reload）使餘額 `> $0` 頂開閘門，此後**自動 100% 優先扣抵每月送的 $10 贈金**；或新建不綁帳單的純 `Free tier` 專案。

### 坑 4：模型退役與預設高思考撞 `25s` 報 `504`（並非代理被擋）
- **根因**：`504` 是 Google 伺服器端超時切斷（舊版 `X-Server-Timeout: 25` 撞上長推理鏈），而非本機連線失敗。
- **解法**：升級預設模型至 **`gemini-4-hydrogen`**，預設配 `thinking_level="medium"`，放寬超時至 `90 秒`，並自動讀取系統代理環境變數。

### 坑 5：雲玩家幻覺（「鯊皮腰帶只有 12 格」）與單面板盲人摸象
- **解法**：升級 Gemini 4 大腦 + 寫死進階級腰帶天生 16 格與單機自強 SSF 鐵律 + 打通**全螢幕實機面板聯動**（優先讀取即時等級、四抗缺口與總 IAS/FCR/FHR 精算檔位）。

### 坑 6：`pygame 2.6` 漏匯出 PS 觸控板常數
- **解法**：透過 `getattr(pygame, "CONTROLLER_BUTTON_TOUCHPAD", 20)` 對接底層 SDL 2.28 列舉值 `20`，事件與輪詢雙通道防呆。
