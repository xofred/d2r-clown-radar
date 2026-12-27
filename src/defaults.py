"""Built-in fallback templates for `config.json` and `rules.md` across `zh-CN`, `zh-TW`, and `en`."""

from __future__ import annotations

import copy
import json
from typing import Any

from src.i18n import (
    DEFAULT_ACCOUNT_PROFILES,
    DEFAULT_RULES_BY_LANG,
    is_builtin_rules_text,
    resolve_language,
)
from src.paths import get_bundle_dir

FALLBACK_CONFIG_DICT: dict[str, Any] = {
    "api_key": "YOUR_GEMINI_API_KEY_HERE",
    "language": "auto",
    "model": "gemini-4-hydrogen",
    "thinking_level": "medium",
    "web_search_grounding": True,
    "hotkey_keyboard": "f9",
    "gamepad_combo_enabled": True,
    "gamepad_touchpad_long_press_sec": 0.6,
    "overlay_position": "top_right",
    "overlay_width": 440,
    "display_seconds": 24,
    "stats_hotkey": "f11",
    "stats_gamepad_enabled": True,
    "stats_display_seconds": 12,
    "career_hotkey": "shift+f11",
    "career_display_seconds": 16,
    "memory_probe_enabled": False,
    "memory_probe_hotkey": "f10",
    "ammo_hud_enabled": True,
    "ammo_hud_poll_ms": 500,
    "ammo_fast_cache_enabled": True,
    "ammo_perf_stats_enabled": False,
    "ammo_hud_margin_right": 140,
    "ammo_hud_margin_top": 108,
    "ammo_low_warning": 120,
    "ammo_critical_warning": 40,
    "account_profile": DEFAULT_ACCOUNT_PROFILES["zh-CN"],
}


def get_default_config_dict(lang_spec: str = "auto") -> dict[str, Any]:
    """Load default config dictionary localized to `lang_spec` (`'auto'`, `'zh-CN'`, `'zh-TW'`, `'en'`)."""
    resolved = resolve_language(lang_spec)
    base = copy.deepcopy(FALLBACK_CONFIG_DICT)

    bundled = get_bundle_dir() / "config.example.json"
    if bundled.is_file():
        try:
            loaded = json.loads(bundled.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base.update(loaded)
        except Exception:
            pass

    base["language"] = lang_spec if lang_spec in {"auto", "zh-CN", "zh-TW", "en"} else "auto"
    base["account_profile"] = DEFAULT_ACCOUNT_PROFILES.get(resolved, DEFAULT_ACCOUNT_PROFILES["zh-CN"])
    return base


def get_default_rules_markdown(lang_spec: str = "auto") -> str:
    """Return built-in anti-hallucination `rules.md` localized to `lang_spec`."""
    resolved = resolve_language(lang_spec)
    if resolved == "zh-CN":
        bundled = get_bundle_dir() / "rules.md"
        if bundled.is_file():
            try:
                text = bundled.read_text(encoding="utf-8").strip()
                if text:
                    return text + "\n"
            except Exception:
                pass
    return DEFAULT_RULES_BY_LANG.get(resolved, DEFAULT_RULES_BY_LANG["zh-CN"])


def is_unmodified_builtin_rules(text: str) -> bool:
    """Check whether `text` matches either any i18n rules template or bundled `rules.md`."""
    if is_builtin_rules_text(text):
        return True
    bundled = get_bundle_dir() / "rules.md"
    if bundled.is_file():
        try:
            if text.strip() == bundled.read_text(encoding="utf-8").strip():
                return True
        except Exception:
            pass
    return False
