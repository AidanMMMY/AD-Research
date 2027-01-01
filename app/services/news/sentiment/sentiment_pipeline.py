"""Async sentiment LLM pipeline.

Stage 1 (every article)
    1. ``entity_extraction``   - symbols, category, importance
    2. ``sentiment_analysis``  - per-symbol score / label / drivers

Stage 2 (importance >= 4 only)
    3. ``impact_chain``        - first/second-order impact

Persists the per-symbol result into the existing
``app.models.research.SentimentData`` table (one row per symbol
per article).  Caches the full per-article payload in Redis keyed by
``url_hash``.

Concurrency
-----------

LLM calls are synchronous (DeepSeek SDK is sync).  Each call runs in
``asyncio.to_thread``; the pipeline holds an ``asyncio.Semaphore`` to
cap in-flight LLM calls (default 20).

JSON robustness
---------------

LLMs are not deterministic.  ``_parse_json`` extracts the first
JSON object / array from the response, falling back to empty.

News articles use a reading receipt checked before inference and again
inside the write transaction. Legacy sentiment records have no news ID.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import DataProviderError
from app.models.etf import ETFInfo
from app.models.research import SentimentData
from app.services.llm import LLMService, get_llm_provider, trial
from app.services.news.evidence import (
    PIPELINES,
    US_PIPELINE,
    marked_us_codes,
    qualifies,
    us_evidence,
)
from app.services.news.sentiment import prompts
from app.services.news.sentiment.cache import SentimentCache
from app.services.news.sentiment.monitor import LLMPipelineMonitor
from app.services.symbol_mapper import internal_code

logger = logging.getLogger(__name__)

# Never rate the beginning of a long article in isolation. The subscription
# workflow shares the summary input bound without adding another model call.
_PROMPT_BODY_MAX_CHARS = 2_000


def rating_limit() -> int:
    return 4_000 if trial.workflows() else _PROMPT_BODY_MAX_CHARS


def _rating_key(article: dict) -> str:
    payload = [article.get("id"), article["url"], article.get("title"), article["body"]]
    return "complete:v1:" + hashlib.sha256(json.dumps(payload).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass
class PipelineResult:
    """Outcome of processing a single article."""

    url: str
    success: bool
    cache_hit: bool = False
    entity: dict | None = None
    sentiment: list[dict] = field(default_factory=list)
    impact: dict | None = None
    symbols: list[str] = field(default_factory=list)
    importance: int = 0
    error: str | None = None
    duration_ms: int = 0
    cost_usd: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def _bounded_number(value: Any, minimum: float = -1.0) -> float | None:
    """Only finite JSON scores in range count as observations, including real zero."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if minimum <= number <= 1.0 else None


class SentimentPipeline:
    """Async LLM-backed sentiment pipeline.

    The provider comes from ``get_llm_provider`` (i.e. the ``LLM_PROVIDER``
    env var), same as every other LLM consumer on the platform — this class
    used to hard-wire ``DeepSeekProvider`` and ignore the env switch.
    """

    def __init__(
        self,
        db: Session,
        llm: LLMService | None = None,
        cache: SentimentCache | None = None,
        monitor: LLMPipelineMonitor | None = None,
        max_concurrency: int | None = None,
        model: str | None = None,
    ) -> None:
        self.db = db
        self.llm = llm or LLMService(get_llm_provider(model=model))
        self.cache = cache or SentimentCache()
        self.monitor = monitor or LLMPipelineMonitor(cache=self.cache)
        # 2026-11-08：并发默认从 20 降到 3 并支持 env 覆盖——20 并发对
        # 免费/共享档 GLM 是 429 风暴（6 小时 9000+ 次 error 1302，还会
        # 挤占每日研报的配额）。生产经 SENTIMENT_LLM_CONCURRENCY 调节。
        from app.config import get_settings

        _cfg = get_settings()
        eff = (
            max_concurrency
            if max_concurrency is not None
            else getattr(_cfg, "sentiment_llm_concurrency", 3)
        )
        self.semaphore = asyncio.Semaphore(eff)
        # 连续 429 熔断：免费档速率被打满时立刻停批，别把配额烧在重试上
        self._consecutive_rate_limits = 0
        # Cost-accounting tag: explicit override wins, else whatever the
        # provider resolved to. Unknown names fall back to the default
        # rates inside LLMPipelineMonitor, so this stays an approximation
        # only.
        self.model = model or getattr(self.llm.provider, "model", None) or "minimax-m3"

    # ------------------------------------------------------------------
    # JSON parsing
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_json(text: str) -> Any:
        text = (text or "").strip()
        if not text:
            return None
        # Strip markdown fences if any
        text = re.sub(r"^```(?:json)?", "", text).rstrip("`").strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        # First {...} block
        m = re.search(r"\{[\s\S]*\}", text)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        # First [...] block
        m = re.search(r"\[[\s\S]*\]", text)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        return None

    @staticmethod
    def _coerce_importance(value: Any) -> int:
        try:
            n = int(round(float(value)))
        except (TypeError, ValueError):
            return 0
        return max(1, min(5, n))

    # ------------------------------------------------------------------
    # LLM wrappers (async, semaphore-bounded, cost-monitored)
    # ------------------------------------------------------------------
    def _public_completion(self, **kwargs):
        # Only public article analysis enters this namespace. Never store a prompt.
        from app.core.cache import cache_get, cache_set
        from app.services.llm.fallback_provider import FallbackProvider

        provider = self.llm.provider
        if not isinstance(provider, FallbackProvider):
            return provider.complete(**kwargs)
        active = provider.cache_namespace()
        if not active:
            return provider.complete(**kwargs)
        payload = json.dumps([active, kwargs], sort_keys=True, ensure_ascii=False)
        key = "news:triage:v1:" + hashlib.sha256(payload.encode()).hexdigest()
        cached = cache_get(key)
        if isinstance(cached, str) and cached:
            return cached
        result = provider.complete(**kwargs)
        if result and provider.last_used_provider == active[0][0]:
            try:
                parsed = self._parse_json(result)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, (list, dict)) and parsed:
                cache_set(key, result, ttl=86400)
        return result

    async def _llm_complete(
        self,
        system: str,
        prompt: str,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> str:
        async with self.semaphore:
            try:
                return await asyncio.to_thread(
                    self._public_completion,
                    prompt=prompt,
                    system=system,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
            except Exception as exc:
                msg = str(exc)
                if "429" in msg or "1302" in msg:
                    self._consecutive_rate_limits += 1
                    if self._consecutive_rate_limits >= 5:
                        logger.error(
                            "sentiment: 连续 %d 次速率限制，熔断本批（剩余项留待下轮）",
                            self._consecutive_rate_limits,
                        )
                        raise DataProviderError("LLM rate-limit circuit breaker tripped") from exc
                else:
                    self._consecutive_rate_limits = 0
                logger.error("LLM call failed: %s", exc)
                raise DataProviderError(f"LLM call failed: {exc}") from exc

    async def _stage(
        self,
        stage_name: str,
        system: str,
        user_prompt: str,
        max_tokens: int = 1024,
    ) -> tuple[Any, int, int, float]:
        """Run one LLM stage, record cost, return (parsed_json, p_tok, c_tok, usd)."""
        start = time.time()
        try:
            result = await self._llm_complete(system, user_prompt, max_tokens=max_tokens)
        except DataProviderError as exc:
            # Sentiment and impact share a token cap. Keep stage attribution
            # without logging any part of the provider response or article.
            logger.warning(
                "LLM stage=%s failed cap=%d cause=%s",
                stage_name,
                max_tokens,
                type(exc.__cause__ or exc).__name__,
            )
            raise
        elapsed_ms = int((time.time() - start) * 1000)
        parsed = self._parse_json(result)
        # MiniMax / DeepSeek do not return token counts on every endpoint,
        # so we estimate.  Rough heuristic: ~1 token / 1.5 Chinese chars
        p_tok = max(1, int(len(user_prompt) / 1.5))
        c_tok = max(1, int(len(result) / 1.5))
        cost = self.monitor.record_call(self.model, p_tok, c_tok)
        logger.info(
            "LLM stage=%s elapsed=%dms p_tok=%d c_tok=%d cost=%.6f",
            stage_name,
            elapsed_ms,
            p_tok,
            c_tok,
            cost,
        )
        return parsed, p_tok, c_tok, cost

    # ------------------------------------------------------------------
    # Single article
    # ------------------------------------------------------------------
    async def process_article(self, article: dict | int) -> PipelineResult:
        """Process a single article.

        Accepts either an article dict (from a crawler) or an int
        ``SentimentData.id`` (legacy ingest path).  When given an int,
        we hydrate it from the DB.
        """
        if isinstance(article, int):
            article = self._hydrate(article)

        url = article.get("url", "") or ""
        title = article.get("title") or article.get("headline", "")
        body = article.get("body") or article.get("content") or ""
        result = PipelineResult(url=url, success=False)

        if not url:
            result.error = "missing url"
            return result

        if not body.strip() or body.strip() == title.strip() or len(body) > rating_limit():
            result.error = "empty, repeated or oversize article"
            return result
        article = {**article, "title": title, "body": body}
        if article.get("id"):
            owned = not self.db.in_transaction()
            try:
                if self._verified_row(article, lock=False) is None:
                    result.error = "unverified article"
                    return result
            finally:
                if owned:
                    self.db.rollback()
        start = time.time()

        # A URL may have a cached result produced from only a headline or a
        # different revision. Never let that entry stamp a new reading receipt.
        key = _rating_key(article)
        cached = self.cache.get_article(key)
        if cached is not None and trial.workflows() and cached.get("importance") not in range(1, 6):
            cached = None
        if cached is not None:
            self.monitor.record_cache_hit()
            result.cache_hit = True
            result.success = True
            result.entity = cached.get("entity")
            result.sentiment = cached.get("sentiment") or []
            result.impact = cached.get("impact")
            result.symbols = cached.get("symbols") or []
            result.importance = cached.get("importance", 0)
            self._filter_cached_symbols(result, title + "\n" + body)
            # Heal-stamp: rows processed before 2026-10-12 could enter the
            # cache without ever stamping ``news_article`` (the old backfill
            # bailed out when no symbols were extracted), which stranded them
            # in the schedulers' selection sets forever. Re-stamp on cache
            # hit so the backlog drains without re-burning LLM tokens.
            try:
                self._backfill_article_sentiment(article, result)
                self.db.commit()
            except Exception as exc:
                self.db.rollback()
                result.success = False
                result.error = "cache writeback rejected"
                logger.warning("cache writeback rejected (%s)", type(exc).__name__)
            return result

        # 失败防抖：最近 10 分钟失败过的行直接跳过，避免 30s 周期反复调 LLM
        # （2026-08-08 循环/断点审计）。
        if self.cache.is_article_failed(url):
            result.error = "failed recently; debounced"
            return result

        # A provider-wide cooldown is temporary. Do not mark an article failed
        # or log a traceback for every item while the whole chain is unavailable.
        if getattr(self.llm.provider, "is_available", True) is False:
            result.error = "LLM provider unavailable"
            return result

        self.monitor.record_cache_miss()

        try:
            entity, p1, c1, cost1 = await self._stage(
                "entity",
                prompts.ENTITY_EXTRACTION_SYSTEM,
                prompts.ENTITY_EXTRACTION_PROMPT.format(title=title, body=body),
                max_tokens=600,
            )
            if trial.workflows() and (
                not isinstance(entity, dict) or type(entity.get("importance")) is not int
                or entity["importance"] not in range(1, 6)
                or not isinstance(entity.get("symbols"), list)
                or not isinstance(entity.get("event_category"), str)
                or not entity["event_category"].strip()
            ):
                raise DataProviderError("Invalid article rating")
            result.entity = entity or {}
            result.importance = self._coerce_importance((entity or {}).get("importance"))

            raw_symbols = (entity or {}).get("symbols") or []
            raw_symbols = self._listed_symbols(raw_symbols, title + "\n" + body)
            result.entity["symbols"] = raw_symbols
            symbols_for_prompt = [
                f"{s.get('symbol')} ({s.get('market', '?')})"
                for s in raw_symbols
                if s.get("symbol")
            ]
            result.symbols = [s.get("symbol") for s in raw_symbols if s.get("symbol")]

            if symbols_for_prompt:
                sent, p2, c2, cost2 = await self._stage(
                    "sentiment",
                    prompts.SENTIMENT_ANALYSIS_SYSTEM,
                    prompts.SENTIMENT_ANALYSIS_PROMPT.format(
                        title=title,
                        body=body,
                        symbols=", ".join(symbols_for_prompt),
                    ),
                    max_tokens=900,
                )
                if isinstance(sent, dict):
                    sent = [sent]
                if isinstance(sent, list):
                    result.sentiment = sent
                    result.sentiment = self._linked_sentiment(result)
                else:
                    result.sentiment = []
            else:
                p2 = c2 = cost2 = 0

            # Stage 3: impact chain for high-importance events only
            if result.importance >= prompts.IMPACT_CHAIN_IMPORTANCE_THRESHOLD:
                impact, p3, c3, cost3 = await self._stage(
                    "impact",
                    prompts.IMPACT_CHAIN_SYSTEM,
                    prompts.IMPACT_CHAIN_PROMPT.format(
                        event=json.dumps(
                            {
                                "title": title,
                                "body": body,
                                "category": (entity or {}).get("event_category"),
                                "importance": result.importance,
                            },
                            ensure_ascii=False,
                        ),
                        symbols=json.dumps(result.symbols, ensure_ascii=False),
                        sentiment=json.dumps(result.sentiment, ensure_ascii=False),
                    ),
                    max_tokens=900,
                )
                result.impact = impact
            else:
                p3 = c3 = cost3 = 0

            result.prompt_tokens = p1 + p2 + p3
            result.completion_tokens = c1 + c2 + c3
            result.cost_usd = cost1 + cost2 + cost3
            result.success = True
            result.duration_ms = int((time.time() - start) * 1000)

            # Persist to DB
            self._persist(article, result)
            # Cache
            self.cache.set_article(
                key,
                {
                    "entity": result.entity,
                    "sentiment": result.sentiment,
                    "impact": result.impact,
                    "symbols": result.symbols,
                    "importance": result.importance,
                },
            )
            return result
        except Exception as exc:
            logger.warning("Article rating failed (%s)", type(exc).__name__)
            result.success = False
            result.error = str(exc)
            result.duration_ms = int((time.time() - start) * 1000)
            # 失败标记（10 分钟 TTL）——下次调度周期直接跳过，防烧钱重试。
            try:
                self.cache.mark_article_failed(url)
            except Exception:
                pass
            return result

    # ------------------------------------------------------------------
    # Batch
    # ------------------------------------------------------------------
    async def process_batch(
        self, articles: list[dict], concurrency: int = 20
    ) -> list[PipelineResult]:
        """Process a list of article dicts concurrently."""
        sem = asyncio.Semaphore(concurrency)

        async def _one(art: dict) -> PipelineResult:
            async with sem:
                return await self.process_article(art)

        return list(await asyncio.gather(*[_one(a) for a in articles]))

    # ------------------------------------------------------------------
    # Retail aggregation
    # ------------------------------------------------------------------
    async def aggregate_retail(
        self, symbol: str, comments: list[str], window_hours: int = 24
    ) -> dict:
        """Aggregate a list of retail comments for one symbol.

        The comments are expected to come from a separate
        ``RetailCrawler`` (out of scope for this module).  We treat
        the first 50 as the working set to bound LLM context size.
        """
        symbol = symbol.upper()
        cached = self.cache.get_retail(symbol, window_hours)
        if cached is not None:
            self.monitor.record_cache_hit()
            return cached
        self.monitor.record_cache_miss()

        sample = comments[:50]
        body = "\n".join(f"- {c[:400]}" for c in sample)
        prompt = prompts.RETAIL_AGGREGATION_PROMPT.format(
            N=len(sample), symbol=symbol, comments=body
        )
        parsed, _, _, _ = await self._stage(
            "retail",
            prompts.RETAIL_AGGREGATION_SYSTEM,
            prompt,
            max_tokens=900,
        )
        out = parsed or {}
        self.cache.set_retail(symbol, window_hours, out)
        return out

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------
    def _hydrate(self, sentiment_id: int) -> dict:
        rec = self.db.query(SentimentData).filter(SentimentData.id == sentiment_id).first()
        if not rec:
            return {"url": f"id:{sentiment_id}"}
        return {
            "url": rec.url or f"sentiment:{rec.id}",
            "title": rec.title or "",
            "body": rec.content or "",
            "instrument_code": rec.instrument_code,
            "published_at": rec.published_at,
        }

    @staticmethod
    def _to_internal_code(symbol: str) -> str:
        """Map an LLM-extracted raw symbol to the internal code convention."""
        try:
            return internal_code(symbol)[:20]
        except ValueError:
            return symbol[:20]

    def _listed_symbols(self, entries: list, original: str) -> list[dict]:
        """Only spend the sentiment call on symbols the platform can resolve."""
        candidates = [
            item for item in entries
            if isinstance(item, dict) and isinstance(item.get("symbol"), str)
            and 0 < len(item["symbol"]) <= 20 and item["symbol"].strip()
        ]
        codes = [self._to_internal_code(item["symbol"]) for item in candidates]
        if not codes:
            return []
        rows = self.db.query(
            ETFInfo.code, ETFInfo.name, ETFInfo.name_zh, ETFInfo.market, ETFInfo.status,
        ).filter(ETFInfo.code.in_(codes)).all()
        listed = {row.code: row for row in rows}
        marked = marked_us_codes(original)
        verified = {}
        for item, code in zip(candidates, codes, strict=True):
            if code not in listed:
                logger.warning("sentiment candidate not in etf_info")
                continue
            if code.endswith(".US") and not us_evidence(listed[code], original, marked):
                continue
            verified.setdefault(code, item)
        return list(verified.values())

    def _linked_sentiment(self, result: PipelineResult) -> list[dict]:
        allowed = {self._to_internal_code(symbol) for symbol in result.symbols}
        return [
            item for item in result.sentiment
            if isinstance(item, dict) and isinstance(item.get("symbol"), str)
            and 0 < len(item["symbol"]) <= 20
            and self._to_internal_code(item["symbol"]) in allowed
            and _bounded_number(item.get("score")) is not None
        ]

    def _filter_cached_symbols(self, result: PipelineResult, original: str) -> None:
        entity = result.entity if isinstance(result.entity, dict) else {}
        listed = self._listed_symbols(entity.get("symbols") or [], original)
        result.entity = {**entity, "symbols": listed}
        result.symbols = [item["symbol"] for item in listed]
        result.sentiment = self._linked_sentiment(result)

    def _valid_instrument_codes(self, codes: list[str]) -> set[str]:
        """Return the subset of ``codes`` present in ``etf_info``.

        Subscription workflows require successful validation. Legacy callers
        fail open (return every code) when the lookup itself breaks —
        the FK constraint at commit time is still the last line of
        defence, and the existing commit guard logs and rolls back.
        """
        unique = list(dict.fromkeys(codes))
        if not unique:
            return set()
        try:
            rows = self.db.query(ETFInfo.code).filter(ETFInfo.code.in_(unique)).all()
            return {r[0] for r in rows}
        except Exception as exc:  # pragma: no cover - defensive
            if trial.workflows():
                raise DataProviderError("Instrument lookup unavailable") from exc
            logger.warning("instrument code validation query failed: %s", exc)
            return set(unique)

    def _persist(self, article: dict, result: PipelineResult) -> None:
        """Write per-symbol rows into ``sentiment_data``.

        We attach the full LLM payload via ``content`` (a denormalised
        copy of the per-symbol row + the article-level metadata) so
        nothing is lost even if the cache expires.

        LLM-extracted symbols are raw tickers (``BA``, ``600519``); they
        are mapped to internal codes (``BA.US``, ``600519.SH``) and
        validated against ``etf_info`` before insert. Unknown codes are
        skipped with a warning instead of aborting the whole batch with
        an FK violation at commit time.
        """
        payloads = [p for p in (result.sentiment or []) if isinstance(p, dict) and p.get("symbol")]
        valid_codes = self._valid_instrument_codes(
            [self._to_internal_code(str(p["symbol"])) for p in payloads]
        )

        records: list[SentimentData] = []
        for sym_payload in payloads:
            sym = self._to_internal_code(str(sym_payload["symbol"]))
            if sym not in valid_codes:
                logger.warning(
                    "sentiment_data skip: %r (raw %r) not in etf_info, url=%s",
                    sym,
                    sym_payload.get("symbol"),
                    article.get("url"),
                )
                continue
            score = _bounded_number(sym_payload.get("score"))
            if score is None:
                continue
            score_dec = Decimal(str(round(score, 4)))
            label = sym_payload.get("label")
            conf = _bounded_number(sym_payload.get("confidence"), minimum=0.0)
            conf_dec = Decimal(str(round(conf, 4))) if conf is not None else None
            try:
                drivers = sym_payload.get("drivers") or []
                drivers_text = "; ".join(str(d) for d in drivers)[:500]
            except Exception:
                drivers_text = ""

            records.append(
                SentimentData(
                    instrument_code=sym,
                    source=US_PIPELINE if sym.endswith(".US") else "llm_pipeline",
                    title=(article.get("title") or "")[:500],
                    content=drivers_text or (article.get("body") or "")[:1000],
                    url=(article.get("url") or "")[:1000],
                    sentiment_score=score_dec,
                    sentiment_label=label if label in ("positive", "negative", "neutral") else None,
                    confidence=conf_dec,
                    published_at=article.get("published_at") or datetime.utcnow(),
                )
            )

        # Pin the receipt until both per-symbol and article results are durable.
        # Never publish a score if the original article has changed.
        try:
            processed = self._backfill_article_sentiment(article, result)
            for rec in records:
                if processed is not None:
                    rec.ingested_at = processed
                self.db.add(rec)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def _verified_row(self, article, *, lock):
        from app.services.news._model_loader import NewsArticle

        row = self.db.get(
            NewsArticle, article["id"], populate_existing=True, with_for_update=lock
        )
        if (
            row is None
            or not qualifies(row)
            or (row.url or f"news:{row.id}") != article["url"]
            or (row.title or "") != article["title"]
            or row.full_content != article["body"]
        ):
            return None
        return row

    def _backfill_article_sentiment(
        self, article: dict, result: PipelineResult
    ) -> datetime | None:
        """Write the LLM triage outcome back onto ``news_article``.

        Averages the per-symbol scores (range ``-1..1``) into a single
        ``-100..100`` article score and stamps ``sentiment_processed_at``.
        No-op when the article has no DB id.

        2026-10-12 poison-queue fix: ``event_category`` / ``importance`` /
        ``sentiment_processed_at`` are now stamped **even when no symbols
        were extracted** (no scores). The old early-return discarded the
        whole writeback for symbol-less articles — the LLM fee was paid
        but the row stayed in the schedulers' selection sets
        (``event_category IS NULL``) forever, got re-selected every tick,
        and was fully re-processed each time the 30-day result cache
        expired. ~85% of the daily inflow took that path, which was also
        the root cause of the ~15% ``importance`` coverage that strangled
        the translation/summary importance gates. Rule of thumb: once the
        LLM has processed a row, the stamp MUST land (even an empty
        result), or the selection set never drains.
        """
        article_id = article.get("id")
        if not article_id:
            return
        scores: list[float] = []
        for sym_payload in result.sentiment or []:
            if not isinstance(sym_payload, dict):
                continue
            score = _bounded_number(sym_payload.get("score"))
            if score is not None:
                scores.append(score)
        updates: dict = {
            "event_category": (result.entity or {}).get("event_category"),
            "importance": result.importance or None,
            "sentiment_processed_at": datetime.utcnow(),
            # An unrated correction cannot inherit the previous version's
            # direction or turn a missing score into a neutral zero.
            "sentiment_score": None,
            "sentiment_label": None,
            "sentiment_drivers": None,
        }
        if scores:
            avg = sum(scores) / len(scores)
            # Unified label vocabulary: positive / negative / neutral.
            # The legacy "bullish/bearish" labels were misaligned with the
            # frontend SENTIMENT_LABELS map (`positive/negative`), causing
            # the retail sentiment board to always read "neutral".
            label = "positive" if avg > 0.15 else "negative" if avg < -0.15 else "neutral"
            updates["sentiment_score"] = int(round(max(-1.0, min(1.0, avg)) * 100))
            updates["sentiment_label"] = label
        row = self._verified_row(article, lock=True)
        if row is None:
            raise DataProviderError("Article changed during rating")
        digest = row.engagement["reading_check"]["sha256"]
        # Preserve an existing write pair on a replay of the identical cached result.
        if (
            result.cache_hit
            and row.engagement.get("rating_input_sha256") == digest
            and row.sentiment_processed_at
        ):
            updates["sentiment_processed_at"] = row.sentiment_processed_at
        row.engagement = {**row.engagement, "rating_input_sha256": digest}
        for field_name, value in updates.items():
            setattr(row, field_name, value)
        return row.sentiment_processed_at

    # ------------------------------------------------------------------
    # Scheduling-friendly entrypoint
    # ------------------------------------------------------------------
    def process_unprocessed(self, limit: int = 100) -> dict:
        """Sync wrapper for the APScheduler.  Returns counts.

        Strategy: look at recent ``sentiment_data`` rows that came from
        the legacy Finnhub flow (the only source we know about before
        the news crawlers are wired) and re-classify them.  When the
        news module adds ``news_article`` rows, this is the place to
        branch on ``source``.
        """
        from app.services.sentiment_service import SentimentService

        legacy = (
            self.db.query(SentimentData)
            .filter(SentimentData.source.notin_(PIPELINES))
            .order_by(SentimentData.ingested_at.desc())
            .limit(limit)
            .all()
        )
        service = SentimentService(self.db)
        done = 0
        for rec in legacy:
            art = {
                "url": rec.url or f"sentiment:{rec.id}",
                "title": rec.title or "",
                "body": rec.content or "",
                "published_at": rec.published_at,
            }
            # Use the existing service to add a parallel LLM-pipeline
            # row; do not touch the original.
            service._classify_sentiment(art["title"], art["body"])
            done += 1
        return {"reclassified": done, "scanned": len(legacy)}
