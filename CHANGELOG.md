# Changelog & 实战踩坑实录

本项目遵循语义化版本规范（Semantic Versioning）。

---

## [v1.0.0] - 2026-12-07 — 初代正式版（赛博迪卡·凯恩满血上线）

### ✨ 核心功能特性
- **暗黑2原生风无焦点悬浮窗（`PySide6` + `Win32 API`）**：
  - 采用 `rgba(18, 16, 15, 228)` 深黑曜石底色 + 暗金双层细边框，触发 `<50ms` 秒弹 `🔍 正在鉴宝...` 迷你条，返回后平滑展开四档配色判决卡片（`UPGRADE` 亮绿 / `KEEP` 暗金 / `STASH` 蓝珀 / `CLOWN` 暗红）并带倒计时条自动淡出。
  - 通过 `SetWindowLongPtrW` 注入 `WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW`，**100% 不抢游戏焦点、鼠标点击完全穿透、不断手柄连招**。
  - 启用 Win10 2004+ / Win11 `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`，让悬浮窗对后续截屏在系统合成器层自动隐身，连续按键重截绝不把旧卡片截进去。
- **手柄后台双保险 + 键盘全局热键**：
  - 预置 `SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1` 及 PS4/PS5 HIDAPI 驱动：支持全模式通用的 **`L3 + R3` 同按（200ms 容差 / 1.5s 冷却）** 与 PS 原生手柄 **`Touchpad`（触摸板物理按键）长按 `0.6s`**，支持蓝牙唤醒与 USB 热插拔自动重连。
  - `pynput` 非拦截式键盘热键（默认 `F9` 触发鉴宝，`Esc` 在卡片显示时秒关且不影响游戏内关闭背包）。
- **全屏实机面板联动精算（`Gemini 4 Hydrogen` + `medium` 深度思考）**：
  - `mss` + `Pillow` 优先识别 D2R 窗口或主屏，长边限制 `<= 1920px`、JPEG 质量 85 起步并严格保障体积 `< 300KB`。
  - 自动联动识别同屏打开的**「角色面板（等级/力敏体/四抗）」**、**「檢視進階屬性（总 IAS/FCR/FHR/双吸/压碎致命/元素吸收/无法冻结）」**与**「傭兵面板」**，精算换装后是否掉档或跨档，且**实机画面面板数值 100% 优先于静态文字档案**。
- **单机自强（SSF）与暗黑2底层防幻觉铁律（外置 `rules.md` 热重载）**：
  - 内置 7 大底层防幻觉铁律（匕首最大 3 孔上限、马赛克 `-30` 巨鹰/符文爪底材与特等修理费、法系/陷阱无形水晶剑不掉耐久红利、黄蓝手套鞋子戒指及格线、物理弓马 A1 佣兵狂巫之弦不可替代性、扩展级腰带天生 16 格与低力量优势、单机自强拒绝战网交易服云毕业装拉踩）。
  - 系统托盘支持一键打开并热重载外部 `config.json`、`rules.md` 与实时刷盘的 `app.log`。

---

## 🕳️ v1.0 开发与实机联调踩坑实录（后来者避坑指南）

从零打通 macOS 跨平台开发 -> GitHub Actions Windows 自动编译 -> 暗黑2实机联调过程中，我们先后踩过并彻底解决了以下 6 个经典深坑：

### 坑 1：Windows `--windowed` 单文件 `.exe` 在 PowerShell CI 冒烟测试中“秒退假挂”
- **现象**：GitHub Actions 前 7 步编译 `D2R-ClownRadar.exe` 全绿，唯独实机冒烟测试 `./D2R-ClownRadar.exe --smoke-test` 报未生成 `config.json` 失败。
- **根因**：PyInstaller 开启 `console=False` 后生成的是 `SUBSYSTEM:WINDOWS` GUI 子系统程序。在 Windows PowerShell 中直接运行 `./GuiApp.exe` **不会同步阻塞等待**，而是 0ms 立即返回执行下一行断言；此时 `--onefile` 自解压引导程序还在后台解压临时目录（约需 2 秒），导致断言提前判死。
- **解法**：CI 脚本改用 `Start-Process -FilePath $exePath -ArgumentList "--smoke-test" -Wait -PassThru` 强制同步等待进程退出码，并在退出时补齐 `pygame.quit()` 确保底层 SDL 线程干净回收。

### 坑 2：下载的构建包解压居然弹窗提示“需要密码”
- **现象**：打包脚本明明没设密码，下载 Artifact 解压时 macOS 归档实用工具 / Windows 自带解压却弹窗索要密码。
- **根因**：① `actions/upload-artifact@v4` 本身就会把传入路径打包成 `.zip`，此前先用 PowerShell `Compress-Archive` 打好 `.zip` 再上传，导致生成了“套娃双层 zip”且带有 `.NET ZipArchive` 特殊头标志；② PyInstaller 默认开启 `upx=True` 压缩未签名二进制，极易触发 Windows Defender 实时扫描锁死文件流，部分解压器读不到流即误报“文件已加密”。
- **解法**：Artifact 直接上传 `dist/package/*` 裸目录消除套娃；发 Release 时改用标准 `7z a -tzip`；Spec 中设置 `upx=False` 避免杀软误报锁流。

### 坑 3：Google AI Pro 明明送了 `$10 eligible GCP credits`，调 API 却报 `402`
- **现象**：实机弹窗报 `402 RESOURCE_EXHAUSTED: Your prepayment credits are depleted`，但 AI Studio 账单页明明挂着 `$10 eligible GCP credits`。
- **根因**：Google AI Studio 的 **Prepay（预充值）** 账单存在“$0 余额锁死墙”——只要现金预存 `Credit balance` 为 `$0.00`，网关直接拒单报 `402`，连已到账的赠金也不让扣。
- **解法**：二选一：① 预存最低档（如 $5，关闭 Auto-reload）使余额 `> $0` 顶开闸门，此后 API 消耗**自动 100% 优先扣每月送的 $10 GCP 赠金**；② 新建一个不关联任何 Billing Account 的纯 `Free tier` 项目生成免费 Key。

### 坑 4：模型退役、默认深度思考撞 `25s` 报 `504`（并非 Clash 代理被墙）
- **现象**：原计划的 `gemini-2.5-flash` 已退役；换 `gemini-3.8-flash` 后偶发 `504 Deadline expired before operation could complete`。
- **根因**：`504` 是谷歌服务端主动掐断而非本地网络被墙。旧客户端设置了 `HttpOptions(timeout=25_000)`（自动附带 `X-Server-Timeout: 25` 请求头），而新一代推理模型在不传 `thinking_level` 时可能触发长思维链，耗时刚过 25 秒即被服务端一刀切。此外还顺手补齐了 `urllib.request.getproxies()` 自动同步 Windows 系统代理环境变量，确保 Clash Verge 无论开 TUN 还是仅开系统代理都能直通。
- **解法**：升级默认模型至 **`gemini-4-hydrogen`**，支持在 `config.json` 配置 `thinking_level`（默认 `"medium"` 兼顾严谨度与速度），并将底层超时放宽至 `90 秒`。

### 坑 5：云玩家幻觉（“鲨皮腰带只有 12 格”）与单面板盲人摸象
- **现象**：早期测试中 `3.8-flash` 出现“普通鲨皮腰带只有 12 格未升飞龙皮”的机制幻觉，并用 110 力量的雷神之力拉踩 20 力量的开荒腰带；或只盯着静态 `account_profile` 猜全身缺吸蓝，无视玩家已经在同屏打开了角色与进阶属性面板。
- **解法**：
  1. 升级大脑至 **`gemini-4-hydrogen`**（可选满血 **`gemini-4-carbon`**）。
  2. 在 `rules.md` 焊死扩展级/精华级腰带天生满 16 格铁律与单机自强（SSF）现实主义评估准则。
  3. 打通**全屏实机面板联动**：只要玩家打开角色面板与「檢視進階屬性」，强制优先读取画面实时等级、四抗缺口、总 IAS/FCR/FHR 与双吸数值来精算档位断点（如实机 87 级差 2 级戴不上 89 级橙链、换下攻速链会跌出 89% IAS 大院长档位等）。

### 坑 6：`pygame 2.6` 漏导出 PS 触摸板常量
- **现象**：`pygame 2.6.1` 内置 SDL `2.28.4` 虽已支持 PS4/PS5 触摸板物理按键（`CONTROLLER_BUTTON_MAX = 21`），但 Python 层漏导出了 `pygame.CONTROLLER_BUTTON_TOUCHPAD` 属性，直接引用会抛 `AttributeError`。
- **解法**：通过 `getattr(pygame, "CONTROLLER_BUTTON_TOUCHPAD", 20)` 精准对接底层 SDL2 枚举值 `20`，同时兼容事件监听与状态轮询双通道。
