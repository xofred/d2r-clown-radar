# Changelog & 实战踩坑实录

> 🌐 **语言 / Language**：**🇨🇳 简体中文** | [🇹🇼 繁體中文](CHANGELOG.zh-TW.md) | [🇺🇸 English](CHANGELOG.en.md)

本项目遵循语义化版本规范（Semantic Versioning）。

---

## [v1.2.0] - 2026-12-10 — 单机只读内存增强：右上角弓箭弹药 HUD & 本地八卦女武神装备

### ✨ 新增与改进
- **右上角防撞车弓箭/弩箭弹药实时微缩 HUD（`src/ammo_hud.py`）**：
  - 默认锚定在游戏窗口右上角（`ammo_hud_margin_right: 140`, `ammo_hud_margin_top: 108`，支持 `config.json` 实时微调），刚好位于场景/难度文字下方、官方低耐久小人与黄/红缺箭图标左侧——视线完全顺手且绝不与官方 UI 撞车。
  - 500ms 后台无阻塞极速轮询（`< 1ms`，零占焦点、鼠标穿透、`WDA_EXCLUDEFROMCAPTURE` 截图隐身），实时显示 **`🏹 500 (+438)`**（当前装备箭矢 + 背包备用箭矢，自动排除城镇储物箱箭袋）。
  - 三档暗黑配色预警（正常暗金象牙白、`≤120` 琥珀黄预警、`≤40` 或射空 `0` 支时猩红呼吸闪烁）；切到术士/法师等非弓弩角色或退回大厅时自动隐藏，大鉴宝/八卦卡片弹出时自动礼让避开。
- **`F10` 本地零费用「八卦女武神装备」暗黑风悬浮面板（`src/valkyrie_gossip.py`）**：
  - 按 `F10` 或托盘菜单一键弹出当前存活女武神的真实服务端血量（如 `3826 / 3784`）、全身 7 件随机蓝/黄装备底材、折算后面板伤害/防御、毒素秒伤换算，以及大奖词条高亮（`★` 伤害加深 / 衰老 / 霜之新星 / 残忍高 ED% / 高跑 / 高抗 / MF）与本地老鸟一句话总评。
- **底层 D2R `3.4.29496.0`（术士 DLC）只读内存引擎突破（`src/memory_probe.py`）**：
  - 严格只读 `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION`，默认关闭（`memory_probe_enabled: false`），并在系统托盘右键菜单提供一键勾选开关。
  - 完整逆向适配 D2R 3.4 扩容后的 `0x240` 字节 `D2StatListExStrc` 与 24 字节 `<QQQ` `D2StatArrayStrc`（分层提取 `BaseStats`、`pMyLastList` 随机词缀子表与 `+0xE8 FullStats`），彻底杜绝相邻穿戴装备词缀串台与背包护身符槽位误判。
- **体验优化**：默认卡片停留时间翻倍至 `24 秒`，渐隐淡出动画延长至 `840ms`。

### 🐛 Bug 修复
- **修复热重载配置误报格式错误（`tr() got multiple values for argument 'lang'`）**：将 `tr(lang, key, /, **kwargs)` 升级为 PEP 570 仅限位置参数签名并将 `reload_ok_b2` 占位符重命名为 `{ui_lang}`，根治参数名冲突；同时收窄异常捕获范围，仅在 `json.JSONDecodeError` 时提示 `config.json` 语法有误，非 JSON 内部异常如实提示「程序内部错误」并向 `app.log` 写入完整 Traceback。

---

## [v1.1.0] - 2026-12-07 — 原生多语言支持（简中 / 繁中 / 英文）与费用指南

### ✨ 新增与改进
- **全链路三语国际化（`zh-CN` / `zh-TW` / `en`）**：
  - `config.json` 新增 `"language": "auto"`（支持 `auto` 自动识别 Windows/macOS 系统语言，或显式指定 `zh-CN`、`zh-TW`、`en`）。
  - 系统托盘右键菜单新增 **「语言 / Language」** 子菜单，一键实时切换悬浮窗徽章、托盘菜单、错误提示、赛博迪卡·凯恩鉴宝黑话，以及未修改过的默认 `account_profile` 与 `rules.md` 模板（玩家自定义修改过的内容会被安全保留）。
  - 支持**跨语种看图鉴宝**（例如繁体中文或英文游戏画面，可强制输出简体中文、道地台湾繁中术语或地道英文 D2 社区黑话 `Charsi food / GG / SSF`）。
  - 悬浮窗字体栈扩充 `Microsoft JhengHei UI`（微軟正黑體）与 `Segoe UI`，确保简繁英高分屏渲染均锐利清晰。
- **文档体系升级**：新增三语完整版 `README`（含单次鉴宝实测成本与 $10 Pro 赠金试算表）及三语 `CHANGELOG`。

---

## [v1.0.0] - 2026-12-07 — 初代正式版（赛博迪卡·凯恩满血上线）

### ✨ 核心功能特性
- **暗黑2原生风无焦点悬浮窗（`PySide6` + `Win32 API`）**：
  - 采用 `rgba(18, 16, 15, 228)` 深黑曜石底色 + 暗金双层细边框，触发 `<50ms` 秒弹 `🔍 正在鉴宝...` 迷你条，返回后平滑展开四档配色判决卡片并带倒计时条自动淡出。
  - 注入 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW`，**100% 不抢游戏焦点、鼠标穿透、不断手柄连招**；启用 `WDA_EXCLUDEFROMCAPTURE` 实现后续截屏自隐身。
- **手柄后台双保险 + 键盘全局热键**：支持全模式通用的 **`L3 + R3` 同按（200ms 容差 / 1.5s 冷却）**、PS 原生手柄 **`Touchpad` 长按 `0.6s`**、蓝牙/USB 热插拔重连及键盘 `F9` / `Esc`。
- **全屏实机面板联动精算（`Gemini 4 Hydrogen` + `medium` 深度思考）**：联动识别同屏角色面板与「檢視進階屬性」精算档位断点与抗性缺口，实机画面数值 100% 优先于静态文字档案；内置 7 大暗黑2底层防幻觉与单机自强（SSF）铁律。

---

## 🕳️ v1.0 开发与实机联调踩坑实录（后来者避坑指南）

### 坑 1：Windows `--windowed` 单文件 `.exe` 在 PowerShell CI 冒烟测试中“秒退假挂”
- **根因**：`console=False` 生成的是 `SUBSYSTEM:WINDOWS` GUI 程序，PowerShell 直接执行 `./GuiApp.exe` 不会同步等待，0ms 立即往下跑断言，而此时单文件包还在后台解压（约 2 秒）。
- **解法**：改用 `Start-Process -Wait -PassThru` 同步等待退出码，并在退出时补齐 `pygame.quit()`。

### 坑 2：下载的构建包解压弹窗提示“需要密码”
- **根因**：① `actions/upload-artifact@v4` 会自动打包 `.zip`，此前先跑 `Compress-Archive` 导致“双层套娃 zip”与 `.NET ZipArchive` 头兼容问题；② `upx=True` 压缩未签名 `.exe` 易触发 Windows Defender 锁死文件流，自带解压器读不到流误报“需要密码”。
- **解法**：Artifact 直接上传裸目录消除套娃；Release 改用标准 `7z a -tzip`；Spec 关闭 `upx=False`。

### 坑 3：Google AI Pro 明明送了 `$10 eligible GCP credits`，调 API 却报 `402`
- **根因**：AI Studio 的 **Prepay（预充值）** 账单存在 `$0` 余额锁死墙——现金 `Credit balance` 为 `$0.00` 时网关直接拒单报 `402`。
- **解法**：预存最低档（如 $5，关闭 Auto-reload）使余额 `> $0` 顶开闸门，此后**自动 100% 优先扣每月送的 $10 赠金**；或新建不绑账单的纯 `Free tier` 项目。

### 坑 4：模型退役与默认高思考撞 `25s` 报 `504`（并非 Clash 被墙）
- **根因**：`504` 是谷歌服务端超时掐断（旧版 `X-Server-Timeout: 25` 撞上长推理链），而非本地连不上。
- **解法**：升级默认模型至 **`gemini-4-hydrogen`**，默认配 `thinking_level="medium"`，放宽超时至 `90 秒`，并自动读取 `urllib.request.getproxies()` 同步 Clash 系统代理。

### 坑 5：云玩家幻觉（“鲨皮腰带只有 12 格”）与单面板盲人摸象
- **解法**：升级 Gemini 4 大脑 + 焊死扩展级腰带天生 16 格与单机自强 SSF 铁律 + 打通**全屏实机面板联动**（优先读取实时等级、四抗缺口与总 IAS/FCR/FHR 精算档位）。

### 坑 6：`pygame 2.6` 漏导出 PS 触摸板常量
- **解法**：通过 `getattr(pygame, "CONTROLLER_BUTTON_TOUCHPAD", 20)` 精准对接底层 SDL 2.28 枚举值 `20`，事件与轮询双通道兜底。
