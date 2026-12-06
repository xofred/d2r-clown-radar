"""Gemini Multimodal AI appraisal client using official `google-genai` SDK."""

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
        description="最终去留判决，仅限 UPGRADE（直接换上）、KEEP（留！好货）、STASH（备胎锁箱）、CLOWN（小丑卖店）"
    )
    item_name: str = Field(
        description="识别到的暗黑2装备简体中文名称（含关键底材或暗金/黄装特征）"
    )
    one_liner: str = Field(
        description="一句话毒舌幽默总结，直接点破结论，不超过35字"
    )
    bullets: list[str] = Field(
        description="3到4条精炼理由：包含具体数值变量、机制档位、适用流派及箱子去留建议"
    )


@dataclass(slots=True)
class AppraisalCardData:
    """Normalized result ready for UI rendering."""

    verdict: str  # UPGRADE | KEEP | STASH | CLOWN | ERROR
    item_name: str
    one_liner: str
    bullets: list[str]
    latency_sec: float = 0.0


USER_TASK_PROMPT = (
    "请结合这张《暗黑破坏神2：重制版》完整全屏截图进行毒舌鉴宝：\n"
    "1. 主体识别：识别光标悬停的装备面板；若同屏存在「目前裝備」对比框，以新装备为判定主体评估替换收益。\n"
    "2. 全屏面板联动：仔细检查画面中是否同时打开了「角色面板（等级/力敏体/四抗）」、「檢視進階屬性（总攻速IAS/高施FCR/打击恢复FHR/双吸/压碎致命/元素吸收/无法冻结）」或「傭兵面板」。"
    "若有打开，必须读取面板实时数值来精算换装后的真实档位跳变与抗性缺口（且实机画面数值优先级高于文字档案）！\n"
    "3. 严格输出符合 JSON Schema 的简体中文结果，bullets 保持 3～4 条高密度干货。"
)


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def parse_appraisal_json(raw_text: str, latency_sec: float = 0.0) -> AppraisalCardData:
    """Parse and sanitize JSON text returned by Gemini into `AppraisalCardData`."""
    cleaned = _strip_json_fences(raw_text)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Model JSON root is not an object")

    raw_verdict = str(data.get("verdict", "CLOWN")).strip().upper()
    if raw_verdict not in {"UPGRADE", "KEEP", "STASH", "CLOWN"}:
        raw_verdict = "CLOWN"

    item_name = str(data.get("item_name") or "未知神秘装备").strip()
    one_liner = str(data.get("one_liner") or "词缀一言难尽，建议仔细核对数值。").strip()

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
        bullets = ["模型未返回详细词条拆解，请重新截屏对准装备属性面板再试。"]

    return AppraisalCardData(
        verdict=raw_verdict,
        item_name=item_name,
        one_liner=one_liner,
        bullets=bullets[:5],
        latency_sec=latency_sec,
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
            # 90s ceiling supports medium/high deep reasoning without premature 504 cuts
            self._client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=90_000),
            )
            self._cached_key = api_key
        return self._client

    def appraise_screenshot(
        self,
        jpeg_bytes: bytes,
        config: AppConfig,
        system_instruction: str,
    ) -> AppraisalCardData:
        """Send compressed JPEG screenshot to Gemini and return structured appraisal."""
        if not config.has_valid_api_key:
            logger.warning("Gemini API key is missing or still set to placeholder.")
            return AppraisalCardData(
                verdict="CLOWN",
                item_name="尚未配置 Gemini API Key",
                one_liner="巧妇难为无米之炊，没填 Key 我拿头给你鉴宝？",
                bullets=[
                    "右键右下角系统托盘图标 -> 点击「打开配置文件 (config.json)」",
                    "将 api_key 字段替换为你自己的 Gemini API Key 并保存",
                    "再次右键托盘 -> 点击「重新加载配置」，无需重启即可生效",
                ],
                latency_sec=0.0,
            )

        t0 = time.perf_counter()
        client = self._get_client(config.effective_api_key)
        image_part = types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg")

        # Apply configurable thinking_level (defaults to 'medium' so reasoning stays sharp & reliable)
        thinking_cfg: types.ThinkingConfig | None = None
        low_model = config.model.lower()
        if any(tag in low_model for tag in ("4-hydrogen", "4-carbon", "4-neon", "3.8-flash", "3.7-flash")):
            lvl = config.thinking_level if config.thinking_level in {"low", "medium", "high"} else "medium"
            thinking_cfg = types.ThinkingConfig(thinking_level=lvl)
        elif "2.5-flash" in low_model:
            thinking_cfg = types.ThinkingConfig(thinking_budget=512)

        gen_config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=AppraisalSchema,
            temperature=0.35,
            thinking_config=thinking_cfg,
        )

        try:
            try:
                response = client.models.generate_content(
                    model=config.model,
                    contents=[image_part, USER_TASK_PROMPT],
                    config=gen_config,
                )
            except Exception as first_err:
                # Fallback if user selected a model variant that rejects thinking_config
                if thinking_cfg is not None and "thinking" in str(first_err).lower():
                    logger.info("Retrying model '%s' without explicit thinking_config", config.model)
                    gen_config.thinking_config = None
                    response = client.models.generate_content(
                        model=config.model,
                        contents=[image_part, USER_TASK_PROMPT],
                        config=gen_config,
                    )
                else:
                    raise

            latency = time.perf_counter() - t0

            # Prefer SDK's validated `.parsed` object if populated, else parse `.text`
            parsed_obj = getattr(response, "parsed", None)
            if isinstance(parsed_obj, AppraisalSchema):
                result = AppraisalCardData(
                    verdict=parsed_obj.verdict.value,
                    item_name=parsed_obj.item_name.strip() or "未知装备",
                    one_liner=parsed_obj.one_liner.strip(),
                    bullets=[b.strip() for b in parsed_obj.bullets if b.strip()][:5]
                    or ["未提供额外说明"],
                    latency_sec=latency,
                )
            else:
                raw_text = getattr(response, "text", "") or ""
                if not raw_text:
                    raise ValueError("Gemini API returned empty response text")
                result = parse_appraisal_json(raw_text, latency_sec=latency)

            logger.info(
                "Appraisal completed in %.2fs -> [%s] %s | %s",
                latency,
                result.verdict,
                result.item_name,
                result.one_liner,
            )
            return result

        except Exception as exc:
            latency = time.perf_counter() - t0
            err_msg = str(exc)
            # Redact API key if any underlying exception ever echoed URL/params
            if config.effective_api_key and config.effective_api_key in err_msg:
                err_msg = err_msg.replace(config.effective_api_key, "***REDACTED***")
            logger.error("Gemini appraisal failed after %.2fs: %s", latency, err_msg, exc_info=True)

            short_reason = err_msg.splitlines()[0][:90] if err_msg else "未知网络或接口错误"
            return AppraisalCardData(
                verdict="CLOWN",
                item_name="AI 鉴宝连接翻车",
                one_liner="迪卡·凯恩掉线了，请检查网络代理或 API Key 配额！",
                bullets=[
                    f"接口报错摘要：{short_reason}",
                    f"当前调用模型：{config.model}（耗时 {latency:.1f}s）",
                    "可右键托盘点击「查看运行日志 (app.log)」排查详细堆栈信息",
                ],
                latency_sec=latency,
            )
