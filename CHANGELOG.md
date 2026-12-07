# Changelog & 实战踩坑实录

> 🌐 **语言 / Language**：**🇨🇳 简体中文** | [🇹🇼 繁體中文](CHANGELOG.zh-TW.md) | [🇺🇸 English](CHANGELOG.en.md)

本项目遵循语义化版本规范（Semantic Versioning）。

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
