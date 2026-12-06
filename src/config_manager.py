"""Configuration and system-prompt manager with auto-generation and hot-reload."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
from typing import Any

from src.defaults import get_default_config_dict, get_default_rules_markdown
from src.paths import get_app_dir, get_config_path, get_rules_path

logger = logging.getLogger(__name__)

VALID_OVERLAY_POSITIONS = {"top_right", "top_left", "bottom_right", "bottom_left"}
VALID_THINKING_LEVELS = {"minimal", "low", "medium", "high"}
PLACEHOLDER_API_KEY = "YOUR_GEMINI_API_KEY_HERE"


@dataclass(slots=True)
class AppConfig:
    """Validated runtime configuration loaded from `config.json`."""

    api_key: str
    model: str
    thinking_level: str
    hotkey_keyboard: str
    gamepad_combo_enabled: bool
    gamepad_touchpad_long_press_sec: float
    overlay_position: str
    overlay_width: int
    display_seconds: float
    account_profile: str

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
        defaults = get_default_config_dict()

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

        return cls(
            api_key=_str("api_key"),
            model=model_name,
            thinking_level=thinking_lvl,
            hotkey_keyboard=hotkey,
            gamepad_combo_enabled=_bool("gamepad_combo_enabled"),
            gamepad_touchpad_long_press_sec=_float("gamepad_touchpad_long_press_sec", 0.0, 5.0),
            overlay_position=pos,
            overlay_width=_int("overlay_width", 320, 820),
            display_seconds=_float("display_seconds", 3.0, 120.0),
            account_profile=_str("account_profile"),
        )


class ConfigManager:
    """Manages external `config.json` and `rules.md` files next to `.exe`."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir: Path = base_dir or get_app_dir()
        self.config_path: Path = get_config_path(self.base_dir)
        self.rules_path: Path = get_rules_path(self.base_dir)
        self.config: AppConfig = AppConfig.from_dict(get_default_config_dict())
        self.rules_markdown: str = get_default_rules_markdown()

    def ensure_files_exist(self) -> None:
        """Create `config.json` and `rules.md` from built-in templates if missing."""
        self.base_dir.mkdir(parents=True, exist_ok=True)

        if not self.config_path.exists():
            default_cfg = get_default_config_dict()
            self.config_path.write_text(
                json.dumps(default_cfg, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            logger.info("Generated default config.json at %s", self.config_path)

        if not self.rules_path.exists():
            default_rules = get_default_rules_markdown()
            self.rules_path.write_text(default_rules, encoding="utf-8")
            logger.info("Generated default rules.md at %s", self.rules_path)

    def load(self) -> tuple[AppConfig, str]:
        """Ensure files exist and reload `config.json` + `rules.md` from disk."""
        self.ensure_files_exist()

        # Load config.json (supporting UTF-8 with or without BOM, as Windows Notepad may add BOM).
        try:
            raw_text = self.config_path.read_text(encoding="utf-8-sig")
            parsed = json.loads(raw_text)
            if not isinstance(parsed, dict):
                raise ValueError("Root of config.json must be a JSON object")
            self.config = AppConfig.from_dict(parsed)
            logger.info(
                "Loaded config.json (model=%s, hotkey=%s, combo=%s, touchpad=%.2fs, pos=%s, width=%d, display=%.1fs)",
                self.config.model,
                self.config.hotkey_keyboard,
                self.config.gamepad_combo_enabled,
                self.config.gamepad_touchpad_long_press_sec,
                self.config.overlay_position,
                self.config.overlay_width,
                self.config.display_seconds,
            )
        except Exception as exc:
            logger.exception("Failed to parse config.json (%s); keeping previous/default settings.", exc)
            raise

        # Load rules.md
        try:
            rules_text = self.rules_path.read_text(encoding="utf-8-sig").strip()
            self.rules_markdown = rules_text if rules_text else get_default_rules_markdown()
            logger.info("Loaded rules.md (%d chars)", len(self.rules_markdown))
        except Exception as exc:
            logger.exception("Failed to read rules.md (%s); falling back to built-in rules.", exc)
            self.rules_markdown = get_default_rules_markdown()

        return self.config, self.rules_markdown

    def build_system_instruction(self) -> str:
        """Combine `rules.md` and `account_profile` into the complete Gemini System Prompt."""
        parts = [self.rules_markdown.strip()]
        if self.config.account_profile:
            parts.append(
                "\n---\n## 四、当前玩家账号与角色档案（Account Profile）\n"
                f"{self.config.account_profile.strip()}\n"
            )
        return "\n".join(parts)
