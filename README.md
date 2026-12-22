# 🤡 D2R ClownRadar（暗黑2重制版 AI 毒舌鉴宝悬浮窗）

> 🌐 **语言 / Language**：**🇨🇳 简体中文** | [🇹🇼 繁體中文](README.zh-TW.md) | [🇺🇸 English](README.en.md)

专为 Windows 版 **《暗黑破坏神2：重制版》（Diablo II: Resurrected，兼容简/繁/英界面与术士 DLC）** 打造的桌面静默截屏 AI 鉴宝工具。

刷图或赌博出装时，只需按下手柄组合键或 `F9`，**无需切出游戏**，画面角落 **<50ms 即时响应**，原地弹出绝对不抢焦点的半透明暗黑风卡片，由「赛博迪卡·凯恩」结合你的角色实时属性面板毒舌判定它是 **【直接换上！】**、**【留！好货】**、**【备胎锁箱】** 还是 **【小丑卖店】**。

---

## ✨ 核心特性

- **🌐 原生三语支持（简体中文 / 繁體中文 / English）**：启动自动识别系统语言，也可通过托盘菜单 **「语言 / Language」** 或 `config.json` 一键实时切换界面、判决徽章、鉴宝黑话与默认规则模板（支持跨语种看图，如繁中/英文游戏界面直接输出简中或英文锐评）。
- **🛡️ 绝对不抢焦点 & 鼠标穿透 & 截图自隐身**：基于 `PySide6` + Win32 原生 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED`，弹窗绝不切出游戏、不断手柄连招；Win10 2004+ / Win11 启用 `WDA_EXCLUDEFROMCAPTURE`，连续重截绝不把旧卡片截进画面。
- **🎮 手柄后台双保险触发（同时生效不冲突）**：
  - **方案 1（全模式通用）**：同时按下 **`L3 + R3`**（左右摇杆下压，200ms 容差，1.5 秒冷却），兼容 PS 原生、Xbox 及 Steam / DS4Windows 模拟 XInput 模式。
  - **方案 2（PS 手柄原生模式）**：长按 **`Touchpad`（触摸板物理按键）0.6 秒** 触发，与游戏内短按开地图互不干扰。
  - 支持游戏途中蓝牙唤醒 / USB 热插拔自动重连。
- **📊 全屏实机面板联动精算**：若同屏打开了 **「角色面板」** 与 **「檢視進階屬性」**，AI 会自动读取实时等级、力敏、四抗缺口及总 IAS / FCR / FHR / 双吸数值，精算换装后是否掉档或跨档（实机面板优先级 100% 高于静态档案）。
- **🌐 术士 DLC 新货 & 3.3/3.4 翻新老暗金绿装自动联网交叉核验** *(v1.3 新增，默认开启)*：内置 Google Search Grounding 实时搜索工具。普通白板底材与蓝黄橙装直接毫秒级秒判（0 搜索消耗）；一旦遇到 **①《术士君临》DLC 新增暗金/绿装/魔导书/巨型远古珠宝/新符文之语**（如无序坠盒 `Entropy Locket`、地狱刑长的意志、基德的赌注），或 **② 3.3 / 3.4 官方重做盘活的 20 年老小丑暗金/绿装/符文之语**（如玛纳德 `+10% FCR`、依森哈德胸甲 `+25% 魔抗`、胜利者之丝绸 `30% IAS + 100% ED`、钢铁面纱 `+2 技能/物免/魔抗`、熔岩羊角 `无法冰冻`、5 孔弓 `永恒 Eternity`，且支持新旧掉落存量并存「眼见为实」），凯恩会**自动先联网查表核对最新官方变量区间与流派定位**（卡片右上角亮起 `🌐` 标记），彻底告别 20 年前旧记忆张口乱判小丑！
- **🏹 单机专属：右上角弓箭弹药实时 HUD & `F10` 八卦女武神 / 术士绑定恶魔透视** *(v1.2 / v1.4 新增，默认关闭，仅限离线单机自娱)*：
  - **防撞车弓箭/弩箭计数挂件**：实时显示 **`🏹 488 (+80)`**（当前箭袋剩余 + 随身背包备用箭矢），锚定于右上角黄金空位（不挡地图名、不撞官方低耐久/缺箭图标、打开手柄物品栏也严丝合缝），支持按全身携带总箭矢数 `≤120` 变黄、`≤40` 或射空 `0` 支变红闪烁预警，切非弓弩角色自动隐身。
  - **`F10` 零费用按职业智能透视召唤神宠**：
    - **亚马逊（女武神盲盒）**：一键弹出当前存活女武神的真实服务端血量、全身 7 件随机蓝/黄装备底材、折算面板伤害/防御与全词缀（高亮 `★` 伤害加深 / 衰老 / 霜之新星 / 愚人 / 高 ED% / 满抗 / 聚气技能）。
    - **术士（绑定野外恶魔 `Bind Demon` 全维度底裤）**：一键透视绑定恶魔的真实种族与 `mlvl`、血量（含 `3.2+` 封顶标注）/防御/真格挡率、**单锤真实物理伤害**（完整计入 `Lv.35` 束缚恶魔 `+900` 悔恨同款独立点伤、乌达兽 **`盾击重锤 2.0s眩晕`**、外源米山力量光环 ED 拆解、**`💥25%粉碎打击`** 与全系元素附伤）、**自动剥离火球宝宝「魔污怪」临时抗火光环后的六维净抗性**，以及隐藏头目词缀（`★ 诅咒 5%破物免`）与精确灵气等级（`神圣冰冻 / 狂热 / 专注 / 信念 / 活力` 等）！
- **⚙️ 外部热更新配置**：`config.json` 与 `rules.md` 完全外置，修改后右键托盘点击 **「重新加载配置」** 即刻生效，无需重新编译 `.exe`。

> [!WARNING]
> **⚠️ 战网联机安全警告（请勿在在线战网开启内存功能！）**
> - **默认状态（`memory_probe_enabled: false`）下，本工具 100% 为纯桌面截屏工具**，绝不调用 `OpenProcess`、绝不触碰 `D2R.exe` 进程内存。
> - **「弓箭弹药 HUD」与「`F10` 八卦女武神 / 术士绑定恶魔透视」需要读取单机内存**：尽管底层严格仅申请 `PROCESS_VM_READ` 纯只读权限（零内存写入、零 Hook、零 DLL 注入），但在线反作弊系统（Battle.net Warden）可能对任何跨进程读取内存的软件敏感。**玩战网在线号时请务必保持该开关关闭，仅限离线单机号（Offline Single-Player）自娱自乐开启！**

---

## 🚀 Windows 玩家 30 秒开箱即用（免装 Python）

1. 前往 GitHub [**Releases**](../../releases) 下载最新 `D2R-ClownRadar-Win64.zip`，解压到任意目录。
2. 双击运行 `D2R-ClownRadar.exe`，右键右下角系统托盘图标 -> **「打开配置文件 (config.json)」**。
3. 将 `"api_key"` 填入你的 [Google AI Studio Gemini API Key](https://aistudio.google.com/apikey) 并保存：
   ```json
   {
     "api_key": "AIzaSy...",
     "language": "auto",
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
4. 右键右下角托盘图标 -> 点击 **「重新加载配置」**（也可在托盘 **「语言 / Language」** 子菜单直接切换简/繁/英）。
5. 进游戏把光标悬停在装备上亮出属性面板（推荐顺手打开角色与进阶属性面板！），按下 **`L3 + R3`**、**长按触摸板 0.6s** 或 **`F9`** 即可鉴宝（按 **`Esc`** 可立即关闭卡片）！

> **💡 游戏显示模式提示**：建议在 D2R 视频设置中使用 **「窗口化全屏（无边框窗口）」** 或 **「窗口化」** 模式，以确保桌面悬浮层稳定置顶渲染。

---

## ⚙️ `config.json` 字段说明

| 字段 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `api_key` | `"YOUR_GEMINI_API_KEY_HERE"` | Gemini API Key（若未改也可读取系统环境变量 `GEMINI_API_KEY`） |
| `language` | `"auto"` | 界面与鉴宝输出语言：`auto`（自动检测）/ `zh-CN` / `zh-TW` / `en` |
| `model` | `"gemini-4-hydrogen"` | Gemini 4 高速主力（满血重型推理填 `"gemini-4-carbon"`，省流填 `"gemini-3.5-flash-lite"`） |
| `thinking_level` | `"medium"` | 思考深度档位：`low`（极速）/ `medium`（默认推荐，算档位抗性稳）/ `high`（深度推演） |
| `web_search_grounding` | `true` | 是否允许 AI 遇到《术士君临》DLC 新增或 3.3/3.4 官方翻新的暗金/绿装/魔导书/巨型珠宝/符文之语时自动调用 Google Search 联网查表核验（Gemini 4 付费账号每月自带 **5,000 次免费**联网检索额度，普通白板与蓝黄装备不触发检索） |
| `hotkey_keyboard` | `"f9"` | 键盘触发热键（支持 `f1`~`f12` 或组合键如 `ctrl+f9`、`alt+f9`） |
| `gamepad_combo_enabled` | `true` | 是否启用 `L3 + R3` 同时下压触发 |
| `gamepad_touchpad_long_press_sec` | `0.6` | PS 手柄触摸板按键长按触发秒数（设为 `0` 可单独关闭触摸板触发） |
| `overlay_position` | `"top_right"` | 悬浮窗角落位置：`top_right` / `top_left` / `bottom_right` / `bottom_left` |
| `overlay_width` | `440` | 鉴宝卡片宽度（像素，范围 `320`～`820`） |
| `display_seconds` | `24` | 卡片自动淡出前的停留秒数 |
| `memory_probe_enabled` | `false` | **（⚠️ 仅限离线单机号自娱！联网战网切勿开启）** 是否启用单机只读内存功能（右上角弓箭弹药 HUD & `F10` 女武神 / 术士绑定恶魔八卦；也可在托盘右键菜单一键勾选开关） |
| `memory_probe_hotkey` | `"f10"` | 开启单机内存功能后，按当前角色职业本地弹出「八卦女武神全身装备 / 术士绑定恶魔面板」卡片的快捷键（零 AI 费用） |
| `ammo_hud_enabled` | `true` | 开启单机内存功能时，是否在拿弓/弩时自动显示右上角弹药小挂件 |
| `ammo_hud_poll_ms` | `500` | 弹药数后台只读轮询间隔（毫秒，范围 `200`～`5000`） |
| `ammo_fast_cache_enabled` | `true` | 是否启用三级弹药指针热缓存（热路径单次仅 `~9–13` 次 `ReadProcessMemory`；设为 `false` 可在同一版本回退全表扫描做 A/B 对照测试） |
| `ammo_perf_stats_enabled` | `false` | 可选性能统计开关：设为 `true` 时在 `app.log` 定期（及热重载/关闭时）显式区分输出 `lifetime` 历史峰值与 `recent(window=N/1200)`（近 10 分钟滑动窗口）的 RPM 次数、命中率、P50/P95/P99/Max 耗时与失效原因（单次 `>=100ms` 慢轮询还会额外打印 `[AmmoSlowPoll]` 分段诊断） |
| `ammo_hud_margin_right` | `140` | 弹药挂件距窗口右边缘像素偏移（默认避开官方右侧缺箭/红耐久小人列） |
| `ammo_hud_margin_top` | `108` | 弹药挂件距窗口顶边缘像素偏移（默认避开右上角地图名/难度文字） |
| `ammo_low_warning` | `120` | **全身携带总弹药数（当前装备 + 背包备用）**低于等于该数量时切换为琥珀黄色预警（官方会在当前箭袋用尽时无缝自动装备背包备用箭袋，按总数预警可杜绝假警报） |
| `ammo_critical_warning` | `40` | **全身携带总弹药数（当前装备 + 背包备用）**低于等于该数量（含总计 `0` 支）时切换为猩红闪烁告警 |
| `account_profile` | *(多号自强档案)* | 你的主力大号、佣兵配装与储备小号说明，AI 会据此判断装备真实价值 |

---

## 💰 每次鉴定费实测试算 & Google AI Pro 白嫖指南

单次按键截屏鉴宝的典型消耗约为：**输入 ~2,900 tokens**（`<300KB` 全屏压缩图约 1,100 tokens + `rules.md` 铁律与角色档案约 1,800 tokens）+ **输出 ~1,000 tokens**（含 `medium` 档位抗性思考推演 + JSON 结构化结论）。

| 模型 (`model`) | 推荐场景 | 官方单价（输入 / 输出） | 按一次鉴定费（实测） | **$10 美元可鉴宝次数** |
| :--- | :--- | :--- | :--- | :--- |
| **`gemini-4-hydrogen`** *(默认首推)* | 高速主力，全屏算档位稳准狠 | `$1.50` / `$7.50` 每百万 tokens | **~$0.011**（约人民币 **8 分钱**） | **约 850 ～ 1,000 次** |
| **`gemini-3.5-flash-lite`** | 极致省流，刷牛场海量粗筛 | `$0.30` / `$2.50` 每百万 tokens | **~$0.002**（约人民币 **1.5 分钱**） | **约 4,500 ～ 5,000 次** |
| **`gemini-4-carbon`** | 满血重型大脑，疑难黄橙手工精算 | `$4.00` / `$20.00` 每百万 tokens | **~$0.028**（约人民币 **2 毛钱**） | **约 300 ～ 400 次** |

### 🎁 零成本吃满 Google AI Pro 订阅福利（防破产双保险）：
1. **每月白领 $10 额度**：订阅 **Google AI Pro** 的同账号登录 [Google AI Studio](https://aistudio.google.com/billing) 可通过 Google Developer Program **每月领取 $10 美元 GCP API 赠金**。*(注：若账单为 Prepay 预付费模式，需保持现金余额 `> $0` 如首充最低档 $5 押金并关闭 Auto-reload，系统会自动优先扣每月送的 $10 赠金)*。
2. **设置月度硬上限锁（Spend Cap）**：在 [AI Studio -> Spend 页面](https://aistudio.google.com/spend) 点击 **`Set spend cap`**（如设为 `$10`），到顶自动熔断，物理杜绝超支。
3. **纯零元免绑卡方案**：在 AI Studio 新建一个**不关联任何 Billing 账单**的项目生成 `Free tier` 免费 Key，永远不会产生账单。

---

## 🛠️ 开发者本地运行与自动打包

```bash
python3.11 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m src.main          # 启动程序
pytest -v                   # 运行单元测试
```

---

## 🔍 常见问题排错（完整实战踩坑详见 [CHANGELOG.md](CHANGELOG.md)）

- **查看日志**：右键托盘图标 -> **「查看运行日志 (app.log)」**，手柄识别型号、每次截屏体积耗时、代理检测与报错堆栈均实时记录。
- **报 `402 Your prepayment credits are depleted`**：Prepay 预付费账单需现金 `Credit balance > $0` 才会解锁总闸门（解锁后优先扣每月送的 $10 赠金）；或新建不绑账单的 `Free tier` 项目生成免费 Key。
- **报 `504 Deadline expired`**：通常并非代理被墙（被墙会报 `ConnectError`），而是高推理档位思考耗时较长；最新版已放宽至 90s 超时并自动同步 Clash 系统代理。
- **游戏内按热键无反应**：若以管理员身份启动了 D2R，请同样右键 `D2R-ClownRadar.exe` 选择 **「以管理员身份运行」**。
- **PS 手柄触摸板未识别**：若开启了 Steam 输入或 DS4Windows 将手柄伪装成了 Xbox 手柄，Windows 底层不暴露触摸板键，请直接使用 **`L3 + R3` 同按** 触发。
