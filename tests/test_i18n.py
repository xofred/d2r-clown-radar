"""Tests for tri-language (`zh-CN`, `zh-TW`, `en`) config switching, prompts, and UI badges."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.config_manager import AppConfig, ConfigManager
from src.defaults import get_default_config_dict
from src.gemini_judge import AppraisalCardData, GeminiJudge
from src.i18n import resolve_language, tr
from src.overlay_window import ClownRadarOverlay


def _ensure_qapp() -> QApplication:
    inst = QApplication.instance()
    if inst is None:
        inst = QApplication([])
    return inst  # type: ignore[return-value]


def test_language_resolution_aliases() -> None:
    assert resolve_language("zh-CN") == "zh-CN"
    assert resolve_language("cn") == "zh-CN"
    assert resolve_language("zh-TW") == "zh-TW"
    assert resolve_language("hk") == "zh-TW"
    assert resolve_language("en") == "en"
    assert resolve_language("en-US") == "en"
    assert resolve_language("auto") in {"zh-CN", "zh-TW", "en"}


def test_language_switch_swaps_unmodified_defaults_and_preserves_custom(tmp_path: Path) -> None:
    mgr = ConfigManager(base_dir=tmp_path)
    mgr.load()

    # Switch to Traditional Chinese -> unmodified profile & rules.md localize to zh-TW
    cfg_tw, rules_tw = mgr.set_language("zh-TW")
    assert cfg_tw.language == "zh-TW"
    assert cfg_tw.resolved_language == "zh-TW"
    assert "單機/自強" in cfg_tw.account_profile
    assert "獄火重生" in rules_tw
    assert "繁體中文" in mgr.build_system_instruction()

    # Switch to English -> unmodified profile & rules.md localize to en
    cfg_en, rules_en = mgr.set_language("en")
    assert cfg_en.resolved_language == "en"
    assert "Offline / SSF" in cfg_en.account_profile
    assert "Charsi food" in rules_en
    assert "Final Output Language Mandate" in mgr.build_system_instruction()

    # Now customize rules.md manually and switch back to zh-CN -> custom rules MUST be preserved!
    custom_rule = "# My Custom Hardcore Ladder Rules\nNever keep non-ethereal titans."
    (tmp_path / "rules.md").write_text(custom_rule, encoding="utf-8")

    cfg_cn, rules_cn = mgr.set_language("zh-CN")
    assert cfg_cn.resolved_language == "zh-CN"
    assert rules_cn == custom_rule
    # Mandate suffix still enforces Simplified Chinese output!
    assert "最终输出语言铁律" in mgr.build_system_instruction()


def test_overlay_and_judge_localization() -> None:
    _ensure_qapp()

    old_env = os.environ.pop("GEMINI_API_KEY", None)
    try:
        judge = GeminiJudge()
        for lang, expected_kw, expected_badge in [
            ("zh-CN", "尚未配置", "【直接换上！】"),
            ("zh-TW", "尚未設定", "【直接換上！】"),
            ("en", "Missing", "[EQUIP NOW!]"),
        ]:
            raw = get_default_config_dict(lang)
            raw["language"] = lang
            cfg = AppConfig.from_dict(raw)
            res = judge.appraise_screenshot(b"fake", cfg, "rules")
            assert expected_kw in res.item_name

            assert tr(lang, "verdict_UPGRADE") == expected_badge
            overlay = ClownRadarOverlay(language=lang)
            overlay.show_scanning()
            overlay.show_appraisal(
                AppraisalCardData(
                    verdict="UPGRADE",
                    item_name="Test",
                    one_liner="GG",
                    bullets=["Line 1"],
                    latency_sec=1.5,
                )
            )
            overlay.dismiss_immediately()
    finally:
        if old_env is not None:
            os.environ["GEMINI_API_KEY"] = old_env
