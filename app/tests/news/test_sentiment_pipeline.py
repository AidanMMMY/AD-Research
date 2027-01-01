"""Unit tests for the sentiment LLM pipeline.

All LLM calls are mocked.  Redis is replaced with a small in-memory
shim (see :mod:`app.tests.news.conftest`).
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime

from app.services.news.sentiment import (
    LLMPipelineMonitor,
    SentimentCache,
    SentimentPipeline,
    prompts,
)
from app.services.news.sentiment.sentiment_pipeline import PipelineResult, _rating_key

# ---------------------------------------------------------------------------
# Stub LLM service
# ---------------------------------------------------------------------------


class StubProvider:
    """Fake ``LLMProvider`` that returns canned responses per stage."""

    def __init__(self, responses: dict[str, str] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[dict] = []
        self.is_available = True

    def complete(self, prompt, system=None, max_tokens=1024, temperature=0.7):
        self.calls.append(
            {"prompt": prompt, "system": system, "max_tokens": max_tokens}
        )
        if "实体" in prompt or "extract" in prompt.lower() or "提取关键信息" in prompt:
            return self.responses.get(
                "entity",
                json.dumps(
                    {
                        "symbols": [
                            {"symbol": "AAPL", "market": "us", "confidence": 0.95}
                        ],
                        "event_category": "earnings",
                        "importance": 5,
                        "reasoning": "earnings beat",
                    },
                    ensure_ascii=False,
                ),
            )
        if "影响链" in prompt or "impact" in prompt.lower():
            return self.responses.get(
                "impact",
                json.dumps(
                    {
                        "first_order": [
                            {"target": "AAPL", "impact": "正面", "reason": "beat"}
                        ],
                        "second_order": [],
                        "time_dimension": {
                            "intraday": "+3%",
                            "1_week": "+5%",
                            "1_month": "neutral",
                            "1_year": "+10%",
                        },
                        "counter_argument": "guidance cautious",
                        "uncertainty": "macro",
                    },
                    ensure_ascii=False,
                ),
            )
        if "散户" in prompt or "retail" in prompt.lower():
            return self.responses.get(
                "retail",
                json.dumps(
                    {
                        "overall_sentiment": 0.4,
                        "bull_bear_ratio": {"bull": 65, "bear": 35},
                        "main_themes": [],
                        "controversy_level": 0.3,
                        "manipulation_signals": {
                            "coordinated_accounts": False,
                            "sudden_consensus": False,
                            "evidence": "",
                        },
                        "vs_smart_money": "aligned",
                        "summary": "mildly bullish",
                    },
                    ensure_ascii=False,
                ),
            )
        # Default: sentiment
        return self.responses.get(
            "sentiment",
            json.dumps(
                [
                    {
                        "symbol": "AAPL",
                        "score": 0.7,
                        "label": "positive",
                        "confidence": 0.9,
                        "drivers": ["beat", "guidance"],
                        "time_horizon": "short_term",
                        "reasoning": "strong quarter",
                    }
                ],
                ensure_ascii=False,
            ),
        )

    def chat(self, messages, system=None, max_tokens=1024, temperature=0.7):
        return self.complete(messages[-1]["content"], system, max_tokens, temperature)

    def check_health(self) -> bool:
        return True


def _make_pipeline(db_session, fake_redis, responses=None, model="minimax-m3"):
    """Build a pipeline wired to a stub provider."""
    from app.services.llm import LLMService

    provider = StubProvider(responses=responses)
    llm = LLMService(provider)  # type: ignore[arg-type]
    cache = SentimentCache(redis_client=fake_redis)
    monitor = LLMPipelineMonitor(cache=cache)
    return SentimentPipeline(
        db=db_session,
        llm=llm,
        cache=cache,
        monitor=monitor,
        model=model,
        max_concurrency=4,
    )


def test_pipeline_routes_through_provider_factory(monkeypatch, db_session, fake_redis):
    """Default LLM wiring must go through ``get_llm_provider`` so the
    ``LLM_PROVIDER`` env switch (MiniMax ↔ DeepSeek) reaches sentiment too.

    Regression test: the pipeline used to hard-wire ``DeepSeekProvider`` and
    silently ignore the env var every other consumer honors.
    """
    import app.services.news.sentiment.sentiment_pipeline as sp

    sentinel = StubProvider()
    captured: dict = {}

    def fake_factory(model=None):
        captured["model"] = model
        return sentinel

    monkeypatch.setattr(sp, "get_llm_provider", fake_factory)

    cache = SentimentCache(redis_client=fake_redis)
    pipe = SentimentPipeline(
        db=db_session,
        cache=cache,
        monitor=LLMPipelineMonitor(cache=cache),
        max_concurrency=2,
    )
    assert pipe.llm.provider is sentinel
    assert captured["model"] is None
    # No explicit model and stub exposes none → cost tag falls back to the
    # platform default so monitor pricing keeps working.
    assert pipe.model == "minimax-m3"

    # An explicit model override is forwarded to the factory verbatim.
    pipe2 = SentimentPipeline(
        db=db_session,
        cache=SentimentCache(redis_client=fake_redis),
        monitor=LLMPipelineMonitor(cache=cache),
        model="deepseek-v4-pro",
        max_concurrency=2,
    )
    assert captured["model"] == "deepseek-v4-pro"
    assert pipe2.model == "deepseek-v4-pro"


# ---------------------------------------------------------------------------
# 1. Prompt templates
# ---------------------------------------------------------------------------


def test_entity_extraction_prompt_substitutes_title_and_body():
    out = prompts.ENTITY_EXTRACTION_PROMPT.format(
        title="My title", body="My body content"
    )
    assert "My title" in out
    assert "My body content" in out
    assert "importance" in out


def test_sentiment_prompt_includes_symbols():
    out = prompts.SENTIMENT_ANALYSIS_PROMPT.format(
        title="t", body="b", symbols="AAPL (us), 600519.SH (cn_a)"
    )
    assert "AAPL" in out
    assert "600519.SH" in out


def test_impact_prompt_substitutes_event_symbols_sentiment():
    out = prompts.IMPACT_CHAIN_PROMPT.format(
        event='{"title":"x"}', symbols='["AAPL"]', sentiment='[{"score":0.5}]'
    )
    assert "first_order" in out
    assert "AAPL" in out


def test_retail_aggregation_prompt_handles_many_comments():
    out = prompts.RETAIL_AGGREGATION_PROMPT.format(
        N=3, symbol="AAPL", comments="- one\n- two\n- three"
    )
    assert "AAPL" in out
    assert "one" in out and "two" in out


# ---------------------------------------------------------------------------
# 2. JSON parsing
# ---------------------------------------------------------------------------


def test_parse_json_handles_fenced_block():
    text = "```json\n{\"a\": 1}\n```"
    assert SentimentPipeline._parse_json(text) == {"a": 1}


def test_parse_json_handles_embedded_object():
    text = "Here you go: {\"x\": 2} - hope that helps"
    assert SentimentPipeline._parse_json(text) == {"x": 2}


def test_parse_json_handles_array():
    text = '[{"a": 1}, {"b": 2}]'
    parsed = SentimentPipeline._parse_json(text)
    assert isinstance(parsed, list) and len(parsed) == 2


def test_parse_json_returns_none_on_garbage():
    assert SentimentPipeline._parse_json("not json at all") is None


def test_coerce_importance_clamps():
    assert SentimentPipeline._coerce_importance(0) == 1
    assert SentimentPipeline._coerce_importance(7) == 5
    assert SentimentPipeline._coerce_importance(3.4) == 3
    assert SentimentPipeline._coerce_importance("bad") == 0


# ---------------------------------------------------------------------------
# 3. End-to-end pipeline (mocked LLM)
# ---------------------------------------------------------------------------


def _article(url: str = "https://example.com/a", title: str = "AAPL beats Q3") -> dict:
    return {
        "url": url,
        "title": title,
        "body": "$AAPL reported strong Q3 earnings, beating expectations by 5%.",
        "published_at": datetime(2026, 7, 1, 10, 0),
    }


def test_process_article_happy_path_writes_db_and_cache(db_session, fake_redis):
    # The persist layer validates instrument codes against etf_info before
    # insert; seed the mapped internal code for the stub's raw "AAPL".
    from app.models.etf import ETFInfo

    db_session.add(ETFInfo(code="AAPL.US", name="Apple Inc"))
    db_session.commit()

    pipe = _make_pipeline(db_session, fake_redis)
    res = asyncio.run(pipe.process_article(_article()))

    assert isinstance(res, PipelineResult)
    assert res.success is True
    assert res.cache_hit is False
    assert res.importance == 5
    assert res.symbols == ["AAPL"]
    assert res.impact is not None  # importance >= 4 -> impact run
    assert res.cost_usd > 0

    # DB row inserted
    from app.models.research import SentimentData

    rows = db_session.query(SentimentData).filter_by(source="llm_pipeline_us_v2").all()
    assert len(rows) == 1
    assert rows[0].instrument_code == "AAPL.US"
    assert rows[0].sentiment_label == "positive"

    # Cache populated
    cached = pipe.cache.get_article(_rating_key(_article()))
    assert cached is not None
    assert cached["importance"] == 5


def test_process_article_skips_symbol_not_in_etf_info(db_session, fake_redis, caplog):
    """Symbols missing from etf_info are skipped, not committed (no FK error)."""
    from app.models.research import SentimentData

    pipe = _make_pipeline(db_session, fake_redis)
    with caplog.at_level("WARNING", logger="app.services.news.sentiment.sentiment_pipeline"):
        res = asyncio.run(pipe.process_article(_article()))

    assert res.success is True
    rows = db_session.query(SentimentData).filter_by(source="llm_pipeline_us_v2").all()
    assert rows == []
    assert any("not in etf_info" in r.message for r in caplog.records)


def test_process_article_cache_hit_skips_llm(db_session, fake_redis):
    pipe = _make_pipeline(db_session, fake_redis)
    a = _article()

    asyncio.run(pipe.process_article(a))
    calls_after_first = len(pipe.llm.provider.calls)

    res2 = asyncio.run(pipe.process_article(a))
    assert res2.cache_hit is True
    assert res2.success is True
    # No new LLM calls on the second run
    assert len(pipe.llm.provider.calls) == calls_after_first
    # Cache hit recorded
    assert pipe.cache.daily_summary()["cache_hits"] >= 1


def test_process_article_low_importance_skips_impact_chain(db_session, fake_redis):
    pipe = _make_pipeline(
        db_session,
        fake_redis,
        responses={
            "entity": json.dumps(
                {
                    "symbols": [{"symbol": "TSLA", "market": "us", "confidence": 0.6}],
                    "event_category": "rumor",
                    "importance": 2,
                    "reasoning": "speculation",
                },
                ensure_ascii=False,
            )
        },
    )
    res = asyncio.run(pipe.process_article(_article(url="https://x.com/2")))
    assert res.importance == 2
    assert res.impact is None  # never invoked


def test_process_article_handles_missing_url(db_session, fake_redis):
    pipe = _make_pipeline(db_session, fake_redis)
    res = asyncio.run(pipe.process_article({"url": "", "title": "x", "body": "y"}))
    assert res.success is False
    assert res.error == "missing url"


def test_process_batch_runs_concurrently(db_session, fake_redis):
    pipe = _make_pipeline(db_session, fake_redis)
    articles = [
        _article(url=f"https://x.com/{i}", title=f"item {i}") for i in range(5)
    ]
    results = asyncio.run(pipe.process_batch(articles, concurrency=3))
    assert len(results) == 5
    assert sum(1 for r in results if r.success) >= 4


# ---------------------------------------------------------------------------
# 4. Retail aggregation
# ---------------------------------------------------------------------------


def test_aggregate_retail_uses_cache(db_session, fake_redis):
    pipe = _make_pipeline(db_session, fake_redis)
    comments = ["bullish", "bearish", "sideways"]
    out1 = asyncio.run(pipe.aggregate_retail("AAPL", comments))
    assert out1["overall_sentiment"] == 0.4

    # Second call -> cache hit, no new LLM invocations
    calls_before = len(pipe.llm.provider.calls)
    out2 = asyncio.run(pipe.aggregate_retail("AAPL", comments))
    assert out2 == out1
    assert len(pipe.llm.provider.calls) == calls_before


# ---------------------------------------------------------------------------
# 5. Monitor / cost
# ---------------------------------------------------------------------------


def test_monitor_records_calls_and_cost(fake_redis):
    cache = SentimentCache(redis_client=fake_redis)
    mon = LLMPipelineMonitor(cache=cache)
    from datetime import date

    today = date(2026, 7, 1)
    usd = mon.record_call("deepseek-v4-flash", prompt_tokens=1000, completion_tokens=500, day=today)
    # (1000/1000)*0.00014 + (500/1000)*0.00028 = 0.00014 + 0.00014 = 0.00028
    assert round(usd, 6) == 0.00028

    mon.record_cache_hit(today)
    mon.record_cache_miss(today)
    snap = mon.daily_summary(today)
    assert snap["total_calls"] == 1
    assert snap["by_model"]["deepseek-v4-flash"]["prompt_tokens"] == 1000
    assert snap["by_model"]["deepseek-v4-flash"]["completion_tokens"] == 500
    assert snap["cache_hits"] == 1
    assert snap["cache_misses"] == 1
    assert snap["cache_hit_rate"] == 0.5


def test_monitor_flush_to_db_creates_table(db_session, fake_redis, monkeypatch):
    # Override SessionLocal to use our in-memory session
    from app.core import database as db_mod

    monkeypatch.setattr(db_mod, "SessionLocal", lambda: db_session)

    cache = SentimentCache(redis_client=fake_redis)
    mon = LLMPipelineMonitor(cache=cache)
    from datetime import date

    today = date(2026, 7, 1)
    mon.record_call("deepseek-v4-flash", 200, 100, day=today)
    snap = mon.flush_to_db(day=today)
    assert snap["total_calls"] == 1
    # table should exist now (portable DDL was applied)
    rows = db_session.execute(
        __import__("sqlalchemy").text("SELECT day, total_calls FROM llm_usage_daily")
    ).fetchall()
    assert len(rows) == 1
    assert rows[0][1] == 1
    assert rows[0][0] == "2026-07-01"


# ---------------------------------------------------------------------------
# 6. Scheduler-side bridging (no actual scheduler tick)
# ---------------------------------------------------------------------------


def test_process_unprocessed_counts_legacy_rows(db_session, fake_redis):
    from app.models.research import SentimentData

    db_session.add(
        SentimentData(
            instrument_code="AAPL",
            source="finnhub_news",
            title="x",
            content="y",
            url="https://x.com/legacy1",
        )
    )
    db_session.commit()

    pipe = _make_pipeline(db_session, fake_redis)
    out = pipe.process_unprocessed(limit=10)
    assert out["scanned"] == 1
    assert out["reclassified"] == 1


# ---------------------------------------------------------------------------
# 7. 2026-10-12 token governance: poison-queue fix + prompt truncation
# ---------------------------------------------------------------------------


def _news_article(db_session, *, url: str, key: str):
    """Seed a minimal ``news_article`` row for the writeback path."""
    from app.services.news._model_loader import NewsArticle
    from app.services.news.acceptance import stamp

    data = _article(url)
    a = NewsArticle(
        source="cls",
        source_id=f"t-{key}",
        url=url,
        url_hash=f"hash-{key}",
        title=data["title"],
        body=data["body"],
        full_content=data["body"],
        language="en",
        market="us",
        published_at=datetime(2026, 10, 1, 10, 0),
    )
    stamp(a, "ingest")
    db_session.add(a)
    db_session.commit()
    db_session.refresh(a)
    return a


_NO_SYMBOL_ENTITY = json.dumps(
    {
        "symbols": [],
        "event_category": "central_bank",
        "importance": 3,
        "reasoning": "macro commentary, no single ticker",
    },
    ensure_ascii=False,
)


def test_symbol_less_article_still_stamped(db_session, fake_redis):
    """No extractable symbols → the triage stamp MUST still land.

    Regression test for the 2026-10-12 poison queue: the old backfill
    returned early when no scores existed, leaving event_category /
    importance / sentiment_processed_at NULL and the row in the
    schedulers' selection sets forever (re-burned every cache expiry).
    """
    from app.services.news._model_loader import NewsArticle

    a = _news_article(db_session, url="https://example.com/macro1", key="m1")
    pipe = _make_pipeline(
        db_session, fake_redis, responses={"entity": _NO_SYMBOL_ENTITY}
    )
    res = asyncio.run(
        pipe.process_article(
            {
                "id": a.id,
                "url": a.url,
                "title": a.title,
                "body": a.body,
                "published_at": a.published_at,
            }
        )
    )
    assert res.success is True
    assert res.symbols == []

    db_session.expire_all()
    row = db_session.get(NewsArticle, a.id)
    assert row.event_category == "central_bank"
    assert row.importance == 3
    assert row.sentiment_processed_at is not None
    # No scores → score/label left untouched (NULL), not fabricated.
    assert row.sentiment_score is None
    assert row.sentiment_label is None


def test_cache_hit_heals_unstamped_row(db_session, fake_redis):
    """A row cached by the old buggy writeback heals on cache hit —
    no new LLM calls, just the stamp."""
    from app.services.news._model_loader import NewsArticle

    a = _news_article(db_session, url="https://example.com/macro2", key="m2")
    pipe = _make_pipeline(
        db_session, fake_redis, responses={"entity": _NO_SYMBOL_ENTITY}
    )
    art = {
        "id": a.id,
        "url": a.url,
        "title": a.title,
        "body": a.body,
        "published_at": a.published_at,
    }
    asyncio.run(pipe.process_article(art))
    calls_after_first = len(pipe.llm.provider.calls)

    # Simulate the pre-fix state: cached, but the DB stamp was lost.
    db_session.query(NewsArticle).filter(NewsArticle.id == a.id).update(
        {
            "event_category": None,
            "importance": None,
            "sentiment_processed_at": None,
        },
        synchronize_session=False,
    )
    db_session.commit()

    res2 = asyncio.run(pipe.process_article(art))
    assert res2.cache_hit is True
    assert len(pipe.llm.provider.calls) == calls_after_first  # zero re-burn

    db_session.expire_all()
    row = db_session.get(NewsArticle, a.id)
    assert row.event_category == "central_bank"
    assert row.importance == 3
    assert row.sentiment_processed_at is not None


def test_oversize_body_is_deferred_without_rating_its_lede(db_session, fake_redis):
    """A risk disclosure at the end must never silently disappear."""
    from app.services.news.sentiment.sentiment_pipeline import (
        _PROMPT_BODY_MAX_CHARS,
    )

    tail_marker = "TAIL_MARKER_NEVER_SENT"
    long_body = ("Opening paragraph with the actual news. " * 100) + tail_marker
    assert len(long_body) > _PROMPT_BODY_MAX_CHARS

    pipe = _make_pipeline(db_session, fake_redis)
    res = asyncio.run(
        pipe.process_article(
            {
                "url": "https://example.com/long-body",
                "title": "AAPL beats Q3",
                "body": long_body,
                "published_at": datetime(2026, 10, 1, 10, 0),
            }
        )
    )
    assert not res.success
    assert not pipe.llm.provider.calls


def test_invalid_symbol_scores_keep_triage_without_fabricating_neutral(db_session, fake_redis):
    from app.models.etf import ETFInfo
    from app.models.research import SentimentData

    db_session.add(ETFInfo(code="AAPL.US", name="Apple Inc"))
    article = _article()
    row = _news_article(db_session, url=article["url"], key="missing-score")
    article["id"] = row.id
    payloads = [{"symbol": "AAPL", "label": "neutral"}]
    for value in (None, "", "bad", True, False, "NaN", "Infinity", 1.01, -1.01, [], {}):
        payloads.append({"symbol": "AAPL", "score": value})
    pipe = _make_pipeline(db_session, fake_redis, responses={"sentiment": json.dumps(payloads)})
    result = asyncio.run(pipe.process_article(article))
    assert result.success and result.symbols == ["AAPL"]
    assert result.sentiment == []
    db_session.refresh(row)
    assert row.importance == 5 and row.sentiment_processed_at is not None
    assert row.sentiment_score is None and row.sentiment_label is None
    assert db_session.query(SentimentData).count() == 0
    cached = pipe.cache.get_article(_rating_key(article))
    cached["sentiment"] = payloads
    pipe.cache.set_article(_rating_key(article), cached)
    replay = asyncio.run(pipe.process_article(article))
    assert replay.cache_hit and replay.sentiment == []
    db_session.refresh(row)
    assert row.sentiment_score is None and row.sentiment_label is None


def test_real_zero_is_valid_and_bad_siblings_do_not_dilute_scores(db_session, fake_redis):
    from app.models.etf import ETFInfo
    from app.models.research import SentimentData

    db_session.add(ETFInfo(code="AAPL.US", name="Apple Inc"))
    for index, (score, label) in enumerate([(0, "neutral"), ("0.24", "positive"), (-1, "negative")]):
        article = _article()
        article["url"] += str(index)
        row = _news_article(db_session, url=article["url"], key=f"valid-{index}")
        article["id"] = row.id
        payloads = [{"symbol": "AAPL"}, {"symbol": "AAPL", "score": score, "label": label}]
        pipe = _make_pipeline(db_session, fake_redis, responses={"sentiment": json.dumps(payloads)})
        result = asyncio.run(pipe.process_article(article))
        assert result.success and len(result.sentiment) == 1
        db_session.refresh(row)
        assert row.sentiment_score == round(float(score) * 100) and row.sentiment_label == label
        stored = db_session.query(SentimentData).filter_by(url=article["url"]).one()
        assert stored.ingested_at == row.sentiment_processed_at
        assert float(stored.sentiment_score) == float(score)
        assert stored.confidence is None


def test_rating_error_identifies_phase_without_payload(db_session, fake_redis, monkeypatch, caplog):
    from app.services.llm import trial

    pipe = _make_pipeline(db_session, fake_redis)

    def paused(**kwargs):
        raise trial.TrialPaused("unavailable")

    monkeypatch.setattr(pipe.llm.provider, "complete", paused)
    item = _article()
    item["body"] = "private_fixture_marker"
    result = asyncio.run(pipe.process_article(item))
    assert not result.success
    assert "stage=entity failed cap=600 cause=TrialPaused" in caplog.text
    assert "private_fixture_marker" not in caplog.text


def test_changed_news_receipt_blocks_old_rating_and_cache(db_session, fake_redis):
    from app.services.news.acceptance import stamp

    item = _article()
    row = _news_article(db_session, url=item["url"], key="revised")
    item["id"] = row.id
    pipe = _make_pipeline(db_session, fake_redis, responses={"entity": _NO_SYMBOL_ENTITY})
    fake_old = {"importance": 5, "entity": {"event_category": "old"}}
    pipe.cache.set_article(item["url"], fake_old)
    result = asyncio.run(pipe.process_article(item))
    assert result.success and not result.cache_hit and result.importance == 3
    assert row.engagement["rating_input_sha256"] == row.engagement["reading_check"]["sha256"]
    row.sentiment_score, row.sentiment_label, row.sentiment_drivers = 80, "positive", ["old"]
    row.full_content = row.body = row.body + " The guidance was withdrawn."
    stamp(row, "ingest")
    db_session.commit()
    calls = len(pipe.llm.provider.calls)
    assert not asyncio.run(pipe.process_article(item)).success
    assert len(pipe.llm.provider.calls) == calls
    item["body"] = row.body
    updated = asyncio.run(pipe.process_article(item))
    assert updated.success and not updated.cache_hit
    assert len(pipe.llm.provider.calls) == calls + 1
    assert row.sentiment_score is None and row.sentiment_label is None
    assert row.sentiment_drivers is None


def test_rating_rechecks_news_before_writing_scores(db_session, fake_redis, monkeypatch):
    from app.models.etf import ETFInfo
    from app.models.research import SentimentData

    db_session.add(ETFInfo(code="AAPL.US", name="Apple Inc"))
    item = _article()
    row = _news_article(db_session, url=item["url"], key="race")
    item["id"] = row.id
    pipe = _make_pipeline(db_session, fake_redis)
    persist = pipe._persist

    def replace_source(article, result):
        row.full_content = "New version"
        db_session.commit()
        persist(article, result)

    monkeypatch.setattr(pipe, "_persist", replace_source)
    assert not asyncio.run(pipe.process_article(item)).success
    assert not row.importance and "rating_input_sha256" not in row.engagement
    assert not db_session.query(SentimentData).count()
    assert not pipe.cache.get_article(_rating_key(item))


def test_subscription_reads_final_caveat_or_defers(db_session, fake_redis, monkeypatch):
    from app.services.llm import trial

    monkeypatch.setattr(trial, "workflows", lambda: True)
    item = _article()
    marker = "THE FORECAST WAS CANCELLED."
    item["body"] = "Market commentary. " * 150 + marker
    pipe = _make_pipeline(db_session, fake_redis)
    assert asyncio.run(pipe.process_article(item)).success
    assert all(marker in call["prompt"] for call in pipe.llm.provider.calls)
    calls = len(pipe.llm.provider.calls)
    item["body"] *= 2
    assert not asyncio.run(pipe.process_article(item)).success
    assert len(pipe.llm.provider.calls) == calls
