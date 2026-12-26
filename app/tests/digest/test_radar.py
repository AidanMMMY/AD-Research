from datetime import UTC, date, datetime, timedelta

from app.models.digest import OpportunityEdition
from app.services.digest import radar
from app.services.news._model_loader import NewsArticle

NOW = datetime(2026, 12, 26, 16, 0, tzinfo=UTC)
START = NOW.replace(tzinfo=None) - timedelta(days=7)
CUTOFF = date(2026, 12, 27)


def _add(db, idx, title, *, published=START, fetched=None, source="zhm_thesun", **kwargs):
    row = NewsArticle(
        id=idx,
        source=source,
        source_id=str(idx),
        title=title,
        url=f"https://example.org/{idx}",
        url_hash=str(idx),
        published_at=published,
        fetched_at=fetched or published,
        language="en",
        **kwargs,
    )
    db.add(row)
    db.flush()
    return row


def test_freezes_only_available_sources_and_distinguishes_previous_week(db_session):
    db = db_session
    assert radar.latest_cutoff(NOW - timedelta(seconds=1)) == CUTOFF - radar.WEEK
    assert radar.publish_edition(db, NOW)["skip_reason"] == "no_source_data"
    row = _add(db, 1, "BYD invests in local assembly in Malaysia")
    _add(db, 2, row.title.upper())
    _add(db, 3, "GWM Malaysia opens 3S Centre", fetched=START + radar.WEEK)
    _add(db, 4, "BYD assembly plant in Thailand", published=START + radar.WEEK)
    _add(db, 5, "BYD assembly line in India", duplicate_of=1)
    _add(db, 6, "Other", title_zh="比亚迪欧洲交付")
    _add(
        db,
        7,
        "Durian exports hit record $4.3B, with most going to China",
        source="asen_vnexpress_biz",
    )
    db.commit()
    assert radar.publish_edition(db, NOW)["written"] == 1
    first = db.get(OpportunityEdition, ("week", CUTOFF)).payload
    assert first["matches"] == 2 and first["scanned"] == 4
    assert first["topics"][0]["evidence"][0]["note"]["label"].startswith("VnExpress")
    assert first["topics"][1]["subject"] == "比亚迪"
    row.title = "revised"
    db.commit()
    assert radar.publish_edition(db, NOW)["skip_reason"] == "already_published"
    assert db.get(OpportunityEdition, ("week", CUTOFF)).payload == first
    _add(db, 8, "BYD factory in Malaysia", published=START + radar.WEEK)
    assert radar.publish_edition(db, NOW + radar.WEEK)["written"] == 1
    next_week = db.get(OpportunityEdition, ("week", CUTOFF + radar.WEEK)).payload
    assert next_week["previous"] and next_week["matches"] == 2
    assert sum(t["repeated"] for t in next_week["topics"]) == 1


def test_no_ticker_inference_or_cross_company_confusion():
    assert not radar._lead("x", "XBYD launch in Thailand")
    assert not radar._lead("x", "BYD and Chery factory in India")
    assert not radar._lead("x", "比亚迪泰国投资盘点")
    assert not radar._lead("x", "BYD assembly in India and Malaysia")
    assert radar._lead("x", "比亚迪印度商用车累计交付超5000台") == ("比亚迪", "印度", "交付与订单")
    assert radar._lead("x", "Investasi BYD di Indonesia") == ("比亚迪", "印尼", "本地制造")


def test_zero_matches_and_truncation(db_session, monkeypatch):
    _add(db_session, 1, "An unrelated headline")
    _add(db_session, 2, "Nothing")
    monkeypatch.setattr(radar, "SCAN_LIMIT", 1)
    result = radar.publish_edition(db_session, NOW)
    assert result["failed"] == ["scan_cap"]
    edition = db_session.get(OpportunityEdition, ("week", CUTOFF)).payload
    assert edition["scanned"] == 1 and not edition["topics"] and edition["truncated"]


def test_periods_and_observability(db_session):
    from app.services.news.world_feeds import LINK_ONLY_SOURCES

    assert radar.window_start(date(2027, 1, 1), "quarter") == date(2026, 10, 1)
    assert not radar._lead("x", "财讯：小米；京东收购欧洲千家门店")
    _add(db_session, 1, "BYD launches in India", published=datetime(2026, 8, 1))
    _add(db_session, 2, "BYD launches in India again", published=datetime(2026, 9, 1))
    _add(
        db_session,
        3,
        "GWM factory in India",
        published=datetime(2026, 9, 5),
        source=next(iter(LINK_ONLY_SOURCES)),
    )
    payload = radar._snapshot(db_session, date(2026, 10, 1), "quarter")
    assert payload["topics"][0]["trend"] == [0, 1, 1]
    assert payload["topics"][0]["symbol"] == "002594.SZ"
    assert payload["topics"][0]["filing"] is None
    assert payload["sources"][0]["last"] is None and payload["matches"] == 2
    assert radar._snapshot(db_session, date(2026, 9, 1), "month")["matches"] == 1
