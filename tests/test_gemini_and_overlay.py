"""Tests for Gemini JSON parsing, missing-key handling, icon generation, and PySide6 overlay flags."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from assets.icon import create_tray_qicon, save_windows_ico
from src.config_manager import AppConfig
from src.defaults import get_default_config_dict
from src.gemini_judge import AppraisalCardData, GeminiJudge, parse_appraisal_json
from src.overlay_window import ClownRadarOverlay


def _ensure_qapp() -> QApplication:
    inst = QApplication.instance()
    if inst is None:
        inst = QApplication([])
    return inst  # type: ignore[return-value]


def test_parse_appraisal_json_and_fences() -> None:
    fenced = """```json
    {
      "verdict": "UPGRADE",
      "item_name": "无形3孔水晶剑（新月底材）",
      "one_liner": "电法铺雷不掉耐久，33力直接毕业！",
      "bullets": [
        "无形水晶剑力量需求仅33点，法系挥动不掉耐久",
        "3孔刚好做13+22+3新月，-35%电抗质变",
        "立刻锁进大箱子留给电法或陷阱刺客"
      ]
    }
    ```"""
    card = parse_appraisal_json(fenced, latency_sec=1.85)
    assert card.verdict == "UPGRADE"
    assert "水晶剑" in card.item_name
    assert len(card.bullets) == 3
    assert card.latency_sec == 1.85


def test_missing_api_key_returns_friendly_guide() -> None:
    cfg = AppConfig.from_dict(get_default_config_dict())
    # Ensure env key doesn't interfere during unit test
    old_env = os.environ.pop("GEMINI_API_KEY", None)
    try:
        judge = GeminiJudge()
        res = judge.appraise_screenshot(b"fake-jpeg", cfg, "rules")
        assert res.verdict == "CLOWN"
        assert "API Key" in res.item_name
        assert any("config.json" in b for b in res.bullets)
    finally:
        if old_env is not None:
            os.environ["GEMINI_API_KEY"] = old_env


def test_icon_generation_and_overlay_non_focus_flags(tmp_path: Path) -> None:
    _ensure_qapp()

    ico_file = save_windows_ico(tmp_path / "icon.ico")
    assert ico_file.is_file() and ico_file.stat().st_size > 1024

    qicon = create_tray_qicon()
    assert not qicon.isNull()

    overlay = ClownRadarOverlay(overlay_position="top_right", overlay_width=440, display_seconds=12)
    flags = overlay.windowFlags()
    assert bool(flags & Qt.WindowType.FramelessWindowHint)
    assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
    assert bool(flags & Qt.WindowType.Tool)
    assert bool(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
    assert bool(flags & Qt.WindowType.WindowTransparentForInput)
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    # Verify Stage 1 -> Stage 2 -> Dismiss lifecycle across all 4 verdicts
    overlay.show_scanning()
    assert overlay.is_card_active

    for v in ("UPGRADE", "KEEP", "STASH", "CLOWN"):
        overlay.show_appraisal(
            AppraisalCardData(
                verdict=v,
                item_name=f"测试装备-{v}",
                one_liner="一句话毒舌测试",
                bullets=["词条1", "词条2", "词条3"],
                latency_sec=2.1,
            )
        )
        assert overlay.is_card_active

    overlay.dismiss_immediately()
    assert not overlay.is_card_active
