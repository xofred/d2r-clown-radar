# Changelog & 实战踩坑实录

> 🌐 **语言 / Language**：**🇨🇳 简体中文** | [🇹🇼 繁體中文](CHANGELOG.zh-TW.md) | [🇺🇸 English](CHANGELOG.en.md)

本项目遵循语义化版本规范（Semantic Versioning）。

---

## [v1.3.4] - 2026-12-14 — 修复「先开工具后开游戏」女武神失联 & 改为按携带总弹药数触发黄红预警

### 🐛 Bug 修复与体验优化
- **修复「先启动 ClownRadar 再启动 D2R.exe」时按 `F10` 始终找不到女武神（`src/memory_probe.py`）**：
  - **根因**：ClownRadar 先启动时，500ms 后台轮询会在 `D2R.exe` 刚创建进程的前 0.5～2 秒（暴雪 `.text` 代码段仍在动态解壳阶段）第一时间挂上并扫描特征码，导致 `_PATTERN_CACHE` 永久缓存了仅含 `ClientTable` 而缺失/未就绪 `ppGame`（`0`）的半成品记录；此后弓箭弹药 HUD 因可回退 `ClientTable` 仍能显示（7.5 小时实机日志中 `left_game: 0 / player_invalid: 6` 完美印证），但强依赖服务端 `pGame` 的 `F10` 女武神八卦则一直报未找到。
  - **修复**：禁止永久缓存 `ppgame_ptr == 0` 的未完成特征码快照（解壳期按 `1.5s` 节流重试），并在玩家进入地图（`ClientTable` 活跃）以及按 `F10` 读取女武神但 `ppGame` 尚未实机激活验证时，自动触发一次性 `force_rescan` 特征码重扫自愈。
- **弹药黄/红预警改为按「当前装备 + 背包备用」总箭矢数判定（`src/ammo_hud.py`、`src/tray_app.py`）**：
  - D2R 会在当前箭袋射空瞬间无缝自动装备背包内的备用箭袋；现统一按 **`equipped_qty + reserve_qty` 全身携带总数** 对比 `ammo_low_warning (120)` 与 `ammo_critical_warning (40)`，消除包里背着备用箭袋却提前闪红报警的假预警。

---

## [v1.3.3] - 2026-12-14 — 冷启动与 TTL 刷新扫描深度瘦身、百毫秒慢轮询诊断与窗口化指标分离

### ⚡ 基于 7.5 小时（54,360 次轮询）实机日志的靶向优化
- **根治初次冷启动 `4.56s / 38,451 次 RPM` 尖峰与大厅/读条盲扫（`src/memory_probe.py`）**：
  - `scan_pattern_offsets` 由「首字节单锚点（x64 指令普遍撞上 `0x48` `REX.W` 前缀，30MB `.text` 触发数百万次 Python 循环）」升级为**最长连续非通配多字节锚点** C 层 `bytes.find()` 搜索；
  - `resolve_or_cache_tables` 与实时轮询在大厅/读条筛选候选指针时关闭对宽松后备特征码假阳性全局变量的 `544` 次偏移盲扫（仅在 `ClientTable` 确认角色已在地图内而标准 `0x2230` 评分为 0 时，才对唯一 `ppGame` 执行一次性偏移自愈），并新增 **`lobby_idle` 大厅待机缓存**（未进图时每拍仅 **1 次** 8 字节读取监测 `*ppGame`）。
- **消除 `ttl_positive_refresh` 非弹药词缀重复解析（未命中 RPM 砍掉 ~90%：`~6,037 次 -> ~600 次`）**：
  - 弹药轮询慢路径改用专用单遍 `txtFileNo` 预过滤扫描器 `_scan_player_ammo_and_hands_fast`，不再调用通用 `collect_inventory_items` 对背包护身符/药水链表做双倍 `StatListEx` 词缀树全解析；非弓弩/非箭袋物品实现 **0 次 `ItemData` 与 0 次 `StatList` 读取**，保持 3 秒软 TTL 弹药准确性 100% 不变（`F10` 女武神装备解析链路完全未改动）。
- **新增 `>=100ms` 单次慢轮询诊断日志（`[AmmoSlowPoll]`）**：单次轮询耗时达到或超过 `100ms` 时自动在 `app.log` 输出独立告警，精确记录执行路径（`path`）、失效原因（`reason`）、分段 RPM 次数（`fast_verify / aob / scan`）与分段耗时（`stages_ms`）。
- **明确区分历史累计峰值与近期滑动窗口百分位数**：性能日志显式拆分为 `lifetime`（累计轮询数、命中率、`>100ms` 慢轮询计数、历史 `max_ms` 与历史 `max_rpm`）与 `recent(window=N/1200)`（固定最近 **1,200 次轮询 = 10 分钟** 滑动窗口的 `avg / p50 / p95 / p99 / max_ms` 与 `avg / max_rpm`）。

---

## [v1.3.2] - 2026-12-11 — 弓箭弹药轮询三级热缓存、A/B 性能统计与独立窗口焦点跟踪

### ⚡ 性能优化与工程加固
- **弹药轮询三级指针热缓存（`src/memory_probe.py`，`ammo_fast_cache_enabled: true`）**：
  - 将 500ms 周期的全物品哈希表扫描收敛为「会话锁 + 已验证指针直读 + 低频软 TTL 兜底」三级缓存，热路径单次轮询 `ReadProcessMemory` 调用从数百上千次降至约 **`9～13` 次**（非弓弩负缓存仅 **`3～7` 次**）；保留 `ammo_fast_cache_enabled: false` 开关以便在同一二进制下直接进行优化前后 A/B 对照测试。
  - **四维强校验与读取失败零脏数据（Fail-Closed）**：每次缓存读取均严格校验当前进程/房间会话（`PID`、`pGame`、`Player UnitAny`、死亡/复活 `Mode`、`pInventory` 签名与头部指针摘要）、物品身份（`dwType`、`dwUnitId`、`dwTxtFileNo`、`dwMode` 非地面/光标）、归属关系（`OwnerID` / `pNodeInv`）与实际装备槽位（`BodyLoc 4/5 + InvPage 0xFF` 或背包 `BodyLoc 0 + InvPage 0`）；失效时在同一轮询周期内立即回退全表重扫，读取异常或离房时立即隐藏 HUD，绝不残留过期数据。
  - **负缓存全边界覆盖**：针对非弓弩角色、空手、重新装备武器、死亡拾尸、按 `W` 切换武器组、小退重开及 `D2R.exe` 进程重启等边界均保留状态检测与有界低频兜底刷新（空手/阵亡 `1.5s`，持非弓武器 `3.5s`）。（注：`F10` 女武神装备解析链路完全独立未作改动）。
- **UI 数据去重与窗口位置/最小化/焦点跟踪彻底解耦（`src/ammo_hud.py`、`src/win32_helper.py`、`src/tray_app.py`）**：
  - 弹药数值不变时后台与 Qt 样式层严格静默去重（零重复 `setStyleSheet` / 重排）；同时由独立定时器跟踪 D2R 窗口拖动缩放、最小化与前台焦点切换（`Alt+Tab` 切到其他软件或最小化时自动隐藏挂件，切回 D2R 立即恢复）。
- **可选轮询性能统计（`ammo_perf_stats_enabled: false`）**：开启后在 `app.log` 定期（及热重载/暂停/退出时）输出 `ReadProcessMemory` 调用次数、正/负缓存命中率、`Avg / P50 / P95 / P99 / Max` 轮询耗时及失效原因统计。

---

## [v1.3.0] - 2026-12-10 — 术士 DLC 新装备 & 3.3/3.4 翻新经典暗金绿装 Google Search 实时联网交叉核验

### ✨ 新增与改进
- **按需 Google Search Grounding 联网防误杀（`src/gemini_judge.py`，默认开启 `web_search_grounding: true`）**：
  - 接入 Gemini 原生 `google_search` 联网检索工具（含 `tools + response_schema` 自适应双层容错回退）。普通白板底材与蓝黄橙装直接凭硬核机制秒判（0 搜索消耗）；一旦遇到 **《术士君临（Reign of the Warlock）》DLC 新增装备**（暗金、绿装、魔导书、巨型远古珠宝、新符文之语）或 **3.3 / 3.4 官方重做盘活的经典老暗金/绿装/符文之语**（与 1.10 旧记忆词条不同或不确定 3.4 最新变量满变区间），自动联网检索交叉核实最新官方变量区间与流派定位。
  - 当某次鉴宝实际触发联网查表时，悬浮卡右上角耗时旁会亮起 **`🌐`** 标记，并在 `app.log` 记录具体检索词。（注：Gemini 4 Tier 1 账号每月自带 **5,000 次免费** Grounding 检索额度）。
- **防幻觉铁律新增第 8 条：眼见为实 + 拒绝 20 年旧记忆盲判（`rules.md` & 三语内置提示词）**：
  - 针对暴雪在 2.4（12 套老绿装加强 + 绿装升级）及 **3.3 / 3.4（重做 27 件老暗金 + 天使套/依森哈德套 + 5 孔弓弩「永恒 Eternity」）** 的大改（如玛纳德的治疗 `+10% FCR`、依森哈德胸甲 `+25% 魔抗` 及全套高跑快恢、胜利者之丝绸 `30% IAS + 50-100% 武器外ED + 20% 高跑`、钢铁面纱 `+2 技能 + 15-25% 物免 + 20-40% 魔抗`、熔岩羊角 `无法冰冻` 等，且老存档旧属性与新掉落新属性并存），强制 **100% 以截图悬浮框实际显示词条为准**，严禁一看老名字就条件反射判小丑；同时精准识别术士 DLC `+% 魔法技能伤害`（无序坠盒）、`-% 敌人魔/火抗`（地狱刑长的意志、基德的赌注）、双 20 速与单机编年史图鉴价值。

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
