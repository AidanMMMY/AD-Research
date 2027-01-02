from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from app.api.v1.news import _article_to_dict
from app.services.agent_forum import material
from app.services.news import acceptance
from app.services.news._model_loader import NewsArticle
from app.services.news.content_fetcher import ContentFetcher
from app.services.news.crawler.types import RawArticle
from app.services.news.normalizer import NewsNormalizer
from app.services.news.sentiment.scheduler_sentiment import _rating_text
from app.services.news.summary_service import _pick_source
from app.services.news.translation_service import translation_source

SHELL = "注：本产品为内容资讯产品，并非投资建议。\n声明：\n" + "\n".join(
    f"{x}、财联社VIP专栏产品仅用于展示。" + "仅限订阅者使用。" * 9 for x in (1, 2, 3)
)
STAMP = datetime(2026, 12, 24, 14, tzinfo=UTC)
TITLE = "机器人、减速器、商业航天和飞机"
TEXT = "\n".join(
    f"第{i}次发射记录中，运营商列出在轨卫星数量和付费用户增长，尚未披露每颗卫星的服务费用。"
    for i in range(19)
)


def fixture_row(source, key, body, url):
    return NewsArticle(
        id=key,
        source_id=str(key),
        url_hash=str(key),
        title=TITLE,
        source=source,
        url=url,
        body=body,
        full_content=body,
        published_at=STAMP,
    )


def test_synthetic_notice_and_native_short_flash(db_session):
    def ingest(i, text):
        raw = RawArticle(
            source="cls",
            source_id=str(i),
            url=f"https://www.cls.cn/detail/{i}",
            title=TITLE,
            body=text,
            body_html=None,
            author=None,
            published_at=STAMP,
            language="zh",
            market="cn_a",
        )
        return NewsNormalizer(db_session).normalize(raw)

    one = ingest(1, SHELL)
    two = ingest(2, "当地气象台今天发布大风预警，部分航班延误。")
    db_session.commit()
    assert one.full_content is None and one.body == SHELL
    assert one.engagement["reading_check"]["result"] == "notice_only"
    assert two.engagement["reading_check"]["result"] == "flash"
    assert not _article_to_dict(one)["body"] and not _rating_text(one)
    assert _pick_source(one) is None and translation_source(one) is None
    assert acceptance.invalid_text(TEXT + "\n" + SHELL) is None


def test_bad_web_candidate_keeps_receipt(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    row = fixture_row("cls", 91, None, "https://www.cls.cn/detail/91")
    db_session.add(row)
    db_session.commit()
    with (
        patch(
            "app.services.news.content_fetcher.ContentFetcher._fetch_html",
            return_value="<html></html>",
        ),
        patch("app.services.news.content_fetcher._extract_with_trafilatura", return_value=SHELL),
        patch("app.services.news.content_fetcher._clean_jina_body", return_value=SHELL),
        patch("app.services.news.content_fetcher.ContentFetcher._call_jina", return_value=""),
    ):
        assert not ContentFetcher(db_session).fetch(91).success
    db_session.refresh(row)
    assert row.engagement["reading_check"]["last_failure"] == "notice_only"
    assert row.full_content is None and row.fulltext_attempts == 1
    row.full_content = TEXT
    row.ai_cleanup_status = "cleaned"
    row.full_content_fetched_at = STAMP
    assert acceptance.classify(row) == "notice_only"
    # Simulate explicit operator clearance after checking the replacement body.
    meta = dict(row.engagement)
    assert meta.pop("reading_hold") == "notice_only"
    assert meta.pop("feed_only_reason") == "notice_only"
    row.engagement = meta
    acceptance.stamp(row, "fetch")
    assert row.engagement["reading_check"]["result"] == "page"
    assert row.engagement["reading_check"]["last_failure"] == "notice_only"


def test_space_refs_replay(db_session, monkeypatch):
    monkeypatch.setenv("FORUM_REQUIRE_BODY", "1")
    rows = [
        fixture_row("cls", 1, SHELL, "https://www.cls.cn/detail/1"),
        fixture_row("global_tmtpost", 2, TEXT, "https://www.tmtpost.com/2.html"),
        fixture_row(
            "huxiu",
            3,
            TEXT.replace("在轨卫星数量和付费用户", "融资"),
            "https://www.huxiu.com/article/3.html",
        ),
        fixture_row("ft", 4, None, "https://ft.com/a"),
        fixture_row("global_tmtpost", 5, TEXT, "https://tmtpost.com.fake.test/5"),
    ]
    assert not material.topical(
        {"category": "专题", "label": "航天与通信"},
        "国资设立卫星互联网产业基金，火箭发射要满足组网需求。",
    )
    assert acceptance.notice_quote("以下内容仅为资讯价值展示非对相关公司的推荐建议")
    assert acceptance.invalid_text("付费用户专享") == "access_notice"
    rows[0].full_content_fetched_at = STAMP
    rows[0].ai_cleanup_status = "cleaned"
    for row in rows:
        acceptance.stamp(row, "ingest")
    db_session.add_all(rows)
    db_session.commit()
    refs = [
        {"id": r.id, "source": r.source, "date": STAMP.isoformat(), "title": r.title} for r in rows
    ]
    src = {"label": "航天与通信", "category": "专题", "refs": refs}
    review = material.annotated(db_session, src, [{"id": 1, "sha256": "old"}])
    assert review["refs"][0]["quality"] == "vip_preview"
    assert review["refs"][0]["pinned"]
    assert review["refs"][1]["quality"] == "source_text", (
        acceptance.classify(rows[1]),
        material._matches(rows[1], refs[1]),
        len(TEXT),
    )
    assert review["refs"][2]["quality"] == "off_topic"
    assert _article_to_dict(rows[0])["full_content"] is None
    assert not _rating_text(rows[0])
    assert material.screened(db_session, {"topic": dict(src, refs=refs[:1])}) == {}
    topic = material.screened(db_session, {"topic": src})["topic"]
    assert [r["id"] for r in topic["refs"]] == [2]
    docs = material.documents(db_session, [topic])
    frozen = material.pin(topic, docs)
    assert material.current(topic, frozen, docs)
    assert not material.current(topic, frozen, {2: TEXT + "更新"})
    assert not material.current(src, frozen, docs)
    assert not material.current(topic, [], docs)
    assert len(refs) == 5


@pytest.mark.parametrize(
    "text", ["Subscribe to continue reading.", "登录后阅读", "声明：\n1、财联社VIP专栏产品内容提示"]
)
def test_walls(text):
    assert acceptance.invalid_text(text)


def test_syndication_is_one_source():
    src = {"refs": [{"id": 1, "source": "huxiu"}, {"id": 2, "source": "global_eastmoney_rss"}]}
    assert len(material.pin(src, {1: "财联社记者获悉" + TEXT, 2: TEXT + "文章来源：财联社"})) == 1


def test_paywall_precedes_extraction(db_session, monkeypatch):
    monkeypatch.setenv("NEWS_ORIGIN_PAUSE", "0")
    row = fixture_row("cls", 94, None, "https://www.cls.cn/detail/94")
    db_session.add(row)
    db_session.commit()
    html = "<html><article><p>预告</p>单篇付费 <b>￥</b>28 可解锁全文</article></html>"
    fetcher = ContentFetcher(db_session)
    with (
        patch.object(fetcher, "_fetch_html", return_value=html) as get,
        patch.object(fetcher, "_call_jina") as jina,
        patch.object(fetcher, "_extract_with_llm_tier") as llm,
    ):
        assert not fetcher.fetch(94).success
        assert not fetcher.fetch(94).success
        get.assert_called_once()
        jina.assert_not_called()
        llm.assert_not_called()
    check = row.engagement["reading_check"]
    assert check["signals"]["marker"] == "paid_wall" and "预告" not in str(check)
    assert not acceptance.page_signals(
        "<script>单篇付费￥28可解锁全文</script>新闻", "origin_html", 200
    ).get("marker")


def test_history_review_is_bounded_and_keeps_original(db_session):
    from sqlalchemy import select

    from app.services.news import reading_watch as watch

    watch.AgentForumTopic.__table__.create(db_session.get_bind(), checkfirst=True)
    bad = fixture_row("cls", 95, None, "https://www.cls.cn/detail/95")
    bad.full_content = SHELL
    bad.importance = 4
    bad.engagement = {"extra": {"cls_type": 20022}}
    wire = fixture_row("cls", 96, TEXT, "https://www.cls.cn/detail/96")
    wire.engagement = {"extra": {"cls_type": 20022}}
    old = fixture_row("old", 97, None, "https://example.org/97")
    db_session.add_all([bad, wire, old])
    db_session.commit()
    visible = select(NewsArticle.id).where(acceptance.admitted(NewsArticle))
    assert set(db_session.scalars(visible)) == {96, 97}
    first = watch.inspect_rows(db_session, {})
    db_session.commit()
    assert first["held"] == [95] and first["affected"][0]["rated"]
    assert (
        bad.full_content == SHELL
        and bad.importance == 4
        and bad.engagement["extra"]["cls_type"] == 20022
    )
    assert watch.inspect_rows(db_session, first)["held"] == []
    assert set(db_session.scalars(visible)) == {96, 97}


def test_diagnosis_no_raw_content(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock

    from app.services.llm import minimax_provider
    from app.services.news import reading_watch as watch

    assert watch.suggest({})["state"] == "no_review"
    monkeypatch.setattr(watch.trial, "workflows", lambda: True)
    monkeypatch.setattr(watch.trial, "uses_ark", lambda: False)
    monkeypatch.setattr(watch.trial, "scheduled", lambda kind: nullcontext(True))
    redis = Mock()
    redis.set.side_effect = [True, False]
    monkeypatch.setattr(watch.trial, "get_redis_client", lambda: redis)
    provider = Mock(is_available=True, model="MiniMax-M3.1-Flash")
    provider.complete.return_value = "parser"
    monkeypatch.setattr(minimax_provider, "MiniMaxProvider", lambda: provider)
    payload = {"not_sent_to_provider": [[1, 3500, 22]] * 3}
    assert watch.suggest(payload)["state"] == "suggested"
    assert watch.suggest(payload)["state"] == "already_attempted"
    assert "not_sent" not in str(provider.complete.call_args)
    provider.complete.assert_called_once()


def test_forum_late_headlines_and_conflict_beyond_lookup_cap(db_session, monkeypatch):
    monkeypatch.setenv("FORUM_REQUIRE_BODY", "1")
    row = fixture_row("global_tmtpost", 501, TEXT, "https://www.tmtpost.com/501.html")
    acceptance.stamp(row, "ingest")
    db_session.add(row)
    db_session.commit()
    ref = {"id": 501, "source": row.source, "date": STAMP.isoformat(), "title": TITLE}
    old = [
        {"category": "专题", "refs": [{"id": j + i} for j in range(5)]} for i in range(1, 401, 5)
    ]
    headline = {"category": "要闻", "refs": [ref]}
    opts = {str(i): src for i, src in enumerate(old)}
    opts["new"] = headline
    refs = material._fair_refs(opts.values())
    assert len(refs) == 256 and list(refs)[:3] == [1, 501, 6]
    assert material.screened(db_session, opts) == {"new": headline}
    opts["tail"] = {"category": "专题", "refs": [dict(ref, title="冲突")]}
    assert not material.screened(db_session, opts)


def test_watch_continues_at_cap_and_rechecks_deferred_without_promoting(db_session, monkeypatch):
    from app.services.news import reading_watch as watch

    watch.AgentForumTopic.__table__.create(db_session.get_bind(), checkfirst=True)
    monkeypatch.setattr(watch, "RECENT", 1)
    monkeypatch.setattr(watch, "BATCH", 4)
    monkeypatch.setattr(watch, "WRITE_LIMIT", 1)
    for i in range(1, 8):
        row = fixture_row(
            "cls", i, SHELL if i in (3, 4) else TEXT, f"https://www.cls.cn/detail/{i}"
        )
        db_session.add(row)
    db_session.commit()
    first = watch.inspect_rows(db_session, {"scanned": 5000, "before": 6})
    db_session.commit()
    assert first["scanned"] == 5004 and first["before"] == 2
    assert first["archive_counts"]["unverified"] == 2
    assert first["held"] == [3] and first["retry_holds"] == [4]
    second = watch.inspect_rows(db_session, first)
    db_session.commit()
    assert second["held"] == [4] and second["batch"] == 0 and not second["exhausted"]
    third = watch.inspect_rows(db_session, second)
    assert third["exhausted"] and third["scanned"] == 5005
    assert watch.inspect_rows(db_session, third)["batch"] == 0
    assert "reading_check" not in (db_session.get(NewsArticle, 5).engagement or {})
    assert len(third["quality"]["trend"]) == 3
    assert third["quality"]["trend"][0]["seen"] == 1


def test_source_quality_counts_current_cache_and_native_dispatch_separately():
    from app.services.news import reading_watch as watch

    rows = [
        fixture_row("global_tmtpost", i, TEXT, f"https://www.tmtpost.com/{i}.html")
        for i in range(1, 5)
    ]
    for row in rows:
        row.language = "en"
        row.translated_zh = "译文"
        row.translation_generated_at = STAMP
        acceptance.stamp(row, "ingest")
    rows[1].full_content_fetched_at = datetime(2027, 1, 1, tzinfo=UTC)
    rows[2].full_content += "changed"
    rows[3].duplicate_of = 1
    wire = fixture_row("cls", 7, None, "https://www.cls.cn/detail/7")
    wire.title = "财联社12月24日电，今日第一艘船舶下水。"
    wire.engagement = {"extra": {"cls_type": -1, "cls_payload": "title"}}
    acceptance.stamp(wire, "ingest")
    quality = watch._metrics([*rows, wire], {}, "now")
    assert quality["trend"][0] == {
        "at": "now",
        "seen": 4,
        "articles": 2,
        "leads": 1,
        "briefs": 1,
        "foreign": 2,
        "translated": 1,
    }
    assert not watch.source_backlog.snapshot([wire], {}, "now")["backlog"]
    for _ in range(10):
        quality = watch._metrics([wire], {"quality": quality}, "after")
    assert len(quality["trend"]) == 6
    assert quality["sources"][0]["prior"]["briefs"] == 1
    assert "prior" not in quality["sources"][0]["prior"]


def test_verified_publisher_flash_is_readable_without_research_admission(db_session):
    from sqlalchemy import select

    from app.api.v1.news import _page_items
    from app.services.news import reading_evidence, source_backlog
    from app.tests.news.test_publisher_sections import FLASH, JIEMIAN, article, fetch

    row = article("jiemian")
    fetch(db_session, row, JIEMIAN, FLASH)
    assert reading_evidence.reason(row) == "publisher_flash"
    assert _article_to_dict(row)["evidence_status"] == "flash"
    assert _page_items(db_session, [row], True)[0]["evidence_status"] == "flash"
    assert not source_backlog.snapshot([row], {}, "now")["backlog"]
    assert not db_session.scalar(
        select(NewsArticle.id).where(reading_evidence.eligible(NewsArticle))
    )
    row.full_content += "改动"
    assert _article_to_dict(row)["evidence_status"] == "lead_only"
