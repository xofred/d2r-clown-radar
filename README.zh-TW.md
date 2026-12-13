# 🤡 D2R ClownRadar（暗黑2獄火重生 AI 毒舌鑑寶懸浮窗）

> 🌐 **語言 / Language**：[🇨🇳 简体中文](README.md) | **🇹🇼 繁體中文** | [🇺🇸 English](README.en.md)

專為 Windows 版 **《暗黑破壞神II：獄火重生》（Diablo II: Resurrected，完美相容繁/簡/英介面與術士 DLC）** 打造的桌面靜默截圖 AI 鑑寶工具。

刷圖或賭博出裝時，只需按下手把組合鍵或 `F9`，**無需切出遊戲**，畫面角落 **<50ms 即時響應**，原地彈出絕對不搶焦點的半透明暗黑風卡片，由「賽博迪卡·凱恩」結合你的角色即時屬性面板毒舌判定它是 **【直接換上！】**、**【留！好貨】**、**【備胎鎖箱】** 還是 **【小丑賣店】**。

---

## ✨ 核心特色

- **🌐 原生三語支援（繁體中文 / 简体中文 / English）**：啟動自動偵測系統語言，亦可透過右下角系統匣選單 **「語言 / Language」** 或 `config.json` 一鍵即時切換介面、判決徽章、道地繁中術語（高施/高跑/粉碎打擊/鑲材/賣恰西）與預設規則範本。
- **🛡️ 絕對不搶焦點 & 滑鼠穿透 & 截圖自隱身**：基於 `PySide6` + Win32 原生 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED`，彈窗絕不切出遊戲、不中斷手把操作；Win10 2004+ / Win11 啟用 `WDA_EXCLUDEFROMCAPTURE`，連續重截絕不把舊卡片截入畫面。
- **🎮 手把背景雙保險觸發（同時生效不衝突）**：
  - **方案 1（全模式通用）**：同時按下 **`L3 + R3`**（左右搖桿下壓，200ms 容差，1.5 秒冷卻），相容 PS 原生、Xbox 及 Steam / DS4Windows 模擬 XInput 模式。
  - **方案 2（PS 手把原生模式）**：長按 **`Touchpad`（觸控板實體按鍵）0.6 秒** 觸發，與遊戲內短按開地圖互不干擾。
  - 支援遊戲途中藍牙喚醒 / USB 熱插拔自動重連。
- **📊 全螢幕實機面板聯動精算**：若同畫面開啟了 **「角色面板」** 與 **「檢視進階屬性」**，AI 會自動讀取即時等級、力敏、四抗缺口及總 IAS / FCR / FHR / 雙吸數值，精算換裝後是否掉檔或跨檔（實機面板優先級 100% 高於靜態文字檔案）。
- **🌐 術士 DLC 新貨 & 3.3/3.4 翻新老暗金套裝自動聯網交叉核驗** *(v1.3 新增，預設開啟)*：內建 Google Search Grounding 即時搜尋工具。普通白板鑲材與藍黃橘裝直接秒判（0 搜尋消耗）；一旦遇到 **①《術士君臨》DLC 新增暗金/套裝/魔導書/巨型遠古珠寶/新符文之語**（如無序墜盒 `Entropy Locket`、地獄刑長的意志、基德的賭注），或 **② 3.3 / 3.4 官方重做盤活的 20 年老小丑暗金/套裝/符文之語**（如瑪那得的治療 `+10% 高施`、依森哈德胸甲 `+25% 魔抗`、勝利者之絲綢 `30% 攻速 + 100% 增傷`、鋼鐵面紗 `+2 技能/物免/魔抗`、熔岩角羊 `無法冰凍`、5 孔弓 `永恆 Eternity`，且支援新舊存量並存「眼見為憑」），凱恩會**自動先聯網查表核對最新官方變數區間與流派價值**（卡片右上角亮起 `🌐` 標記），徹底告別 20 年前舊記憶張口誤殺好貨！
- **🏹 單機專屬：右上角弓箭彈藥即時 HUD & `F10` 八卦女武神全身裝備** *(v1.2 新增，預設關閉，僅限離線單機自娛)*：
  - **防撞車弓箭/弩箭計數掛件**：即時顯示 **`🏹 488 (+80)`**（目前箭袋剩餘 + 隨身背包備用箭矢），錨定於右上角黃金空位（不擋地區名、不撞官方低耐久/缺箭圖示、開啟手把物品欄亦嚴絲合縫），支援 `≤120` 變黃、`≤40` 或射空 `0` 支變紅閃爍預警，切非弓弩角色自動隱身。
  - **`F10` 零費用本地開盲盒看女武神詞條**：一鍵彈出目前存活女武神的真實伺服器端血量、全身 7 件隨機藍/黃裝底材、折算面板傷害/防禦與全詞綴（高亮 `★` 傷害加深 / 衰老 / 霜之新星 / 愚人 / 高 ED% / 滿抗 / 聚氣技能）。
- **⚙️ 外部熱重載設定**：`config.json` 與 `rules.md` 完全外置，修改後右鍵系統匣點選 **「重新載入設定」** 即刻生效，免重新編譯 `.exe`。

> [!WARNING]
> **⚠️ Battle.net 連線安全警告（請勿在線上戰網開啟記憶體功能！）**
> - **預設狀態（`memory_probe_enabled: false`）下，本工具 100% 為純桌面截圖工具**，絕不呼叫 `OpenProcess`、絕不觸碰 `D2R.exe` 程序記憶體。
> - **「弓箭彈藥 HUD」與「`F10` 八卦女武神裝備」需讀取單機記憶體**：儘管底層嚴格僅申請 `PROCESS_VM_READ` 純唯讀權限（零記憶體寫入、零 Hook、零 DLL 注入），但線上反作弊系統（Warden）可能對任何跨程序讀取記憶體的軟體敏感。**遊玩線上戰網角色時請務必保持此開關關閉，僅限離線單機角色（Offline Single-Player）自娛自樂開啟！**

---

## 🚀 Windows 玩家 30 秒開箱即用（免裝 Python）

1. 前往 GitHub [**Releases**](../../releases) 下載最新 `D2R-ClownRadar-Win64.zip`，解壓縮至任意資料夾。
2. 雙擊執行 `D2R-ClownRadar.exe`，右鍵點擊右下角系統匣圖示 -> **「開啟設定檔 (config.json)」**。
3. 將 `"api_key"` 填入你的 [Google AI Studio Gemini API Key](https://aistudio.google.com/apikey) 並儲存：
   ```json
   {
     "api_key": "AIzaSy...",
     "language": "zh-TW",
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
4. 右鍵右下角系統匣圖示 -> 點選 **「重新載入設定」**（亦可在選單 **「語言 / Language」** 直接勾選 `繁體中文 (zh-TW)`，未修改過的預設規則會自動切換為繁中版）。
5. 進遊戲將游標懸停於裝備上顯示屬性框（推薦順手打開角色與檢視進階屬性面板！），按下 **`L3 + R3`**、**長按觸控板 0.6s** 或 **`F9`** 即可鑑寶（按 **`Esc`** 可立即關閉卡片）！

> **💡 遊戲顯示模式提示**：建議在 D2R 視訊設定中使用 **「視窗化全螢幕（無邊框視窗）」** 或 **「視窗化」** 模式，以確保桌面懸浮層穩定置頂渲染。

---

## ⚙️ `config.json` 欄位說明

| 欄位 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `api_key` | `"YOUR_GEMINI_API_KEY_HERE"` | Gemini API Key（若未改亦可讀取系統環境變數 `GEMINI_API_KEY`） |
| `language` | `"auto"` | 介面與鑑寶輸出語言：`auto`（自動偵測）/ `zh-TW` / `zh-CN` / `en` |
| `model` | `"gemini-4-hydrogen"` | Gemini 4 高速主力（滿血重型推理填 `"gemini-4-carbon"`，省流填 `"gemini-3.5-flash-lite"`） |
| `thinking_level` | `"medium"` | 思考深度檔位：`low`（極速）/ `medium`（預設推薦，算檔位抗性穩）/ `high`（深度推演） |
| `web_search_grounding` | `true` | 是否允許 AI 遇到《術士君臨》DLC 新增或 3.3/3.4 官方翻新的暗金/套裝/魔導書/巨型珠寶/符文之語時自動呼叫 Google Search 聯網查表核驗（Gemini 4 付費帳號每月自帶 **5,000 次免費**聯網檢索額度，普通白板與藍黃裝不觸發檢索） |
| `hotkey_keyboard` | `"f9"` | 鍵盤觸發熱鍵（支援 `f1`~`f12` 或組合鍵如 `ctrl+f9`、`alt+f9`） |
| `gamepad_combo_enabled` | `true` | 是否啟用 `L3 + R3` 同時下壓觸發 |
| `gamepad_touchpad_long_press_sec` | `0.6` | PS 手把觸控板按鍵長按觸發秒數（設為 `0` 可單獨關閉觸控板觸發） |
| `overlay_position` | `"top_right"` | 懸浮窗角落位置：`top_right` / `top_left` / `bottom_right` / `bottom_left` |
| `overlay_width` | `440` | 鑑寶卡片寬度（像素，範圍 `320`～`820`） |
| `display_seconds` | `24` | 卡片自動淡出前的停留秒數 |
| `memory_probe_enabled` | `false` | **（⚠️ 僅限離線單機自娛！線上戰網切勿開啟）** 是否啟用單機唯讀記憶體功能（右上角弓箭彈藥 HUD & `F10` 女武神八卦；亦可於系統匣右鍵選單一鍵勾選開關） |
| `memory_probe_hotkey` | `"f10"` | 開啟單機記憶體功能後，本地彈出「八卦女武神全身裝備」卡片的快捷鍵（零 AI 費用） |
| `ammo_hud_enabled` | `true` | 開啟單機記憶體功能時，是否在拿弓/弩時自動顯示右上角彈藥小掛件 |
| `ammo_hud_poll_ms` | `500` | 彈藥數背景唯讀輪詢間隔（毫秒，範圍 `200`～`5000`） |
| `ammo_fast_cache_enabled` | `true` | 是否啟用三級彈藥指標熱快取（熱路徑單次僅 `~9–13` 次 `ReadProcessMemory`；設為 `false` 可在同一版本回退全表掃描做 A/B 對照測試） |
| `ammo_perf_stats_enabled` | `false` | 可選效能統計開關：設為 `true` 時於 `app.log` 定期（及熱重載/關閉時）顯式區分輸出 `lifetime` 歷史峰值與 `recent(window=N/1200)`（近 10 分鐘滑動視窗）的 RPM 次數、命中率、P50/P95/P99/Max 耗時與失效原因（單次 `>=100ms` 慢輪詢亦會額外列印 `[AmmoSlowPoll]` 分段診斷） |
| `ammo_hud_margin_right` | `140` | 彈藥掛件距視窗右邊緣像素偏移（預設避開官方右側缺箭/紅耐久小人列） |
| `ammo_hud_margin_top` | `108` | 彈藥掛件距視窗頂邊緣像素偏移（預設避開右上角地區名/難度文字） |
| `ammo_low_warning` | `120` | **全身攜帶總彈藥數（目前裝備 + 背包備用）**低於等於該數量時切換為琥珀黃色預警（官方會在目前箭袋用盡時無縫自動裝備背包備用箭袋，按總數預警可杜絕假警報） |
| `ammo_critical_warning` | `40` | **全身攜帶總彈藥數（目前裝備 + 背包備用）**低於等於該數量（含總計 `0` 支）時切換為猩紅閃爍告警 |
| `account_profile` | *(多號自強檔案)* | 你的主力大號、傭兵配裝與儲備小號說明，AI 會據此判斷裝備真實價值 |

---

## 💰 每次鑑定費實測試算 & Google AI Pro 額度指南

單次按鍵截圖鑑寶的典型消耗約為：**輸入 ~2,900 tokens**（`<300KB` 全螢幕壓縮圖約 1,100 tokens + `rules.md` 鐵律與角色檔案約 1,800 tokens）+ **輸出 ~1,000 tokens**（含 `medium` 檔位抗性思考推演 + JSON 結構化結論）。

| 模型 (`model`) | 推薦場景 | 官方單價（輸入 / 輸出） | 按一次鑑定費（實測） | **$10 美元可鑑寶次數** |
| :--- | :--- | :--- | :--- | :--- |
| **`gemini-4-hydrogen`** *(預設首推)* | 高速主力，全螢幕算檔位穩準狠 | `$1.50` / `$7.50` 每百萬 tokens | **~$0.011**（約 **NT$ 0.35 / HK$ 0.08**） | **約 850 ～ 1,000 次** |
| **`gemini-3.5-flash-lite`** | 極致省流，刷牛場海量粗篩 | `$0.30` / `$2.50` 每百萬 tokens | **~$0.002**（約 **NT$ 0.06 / HK$ 0.015**） | **約 4,500 ～ 5,000 次** |
| **`gemini-4-carbon`** | 滿血重型大腦，疑難黃橘手工精算 | `$4.00` / `$20.00` 每百萬 tokens | **~$0.028**（約 **NT$ 0.90 / HK$ 0.22**） | **約 300 ～ 400 次** |

### 🎁 零額外成本善用 Google AI Pro 訂閱福利（防超支雙保險）：
1. **每月領取 $10 額度**：訂閱 **Google AI Pro** 的同帳號登入 [Google AI Studio](https://aistudio.google.com/billing)，可透過 Google Developer Program **每月領取 $10 美元 GCP API 贈金**。*(註：若帳單為 Prepay 預付模式，需保持現金餘額 `> $0` 如首儲最低檔 $5 押金並關閉 Auto-reload，系統會自動優先扣抵每月送的 $10 贈金)*。
2. **設定月度硬上限鎖（Spend Cap）**：在 [AI Studio -> Spend 頁面](https://aistudio.google.com/spend) 點選 **`Set spend cap`**（如設為 `$10`），到頂自動熔斷，徹底杜絕超支。
3. **純零元免綁卡方案**：在 AI Studio 建立一個**不關聯任何 Billing 帳單**的新專案產生 `Free tier` 免費 Key，永遠不會產生帳單。

---

## 🛠️ 開發者本機執行與測試

```bash
python3.11 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m src.main          # 啟動程式
pytest -v                   # 執行單元測試
```

---

## 🔍 常見問題排錯（完整實戰踩坑詳見 [CHANGELOG.zh-TW.md](CHANGELOG.zh-TW.md)）

- **檢視日誌**：右鍵系統匣圖示 -> **「檢視執行日誌 (app.log)」**，手把連線型號、每次截圖體積耗時、代理偵測與錯誤堆疊均即時寫入。
- **報 `402 Your prepayment credits are depleted`**：Prepay 預付帳單需現金 `Credit balance > $0` 才會解鎖閘門（解鎖後優先扣每月送的 $10 贈金）；或新建不綁帳單的 `Free tier` 專案產生免費 Key。
- **報 `504 Deadline expired`**：通常並非網路被擋，而是高推理檔位思考耗時較長；最新版已放寬至 90s 超時並自動同步系統代理。
- **遊戲內按熱鍵無反應**：若以系統管理員身分啟動 D2R，請同樣右鍵 `D2R-ClownRadar.exe` 選擇 **「以系統管理員身分執行」**。
- **PS 手把觸控板未辨識**：若開啟了 Steam 輸入或 DS4Windows 將手把偽裝成 Xbox 手把，Windows 底層不暴露觸控板鍵，請直接使用 **`L3 + R3` 同按** 觸發。
