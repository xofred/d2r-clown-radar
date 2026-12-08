"""Tests for external `config.json` and `rules.md` auto-generation, BOM handling, and hot-reload."""

from __future__ import annotations

import json
from pathlib import Path

from src.config_manager import ConfigManager


def test_auto_generates_default_config_and_rules(tmp_path: Path) -> None:
    mgr = ConfigManager(base_dir=tmp_path)
    cfg, rules = mgr.load()

    assert (tmp_path / "config.json").is_file()
    assert (tmp_path / "rules.md").is_file()

    assert cfg.model == "gemini-4-hydrogen"
    assert cfg.hotkey_keyboard == "f9"
    assert cfg.gamepad_combo_enabled is True
    assert cfg.gamepad_touchpad_long_press_sec == 0.6
    assert cfg.overlay_position == "top_right"
    assert cfg.overlay_width == 440
    assert cfg.display_seconds == 24.0
    assert cfg.has_valid_api_key is False

    # Verify anti-hallucination core rules are present regardless of host OS locale,
    # and explicitly verify zh-CN keywords after switching to zh-CN.
    assert cfg.resolved_language in {"zh-CN", "zh-TW", "en"}
    mgr.set_language("zh-CN")
    sys_prompt = mgr.build_system_instruction()
    assert "波形刀" in sys_prompt
    assert "马赛克" in sys_prompt
    assert "无形" in sys_prompt
    assert "狂巫之弦" in sys_prompt
    assert "92+大号术士" in sys_prompt


def test_hot_reload_and_utf8_bom_support(tmp_path: Path) -> None:
    mgr = ConfigManager(base_dir=tmp_path)
    mgr.load()

    updated = {
        "api_key": "AIzaSyTestRealKey123",
        "model": "gemini-2.5-pro",
        "hotkey_keyboard": "F10",
        "gamepad_combo_enabled": False,
        "gamepad_touchpad_long_press_sec": 0.8,
        "overlay_position": "bottom_left",
        "overlay_width": 500,
        "display_seconds": 15,
        "account_profile": "测试赛季电法开荒号",
    }
    # Simulate Windows Notepad saving UTF-8 with BOM (\ufeff)
    (tmp_path / "config.json").write_bytes(
        b"\xef\xbb\xbf" + json.dumps(updated, ensure_ascii=False).encode("utf-8")
    )

    cfg, _ = mgr.load()
    assert cfg.has_valid_api_key is True
    assert cfg.effective_api_key == "AIzaSyTestRealKey123"
    assert cfg.model == "gemini-2.5-pro"
    assert cfg.hotkey_keyboard == "f10"
    assert cfg.gamepad_combo_enabled is False
    assert cfg.gamepad_touchpad_long_press_sec == 0.8
    assert cfg.overlay_position == "bottom_left"
    assert cfg.overlay_width == 500
    assert cfg.display_seconds == 15.0


def test_invalid_bounds_are_safely_clamped(tmp_path: Path) -> None:
    mgr = ConfigManager(base_dir=tmp_path)
    mgr.ensure_files_exist()
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "overlay_position": "middle_nowhere",
                "overlay_width": 99999,
                "display_seconds": 0.1,
            }
        ),
        encoding="utf-8",
    )
    cfg, _ = mgr.load()
    assert cfg.overlay_position == "top_right"
    assert cfg.overlay_width == 820
    assert cfg.display_seconds == 3.0
