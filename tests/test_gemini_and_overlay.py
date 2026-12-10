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
from src.gemini_judge import (
    AppraisalCardData,
    GeminiJudge,
    extract_grounding_queries,
    parse_appraisal_json,
)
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


def test_google_search_grounding_and_schema_fallback_and_overlay_globe_badge(monkeypatch) -> None:
    _ensure_qapp()

    # 1. Verify prose-wrapped JSON from grounded text fallback parses cleanly
    grounded_prose = (
        "Checked Reign of the Warlock Entropy Locket roll ranges via search:\n"
        '{"verdict": "KEEP", "item_name": "无序坠盒 (Entropy Locket)", '
        '"one_liner": "术士DLC魔法增伤毕业项链，焊死在共享箱！", '
        '"bullets": ["+7%魔法技能伤害稀有独立乘区", "电抗38%准满变+12MDR满变", "混沌术士/锤丁/骨死灵通吃"]}\n'
    )
    parsed = parse_appraisal_json(grounded_prose, latency_sec=3.2, web_searched=True)
    assert parsed.verdict == "KEEP"
    assert parsed.web_searched is True
    assert "无序坠盒" in parsed.item_name

    # 2. Verify ClownRadarOverlay displays `🌐` when web_searched is True
    overlay = ClownRadarOverlay(language="zh-CN")
    overlay.show_appraisal(parsed)
    assert "🌐" in overlay._meta_label.text()
    overlay.dismiss_immediately()

    # 3. Verify GeminiJudge passes `google_search` tool & falls back keeping `google_search` if schema+tools rejected
    calls: list[object] = []

    class _FakeGroundingMeta:
        web_search_queries = ["D2R Reign of the Warlock Entropy Locket unique amulet"]
        grounding_chunks = []

    class _FakeCandidate:
        grounding_metadata = _FakeGroundingMeta()

    class _FakeResponse:
        parsed = None
        text = grounded_prose
        candidates = [_FakeCandidate()]

    class _FakeModels:
        def generate_content(self, *, model, contents, config):
            calls.append(config)
            # Simulate endpoint rejecting `tools` + `response_schema` on first call, succeeding on relaxed retry
            if config.tools and config.response_schema is not None:
                raise RuntimeError("400 INVALID_ARGUMENT: Controlled generation schema not supported with google_search tool")
            return _FakeResponse()

    class _FakeClient:
        models = _FakeModels()

    judge = GeminiJudge()
    monkeypatch.setattr(judge, "_get_client", lambda _key: _FakeClient())

    raw_cfg = get_default_config_dict("zh-CN")
    raw_cfg["api_key"] = "AIzaSyFakeTestKey123456"
    cfg = AppConfig.from_dict(raw_cfg)
    assert cfg.web_search_grounding is True

    used, queries = extract_grounding_queries(_FakeResponse())
    assert used is True
    assert "Entropy Locket" in queries[0]

    res = judge.appraise_screenshot(b"fake-jpeg", cfg, "system rules")
    assert len(calls) == 2
    assert calls[0].tools is not None
    assert calls[1].tools is not None and calls[1].response_schema is None
    assert res.verdict == "KEEP"
    assert res.web_searched is True

