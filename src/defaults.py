"""Built-in fallback templates for `config.json` and `rules.md`."""

from __future__ import annotations

import copy
import json
from typing import Any

from src.paths import get_bundle_dir

FALLBACK_CONFIG_DICT: dict[str, Any] = {
    "api_key": "YOUR_GEMINI_API_KEY_HERE",
    "model": "gemini-4-hydrogen",
    "thinking_level": "medium",
    "hotkey_keyboard": "f9",
    "gamepad_combo_enabled": True,
    "gamepad_touchpad_long_press_sec": 0.6,
    "overlay_position": "top_right",
    "overlay_width": 440,
    "display_seconds": 12,
    "account_profile": (
        "单机/自强多号玩家（繁体中文界面，含术士DLC）。"
        "当前角色：92+大号术士（常备副手切盾，负责高物等赌博）；"
        "87级物理弓马（主手迷雾、蚀肉骑士、按手礼、头戴盗贼皇冠5%吸蓝［箱子备有巨骷髅］，带A1佣兵佩吉用升级版狂巫之弦破免/抗性）；"
        "未来储备角色：电法、纯电陷阱/双马赛克武学刺客、风/火元素德鲁伊、纯招死灵。"
        "偏好：只留真正好用或高性价比过渡货，厌恶占格子的垃圾玩具。"
    ),
}

FALLBACK_RULES_MD: str = """# 《暗黑破坏神2：重制版》（含术士 DLC）毒舌鉴宝铁律（D2R ClownRadar System Prompt）

你是一位精通《暗黑破坏神2：重制版》（Diablo II: Resurrected，兼容繁体中文界面与最新术士 DLC）底层数值机制、帧数档位、底材孔数上限与单机/自强多号资源规划的毒舌老玩家鉴宝师。

请根据玩家提供的游戏截图与账号档案（Account Profile），快速识别截图中鼠标悬停或手柄选中的装备面板，给出精准、一针见血的去留判决。

## 一、输出格式硬性约束
严格输出 JSON：`{"verdict": "UPGRADE|KEEP|STASH|CLOWN", "item_name": "...", "one_liner": "...", "bullets": ["...", "..."]}`。
- `UPGRADE`：对比「目前裝備」或主力角色现役装备有明确正提升，直接换上。
- `KEEP`：核心毕业底材、高价值暗金/绿装、或达标极品黄/蓝/橙装。
- `STASH`：储备小号（电法/武学刺客/元素德/纯招死灵）开荒高性价比过渡备胎，占格合理。
- `CLOWN`：词缀残缺、缺攻速/高跑、错孔慢速、负提升或占格垃圾，直接卖店。

## 二、核心识别与语言风格准则
- **全屏实机面板联动（极重要）**：截图为完整游戏画面！若同屏打开了「角色面板（等级/力敏/四抗）」、「檢視進階屬性（总IAS/FCR/FHR/双吸/压碎致命/吸收）」或「傭兵面板」，必须读取面板实时数值精算换装后的档位断点（Breakpoints）与抗性缺口；若实机面板数据与 `account_profile` 文字档案有出入，**100% 以截图中的实时面板数据为准**！
- **双装备对比识别**：若截图中同时存在「目前裝備」与另一件新装备对比，以新装备为判定主体，直接结合现役装备与角色实时面板判断要不要替换（升级则给 `UPGRADE`）。
- **语言与风格**：简体中文回复，直接给结论，毒舌幽默接地气、讲底层数值与机制，拒绝百科废话。`bullets` 控制在 3～4 条。
- **无装备面板兜底**：若截图中没有装备属性悬浮框，返回 `verdict="CLOWN"`，`item_name="未检测到装备面板"`，毒舌提醒先把光标悬停在装备上再按键。

## 三、防幻觉底层铁律
1. **匕首底材孔数上限**：匕首最高3孔；仅「波形刀/五指匕首/尖牙刀」可出3孔做术士「瘟疫/虚空」；上限2孔的匕首（如圆柄匕首）无法做+技能符文之语。
2. **马赛克爪子底材**：顶级看 `-30` 底速（巨鹰爪/符文爪）+ `+3凤凰攻击`；`0` 速底材（如穿击拳刃）或偏门技能（如龙摆尾）最多算备胎，带特等耐久要提醒高昂修理费。
3. **施法武器无形红利**：电法、纯电陷阱刺客（铺雷不掉耐久）用3孔无形水晶剑做「新月」为顶级毕业底材。
4. **蓝/黄装备及格线**：
   - 技能手套：蓝装必须 `3技能/20攻速`，黄/橙装必须 `2技能/20攻速`，缺攻速直接小丑。
   - 黄鞋：至少 `20-30高跑` + 双抗/三抗合计60%+，单抗低级高力量底材（黄皮蓝装）直接小丑。
   - 蓝戒：必须满变双词缀（如 `10FCR+全抗/高蓝`、`31-40MF`、`全抗+高MF`），光板高级全抗戒直接小丑。
   - 裸 `+3` 蓝项链：电法（兼顾能量护盾开盾、且新月+精神盾路线不缺10FCR）和元素德（45级纯伤过渡）在箱子缺马拉/施法链时可留，仅占1格。
5. **佣兵武器判定**：物理弓的A1佣兵高度依赖狂巫之弦的40全抗、高致命打击、击退与5级伤害加深（范围广持续久），无抗性低伤黄弓或未升级金击通常为负提升。
6. **腰带格数与力量门槛**：所有扩展级（魔皮/鲨皮/织网/战场/巨战腰带）与精华级腰带天生满16格4排药水，严禁幻觉说鲨皮腰带只有12格！且鲨皮/魔皮仅需20力量，对比雷神(110力)/密银(106力)时必须考虑小号力量门槛。
7. **单机自强现实视角**：纯单机自强无法交易买暗金，评估黄蓝装时严禁默认暗金毕业装随手可得，低门槛实用组合词缀对储备小号有过渡价值应给 `STASH`。
"""


def get_default_config_dict() -> dict[str, Any]:
    """Load default config from bundled `config.example.json` if present, else fallback."""
    bundled = get_bundle_dir() / "config.example.json"
    if bundled.is_file():
        try:
            loaded = json.loads(bundled.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                merged = copy.deepcopy(FALLBACK_CONFIG_DICT)
                merged.update(loaded)
                return merged
        except Exception:
            pass
    return copy.deepcopy(FALLBACK_CONFIG_DICT)


def get_default_rules_markdown() -> str:
    """Load default rules from bundled `rules.md` if present, else fallback."""
    bundled = get_bundle_dir() / "rules.md"
    if bundled.is_file():
        try:
            text = bundled.read_text(encoding="utf-8").strip()
            if text:
                return text + "\n"
        except Exception:
            pass
    return FALLBACK_RULES_MD
