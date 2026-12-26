"""Gemini Multimodal AI appraisal client with `zh-CN` / `zh-TW` / `en` localization."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
import logging
import os
import time
import urllib.request

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from src.config_manager import AppConfig
from src.i18n import USER_TASK_PROMPTS, tr
from src.session_stats import clamp_loot_score, is_no_item_placeholder

logger = logging.getLogger(__name__)


class Verdict(str, Enum):
    """Four standardized item appraisal verdicts."""

    UPGRADE = "UPGRADE"
    KEEP = "KEEP"
    STASH = "STASH"
    CLOWN = "CLOWN"


class AppraisalSchema(BaseModel):
    """Strict JSON output schema passed to Gemini `response_schema`."""

    verdict: Verdict = Field(
        description="Final verdict enum: UPGRADE | KEEP | STASH | CLOWN"
    )
    item_name: str = Field(
        description="Recognized Diablo II item name & base/affix summary in the requested output language"
    )
    one_liner: str = Field(
        description="Witty, punchy one-sentence conclusion (under ~35 chars in CJK or ~18 words in English)"
    )
    bullets: list[str] = Field(
        description="3 to 4 high-density bullet reasons covering exact roll ranges, breakpoints, build fit, and stash/Charsi advice"
    )
    loot_score: int = Field(
        default=50,
        description="0-100 SSF loot value score: UPGRADE 88-100, KEEP 72-89, STASH 45-71, CLOWN 0-40 (0 if no item tooltip visible)",
    )
    tooltip_fingerprint: str = Field(
        default="",
        description=(
            "Compact language-agnostic dedup key built ONLY from the hovered item's English base/unique name, "
            "'eth' if ethereal, socket count if >0, and rolled stat numbers (omit current/max durability), "
            "e.g. 'griffons_eye|218|-20|15', 'giant_thresher|99|60|171|111|152|66|eth', or 'rare_ring|10|18|28|19' "
            "(empty string if no item tooltip visible)"
        ),
    )


@dataclass(slots=True)
class AppraisalCardData:
    """Normalized result ready for UI rendering."""

    verdict: str  # UPGRADE | KEEP | STASH | CLOWN
    item_name: str
    one_liner: str
    bullets: list[str]
    latency_sec: float = 0.0
    web_searched: bool = False
    loot_score: int = 0
    tooltip_fingerprint: str = ""
    is_error: bool = False
    is_no_item: bool = False


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    # If search-grounded text includes leading/trailing commentary around `{...}`, slice the JSON object
    if not text.startswith("{"):
        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if 0 <= first_brace < last_brace:
            text = text[first_brace : last_brace + 1]
    return text


def extract_grounding_queries(response: object) -> tuple[bool, list[str]]:
    """Inspect Gemini `response.candidates[0].grounding_metadata` to detect live Google Search usage."""
    try:
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            return False, []
        gm = getattr(candidates[0], "grounding_metadata", None)
        if gm is None:
            return False, []
        queries = [str(q).strip() for q in (getattr(gm, "web_search_queries", None) or []) if str(q).strip()]
        chunks = getattr(gm, "grounding_chunks", None) or []
        used = bool(queries or chunks)
        return used, queries
    except Exception:
        return False, []


def parse_appraisal_json(
    raw_text: str,
    latency_sec: float = 0.0,
    lang: str = "zh-CN",
    web_searched: bool = False,
) -> AppraisalCardData:
    """Parse and sanitize JSON text returned by Gemini into `AppraisalCardData`."""
    cleaned = _strip_json_fences(raw_text)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        first_b = cleaned.find("{")
        last_b = cleaned.rfind("}")
        if 0 <= first_b < last_b:
            data = json.loads(cleaned[first_b : last_b + 1])
        else:
            raise
    if not isinstance(data, dict):
        raise ValueError("Model JSON root is not an object")

    raw_verdict = str(data.get("verdict", "CLOWN")).strip().upper()
    if raw_verdict not in {"UPGRADE", "KEEP", "STASH", "CLOWN"}:
        raw_verdict = "CLOWN"

    item_name = str(data.get("item_name") or tr(lang, "judge_unknown_item")).strip()
    one_liner = str(data.get("one_liner") or tr(lang, "judge_default_oneliner")).strip()

    raw_bullets = data.get("bullets")
    bullets: list[str] = []
    if isinstance(raw_bullets, list):
        for b in raw_bullets:
            s = str(b).strip()
            if s:
                bullets.append(s)
    elif isinstance(raw_bullets, str) and raw_bullets.strip():
        bullets.append(raw_bullets.strip())

    if not bullets:
        bullets = [tr(lang, "judge_empty_bullets")]

    no_item = is_no_item_placeholder(item_name, one_liner)
    score = 0 if no_item else clamp_loot_score(data.get("loot_score"), raw_verdict)
    fp = "" if no_item else str(data.get("tooltip_fingerprint") or "").strip()

    return AppraisalCardData(
        verdict=raw_verdict,
        item_name=item_name,
        one_liner=one_liner,
        bullets=bullets[:5],
        latency_sec=latency_sec,
        web_searched=web_searched,
        loot_score=score,
        tooltip_fingerprint=fp,
        is_error=False,
        is_no_item=no_item,
    )


class GeminiJudge:
    """Thread-safe wrapper around official `google.genai.Client`."""

    def __init__(self) -> None:
        self._cached_key: str | None = None
        self._client: genai.Client | None = None

    def _sync_system_proxy_env(self) -> None:
        """Ensure Windows System Proxy (e.g. Clash Verge system-proxy mode) is visible to httpx."""
        if os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or os.environ.get("ALL_PROXY"):
            return
        try:
            sys_proxies = urllib.request.getproxies()
            https_px = sys_proxies.get("https") or sys_proxies.get("http")
            if https_px:
                os.environ["HTTPS_PROXY"] = https_px
                os.environ.setdefault("HTTP_PROXY", sys_proxies.get("http", https_px))
                logger.info("Detected OS system proxy for Gemini client: %s", https_px)
        except Exception:
            pass

    def _get_client(self, api_key: str) -> genai.Client:
        self._sync_system_proxy_env()
        if self._client is None or self._cached_key != api_key:
            # 55s ceiling gives >2.5x headroom above typical 8-21s grounded calls while failing fast on dead proxy sockets
            self._client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=55_000),
            )
            self._cached_key = api_key
        return self._client

    def appraise_screenshot(
        self,
        jpeg_bytes: bytes,
        config: AppConfig,
        system_instruction: str,
    ) -> AppraisalCardData:
        """Send compressed JPEG screenshot to Gemini and return localized structured appraisal."""
        lang = config.resolved_language

        if not config.has_valid_api_key:
            logger.warning("Gemini API key is missing or still set to placeholder.")
            return AppraisalCardData(
                verdict="CLOWN",
                item_name=tr(lang, "judge_nokey_title"),
                one_liner=tr(lang, "judge_nokey_oneliner"),
                bullets=[
                    tr(lang, "judge_nokey_b1"),
                    tr(lang, "judge_nokey_b2"),
                    tr(lang, "judge_nokey_b3"),
                ],
                latency_sec=0.0,
                is_error=True,
            )

        t0 = time.perf_counter()
        client = self._get_client(config.effective_api_key)
        image_part = types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg")
        user_prompt = USER_TASK_PROMPTS.get(lang, USER_TASK_PROMPTS["zh-CN"])

        thinking_cfg: types.ThinkingConfig | None = None
        low_model = config.model.lower()
        if any(tag in low_model for tag in ("4-hydrogen", "4-carbon", "4-neon", "3.8-flash", "3.7-flash")):
            lvl = config.thinking_level if config.thinking_level in {"low", "medium", "high"} else "medium"
            thinking_cfg = types.ThinkingConfig(thinking_level=lvl)
        elif "2.5-flash" in low_model:
            thinking_cfg = types.ThinkingConfig(thinking_budget=512)

        search_tools = (
            [types.Tool(google_search=types.GoogleSearch())]
            if config.web_search_grounding
            else None
        )

        gen_config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=search_tools,
            response_mime_type="application/json",
            response_schema=AppraisalSchema,
            temperature=0.35,
            thinking_config=thinking_cfg,
        )

        try:
            try:
                response = client.models.generate_content(
                    model=config.model,
                    contents=[image_part, user_prompt],
                    config=gen_config,
                )
            except Exception as first_err:
                err_low = str(first_err).lower()
                # Fallback A: If an endpoint rejects combining `google_search` with strict `response_schema`
                # or `response_mime_type`, preserve `google_search` first and parse JSON from text!
                if search_tools is not None and any(
                    kw in err_low for kw in ("tool", "search", "schema", "mime", "controlled", "grounding")
                ):
                    logger.info(
                        "Model '%s' rejected tools+schema combination (%s); retrying with Google Search + text JSON.",
                        config.model,
                        first_err,
                    )
                    relaxed_cfg = types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        tools=search_tools,
                        temperature=0.35,
                        thinking_config=thinking_cfg,
                    )
                    try:
                        response = client.models.generate_content(
                            model=config.model,
                            contents=[image_part, user_prompt],
                            config=relaxed_cfg,
                        )
                    except Exception:
                        logger.info("Retrying model '%s' without search_tools fallback.", config.model)
                        gen_config.tools = None
                        response = client.models.generate_content(
                            model=config.model,
                            contents=[image_part, user_prompt],
                            config=gen_config,
                        )
                elif thinking_cfg is not None and "thinking" in err_low:
                    logger.info("Retrying model '%s' without explicit thinking_config", config.model)
                    gen_config.thinking_config = None
                    response = client.models.generate_content(
                        model=config.model,
                        contents=[image_part, user_prompt],
                        config=gen_config,
                    )
                else:
                    raise

            latency = time.perf_counter() - t0
            web_used, web_queries = extract_grounding_queries(response)
            if web_used:
                logger.info("🌐 Search grounding queries executed: %s", web_queries)

            parsed_obj = getattr(response, "parsed", None)
            if isinstance(parsed_obj, AppraisalSchema):
                clean_name = parsed_obj.item_name.strip() or tr(lang, "judge_unknown_item")
                clean_one = parsed_obj.one_liner.strip()
                no_item = is_no_item_placeholder(clean_name, clean_one)
                result = AppraisalCardData(
                    verdict=parsed_obj.verdict.value,
                    item_name=clean_name,
                    one_liner=clean_one,
                    bullets=[b.strip() for b in parsed_obj.bullets if b.strip()][:5]
                    or [tr(lang, "judge_empty_bullets")],
                    latency_sec=latency,
                    web_searched=web_used,
                    loot_score=0 if no_item else clamp_loot_score(parsed_obj.loot_score, parsed_obj.verdict.value),
                    tooltip_fingerprint="" if no_item else parsed_obj.tooltip_fingerprint.strip(),
                    is_error=False,
                    is_no_item=no_item,
                )
            else:
                raw_text = getattr(response, "text", "") or ""
                if not raw_text:
                    raise ValueError("Gemini API returned empty response text")
                result = parse_appraisal_json(
                    raw_text,
                    latency_sec=latency,
                    lang=lang,
                    web_searched=web_used,
                )

            logger.info(
                "Appraisal [%s] completed in %.2fs (web=%s) -> [%s] %s | %s",
                lang,
                latency,
                web_used,
                result.verdict,
                result.item_name,
                result.one_liner,
            )
            return result

        except Exception as exc:
            latency = time.perf_counter() - t0
            err_msg = str(exc)
            if config.effective_api_key and config.effective_api_key in err_msg:
                err_msg = err_msg.replace(config.effective_api_key, "***REDACTED***")
            logger.error("Gemini appraisal failed after %.2fs: %s", latency, err_msg, exc_info=True)

            short_reason = err_msg.splitlines()[0][:96] if err_msg else "Unknown API error"
            return AppraisalCardData(
                verdict="CLOWN",
                item_name=tr(lang, "judge_api_err_title"),
                one_liner=tr(lang, "judge_api_err_oneliner"),
                bullets=[
                    tr(lang, "judge_api_err_b1", err=short_reason),
                    tr(lang, "judge_api_err_b2", model=config.model, sec=latency),
                    tr(lang, "judge_api_err_b3"),
                ],
                latency_sec=latency,
                is_error=True,
            )
