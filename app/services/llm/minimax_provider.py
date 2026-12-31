"""MiniMax LLM provider via OpenAI-compatible API.

Uses the openai Python SDK with custom base_url pointing to MiniMax.
Requires MINIMAX_API_KEY env var (or MINIMAX_CN_API_KEY for China endpoint).

Subscription routes are scoped by workflow. MINIMAX_MODEL applies outside subscription mode.
API docs: https://platform.minimax.io/docs
"""

import logging
import os
import re

import httpx
from openai import OpenAI

from app.services.llm import trial
from app.services.llm.base import LLMProvider

# MiniMax 推理模型（minimax-m3 等）会把思维链以 <think>...</think> 形式
# 混在正文里返回。2026-08-18 实踩：切换 MiniMax 主链路后每日研报 35k 字
# 里一半是 think 原文直接出站。翻译管线在 app/services/news/
# translation_service.py 有自己的 _strip_think_tags，但 digest/研报/营销
# 过滤等调用方没有——统一在 provider 出口剥除，一次修复全部调用方。
# 未闭合的 think 块（输出截断）一并剥到文末；整块只有 think 时返回空串，
# 让调用方走既有的"空输出=失败/降级"路径。
_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_UNCLOSED_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)


def _strip_think(text: str) -> str:
    if not text or "<think>" not in text.lower():
        return text
    stripped = _THINK_TAG_RE.sub("", text)
    stripped = _THINK_UNCLOSED_RE.sub("", stripped)
    return stripped.strip()


logger = logging.getLogger(__name__)
_DEFAULT_MODEL = "MiniMax-M3"
_RATING_MODEL = "DeepSeek-Flash"
# Global endpoint (for users outside China)
_BASE_URL = "https://api.minimax.io/v1"
# China endpoint
_CN_BASE_URL = "https://api.minimax.cn/v1"

_NO_KEY_MSG = (
    "AI 功能未配置。请在 .env 中设置 MINIMAX_API_KEY。\n"
    "获取 Key: https://platform.minimax.io/\n"
    "模型: minimax-m3"
)


_FLASH = "MiniMax-M3.1-Flash"
_FLAGSHIP = "MiniMax-M4"
_ADAPTIVE = {_FLASH, _FLAGSHIP}
_SUBSCRIPTION_ROUTES = {
    "report_evidence": ("REPORT_EVIDENCE", {_RATING_MODEL}),
    "report_edit": ("REPORT_EDIT", {_FLASH, _FLAGSHIP}),
    "report_review": ("REPORT_REVIEW", {_FLASH}),
    "digest": ("DIGEST", {_DEFAULT_MODEL, _FLASH}),
    "rating": ("RATING", {_DEFAULT_MODEL, _RATING_MODEL}),
    "news_summary": ("NEWS_SUMMARY", {_DEFAULT_MODEL, _RATING_MODEL, _FLASH}),
    "news_translate": ("NEWS_TRANSLATE", {_DEFAULT_MODEL, _RATING_MODEL, _FLASH}),
    "report_summary": ("REPORT_SUMMARY", {_DEFAULT_MODEL, _FLASH}),
    "research": ("RESEARCH", {_DEFAULT_MODEL, _FLASH, _FLAGSHIP}),
    "chat": ("CHAT", {_DEFAULT_MODEL, _FLASH}),
    "translate": ("TRANSLATE", {_DEFAULT_MODEL, _RATING_MODEL, _FLASH}),
    "summary": ("SUMMARY", {_DEFAULT_MODEL, _RATING_MODEL, _FLASH}),
    "article": ("ARTICLE", {_DEFAULT_MODEL, _FLASH}),
}


def subscription_model(translation_language: str | None = None) -> str:
    """Only trust server configuration for the currently authorized workflow."""
    kind = trial.request_kind()
    if kind == "reading_diagnosis":
        if not trial.workflows():
            raise trial.TrialPaused("News diagnosis unavailable")
        return _FLASH
    if kind in trial.FORUM:
        if not trial.workflows():
            raise trial.TrialPaused("Forum subscription unavailable")
        return _FLASH if kind == "forum_author" else _RATING_MODEL
    if kind not in _SUBSCRIPTION_ROUTES or (kind in trial.WORKFLOWS and not trial.workflows()):
        return _DEFAULT_MODEL
    role, allowed = _SUBSCRIPTION_ROUTES[kind]
    if (kind in ("news_translate","translate") and translation_language
            and translation_language.lower().split("-")[0]=="ko" and trial.workflows()):
        role="NEWS_TRANSLATE_KO"
    # Existing installations without an editor setting keep the previous editor.
    default = _FLASH if kind == "report_edit" else _DEFAULT_MODEL
    selected = os.getenv(f"MINIMAX_SUBSCRIPTION_{role}_MODEL") or default
    if selected not in allowed:
        raise trial.TrialPaused("Unknown subscription model for workflow")
    return selected


def _translation_route(language, stage):
    if stage and (stage not in {"repair", "verify"} or trial.request_kind() != "news_translate"
                  or not trial.workflows()):
        raise trial.TrialPaused("Numeric translation recovery unavailable")
    primary = subscription_model(language)
    if stage == "verify":
        # The two existing subscription routes only. Never accept a caller-supplied ID.
        if primary not in {_FLASH, _RATING_MODEL}:
            raise trial.TrialPaused("No independent translation reviewer")
        return _RATING_MODEL if primary == _FLASH else _FLASH
    return primary


class MiniMaxProvider(LLMProvider):
    """MiniMax LLM provider via OpenAI-compatible API.

    MiniMax's API is fully compatible with the OpenAI SDK.
    Supports both global (api.minimax.io) and China (api.minimax.cn) endpoints.
    """

    def __init__(
        self, model: str | None = None, *, translation_language: str | None = None,
        translation_stage: str = "",
    ) -> None:
        self._translation_stage = translation_stage
        if translation_stage and not trial.enabled():
            raise trial.TrialPaused("Translation recovery requires subscription")
        self._translation_language = translation_language
        # Prioritize China endpoint key, then global key
        api_key = os.getenv("MINIMAX_CN_API_KEY", "") or os.getenv("MINIMAX_API_KEY", "")
        if trial.enabled():
            api_key = os.getenv("MINIMAX_CN_API_KEY", "")
            model = _translation_route(translation_language, translation_stage)
        self._available = bool(api_key) and trial.permitted() and not trial.uses_ark()

        # Use China endpoint if:
        #   1. MINIMAX_CN_API_KEY is explicitly set, OR
        #   2. The key prefix suggests a China-issued key (sk-cp-*)
        use_cn = bool(os.getenv("MINIMAX_CN_API_KEY", ""))
        if not use_cn and api_key and api_key.startswith("sk-cp-"):
            use_cn = True
        base_url = _CN_BASE_URL if use_cn else _BASE_URL

        self._client: OpenAI | None = None
        if self._available:
            # Bounded timeout (perf audit 2026-08-06): the openai SDK default
            # (~600 s) let a slow upstream hang request-path LLM calls for
            # minutes. 60 s read is generous for long generations while still
            # failing fast.
            self._client = OpenAI(
                api_key=api_key,
                base_url=base_url,
                max_retries=0,
                timeout=httpx.Timeout(15.0 if translation_stage else 60.0, connect=8.0 if translation_stage else 10.0),
            )
        requested = model or os.getenv("MINIMAX_MODEL", "") or _DEFAULT_MODEL
        self.model = _DEFAULT_MODEL if requested.lower() == "minimax-m3" else requested

    @property
    def is_available(self) -> bool:
        return self._available and trial.permitted()

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.7,
    ) -> str:
        if not self._available:
            return _NO_KEY_MSG
        if self._client is None:
            return _NO_KEY_MSG

        messages: list[dict] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        return self._request(messages, max_tokens, temperature)

    def chat(
        self,
        messages: list[dict[str, str]],
        system: str | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.7,
    ) -> str:
        if not self._available:
            return _NO_KEY_MSG
        if self._client is None:
            return _NO_KEY_MSG

        api_messages: list[dict] = []
        if system:
            api_messages.append({"role": "system", "content": system})
        for msg in messages:
            api_messages.append(
                {
                    "role": msg.get("role", "user"),
                    "content": msg.get("content", ""),
                }
            )

        return self._request(api_messages, max_tokens, temperature)

    def _request(self, messages: list[dict], max_tokens: int, temperature: float) -> str:
        if self._client is None:
            raise RuntimeError("MiniMax unavailable")
        if trial.enabled() and (len(str(messages)) > 24000 or max_tokens > 4096):
            raise trial.TrialPaused("Subscription prompt exceeds context guard")
        if self._translation_stage and not trial.enabled():
            raise trial.TrialPaused("Subscription unavailable")
        if trial.enabled() and self.model != _translation_route(
            self._translation_language, self._translation_stage
        ):
            raise trial.TrialPaused("Subscription scope changed")
        with trial.reservation() as event:
            if trial.request_kind() in trial.FORUM:
                self.forum_usage = event
            return self._generate(messages, max_tokens, temperature, event)

    def _generate(self, messages, max_tokens, temperature, event):
        # M3 counts reasoning tokens towards the completion limit. Keep a bounded
        # allowance even for the short JSON classification calls.
        is_m3 = self.model == _DEFAULT_MODEL
        # M3 chat defaults to extended thinking. The compact JSON and
        # translation tasks must leave room for the actual response.
        if trial.enabled():
            event["requested"] = self.model
            if self._translation_stage:
                event["translation_stage"] = self._translation_stage
        compact = (is_m3 or self.model == _RATING_MODEL) and event.get("kind") in {
            "research",
            "chat",
            "summary",
            "translate",
            "article",
            *trial.WORKFLOWS,
            *trial.FORUM,
        }
        if self.model in _ADAPTIVE:
            # Thinking cannot be disabled. Keep a bounded allowance separate from
            # the requested answer and avoid the upstream default of max effort.
            options = {
                "max_tokens": max_tokens + 2048,
                "extra_body": {
                    "reasoning_effort": (
                        "medium"
                        if self.model == _FLAGSHIP and event.get("kind") != "report_edit"
                        else "low"
                    ),
                },
            }
        else:
            options = {
                "max_tokens": max_tokens + 1024 if is_m3 else max_tokens,
                "extra_body": {"thinking": {"type": "disabled"}} if compact else None,
            }
            if self.model != _RATING_MODEL:
                options["temperature"] = 1.0 if is_m3 else temperature
        response = self._client.chat.completions.create(
            model=self.model, messages=messages, **options
        )
        choice = response.choices[0] if response.choices else None
        usage = response.usage
        if trial.enabled():
            event["http"] = 200
            finish = choice.finish_reason if choice else None
            event["finish"] = finish if finish in ("stop", "length", "content_filter") else "other"
            allowed = {self.model}
            if self.model == _RATING_MODEL:
                allowed.add("DeepSeek-V4.1-Flash-1214")
            if response.model not in allowed or not usage:
                raise trial.TrialPaused("Unexpected subscription model or missing usage")
            self.returned_model = response.model
            event.update(
                model=response.model,
                input=usage.prompt_tokens or 0,
                output=usage.completion_tokens or 0,
            )
            # These are subsets of the totals. Missing detail is not zero usage.
            for field, details, key in (
                ("cached_input", "prompt_tokens_details", "cached_tokens"),
                ("reasoning_output", "completion_tokens_details", "reasoning_tokens"),
            ):
                value = getattr(getattr(usage, details, None), key, None)
                if type(value) is int and value >= 0:
                    event[field] = value
            if event.get("kind") == "report_edit":
                # The vendor enforces a single combined limit. Never infer a
                # visible-token count when the reasoning breakdown is absent.
                self.edit_usage = {
                    k: event[k] for k in ("finish", "model", "input", "output", "reasoning_output")
                    if k in event
                }
                if 0 <= event.get("reasoning_output", -1) <= event["output"]:
                    self.edit_usage["non_reasoning_output"] = event["output"] - event["reasoning_output"]
            if finish == "length" and event.get("kind") in trial.REVIEWS:
                raise trial.OutputTruncated("Subscription output truncated")
            if (
                not choice
                or choice.finish_reason != "stop"
                or not _strip_think(choice.message.content or "").strip()
            ):
                raise trial.TrialPaused("Invalid subscription output")
        logger.info(
            "MiniMax requested=%s returned=%s finish=%s input_tokens=%s output_tokens=%s",
            self.model,
            response.model,
            choice.finish_reason if choice else "none",
            usage.prompt_tokens if usage else None,
            usage.completion_tokens if usage else None,
        )
        if not choice or choice.finish_reason != "stop":
            raise RuntimeError("Incomplete MiniMax response")
        text = _strip_think(choice.message.content or "").strip()
        if not text:
            raise RuntimeError("Empty MiniMax response")
        return text

    def check_health(self) -> bool:
        if not self._available:
            return False
        try:
            result = self.complete("ping")
            return bool(result and len(result) > 0)
        except Exception:
            return False
