"""Configuration and system-prompt manager with multi-language support (`zh-CN`, `zh-TW`, `en`)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
from typing import Any

from src.defaults import (
    get_default_config_dict,
    get_default_rules_markdown,
    is_unmodified_builtin_rules,
)
from src.i18n import (
    DEFAULT_ACCOUNT_PROFILES,
    LANGUAGE_ALIASES,
    LANGUAGE_MANDATE_SUFFIX,
    is_builtin_profile_text,
    resolve_language,
)
from src.paths import get_app_dir, get_config_path, get_rules_path

logger = logging.getLogger(__name__)

VALID_OVERLAY_POSITIONS = {"top_right", "top_left", "bottom_right", "bottom_left"}
VALID_THINKING_LEVELS = {"minimal", "low", "medium", "high"}
PLACEHOLDER_API_KEY = "YOUR_GEMINI_API_KEY_HERE"


def normalize_language_setting(raw_lang: str | None) -> str:
    """Normalize config `language` setting into `'auto'`, `'zh-CN'`, `'zh-TW'`, or `'en'`."""
    cleaned = (raw_lang or "auto").strip()
    low = cleaned.lower()
    if not low or low == "auto":
        return "auto"
    if low in LANGUAGE_ALIASES:
        return LANGUAGE_ALIASES[low]
    logger.warning("Unknown language '%s'; falling back to 'auto'.", cleaned)
    return "auto"


@dataclass(slots=True)
class AppConfig:
    """Validated runtime configuration loaded from `config.json`."""

    api_key: str
    language: str
    model: str
    thinking_level: str
    web_search_grounding: bool
    hotkey_keyboard: str
    gamepad_combo_enabled: bool
    gamepad_touchpad_long_press_sec: float
    overlay_position: str
    overlay_width: int
    display_seconds: float
    stats_hotkey: str
    stats_gamepad_enabled: bool
    stats_display_seconds: float
    career_hotkey: str
    career_display_seconds: float
    memory_probe_enabled: bool
    memory_probe_hotkey: str
    ammo_hud_enabled: bool
    ammo_hud_poll_ms: int
    ammo_fast_cache_enabled: bool
    ammo_perf_stats_enabled: bool
    ammo_hud_margin_right: int
    ammo_hud_margin_top: int
    ammo_low_warning: int
    ammo_critical_warning: int
    account_profile: str

    @property
    def resolved_language(self) -> str:
        """Return concrete active language code (`'zh-CN'`, `'zh-TW'`, or `'en'`)."""
        return resolve_language(self.language)

    @property
    def has_valid_api_key(self) -> bool:
        key = self.effective_api_key
        return bool(key and key != PLACEHOLDER_API_KEY)

    @property
    def effective_api_key(self) -> str:
        """Allow `GEMINI_API_KEY` env var as fallback when `config.json` uses placeholder."""
        cleaned = (self.api_key or "").strip()
        if cleaned and cleaned != PLACEHOLDER_API_KEY:
            return cleaned
        env_key = os.environ.get("GEMINI_API_KEY", "").strip()
        return env_key or cleaned

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AppConfig:
        lang_setting = normalize_language_setting(str(raw.get("language", "auto")))
        defaults = get_default_config_dict(lang_setting)

        def _str(key: str) -> str:
            val = raw.get(key, defaults[key])
            return str(val).strip() if val is not None else str(defaults[key]).strip()

        def _bool(key: str) -> bool:
            val = raw.get(key, defaults[key])
            if isinstance(val, bool):
                return val
            if isinstance(val, str):
                return val.strip().lower() in {"1", "true", "yes", "on"}
            return bool(val)

        def _float(key: str, minimum: float, maximum: float) -> float:
            val = raw.get(key, defaults[key])
            try:
                num = float(val)
            except (TypeError, ValueError):
                num = float(defaults[key])
            return max(minimum, min(maximum, num))

        def _int(key: str, minimum: int, maximum: int) -> int:
            val = raw.get(key, defaults[key])
            try:
                num = int(val)
            except (TypeError, ValueError):
                num = int(defaults[key])
            return max(minimum, min(maximum, num))

        pos = _str("overlay_position").lower()
        if pos not in VALID_OVERLAY_POSITIONS:
            logger.warning("Unknown overlay_position '%s'; falling back to 'top_right'.", pos)
            pos = "top_right"

        model_name = _str("model") or "gemini-4-hydrogen"
        thinking_lvl = _str("thinking_level").lower() or "medium"
        if thinking_lvl not in VALID_THINKING_LEVELS:
            logger.warning("Unknown thinking_level '%s'; falling back to 'medium'.", thinking_lvl)
            thinking_lvl = "medium"
        hotkey = _str("hotkey_keyboard").lower() or "f9"
        probe_hotkey = _str("memory_probe_hotkey").lower() or "f10"
        stats_hk_raw = raw.get("stats_hotkey", defaults["stats_hotkey"])
        stats_hotkey = str(stats_hk_raw).strip().lower() if stats_hk_raw is not None else "f11"
        career_hk_raw = raw.get("career_hotkey", defaults["career_hotkey"])
        career_hotkey = str(career_hk_raw).strip().lower() if career_hk_raw is not None else "shift+f11"
        crit_warn = _int("ammo_critical_warning", 0, 500)
        low_warn = max(crit_warn, _int("ammo_low_warning", 1, 500))

        return cls(
            api_key=_str("api_key"),
            language=lang_setting,
            model=model_name,
            thinking_level=thinking_lvl,
            web_search_grounding=_bool("web_search_grounding"),
            hotkey_keyboard=hotkey,
            gamepad_combo_enabled=_bool("gamepad_combo_enabled"),
            gamepad_touchpad_long_press_sec=_float("gamepad_touchpad_long_press_sec", 0.0, 5.0),
            overlay_position=pos,
            overlay_width=_int("overlay_width", 320, 820),
            display_seconds=_float("display_seconds", 3.0, 120.0),
            stats_hotkey=stats_hotkey,
            stats_gamepad_enabled=_bool("stats_gamepad_enabled"),
            stats_display_seconds=_float("stats_display_seconds", 3.0, 120.0),
            career_hotkey=career_hotkey,
            career_display_seconds=_float("career_display_seconds", 3.0, 120.0),
            memory_probe_enabled=_bool("memory_probe_enabled"),
            memory_probe_hotkey=probe_hotkey,
            ammo_hud_enabled=_bool("ammo_hud_enabled"),
            ammo_hud_poll_ms=_int("ammo_hud_poll_ms", 200, 5000),
            ammo_fast_cache_enabled=_bool("ammo_fast_cache_enabled"),
            ammo_perf_stats_enabled=_bool("ammo_perf_stats_enabled"),
            ammo_hud_margin_right=_int("ammo_hud_margin_right", 8, 1600),
            ammo_hud_margin_top=_int("ammo_hud_margin_top", 8, 1200),
            ammo_low_warning=low_warn,
            ammo_critical_warning=crit_warn,
            account_profile=_str("account_profile"),
        )


class ConfigManager:
    """Manages external `config.json` and `rules.md` files next to `.exe`."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir: Path = base_dir or get_app_dir()
        self.config_path: Path = get_config_path(self.base_dir)
        self.rules_path: Path = get_rules_path(self.base_dir)
        self.config: AppConfig = AppConfig.from_dict(get_default_config_dict())
        self.rules_markdown: str = get_default_rules_markdown(self.config.language)

    def ensure_files_exist(self) -> None:
        """Create `config.json` and `rules.md` localized to OS language if missing."""
        self.base_dir.mkdir(parents=True, exist_ok=True)

        if not self.config_path.exists():
            default_cfg = get_default_config_dict("auto")
            self.config_path.write_text(
                json.dumps(default_cfg, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            logger.info("Generated default config.json at %s", self.config_path)

        if not self.rules_path.exists():
            lang_hint = "auto"
            if self.config_path.exists():
                try:
                    raw_obj = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
                    if isinstance(raw_obj, dict):
                        lang_hint = str(raw_obj.get("language", "auto"))
                except Exception:
                    pass
            default_rules = get_default_rules_markdown(lang_hint)
            self.rules_path.write_text(default_rules, encoding="utf-8")
            logger.info("Generated default rules.md (lang=%s) at %s", resolve_language(lang_hint), self.rules_path)

    def load(self) -> tuple[AppConfig, str]:
        """Ensure files exist and reload `config.json` + `rules.md` from disk."""
        self.ensure_files_exist()

        try:
            raw_text = self.config_path.read_text(encoding="utf-8-sig")
            parsed = json.loads(raw_text)
            if not isinstance(parsed, dict):
                raise json.JSONDecodeError("Root of config.json must be a JSON object", raw_text, 0)
            self.config = AppConfig.from_dict(parsed)
            logger.info(
                "Loaded config.json (lang=%s->%s, model=%s, thinking=%s, hotkey=%s, pos=%s)",
                self.config.language,
                self.config.resolved_language,
                self.config.model,
                self.config.thinking_level,
                self.config.hotkey_keyboard,
                self.config.overlay_position,
            )
        except json.JSONDecodeError as exc:
            logger.warning("Invalid JSON syntax in config.json (%s); keeping previous/default settings.", exc)
            raise
        except Exception as exc:
            logger.exception("Internal error while loading config.json (%s); keeping previous/default settings.", exc)
            raise

        try:
            rules_text = self.rules_path.read_text(encoding="utf-8-sig").strip()
            self.rules_markdown = (
                rules_text if rules_text else get_default_rules_markdown(self.config.language)
            )
            logger.info("Loaded rules.md (%d chars)", len(self.rules_markdown))
        except Exception as exc:
            logger.exception("Failed to read rules.md (%s); falling back to built-in rules.", exc)
            self.rules_markdown = get_default_rules_markdown(self.config.language)

        return self.config, self.rules_markdown

    def set_language(self, lang_spec: str) -> tuple[AppConfig, str]:
        """Persist `language` choice to `config.json` (and swap unmodified default templates)."""
        normalized = normalize_language_setting(lang_spec)
        target_lang = resolve_language(normalized)

        self.ensure_files_exist()
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                data = get_default_config_dict(normalized)
        except Exception:
            data = get_default_config_dict(normalized)

        data["language"] = normalized

        # If account_profile is still an unmodified built-in template, localize it automatically
        cur_profile = str(data.get("account_profile", ""))
        if is_builtin_profile_text(cur_profile):
            data["account_profile"] = DEFAULT_ACCOUNT_PROFILES[target_lang]

        self.config_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        # If rules.md is still an unmodified built-in template, localize it automatically too
        if self.rules_path.exists():
            try:
                cur_rules = self.rules_path.read_text(encoding="utf-8-sig")
                if is_unmodified_builtin_rules(cur_rules):
                    self.rules_path.write_text(
                        get_default_rules_markdown(target_lang),
                        encoding="utf-8",
                    )
            except Exception as exc:
                logger.warning("Could not update default rules.md language: %s", exc)

        return self.load()

    def set_memory_probe_enabled(self, enabled: bool) -> tuple[AppConfig, str]:
        """Persist `memory_probe_enabled` toggle to `config.json` and hot-reload."""
        self.ensure_files_exist()
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                data = get_default_config_dict(self.config.language)
        except Exception:
            data = get_default_config_dict(self.config.language)

        data["memory_probe_enabled"] = bool(enabled)
        self.config_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return self.load()

    def build_system_instruction(self) -> str:
        """Combine `rules.md`, `account_profile`, and high-priority output language mandate."""
        lang = self.config.resolved_language
        parts = [self.rules_markdown.strip()]
        if self.config.account_profile:
            profile_header = {
                "zh-CN": "## 四、当前玩家账号与角色档案（Account Profile）",
                "zh-TW": "## 四、目前玩家帳號與角色檔案（Account Profile）",
                "en": "## 4. Player Account & Roster Profile (Account Profile)",
            }.get(lang, "## Account Profile")
            parts.append(f"\n---\n{profile_header}\n{self.config.account_profile.strip()}\n")

        parts.append(LANGUAGE_MANDATE_SUFFIX.get(lang, LANGUAGE_MANDATE_SUFFIX["zh-CN"]))
        return "\n".join(parts)
