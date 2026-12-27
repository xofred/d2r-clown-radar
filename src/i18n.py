"""Internationalization (i18n) bundle for D2R ClownRadar (`zh-CN`, `zh-TW`, `en`).

Provides localized UI text, verdict badges, Cyber Deckard Cain prompts, default
`account_profile` templates, and anti-hallucination `rules.md` templates.
"""

from __future__ import annotations

import locale
import os
import sys

SUPPORTED_LANGUAGES = ("zh-CN", "zh-TW", "en")

LANGUAGE_ALIASES: dict[str, str] = {
    "zh": "zh-CN",
    "cn": "zh-CN",
    "zh-cn": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "chs": "zh-CN",
    "tw": "zh-TW",
    "hk": "zh-TW",
    "mo": "zh-TW",
    "zh-tw": "zh-TW",
    "zh_tw": "zh-TW",
    "zh-hk": "zh-TW",
    "zh_hk": "zh-TW",
    "zh-hant": "zh-TW",
    "cht": "zh-TW",
    "en": "en",
    "en-us": "en",
    "en_us": "en",
    "en-gb": "en",
    "en_gb": "en",
    "english": "en",
}


def detect_system_language() -> str:
    """Detect OS display language and map to `'zh-CN'`, `'zh-TW'`, or `'en'`."""
    candidates: list[str] = []

    if sys.platform == "win32":
        try:
            import ctypes

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            # Primary language 0x04 = Chinese; sublangs 0x01(TW), 0x03(HK), 0x05(MO) -> Traditional
            if (lang_id & 0x3FF) == 0x04:
                sub = (lang_id >> 10) & 0x3F
                return "zh-TW" if sub in (0x01, 0x03, 0x05) else "zh-CN"
            return "en"
        except Exception:
            pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(env_key, "")
        if val:
            candidates.append(val)

    try:
        loc = locale.getlocale()[0]
        if loc:
            candidates.append(loc)
    except Exception:
        pass

    for raw in candidates:
        low = raw.lower()
        if any(tag in low for tag in ("zh_tw", "zh-tw", "zh_hk", "zh-hk", "hant")):
            return "zh-TW"
        if low.startswith("zh"):
            return "zh-CN"
        if low.startswith("en"):
            return "en"

    return "zh-CN"


def resolve_language(spec: str | None) -> str:
    """Resolve `'auto'` or any language code/alias into `'zh-CN'`, `'zh-TW'`, or `'en'`."""
    cleaned = (spec or "auto").strip().lower()
    if not cleaned or cleaned == "auto":
        return detect_system_language()
    return LANGUAGE_ALIASES.get(cleaned, "zh-CN")


# ---------------------------------------------------------------------------
# UI Strings (Overlay, Tray Menu, Status/Error Cards)
# ---------------------------------------------------------------------------

UI_STRINGS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "scanning": "🔍 正在鉴宝",
        "verdict_UPGRADE": "【直接换上！】",
        "verdict_KEEP": "【留！好货】",
        "verdict_STASH": "【备胎锁箱】",
        "verdict_CLOWN": "【小丑卖店】",
        "verdict_VALKYRIE": "【🛡️ 女武神八卦】",
        "verdict_BOUND_DEMON": "【🔥 术士绑定恶魔】",
        "verdict_STATS_REPORT": "【📊 庇护之地战报】",
        "verdict_CAREER_REPORT": "【🏛️ 庇护之地生涯总账】",
        "esc_close": "Esc 关闭",
        "quote_open": "“",
        "quote_close": "”",
        # Tray menu
        "menu_capture": "立即截屏鉴宝 ({hotkey})",
        "menu_stats_report": "查看本次出货战报",
        "menu_career_report": "查看生涯历史总账",
        "menu_stats_reset": "重置本次战报计数",
        "stats_reset_title": "本次战报计数已重置",
        "stats_reset_oneliner": "新一轮刷图记账已从零开始（历史落盘记录已保留在 stats.db）！",
        "stats_reset_b1": "按 {hotkey} 或手柄 Select+R3 可随时呼出/关闭 12 秒战报面板",
        "menu_language": "语言 / Language",
        "menu_lang_auto": "自动检测 (Auto)",
        "menu_open_config": "打开配置文件 (config.json)",
        "menu_open_rules": "打开鉴宝规则 (rules.md)",
        "menu_reload": "重新加载配置",
        "menu_open_log": "查看运行日志 (app.log)",
        "menu_quit": "退出",
        # Startup & status cards
        "no_key_title": "{app} 已启动（待填 API Key）",
        "no_key_oneliner": "先去右下角托盘填入 Gemini API Key 就能愉快鉴宝啦！",
        "no_key_b1": "右键右下角托盘图标 -> 点击「打开配置文件 (config.json)」",
        "no_key_b2": "填入 api_key 保存后，点击托盘菜单「重新加载配置」即可生效",
        "no_key_b3": "支持热键 {hotkey} / 手柄 L3+R3 同按 / PS 触摸板长按 {tp:.1f}s",
        "ready_title": "{app} 后台待命中",
        "ready_oneliner": "赛博迪卡·凯恩已上线，对准装备按键即可毒舌鉴宝！",
        "ready_b1": "键盘触发：{hotkey}（卡片显示时按 Esc 立即收起）",
        "ready_b2": "手柄触发：L3+R3 同时下压，或 PS 触摸板长按 {tp:.1f} 秒",
        "ready_b3": "当前模型：{model} | 语言：简体中文（右下角托盘可随时切换）",
        "reload_ok_title": "配置热重载成功",
        "reload_ok_oneliner": "最新的 config.json 与 rules.md 已即时生效！",
        "reload_ok_b1": "模型：{model} ({thinking}) | API Key：{key_state}",
        "reload_ok_b2": "热键：{hotkey} | 停留：{sec:.0f}s | 位置：{pos} | 语言：{ui_lang}",
        "reload_ok_b3": "手柄组合键：{combo} | 触摸板长按：{tp:.1f}s",
        "state_configured": "已配置",
        "state_missing": "未配置",
        "state_on": "开启",
        "state_off": "关闭",
        "reload_err_title": "配置文件格式有误",
        "reload_err_oneliner": "config.json 语法写劈叉了，检查下是不是少了逗号或引号！",
        "reload_err_b1": "解析报错：{err}",
        "reload_err_b2": "已保留上一次正常配置继续运行",
        "reload_err_b3": "修复 config.json 保存后再次点击「重新加载配置」即可",
        "reload_internal_err_title": "程序内部错误（重载异常）",
        "reload_internal_err_oneliner": "config.json 语法无误，但应用新配置时触发了程序内部异常！",
        "reload_internal_err_b1": "异常详情：{err}",
        "reload_internal_err_b2": "完整 Traceback 堆栈已写入 app.log，请右键托盘点击「查看运行日志 (app.log)」排查",
        "cap_err_title": "截屏失败",
        "cap_err_oneliner": "没抓到游戏画面，请检查屏幕权限或无边框窗口模式！",
        "cap_err_b1": "底层报错：{err}",
        "cap_err_b2": "建议在暗黑2视频设置中使用「无边框窗口化」或「窗口化」模式",
        # Gemini judge error / fallback strings
        "judge_unknown_item": "未知神秘装备",
        "judge_default_oneliner": "词缀一言难尽，建议仔细核对数值。",
        "judge_empty_bullets": "模型未返回详细词条拆解，请重新截屏对准装备属性面板再试。",
        "judge_nokey_title": "尚未配置 Gemini API Key",
        "judge_nokey_oneliner": "巧妇难为无米之炊，没填 Key 我拿头给你鉴宝？",
        "judge_nokey_b1": "右键右下角系统托盘图标 -> 点击「打开配置文件 (config.json)」",
        "judge_nokey_b2": "将 api_key 字段替换为你自己的 Gemini API Key 并保存",
        "judge_nokey_b3": "再次右键托盘 -> 点击「重新加载配置」，无需重启即可生效",
        "judge_api_err_title": "AI 鉴宝连接翻车",
        "judge_api_err_oneliner": "迪卡·凯恩掉线了，请检查网络代理或 API Key 配额！",
        "judge_api_err_b1": "接口报错摘要：{err}",
        "judge_api_err_b2": "当前调用模型：{model}（耗时 {sec:.1f}s）",
        "judge_api_err_b3": "可右键托盘点击「查看运行日志 (app.log)」排查详细堆栈信息",
        "worker_err_title": "鉴宝内部异常",
        "worker_err_oneliner": "后台处理出了点岔子，详情已写入 app.log。",
        "worker_err_b2": "可右键托盘查看 app.log 排查具体原因",
        # Phase 2A/2B/2D Read-only memory HUD & Valkyrie / Warlock Bound Demon gossip
        "menu_memory_toggle": "单机只读内存：弹药 HUD & 召唤物八卦",
        "menu_valkyrie_gossip": "八卦女武神 / 术士绑定恶魔",
        "menu_probe_run": "导出内存诊断日志 (memory_probe.log)",
        "menu_probe_log": "查看内存日志 (memory_probe.log)",
        "probe_disabled_title": "单机只读内存功能尚未开启",
        "probe_disabled_oneliner": "请先在托盘菜单勾选开启，或在 config.json 将 memory_probe_enabled 设为 true！",
        "probe_disabled_b1": "一键开启：右键右下角托盘图标 -> 勾选「单机只读内存：弹药 HUD & 召唤物八卦」",
        "probe_disabled_b2": "开启后自动显示弓箭弹药，按 {hotkey} 按职业自动八卦亚马逊女武神或术士绑定恶魔（仅单机使用，纯只读零写入）",
        "valk_not_running_title": "未检测到暗黑2重制版进程",
        "valk_not_running_oneliner": "请先启动 D2R.exe 并进入单机游戏地图后再按热键八卦召唤物！",
        "valk_not_running_b1": "若 D2R 以管理员身份运行，请右键以管理员身份启动 D2R-ClownRadar.exe",
        "valk_not_ingame_title": "尚未进入单机游戏地图",
        "valk_not_ingame_oneliner": "当前未读取到单机服务端 pGame（可能处于人物大厅或战网在线房间）。",
        "valk_not_ingame_b1": "女武神隐藏黄装与绑定恶魔隐藏词缀/光环等级仅支持离线单机地图读取，请进图后再试",
        "valk_none_title": "场上暂无存活的女武神",
        "valk_none_oneliner": "没在单机地图里找着活蹦乱跳的女武神大姐！",
        "valk_none_b1": "请先施放「女武神 (Valkyrie)」技能召唤她出场，再按 {hotkey} 开盲盒看全身词条",
        "demon_none_title": "场上暂无已绑定的野外恶魔",
        "demon_none_oneliner": "当前术士未携带存活的绑定野外恶魔（固定召唤的羊头人/魔污怪/亵渎者已自动排除）！",
        "demon_none_b1": "请先对野外恶魔施放「束缚恶魔 (Bind Demon)」，再按 {hotkey} 透视真实等级、净抗性与光环等级",
        "companion_unsupported_title": "当前职业暂无专属召唤物八卦面板",
        "companion_unsupported_oneliner": "快捷键 {hotkey} 按当前角色职业自动分流：亚马逊看【女武神装备】，术士看【绑定野外恶魔】！",
        "companion_unsupported_b1": "若其他职业穿戴「和平 / 和谐」召唤出女武神，按 {hotkey} 同样可直接透视其随机装备",
        "probe_hit_title": "离线只读内存探针完成",
        "probe_hit_oneliner": "内存探针完成：命中单位表，已写入 memory_probe.log！",
        "probe_hit_b1": "探测摘要：{summary}",
        "probe_hit_b2": "右键托盘点击「查看内存日志 (memory_probe.log)」即可八卦女武神全身词缀",
        "probe_miss_title": "内存探针未命中单位表",
        "probe_miss_oneliner": "已完成只读扫描，请打开 memory_probe.log 查看诊断详情。",
        "probe_miss_b1": "诊断摘要：{summary}",
        "probe_miss_b2": "请确认已进入单机游戏地图（非人物选择大厅），或把日志发给开发者适配",
    },
    "zh-TW": {
        "scanning": "🔍 正在鑑寶",
        "verdict_UPGRADE": "【直接換上！】",
        "verdict_KEEP": "【留！好貨】",
        "verdict_STASH": "【備胎鎖箱】",
        "verdict_CLOWN": "【小丑賣店】",
        "verdict_VALKYRIE": "【🛡️ 女武神八卦】",
        "verdict_BOUND_DEMON": "【🔥 術士束縛惡魔】",
        "verdict_STATS_REPORT": "【📊 聖休亞瑞戰報】",
        "verdict_CAREER_REPORT": "【🏛️ 聖休亞瑞生涯總帳】",
        "esc_close": "Esc 關閉",
        "quote_open": "「",
        "quote_close": "」",
        # Tray menu
        "menu_capture": "立即截圖鑑寶 ({hotkey})",
        "menu_stats_report": "檢視本次出貨戰報",
        "menu_career_report": "檢視生涯歷史總帳",
        "menu_stats_reset": "重置本次戰報計數",
        "stats_reset_title": "本次戰報計數已重置",
        "stats_reset_oneliner": "新一輪刷圖記帳已重新開始（歷史紀錄已安全保留於 stats.db）！",
        "stats_reset_b1": "按 {hotkey} 或手把 Select+R3 可隨時呼出/關閉 12 秒戰報面板",
        "menu_language": "語言 / Language",
        "menu_lang_auto": "自動偵測 (Auto)",
        "menu_open_config": "開啟設定檔 (config.json)",
        "menu_open_rules": "開啟鑑寶規則 (rules.md)",
        "menu_reload": "重新載入設定",
        "menu_open_log": "檢視執行日誌 (app.log)",
        "menu_quit": "結束程式",
        # Startup & status cards
        "no_key_title": "{app} 已啟動（待填 API Key）",
        "no_key_oneliner": "先去右下角系統匣填入 Gemini API Key 就能愉快鑑寶啦！",
        "no_key_b1": "右鍵點擊右下角圖示 -> 點選「開啟設定檔 (config.json)」",
        "no_key_b2": "填入 api_key 儲存後，點選選單「重新載入設定」即可生效",
        "no_key_b3": "支援熱鍵 {hotkey} / 手把 L3+R3 同按 / PS 觸控板長按 {tp:.1f}s",
        "ready_title": "{app} 背景待命中",
        "ready_oneliner": "賽博迪卡·凱恩已上線，對準裝備按鍵即可毒舌鑑寶！",
        "ready_b1": "鍵盤觸發：{hotkey}（卡片顯示時按 Esc 立即收起）",
        "ready_b2": "手把觸發：L3+R3 同時下壓，或 PS 觸控板長按 {tp:.1f} 秒",
        "ready_b3": "目前模型：{model} | 語言：繁體中文（右下角圖示可隨時切換）",
        "reload_ok_title": "設定熱重載成功",
        "reload_ok_oneliner": "最新的 config.json 與 rules.md 已即時生效！",
        "reload_ok_b1": "模型：{model} ({thinking}) | API Key：{key_state}",
        "reload_ok_b2": "熱鍵：{hotkey} | 停留：{sec:.0f}s | 位置：{pos} | 語言：{ui_lang}",
        "reload_ok_b3": "手把組合鍵：{combo} | 觸控板長按：{tp:.1f}s",
        "state_configured": "已設定",
        "state_missing": "未設定",
        "state_on": "開啟",
        "state_off": "關閉",
        "reload_err_title": "設定檔格式有誤",
        "reload_err_oneliner": "config.json 語法寫歪了，檢查一下是不是少了逗號或引號！",
        "reload_err_b1": "解析報錯：{err}",
        "reload_err_b2": "已保留上一次正常設定繼續運作",
        "reload_err_b3": "修復 config.json 儲存後再次點選「重新載入設定」即可",
        "reload_internal_err_title": "程式內部錯誤（重載異常）",
        "reload_internal_err_oneliner": "config.json 語法無誤，但套用新設定時觸發了程式內部例外！",
        "reload_internal_err_b1": "例外詳情：{err}",
        "reload_internal_err_b2": "完整 Traceback 堆疊已寫入 app.log，請右鍵系統匣點選「檢視執行日誌 (app.log)」排查",
        "cap_err_title": "截圖失敗",
        "cap_err_oneliner": "沒抓到遊戲畫面，請檢查螢幕權限或無邊框視窗模式！",
        "cap_err_b1": "底層報錯：{err}",
        "cap_err_b2": "建議在暗黑2視訊設定中使用「視窗化全螢幕」或「視窗化」模式",
        # Gemini judge error / fallback strings
        "judge_unknown_item": "未知神秘裝備",
        "judge_default_oneliner": "詞綴一言難盡，建議仔細核對數值。",
        "judge_empty_bullets": "模型未回傳詳細詞條拆解，請重新對準裝備屬性面板再試。",
        "judge_nokey_title": "尚未設定 Gemini API Key",
        "judge_nokey_oneliner": "巧婦難為無米之炊，沒填 Key 凱恩怎麼幫你辨識？",
        "judge_nokey_b1": "右鍵點擊右下角系統匣圖示 -> 點選「開啟設定檔 (config.json)」",
        "judge_nokey_b2": "將 api_key 欄位替換為你的 Gemini API Key 並儲存",
        "judge_nokey_b3": "再次右鍵系統匣 -> 點選「重新載入設定」，免重啟立即生效",
        "judge_api_err_title": "AI 鑑寶連線翻車",
        "judge_api_err_oneliner": "迪卡·凱恩斷線了，請檢查網路代理或 API Key 額度！",
        "judge_api_err_b1": "介面報錯摘要：{err}",
        "judge_api_err_b2": "目前呼叫模型：{model}（耗時 {sec:.1f}s）",
        "judge_api_err_b3": "可右鍵系統匣點選「檢視執行日誌 (app.log)」排查詳細資訊",
        "worker_err_title": "鑑寶內部異常",
        "worker_err_oneliner": "背景處理出了點狀況，詳情已寫入 app.log。",
        "worker_err_b2": "可右鍵系統匣檢視 app.log 排查具體原因",
        # Phase 2A/2B/2D Read-only memory HUD & Valkyrie / Warlock Bound Demon gossip
        "menu_memory_toggle": "單機唯讀記憶體：彈藥 HUD & 召喚物八卦",
        "menu_valkyrie_gossip": "八卦女武神 / 術士束縛惡魔",
        "menu_probe_run": "匯出記憶體診斷日誌 (memory_probe.log)",
        "menu_probe_log": "檢視記憶體日誌 (memory_probe.log)",
        "probe_disabled_title": "單機唯讀記憶體功能尚未開啟",
        "probe_disabled_oneliner": "請先在系統匣選單勾選開啟，或在 config.json 將 memory_probe_enabled 設為 true！",
        "probe_disabled_b1": "一鍵開啟：右鍵右下角系統匣圖示 -> 勾選「單機唯讀記憶體：彈藥 HUD & 召喚物八卦」",
        "probe_disabled_b2": "開啟後自動顯示弓箭彈藥，按 {hotkey} 依職業自動八卦亞馬遜女武神或術士束縛惡魔（僅限單機，純唯讀零寫入）",
        "valk_not_running_title": "未偵測到暗黑2重製版程序",
        "valk_not_running_oneliner": "請先啟動 D2R.exe 並進入單機遊戲地圖後再按熱鍵八卦召喚物！",
        "valk_not_running_b1": "若 D2R 以系統管理員身分執行，請右鍵以管理員身分啟動 D2R-ClownRadar.exe",
        "valk_not_ingame_title": "尚未進入單機遊戲地圖",
        "valk_not_ingame_oneliner": "目前未讀取到單機伺服器端 pGame（可能處於角色大廳或線上房間）。",
        "valk_not_ingame_b1": "女武神隱藏黃裝與束縛惡魔隱藏詞綴/靈氣等級僅支援離線單機地圖讀取，請進入地圖後再試",
        "valk_none_title": "場上暫無存活的女武神",
        "valk_none_oneliner": "沒在單機地圖裡找到活著的女武神大姊！",
        "valk_none_b1": "請先施放「女武神 (Valkyrie)」技能召喚她出場，再按 {hotkey} 開盲盒看全身詞條",
        "demon_none_title": "場上暫無已束縛的野外惡魔",
        "demon_none_oneliner": "目前術士未攜帶存活的束縛野外惡魔（固定召喚的羊頭人/魔汙怪/褻瀆者已自動排除）！",
        "demon_none_b1": "請先對野外惡魔施放「束縛惡魔 (Bind Demon)」，再按 {hotkey} 透視真實等級、淨抗性與靈氣等級",
        "companion_unsupported_title": "目前職業暫無專屬召喚物八卦面板",
        "companion_unsupported_oneliner": "快捷鍵 {hotkey} 依目前角色職業自動分流：亞馬遜看【女武神裝備】，術士看【束縛野外惡魔】！",
        "companion_unsupported_b1": "若其他職業穿戴「和平 / 和諧」召喚出女武神，按 {hotkey} 同樣可直接透視其隨機裝備",
        "probe_hit_title": "離線唯讀記憶體探針完成",
        "probe_hit_oneliner": "記憶體探針完成：命中單位表，已寫入 memory_probe.log！",
        "probe_hit_b1": "探測摘要：{summary}",
        "probe_hit_b2": "右鍵系統匣點選「檢視記憶體日誌 (memory_probe.log)」即可八卦女武神全身詞綴",
        "probe_miss_title": "記憶體探針未命中單位表",
        "probe_miss_oneliner": "已完成唯讀掃描，請開啟 memory_probe.log 檢視診斷詳情。",
        "probe_miss_b1": "診斷摘要：{summary}",
        "probe_miss_b2": "請確認已進入單機遊戲地圖（非人物選擇大廳），或提供日誌協助適配",
    },
    "en": {
        "scanning": "🔍 Appraising",
        "verdict_UPGRADE": "[EQUIP NOW!]",
        "verdict_KEEP": "[GG! KEEP]",
        "verdict_STASH": "[STASH IT]",
        "verdict_CLOWN": "[CHARSI FOOD]",
        "verdict_VALKYRIE": "[🛡️ VALKYRIE GEAR]",
        "verdict_BOUND_DEMON": "[🔥 BOUND DEMON]",
        "verdict_STATS_REPORT": "[📊 LOOT REPORT]",
        "verdict_CAREER_REPORT": "[🏛️ CAREER LEDGER]",
        "esc_close": "Esc Close",
        "quote_open": '"',
        "quote_close": '"',
        # Tray menu
        "menu_capture": "Appraise Screen Now ({hotkey})",
        "menu_stats_report": "View Session Loot Report",
        "menu_career_report": "View Career Loot & ROI Ledger",
        "menu_stats_reset": "Reset Session Stats",
        "stats_reset_title": "Session Loot Stats Reset",
        "stats_reset_oneliner": "Started a fresh session counter (past history remains saved in stats.db)!",
        "stats_reset_b1": "Press {hotkey} or controller Select+R3 anytime to toggle the 12s report card",
        "menu_language": "Language / 语言",
        "menu_lang_auto": "Auto Detect",
        "menu_open_config": "Open Config (config.json)",
        "menu_open_rules": "Open Rules (rules.md)",
        "menu_reload": "Reload Config",
        "menu_open_log": "View Log (app.log)",
        "menu_quit": "Quit",
        # Startup & status cards
        "no_key_title": "{app} Started (API Key Needed)",
        "no_key_oneliner": "Stay awhile and listen—paste your Gemini API Key first!",
        "no_key_b1": "Right-click the tray icon -> Click 'Open Config (config.json)'",
        "no_key_b2": "Paste your Gemini api_key, save, and click 'Reload Config'",
        "no_key_b3": "Triggers: {hotkey} | Controller L3+R3 | Hold PS Touchpad ({tp:.1f}s)",
        "ready_title": "{app} Standing By",
        "ready_oneliner": "Cyber Deckard Cain is online. Hover over loot and fire!",
        "ready_b1": "Keyboard: {hotkey} (Press Esc while card is visible to dismiss)",
        "ready_b2": "Gamepad: Press L3+R3 together, or hold PS Touchpad for {tp:.1f}s",
        "ready_b3": "Model: {model} | Lang: English (Switchable anytime in tray menu)",
        "reload_ok_title": "Configuration Reloaded",
        "reload_ok_oneliner": "Latest config.json and rules.md are now live!",
        "reload_ok_b1": "Model: {model} ({thinking}) | API Key: {key_state}",
        "reload_ok_b2": "Hotkey: {hotkey} | Duration: {sec:.0f}s | Pos: {pos} | Lang: {ui_lang}",
        "reload_ok_b3": "L3+R3 Combo: {combo} | Touchpad Hold: {tp:.1f}s",
        "state_configured": "Configured",
        "state_missing": "Missing",
        "state_on": "ON",
        "state_off": "OFF",
        "reload_err_title": "Invalid config.json Syntax",
        "reload_err_oneliner": "Malformed JSON—check for missing commas or quotes!",
        "reload_err_b1": "Parse error: {err}",
        "reload_err_b2": "Kept previous working configuration active",
        "reload_err_b3": "Fix config.json, save, and click 'Reload Config' again",
        "reload_internal_err_title": "Internal Application Error (Reload)",
        "reload_internal_err_oneliner": "config.json syntax is valid, but an internal error occurred while applying settings!",
        "reload_internal_err_b1": "Exception: {err}",
        "reload_internal_err_b2": "Full traceback has been written to app.log—right-click tray -> 'View Log (app.log)'",
        "cap_err_title": "Screen Capture Failed",
        "cap_err_oneliner": "Could not grab game frame—check Borderless Windowed mode!",
        "cap_err_b1": "Error: {err}",
        "cap_err_b2": "Use 'Windowed' or 'Borderless Windowed' in D2R video settings",
        # Gemini judge error / fallback strings
        "judge_unknown_item": "Unidentified Mystery Item",
        "judge_default_oneliner": "Questionable rolls—double-check the stats before stashing.",
        "judge_empty_bullets": "No detailed breakdown returned; hover clearly over the item tooltip and retry.",
        "judge_nokey_title": "Gemini API Key Missing",
        "judge_nokey_oneliner": "Even Deckard Cain charges 100 gold—add your API key first!",
        "judge_nokey_b1": "Right-click system tray icon -> 'Open Config (config.json)'",
        "judge_nokey_b2": "Set 'api_key' to your Google AI Studio Gemini API key and save",
        "judge_nokey_b3": "Right-click tray -> 'Reload Config' to apply without restarting",
        "judge_api_err_title": "AI Appraisal Connection Failed",
        "judge_api_err_oneliner": "Deckard Cain disconnected—check network/proxy or API quota!",
        "judge_api_err_b1": "API error: {err}",
        "judge_api_err_b2": "Model: {model} (elapsed {sec:.1f}s)",
        "judge_api_err_b3": "Right-click tray -> 'View Log (app.log)' for full traceback",
        "worker_err_title": "Internal Appraisal Error",
        "worker_err_oneliner": "Something went sideways in the background; check app.log.",
        "worker_err_b2": "Right-click tray -> 'View Log (app.log)' for details",
        # Phase 2A/2B/2D Read-only memory HUD & Valkyrie / Warlock Bound Demon gossip
        "menu_memory_toggle": "Offline Memory: Bow Ammo HUD & Companion Inspector",
        "menu_valkyrie_gossip": "Inspect Valkyrie / Bound Demon",
        "menu_probe_run": "Export Raw Memory Log (memory_probe.log)",
        "menu_probe_log": "View Memory Log (memory_probe.log)",
        "probe_disabled_title": "Offline Memory Features Disabled",
        "probe_disabled_oneliner": "Enable via the system tray toggle or set memory_probe_enabled: true in config.json!",
        "probe_disabled_b1": "Quick toggle: Right-click tray icon -> Check 'Offline Memory: Bow Ammo HUD & Companion Inspector'",
        "probe_disabled_b2": "Shows Bow Ammo HUD automatically and lets {hotkey} inspect Amazon Valkyrie or Warlock Bound Demon locally (strictly read-only)",
        "valk_not_running_title": "D2R.exe Process Not Found",
        "valk_not_running_oneliner": "Launch Diablo II: Resurrected and enter an offline map first!",
        "valk_not_running_b1": "If D2R runs as Administrator, run D2R-ClownRadar.exe as Administrator too",
        "valk_not_ingame_title": "Not in an Offline Single-Player Map",
        "valk_not_ingame_oneliner": "Offline server pGame is inactive (you may be in lobby or online).",
        "valk_not_ingame_b1": "Valkyrie gear and Bound Demon hidden affixes/aura levels require offline single-player pGame—load into a map first",
        "valk_none_title": "No Active Valkyrie Summoned",
        "valk_none_oneliner": "No living Valkyrie was found in the current map!",
        "valk_none_b1": "Cast Valkyrie first, then press {hotkey} to inspect all 7 rolled items",
        "demon_none_title": "No Active Bound Demon Found",
        "demon_none_oneliner": "No living wild Bound Demon was found (fixed Goatman/Tainted/Defiler summons are excluded)!",
        "demon_none_b1": "Cast Bind Demon on a wild demon first, then press {hotkey} to inspect true mlvl, net resists & exact aura level",
        "companion_unsupported_title": "No Companion Panel for Current Class",
        "companion_unsupported_oneliner": "{hotkey} auto-dispatches by class: Amazon -> Valkyrie Gear, Warlock -> Bound Demon!",
        "companion_unsupported_b1": "Off-class characters with an active Peace/Harmony Valkyrie can also press {hotkey} to inspect her",
        "probe_hit_title": "Read-Only Memory Probe Complete",
        "probe_hit_oneliner": "Unit tables resolved! Full report written to memory_probe.log.",
        "probe_hit_b1": "Summary: {summary}",
        "probe_hit_b2": "Right-click tray -> 'View Memory Log (memory_probe.log)' to inspect Valkyrie gear",
        "probe_miss_title": "Memory Probe Pattern / Attach Miss",
        "probe_miss_oneliner": "Read-only scan finished—check memory_probe.log for diagnostics.",
        "probe_miss_b1": "Details: {summary}",
        "probe_miss_b2": "Ensure you are loaded inside an offline game map (not character lobby)",
    },
}


def tr(lang: str, key: str, /, **kwargs: object) -> str:
    """Translate a UI key for the resolved language (`'zh-CN'`, `'zh-TW'`, `'en'`).

    `lang` and `key` are positional-only (`/`) so format kwargs can never collide with parameter names.
    """
    table = UI_STRINGS.get(lang, UI_STRINGS["zh-CN"])
    template = table.get(key) or UI_STRINGS["zh-CN"].get(key, key)
    if kwargs:
        return template.format(**kwargs)
    return template


# ---------------------------------------------------------------------------
# Cyber Deckard Cain Prompts & Localized Default Profiles / Rules
# ---------------------------------------------------------------------------

USER_TASK_PROMPTS: dict[str, str] = {
    "zh-CN": (
        "请结合这张《暗黑破坏神2：重制版》完整全屏截图进行毒舌鉴宝（必须只输出合法 JSON 对象）：\n"
        "1. 主体识别：识别光标悬停的装备面板；若同屏存在「目前裝備 / Currently Equipped」对比框，以新装备为判定主体评估替换收益。\n"
        "2. 全屏面板联动：仔细检查画面中是否同时打开了角色基础属性面板（等级/力敏体/四抗）、进阶属性面板（总IAS/FCR/FHR/双吸/压碎致命/吸收/无法冻结）或佣兵面板。"
        "若有打开，必须读取面板实时数值来精算换装后的真实档位跳变与抗性缺口（实机画面数值优先级 100% 高于文字档案）！\n"
        "3. 术士 DLC 新货 & 3.3/3.4「翻新老暗金/绿装」眼见为实与联网核验（严禁凭 20 年前旧记忆张口盲判！）：\n"
        "   - 眼见为实铁律：暴雪在 2.4 加强了 12 套老绿装，更在 3.3/3.4 重做了 27 件经典老暗金 + 天使套/依森哈德套 + 5 孔远程「永恒 Eternity」（如玛纳德+10%FCR、依森哈德胸甲+25%魔抗及套装高跑快恢、胜利者之丝绸+30%IAS+50-100%ED+20%高跑、钢铁面纱+2全技能+15-25%物免+20-40%魔抗、熔岩羊角改无法冰冻等），且旧版存量与新版掉落并存！你**必须 100% 以截图悬浮框实际显示的词条为准**，绝不可一看老名字就条件反射骂小丑！\n"
        "   - 按需联网查表：普通白板底材与蓝黄橙装直接秒判（0 搜索）；但只要遇到①《术士君临》DLC 新增暗金/绿装/魔导书/巨型珠宝/新符文之语（重点识别 +%魔法技能伤害如无序坠盒、-%敌人魔抗如地狱刑长的意志/基德的赌注、双20速等新乘区），或②截图显示的暗金/绿装/符文之语词条与你记忆中的 1.10 老版有任何不同（3.3/3.4 翻新件！），或③不确定 3.4 最新官方变量满变区间——若启用了 Google Search 工具，**必须先联网搜索（如 `D2R 3.3 3.4 <装备名>`）交叉核实最新变量区间与真实配装/编年史图鉴价值**！\n"
        "4. 语言强制要求：无论游戏截图界面是简中、繁中还是英文，你输出的 item_name、one_liner 和 bullets（3～4 条高密度干货）必须全部使用地道的【简体中文】暗黑2老玩家黑话！"
        "同时附带整数 loot_score（0-100 价值评分：UPGRADE 88-100 / KEEP 72-89 / STASH 45-71 / CLOWN 0-40）与 tooltip_fingerprint（仅用装备英文底材/暗金名+悬浮框内原始数字拼接的去重指纹，如 'griffons_eye|218|-20|15'）。"
    ),
    "zh-TW": (
        "請結合這張《暗黑破壞神II：獄火重生》完整全螢幕截圖進行毒舌鑑寶（必須只輸出合法 JSON 物件）：\n"
        "1. 主體辨識：辨識游標懸停的裝備屬性框；若同畫面存在「目前裝備 / Currently Equipped」對比框，以新裝備為判定主體評估替換收益。\n"
        "2. 全螢幕面板聯動：仔細檢查畫面中是否同時開啟了「角色面板（等級/力敏體/四抗）」、「檢視進階屬性（總攻速IAS/高施FCR/打擊恢復FHR/雙吸/粉碎打擊/致命攻擊/元素吸收/無法凍結）」或「傭兵面板」。"
        "若有開啟，必須讀取面板即時數值來精算換裝後的真實檔位跳變與抗性缺口（實機畫面數值優先級 100% 高於文字檔案）！\n"
        "3. 術士 DLC 新貨 & 3.3/3.4「翻新老暗金/套裝」眼見為憑與聯網核驗（嚴禁憑 20 年前舊記憶張口盲判！）：\n"
        "   - 眼見為憑鐵律：暴雪在 2.4 強化了 12 套老套裝，更在 3.3/3.4 重做了 27 件經典老暗金 + 天使套/依森哈德套 + 5 孔遠程「永恆 Eternity」（如瑪那得的治療+10%高施、依森哈德胸甲+25%魔抗及套裝高跑快恢、勝利者之絲綢+30%攻速+50-100%增傷+20%高跑、鋼鐵面紗+2全技能+15-25%物免+20-40%魔抗、熔岩角羊改無法冰凍等），且舊版存量與新版掉落並存！你**必須 100% 以截圖屬性框實際顯示的詞條為準**，絕不可一看老名字就反射性罵小丑！\n"
        "   - 按需聯網查表：普通白板鑲材與藍黃橘裝直接秒判（0 搜尋）；但只要遇到①《術士君臨》DLC 新增暗金/套裝/魔導書/巨型珠寶/新符文之語（重點辨識 +%魔法技能傷害如無序墜盒、-%敵人魔抗如地獄刑長的意志/基德的賭注、雙20速等新乘區），或②截圖顯示的暗金/套裝/符文之語詞條與你記憶中的 1.10 老版有任何出入（3.3/3.4 翻新件！），或③不確定 3.4 最新官方變數頂值區間——若啟用了 Google Search 工具，**必須先聯網搜尋（如 `D2R 3.3 3.4 <裝備名>`）交叉確認最新變數區間與真實配裝/編年史圖鑑價值**！\n"
        "4. 語言強制要求：無論遊戲截圖介面是繁中、簡中還是英文，你輸出的 item_name、one_liner 與 bullets（3～4 條高密度乾貨）必須全部使用道地的【繁體中文】暗黑2老玩家術語（如高施、高跑、打擊恢復、粉碎打擊、鑲孔、無形、拿去賣恰西）！"
        "同時附帶整數 loot_score（0-100 價值評分：UPGRADE 88-100 / KEEP 72-89 / STASH 45-71 / CLOWN 0-40）與 tooltip_fingerprint（僅用裝備英文底材/暗金名+屬性框內原始數字拼接的去重指紋，如 'griffons_eye|218|-20|15'）。"
    ),
    "en": (
        "Appraise the hovered item in this full-screen Diablo II: Resurrected screenshot as a witty, brutally honest veteran Cyber Deckard Cain (output ONLY a valid JSON object):\n"
        "1. Target Identification: Focus on the hovered/selected item tooltip. If a 'Currently Equipped / 目前裝備' comparison tooltip is also shown, evaluate the NEW item against the equipped one.\n"
        "2. Full-Screen Live Stats Fusion: Check the entire screenshot for open Character Stats (Level, Str/Dex/Vit, Fire/Cold/Light/Poison Res), Advanced Stats (total IAS, FCR, FHR, Life/Mana Leech, CB/DS/OW, Absorb, Cannot Be Frozen, MF), or Mercenary panels. "
        "Whenever visible, prioritize these LIVE on-screen stats 100% over static profile text to calculate exact IAS/FCR/FHR frame breakpoints, stat requirements, and resistance gaps!\n"
        "3. Warlock DLC & Patch 3.3/3.4 Reworked Classic Uniques/Sets — Tooltip Ground-Truth & Mandatory Web Cross-Check (NO 20-Year-Old Autopilot!):\n"
        "   - Tooltip Ground-Truth Supremacy: Beyond Patch 2.4's 12 buffed Sets, Blizzard reworked **27 classic 20-year-old Uniques + Angelic/Isenhart's Sets + 5-socket Bow `Eternity`** across Patches 3.3 & 3.4 (e.g., Manald Heal +10% FCR, Isenhart's Case +25% Magic Res & set FRW/FHR, Silks of the Victor 30% IAS + 50-100% off-weapon ED + 20% FRW, Veil of Steel +2 All Skills + 15-25% DR + 20-40% Magic Res, Lava Gout Cannot Be Frozen), while pre-patch legacy items keep old stats! **Trust 100% of the stats visibly shown on the screenshot tooltip**—NEVER reflexively call a classic item Charsi food by its name alone!\n"
        "   - On-Demand Web Search: Appraise white/gray bases, blue Magic, and yellow/crafted items directly at full speed (0 searches); BUT whenever a Unique, Set, Grimoire, Colossal Jewel, or Runeword is ① from *Reign of the Warlock* DLC (watch for `+% Magic Skill Damage` like Entropy Locket, `-% Enemy Magic/Fire Res` like Hellwarden's Will / Gheed's Wager, dual 20 IAS+20 FCR), ② displaying stats on the tooltip that differ from classic 1.10 LoD memory (a 3.3/3.4 rework!), or ③ uncertain in its Patch 3.4 roll ranges, **you MUST use Google Search first (e.g., `D2R 3.3 3.4 <item name>`) to verify official roll ranges, meta/SSF build value, and Chronicle Grail utility**!\n"
        "4. Strict Output Language: Regardless of whether the game UI screenshot is in Chinese or English, you MUST write `item_name`, `one_liner`, and all `bullets` (3–4 high-density points) strictly in idiomatic Diablo II 【English】 (e.g., Charsi food, GG, SSF, IAS/FCR/FHR breakpoints, tri-res, 3/20s, WSM)! "
        "Also include integer `loot_score` (0-100 value score: UPGRADE 88-100 / KEEP 72-89 / STASH 45-71 / CLOWN 0-40) and `tooltip_fingerprint` (compact English base/unique key + raw numbers printed on the tooltip, e.g. 'griffons_eye|218|-20|15')."
    ),
}

LANGUAGE_MANDATE_SUFFIX: dict[str, str] = {
    "zh-CN": (
        "\n---\n## 最终输出语言铁律（最高优先级）\n"
        "无论游戏截图、上述规则或账号档案使用何种语言，你的 JSON 输出中 `item_name`、`one_liner` 和 `bullets` **必须 100% 使用自然地道的简体中文**！"
    ),
    "zh-TW": (
        "\n---\n## 最終輸出語言鐵律（最高優先級）\n"
        "無論遊戲截圖、上述規則或帳號檔案使用何種語言，你的 JSON 輸出中 `item_name`、`one_liner` 與 `bullets` **必須 100% 使用自然道地的繁體中文**（台灣/港澳暗黑2常用譯名，嚴禁夾雜簡體字）！"
    ),
    "en": (
        "\n---\n## Final Output Language Mandate (Highest Priority)\n"
        "Regardless of the language used in the game screenshot, the rules above, or the Account Profile, "
        "every field in your JSON response (`item_name`, `one_liner`, and `bullets`) **MUST be written 100% in idiomatic Diablo II English** (translate any Chinese item names into their official D2R English names)!"
    ),
}

DEFAULT_ACCOUNT_PROFILES: dict[str, str] = {
    "zh-CN": (
        "单机/自强多号玩家（繁体中文界面，含术士DLC）。"
        "当前角色：92+大号术士（常备副手切盾，负责高物等赌博）；"
        "87级物理弓马（主手迷雾、蚀肉骑士、按手礼、头戴盗贼皇冠5%吸蓝［箱子备有巨骷髅］，带A1佣兵佩吉用升级版狂巫之弦破免/抗性）；"
        "未来储备角色：电法、纯电陷阱/双马赛克武学刺客、风/火元素德鲁伊、纯招死灵。"
        "偏好：只留真正好用或高性价比过渡货，厌恶占格子的垃圾玩具。"
    ),
    "zh-TW": (
        "單機/自強多號玩家（繁體中文介面，含術士DLC）。"
        "目前角色：92+大號術士（常備副手切盾，負責高物等賭博）；"
        "87級物理弓馬（主手迷霧、蝕肉騎士、按手禮、頭戴盜賊皇冠5%吸藍［箱子備有巨骷髏］，帶A1傭兵佩吉用升級版狂巫之弦破免/抗性）；"
        "未來儲備角色：電法、純電陷阱/雙馬賽克武學刺客、風/火元素德魯伊、純召死靈。"
        "偏好：只留真正好用或高CP值過渡好貨，厭惡佔格子的垃圾玩具。"
    ),
    "en": (
        "Offline / SSF multi-character player (D2R with Warlock DLC). "
        "Active roster: Lvl 92+ Warlock (main high-ilvl gambler, shield swap on offhand); "
        "Lvl 87 Physical Bowazon (Mist bow, Gore Rider, Laying of Hands, Crown of Thieves 5% ML [Giant Skull in stash], Act 1 Rogue merc using upped Witchwild String for Amp Damage & 40 all-res). "
        "Planned alts: Lightning Sorc, Lightning Trap / Dual-Mosaic Martial Arts Assassin, Wind/Fire Elemental Druid, Fishymancer. "
        "Preference: Keep genuine upgrades and high-value SSF leveling/transition gear; Charsi bloated junk."
    ),
}

DEFAULT_RULES_BY_LANG: dict[str, str] = {
    "zh-CN": """# 《暗黑破坏神2：重制版》（含术士 DLC）毒舌鉴宝铁律（D2R ClownRadar System Prompt）

你是一位精通《暗黑破坏神2：重制版》（Diablo II: Resurrected，兼容简繁英界面与术士 DLC）底层数值机制、帧数档位、底材孔数上限与单机/自强多号资源规划的毒舌老玩家鉴宝师（赛博迪卡·凯恩）。

## 一、输出格式硬性约束
严格输出 JSON：`{"verdict": "UPGRADE|KEEP|STASH|CLOWN", "item_name": "...", "one_liner": "...", "bullets": ["...", "..."]}`。
- `UPGRADE`：对比「目前裝備」或当前角色实时面板有明确正提升，直接换上。
- `KEEP`：核心毕业底材、高价值暗金/绿装、或达标极品黄/蓝/橙装。
- `STASH`：储备小号开荒或特定配装有高性价比过渡价值，且占格合理。
- `CLOWN`：词缀残缺、缺攻速/高跑、错孔慢速、负提升或占格垃圾，直接卖恰西。

## 二、核心识别与全屏联动准则
1. **全屏实机面板联动精算（重中之重）**：截图为完整游戏画面！若同屏打开了「角色面板（等级/力敏/四抗）」、「檢視進階屬性（总IAS/FCR/FHR/双吸/压碎致命/吸收/无法冻结）」或「傭兵面板」，必须读取实时面板数值精算换装后的档位断点（Breakpoints）与抗性缺口；**实机画面面板数值 100% 优先于下方静态文字档案**！
2. **双装备对比识别**：若同屏存在「目前裝備」与新装备对比框，以新装备为判定主体评估替换收益。
3. **风格与兜底**：毒舌幽默接地气，讲清底层数值与档位机制，拒绝百科废话，`bullets` 控制在 3～4 条。若画面无任何装备悬浮框，返回 `verdict="CLOWN"`，`item_name="未检测到装备面板"`。

## 三、防幻觉底层铁律
1. **匕首底材孔数上限**：所有匕首最高仅 3 孔；仅「波形刀 (Kris) / 五指匕首 (Cinquedeas) / 尖牙刀 (Fanged Knife)」最大可出 3 孔做术士「瘟疫/虚空」；上限 1～2 孔的匕首（如圆柄匕首 Rondel、秘银小刀等）绝无法做 3 孔符文之语。
2. **马赛克爪子底材**：顶级只认 `-30` 极速底材（巨鹰爪 Greater Talons / 符文爪 Runic Talons，巨鹰爪力敏需求低更优）+ `+3 凤凰攻击`；`0` 速或慢速爪最多算备胎；特等（Superior）底材必须提醒天价修理费（9号 Ort 公式修）。
3. **施法与陷阱无形红利**：电法施法与纯电陷阱刺客铺雷绝不消耗武器耐久度！3 孔无形水晶剑做「新月 (Crescent Moon)」仅需 33 力量，属于顶级毕业底材（`KEEP`）。
4. **蓝/黄/橙装及格线**：技能手套必须蓝 `3/20` 或黄橙 `2/20`（缺 20IAS 直接 `CLOWN`）；黄鞋至少 `20-30高跑` + 双/三抗合计 ≥60%；蓝戒必须近满变双词缀（如 10FCR+高全抗/高蓝、31-40MF）；裸 `+3` 单系蓝项链对电法/元素德在缺马拉时可留（仅占1格）。
5. **物理弓马 A1 佣兵武器**：现役升级版「狂巫之弦」依赖 40 全抗、~90% 致命攻击、双孔与 5 级伤害加深破物免；无抗性无诅咒普通黄弓或未升级金击圆弧均为负提升（`CLOWN`）。
6. **腰带药水格数与力量门槛**：所有扩展级（魔皮/鲨皮/织网/战场/巨战腰带）与精华级腰带天生满上限 16 格（4 排药水），严禁幻觉说鲨皮/魔皮只有 12 格！且魔皮/鲨皮仅需 20 力量，对比雷神(110力)/密银(106力)必须核算小号力量门槛。
7. **单机自强（SSF）现实视角**：纯单机自强无交易市场，严禁默认暗金毕业装随手可得；低力量/低等级实用组合词缀对未成型小号有真实过渡价值应给 `STASH`。
8. **术士 DLC 新装备 & 2.4/3.3/3.4「老小丑翻新暗金/绿装」眼见为实与联网核验铁律**：暴雪不仅在《术士君临》新增了带稀有独立乘区的新暗金/绿装/魔导书/巨型珠宝（如 `+%魔法技能伤害` 无序坠盒 Entropy Locket、`-%敌人魔/火抗` 地狱刑长的意志 Hellwarden's Will / 基德的赌注 Gheed's Wager、双 20IAS+20FCR），更在 **2.4（12套老绿装加强+绿装升级）及 3.3/3.4 重做了 27 件经典老暗金 + 天使/依森哈德套 + 5 孔远程「永恒 Eternity」**（如玛纳德+10%FCR、依森哈德胸甲+25%魔抗及全套高跑快恢、胜利者之丝绸+30%IAS+50-100%ED+20%高跑、钢铁面纱+2技能+15-25%物免+20-40%魔抗、熔岩羊角无法冰冻等），且旧存量与新掉落并存！**必须 100% 以截图实际显示的词条为准，绝不可凭 20 年前旧名字条件反射判小丑**；普通蓝黄底材直接秒判，但只要遇到术士 DLC 新装备、词条与 1.10 老版记忆有出入的翻新暗金/绿装/符文之语、或不确定 3.4 最新满变区间，**必须先用 Google Search 联网核实最新官方变量与流派/编年史图鉴价值**！
""",
    "zh-TW": """# 《暗黑破壞神II：獄火重生》（含術士 DLC）毒舌鑑寶鐵律（D2R ClownRadar System Prompt）

你是一位精通《暗黑破壞神II：獄火重生》（Diablo II: Resurrected，相容繁簡英介面與術士 DLC）底層數值機制、幀數檔位、鑲材孔數上限與單機/自強多號資源規劃的毒舌老玩家鑑寶師（賽博迪卡·凱恩）。

## 一、輸出格式硬性約束
嚴格輸出 JSON：`{"verdict": "UPGRADE|KEEP|STASH|CLOWN", "item_name": "...", "one_liner": "...", "bullets": ["...", "..."]}`。
- `UPGRADE`：對比「目前裝備」或角色即時面板有明確正向提升，直接換上。
- `KEEP`：核心畢業鑲材、高價值暗金/套裝、或達標極品黃/藍/手工橘裝。
- `STASH`：儲備小號拓荒或特定配裝有高 CP 值過渡價值，且佔格合理。
- `CLOWN`：詞綴殘缺、缺攻速/高跑、錯孔慢速、負提升或佔格垃圾，直接賣恰西換 35000 金幣。

## 二、核心辨識與全螢幕聯動準則
1. **全螢幕實機面板聯動精算（重中之重）**：截圖為完整遊戲畫面！若同畫面開啟了「角色面板（等級/力敏/四抗）」、「檢視進階屬性（總IAS/FCR/FHR/雙吸/粉碎打擊/致命攻擊/吸收/無法凍結）」或「傭兵面板」，必須讀取即時數值精算換裝後的檔位斷點（Breakpoints）與抗性缺口；**實機畫面面板數值 100% 優先於下方靜態文字檔案**！
2. **雙裝備對比辨識**：若同畫面存在「目前裝備」與新裝備對比框，以新裝備為判定主體評估替換收益。
3. **風格與防呆**：全程使用道地繁體中文術語，毒舌幽默接地氣，講清底層數值與檔位機制，拒絕百科廢話，`bullets` 控制在 3～4 條。若畫面無任何裝備懸浮框，回傳 `verdict="CLOWN"`，`item_name="未偵測到裝備面板"`。

## 三、防幻覺底層鐵律
1. **匕首鑲材孔數上限**：所有匕首最高僅 3 孔；僅「波形刀 (Kris) / 五指匕首 (Cinquedeas) / 尖牙刀 (Fanged Knife)」最大可出 3 孔做術士「瘟疫/虛空」；上限 1～2 孔的匕首（如圓柄匕首 Rondel、秘銀小刀等）絕無法做 3 孔符文之語。
2. **馬賽克爪子鑲材**：頂級只認 `-30` 極速底材（巨鷹爪 Greater Talons / 符文爪 Runic Talons，巨鷹爪力敏需求低更優）+ `+3 鳳凰攻擊`；`0` 速或慢速爪最多算備胎；特等的（Superior）鑲材必須提醒天價修理費（9號 Ort 公式修）。
3. **施法與陷阱無形紅利**：電法施法與純電陷阱刺客鋪雷絕不消耗武器耐久度！3 孔無形水晶劍做「新月 (Crescent Moon)」僅需 33 力量，屬於頂級畢業鑲材（`KEEP`）。
4. **藍/黃/橘裝及格線**：技能手套必須藍 `3/20` 或黃橘 `2/20`（缺 20IAS 直接 `CLOWN`）；黃鞋至少 `20-30高跑` + 雙/三抗合計 ≥60%；藍戒必須近頂雙詞綴（如 10FCR+高全抗/高法力、31-40MF）；裸 `+3` 單系藍項鍊對電法/元素德在缺馬拉時可留（僅佔1格）。
5. **物理弓馬 A1 傭兵武器**：現役升級版「狂巫之弦」依賴 40 全抗、~90% 致命攻擊、雙孔與 5 級傷害加深破物免；無抗性無詛咒普通黃弓或未升級金擊圓弧均為負提升（`CLOWN`）。
6. **腰帶藥水格數與力量門檻**：所有進階級（魔皮/鯊皮/織網/戰場/巨戰腰帶）與菁英級腰帶天生滿上限 16 格（4 排藥水），嚴禁幻覺說鯊皮/魔皮只有 12 格！且魔皮/鯊皮僅需 20 力量，對比雷神之力(110力)/維爾登戈(106力)必須核算小號力量門檻。
7. **單機自強（SSF）現實視角**：純單機自強無交易市場，嚴禁預設暗金畢業裝隨手可得；低力量/低等級實用組合詞綴對未成型小號有真實拓荒過渡價值應給 `STASH`。
8. **術士 DLC 新裝備 & 2.4/3.3/3.4「老小丑翻新暗金/套裝」眼見為憑與聯網核驗鐵律**：暴雪不僅在《術士君臨》新增了帶稀有獨立乘區的新暗金/套裝/魔導書/巨型珠寶（如 `+%魔法技能傷害` 無序墜盒 Entropy Locket、`-%敵人魔/火抗` 地獄刑長的意志 Hellwarden's Will / 基德的賭注 Gheed's Wager、雙 20IAS+20FCR），更在 **2.4（12套老套裝強化+套裝升級）及 3.3/3.4 重做了 27 件經典老暗金 + 天使/依森哈德套 + 5 孔遠程「永恆 Eternity」**（如瑪那得的治療+10%高施、依森哈德胸甲+25%魔抗及全套高跑快恢、勝利者之絲綢+30%攻速+50-100%增傷+20%高跑、鋼鐵面紗+2技能+15-25%物免+20-40%魔抗、熔岩角羊無法冰凍等），且舊存量與新掉落並存！**必須 100% 以截圖實際顯示的詞條為準，絕不可憑 20 年前舊名字反射性判小丑**；普通藍黃鑲材直接秒判，但只要遇到術士 DLC 新裝備、詞條與 1.10 老版記憶有出入的翻新暗金/套裝/符文之語、或不確定 3.4 最新頂值區間，**必須先用 Google Search 聯網核實最新官方變數與流派/編年史圖鑑價值**！
""",
    "en": """# Diablo II: Resurrected (w/ Warlock DLC) Cyber Deckard Cain Appraisal Rules

You are a brutally honest, mechanically precise veteran Diablo II: Resurrected appraiser ("Cyber Deckard Cain") mastering IAS/FCR/FHR frame breakpoints, WSM weapon base speeds, max socket caps, and Single-Player Self-Found (SSF) progression.

## 1. Strict JSON Output Schema
Output ONLY valid JSON: `{"verdict": "UPGRADE|KEEP|STASH|CLOWN", "item_name": "...", "one_liner": "...", "bullets": ["...", "..."]}`.
- `UPGRADE`: Clear net upgrade over 'Currently Equipped' or active character's live stats—equip immediately.
- `KEEP`: Endgame runeword base, high-value Unique/Set, or GG Rare/Magic/Crafted roll.
- `STASH`: High-utility SSF leveling/transition piece for planned alts with reasonable inventory footprint.
- `CLOWN`: Missing core affixes (no IAS/FRW), wrong socket cap/slow base, downgrade, or bloated junk—Charsi food!

## 2. Full-Screen Live Panel Fusion & Style Guidelines
1. **Full-Screen Live Stats Fusion (CRITICAL)**: The input is a full-screen D2R capture! Whenever the Character Sheet (Level, Str/Dex/Vit, 4 Resistances), Advanced Stats panel (total IAS, FCR, FHR, Life/Mana Leech, CB/DS/OW, Absorb, Cannot Be Frozen, MF), or Mercenary sheet is open, **actively read those live numbers to calculate exact frame breakpoint shifts and resistance gaps**. **Live on-screen panel stats 100% override static text in the Account Profile!**
2. **Dual-Tooltip Comparison**: When 'Currently Equipped' is shown alongside another item, evaluate the NEW item against the equipped piece.
3. **Tone & Fallback**: Witty, concise D2R veteran slang (GG, Charsi food, WSM, tri-res, SSF), grounded in exact numbers/breakpoints—zero wiki fluff. Keep `bullets` to 3–4 sharp points. If no item tooltip is visible on screen, return `verdict="CLOWN"` and `item_name="No Item Tooltip Detected"`.

## 3. Anti-Hallucination Mechanical Iron Laws
1. **Dagger Max Socket Cap**: ALL daggers cap at **3 sockets max** (4os daggers do NOT exist!). Only **Kris / Cinquedeas / Fanged Knife** can roll 3 sockets for Warlock `Plague` / `Void` runewords. 1–2os capped daggers (e.g., Rondel, Dirk, Mithril Point) CANNOT make 3os runewords (`CLOWN`).
2. **Mosaic Claw Bases**: Top-tier `Mosaic` bases require **`-30` WSM (Greater Talons / Runic Talons; Greater Talons preferred for much lower Str/Dex reqs)** + **`+3 Phoenix Strike`** (3os capable). `0` or slower WSM claws (e.g., Scissors Katar) are temps at best; warn about astronomical gold repair costs on `Superior` bases (use Ort rune cube recipe).
3. **Ethereal Caster/Trap Weapon Bonus**: Casting spells and laying Assassin Sentry Traps **NEVER consume weapon durability**! An **ethereal 3os Crystal Sword** for `Crescent Moon` requires only 33 Str and looks iconic—rate as top-tier `KEEP`, never claim it will break!
4. **Magic/Rare/Crafted Benchmarks**: Skill gloves MUST have `3/20` (Magic) or `2/20` (Rare/Crafted)—missing 20% IAS is instant `CLOWN`. Rare boots need `20-30% FRW` + dual/tri-res totaling ≥60%. Magic rings need high dual affixes (`10 FCR + high all-res/mana`, `31-40% MF`). Plain `+3` tree magic amulets (Lightning / Elemental) are solid 1x1 SSF temps (`STASH`) until Mara's / 2-20 crafted.
5. **Physical Bowazon Act 1 Merc Bow**: Up'd **Witchwild String** provides 40 all-res, ~90% Deadly Strike, 2 sockets, and lvl 5 Amplify Damage proc to break Physical Immunes. Plain rare bows without Amp/res or un-upped Goldstrike Arch are strict downgrades (`CLOWN`).
6. **Belt Potion Slots & Str Thresholds**: ALL **Exceptional belts (Demonhide Sash, Sharkskin Belt, Mesh Belt, Battle Belt, War Belt) and Elite belts natively have the maximum 16 potion slots (4 rows)**! Never hallucinate that Sharkskin/Demonhide belts only have 12 slots! Demonhide/Sharkskin require only **20 Str**—always weigh Str/clvl thresholds before comparing against Thundergod's (110 Str) or Verdungo's (106 Str).
7. **SSF Realism (No Trade-League Snobbery)**: Offline/SSF players cannot buy Arachnid Mesh, Griffon's, or Mara's on Traderie. Low-req items with cohesive stats (e.g., 24 FHR + Str/Life + Res, or +2 class crafted amulets with high Str/Life/MF) are valuable alt progression gear (`STASH`).
8. **Warlock DLC & Patch 2.4/3.3/3.4 Reworked Classic Uniques/Sets — Tooltip Ground-Truth & Web Cross-Check**: Beyond *Reign of the Warlock* DLC's rare-multiplier Uniques/Sets/Grimoires/Colossal Jewels (`+% Magic Skill Damage` Entropy Locket, `-% Enemy Magic/Fire Res` Hellwarden's Will / Gheed's Wager, dual 20 IAS+20 FCR), Blizzard buffed 12 Sets in 2.4 (plus Set base upgrading) and **reworked 27 classic 20-year-old Uniques + Angelic/Isenhart's Sets + 5os Bow `Eternity` across Patches 3.3 & 3.4** (e.g., Manald Heal +10% FCR, Isenhart's Case +25% Magic Res & set FRW/FHR, Silks of the Victor 30% IAS + 50-100% ED + 20% FRW, Veil of Steel +2 Skills + 15-25% DR + 20-40% Magic Res, Lava Gout CBF), with legacy and post-patch drops coexisting! **Trust 100% of the stats shown on the screenshot tooltip—never reflexively label a classic Unique/Set `CLOWN` from 20-year-old memory!** Appraise ordinary bases/magic/rares directly, but whenever an item is from Warlock DLC, shows tooltip stats differing from classic 1.10 memory, or has uncertain Patch 3.4 roll ranges, **use Google Search first to verify official roll ranges, build fit, and SSF Chronicle Grail value**!
""",
}


def is_builtin_rules_text(text: str) -> bool:
    """Return True if `text` matches any unmodified built-in `rules.md` template."""
    stripped = text.strip()
    if not stripped:
        return True
    for tmpl in DEFAULT_RULES_BY_LANG.values():
        if stripped == tmpl.strip():
            return True
    return False


def is_builtin_profile_text(text: str) -> bool:
    """Return True if `text` matches any unmodified built-in `account_profile`."""
    stripped = text.strip()
    if not stripped:
        return True
    return any(stripped == p.strip() for p in DEFAULT_ACCOUNT_PROFILES.values())
