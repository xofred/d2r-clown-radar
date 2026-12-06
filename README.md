# 🤡 D2R ClownRadar（暗黑2重制版 AI 毒舌鉴宝悬浮窗）

专为 Windows 版 **《暗黑破坏神2：重制版》（Diablo II: Resurrected，繁中界面 / 含术士 DLC）** 打造的桌面静默截屏鉴宝工具。

刷图/赌博出装时只需手柄组合键或按一下 `F9`，无需切出游戏，画面角落 **<50ms 即时响应**，**3 秒内**弹出绝对不抢焦点的半透明暗黑风卡片，用最硬核的档位底材知识毒舌判定它是 **【直接换上！】**、**【留！好货】**、**【备胎锁箱】** 还是 **【小丑卖店】**。

---

## ✨ 核心特性

- **绝对不抢焦点 & 鼠标穿透**：基于 `PySide6` + Win32 原生 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED`，弹窗绝不切出游戏、绝不打断手柄连招；在 Win10 2004+ / Win11 下支持 `WDA_EXCLUDEFROMCAPTURE` 截图自隐身，连续重截不穿帮。
- **手柄双保险后台触发（同时生效不冲突）**：
  - **方案 1（全模式通用）**：同时按下 **`L3 + R3`**（左右摇杆下压，200ms 容差，1.5 秒防误触冷却），完美兼容 PS 原生、Xbox 及 Steam / DS4Windows 模拟 XInput 模式。
  - **方案 2（PS 手柄原生模式）**：长按 **`Touchpad`（触摸板物理按键）0.6 秒** 触发，与游戏内短按开地图/背包互不干扰。
  - 支持游戏途中手柄蓝牙唤醒 / USB 热插拔自动重连。
- **键盘热键备用**：默认 **`F9`** 立即截屏鉴宝（卡片显示时再按立即重截新装备；按 **`Esc`** 立即收起卡片且不影响游戏内关背包）。
- **外部热更新配置**：`config.json`（模型、热键、角色档案）与 `rules.md`（防幻觉暗黑2鉴宝铁律）完全外置，修改后右键托盘点击 **「重新加载配置」** 即刻生效，无需重编 `.exe`。

---

## 🚀 Windows 玩家 30 秒开箱即用（免装 Python）

1. 前往 GitHub **Actions**（或 **Releases**）下载最新 `D2R-ClownRadar-Win64.zip`，解压到任意纯英文或常规目录。
2. 打开解压目录中的 `config.json`（或先双击运行 `D2R-ClownRadar.exe`，右键右下角系统托盘图标 -> **「打开配置文件 (config.json)」**）。
3. 将 `"api_key"` 填入你的 [Google AI Studio Gemini API Key](https://aistudio.google.com/apikey) 并保存：
   ```json
   {
     "api_key": "AIzaSy...",
     "model": "gemini-4-hydrogen",
     "thinking_level": "medium",
     "hotkey_keyboard": "f9",
     "gamepad_combo_enabled": true,
     "gamepad_touchpad_long_press_sec": 0.6,
     "overlay_position": "top_right",
     "overlay_width": 440,
     "display_seconds": 12,
     "account_profile": "..."
   }
   ```
4. 右键右下角托盘图标 -> 点击 **「重新加载配置」**。
5. 进游戏把鼠标或手柄光标悬停在装备上亮出属性面板（支持与「目前裝備」同屏双面板对比！），按下 **`L3 + R3`**、**长按触摸板 0.6s** 或 **`F9`** 即可鉴宝！

> **💡 游戏显示模式提示**：建议在 D2R 视频设置中使用 **「窗口化全屏（无边框窗口）」** 或 **「窗口化」** 模式，以确保桌面悬浮层稳定置顶渲染。

---

## ⚙️ `config.json` 字段说明

| 字段 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `api_key` | `"YOUR_GEMINI_API_KEY_HERE"` | Gemini API Key（若未改也可读取系统环境变量 `GEMINI_API_KEY`） |
| `model` | `"gemini-4-hydrogen"` | Gemini 4 高速主力（满血重型推理可填 `"gemini-4-carbon"`，省流填 `"gemini-3.5-flash-lite"`） |
| `thinking_level` | `"medium"` | 思考深度档位：`low`（极速）/ `medium`（默认推荐，算档位抗性稳）/ `high`（深度推演） |
| `hotkey_keyboard` | `"f9"` | 键盘触发热键（支持 `f1`~`f12` 或组合键如 `ctrl+f9`、`alt+f9`） |
| `gamepad_combo_enabled` | `true` | 是否启用 `L3 + R3` 同时下压触发 |
| `gamepad_touchpad_long_press_sec` | `0.6` | PS 手柄触摸板按键长按触发秒数（设为 `0` 可单独关闭触摸板触发） |
| `overlay_position` | `"top_right"` | 悬浮窗角落位置：`top_right` / `top_left` / `bottom_right` / `bottom_left` |
| `overlay_width` | `440` | 鉴宝卡片宽度（像素，范围 `320`～`820`） |
| `display_seconds` | `12` | 卡片自动淡出前的停留秒数 |
| `account_profile` | *(多号自强档案)* | 你的主力大号、佣兵配装与储备小号说明，AI 会据此判断装备对你的真实价值 |

---

## 💰 每次鉴定费实测试算 & Google AI Pro 白嫖指南

单次按键截屏鉴宝的典型 Token 消耗约为：**输入 ~2,900 tokens**（`<300KB` 全屏压缩图约 1,100 tokens + `rules.md` 铁律与角色档案约 1,800 tokens）+ **输出 ~1,000 tokens**（含 `medium` 档位抗性思考推演 + JSON 结构化结论）。

按官方 API 标准定价折算实测成本如下：

| 模型 (`model`) | 推荐场景 | 官方单价（输入 / 输出） | 按一次鉴定费（实测） | **$10 美元可鉴宝次数** |
| :--- | :--- | :--- | :--- | :--- |
| **`gemini-4-hydrogen`** *(默认首推)* | 高速主力，全屏算档位稳准狠 | `$1.50` / `$7.50` 每百万 tokens | **~$0.011**（约人民币 **8 分钱**） | **约 850 ～ 1,000 次** |
| **`gemini-3.5-flash-lite`** | 极致省流，刷牛场海量粗筛 | `$0.30` / `$2.50` 每百万 tokens | **~$0.002**（约人民币 **1.5 分钱**） | **约 4,500 ～ 5,000 次** |
| **`gemini-4-carbon`** | 满血重型大脑，疑难黄橙手工精算 | `$4.00` / `$20.00` 每百万 tokens | **~$0.028**（约人民币 **2 毛钱**） | **约 300 ～ 400 次** |

### 🎁 怎么零成本吃满 Google AI Pro 订阅福利（防破产双保险）：
1. **每月白领 $10 额度**：如果你本身订了 **Google AI Pro**，用同账号登录 [Google AI Studio](https://aistudio.google.com/billing) 可通过 Google Developer Program **每月领取 $10 美元 GCP API 赠金**（足够每天鉴宝 30 件装备爽刷一整月）。*(注：若账单为 Prepay 预付费模式，需保持现金余额 `> $0` 如首充最低档 $5 押金并关闭 Auto-reload，系统会自动优先扣每月送的 $10 赠金)*。
2. **设置月度硬上限锁（Spend Cap）**：在 [AI Studio -> Spend 页面](https://aistudio.google.com/spend) 点击 **`Set spend cap`**（比如设为 `$10`），到顶自动熔断，物理杜绝月底超支。
3. **纯零元免绑卡方案**：在 AI Studio 新建一个**不关联任何 Billing 账单**的项目生成 `Free tier` 免费 Key，永远不可能产生任何账单。

---

## 🛠️ 开发者本地运行与自动打包（macOS / Windows）

```bash
# 1. 创建 Python 3.11+ 虚拟环境并安装依赖
python3.11 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. 启动程序（首次启动会自动生成本地 config.json）
python -m src.main

# 3. 运行单元测试
pytest -v
```

### GitHub Actions 自动构建发布
- 每次 `push` 到 `main` 分支（或在 GitHub 网页手动触发 `workflow_dispatch`），`.github/workflows/build-windows.yml` 会自动在 `windows-latest` 上编译单文件无黑框 `D2R-ClownRadar.exe` 并上传 `D2R-ClownRadar-Win64.zip` 产物。
- 推送版本标签（如 `git tag v1.0.0 && git push origin v1.0.0`）时，会自动创建 GitHub Release 并挂载 `D2R-ClownRadar-Win64.zip`。

---

## 🔍 常见问题排错（更多实战细节详见 [CHANGELOG.md](CHANGELOG.md)）

- **查看日志**：右键托盘图标 -> **「查看运行日志 (app.log)」**。手柄连接识别型号、每次截屏体积耗时、系统代理检测与 API 报错堆栈均实时刷盘记录。
- **报 `402 Your prepayment credits are depleted`（明明有 Google AI Pro 送的 $10 额度）**：Google AI Studio 预付费（Prepay）账单要求现金 `Credit balance > $0` 才会解锁总闸门（解锁后优先扣每月送的 $10 赠金）；若不想预存押金，可在 AI Studio 新建一个不绑 Billing 的纯 `Free tier` 项目生成免费 Key。
- **报 `504 Deadline expired`**：通常不是代理被墙（被墙会报 `ConnectError`），而是高推理模型思考超时；确保使用最新版程序（已放宽至 90s 超时并自动同步 Clash 系统代理），或将 `thinking_level` 调为 `"medium"` / `"low"`。
- **游戏内按热键无反应**：若以管理员权限启动了 D2R 或战网客户端，请同样右键 `D2R-ClownRadar.exe` 选择 **「以管理员身份运行」**（Windows UIPI 安全机制限制普通进程监听管理员窗口的全局热键）。
- **PS 手柄触摸板未识别**：若开启了 Steam 输入或 DS4Windows 将手柄完全伪装成了 Xbox 360 手柄，Windows 底层不会暴露 PS 触摸板按键，此时请直接使用 **`L3 + R3` 同按** 触发。
