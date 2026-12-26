from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.api.v1.news import replay_headlines
from app.models.cninfo_report import CninfoReport
from app.models.etf import ETFInfo
from app.services import filing_peers
from app.services.filing_period import period_year, year_expression
from app.services.news._model_loader import NewsArticle
from app.services.venues import venue, venue_filter


def test_venue_filter_and_display_agree(db_session):
    apple = ETFInfo(
        code="AAPL.US", name="Apple Inc.", market="US", instrument_type="STOCK", exchange="NYSE"
    )
    unknown = ETFInfo(
        code="UNVERIFIED.US", name="Unknown", market="US", instrument_type="STOCK", exchange="NYSE"
    )
    db_session.add_all([apple, unknown])
    db_session.flush()
    assert venue(apple) == ("NASDAQ", "2026-12-24")
    assert venue(unknown) == (None, None)
    assert db_session.scalars(select(ETFInfo).where(venue_filter("NASDAQ"))).all() == [apple]
    assert not db_session.scalars(select(ETFInfo).where(venue_filter("NYSE"))).all()
    apple.name = "Another issuer"
    assert venue(apple) == (None, None)
    assert not db_session.scalars(select(ETFInfo).where(venue_filter("NASDAQ"))).all()


def test_fiscal_labels_and_sqlite_agree(db_session):
    assert period_year("2026 年半年度报告", "semi", 2025) == 2026
    assert period_year("2026年第一季度报告", "q1", 2025) == 2026
    assert period_year("2026年第三季度报告（修订版）", "q3", 2025) == 2026
    assert period_year("关于2025年和2026年第三季度报告", "q3", 2024) == 2024
    assert period_year("2026年三季度报告", "annual", 2025) == 2025
    assert (
        db_session.scalars(select(year_expression(db_session)).select_from(CninfoReport)).all()
        == []
    )


def test_replay_never_includes_late_or_enriched_data(db_session):
    when = datetime(2026, 12, 1, tzinfo=UTC)
    for i in range(2):
        db_session.add(
            NewsArticle(
                id=i + 1,
                source="source",
                source_id=str(i),
                url_hash=str(i),
                url="https://example.org",
                title="evidence",
                title_zh="未来译文",
                importance=5,
                published_at=when.replace(tzinfo=None) - timedelta(minutes=10),
                fetched_at=when.replace(tzinfo=None) + timedelta(minutes=i - 1),
            )
        )
    db_session.flush()
    items = replay_headlines(when, None, None, db_session)["items"]
    assert [i["id"] for i in items] == [1]
    assert "importance" not in items[0] and "title_zh" not in items[0]


def test_auto_units_and_isolation(db_session):
    byd, gwm = filing_peers.AUTO
    assert Decimal(byd["cells"]["sales"]["current"]) * byd["unit_multiplier"] == 803964958000
    assert gwm["unit_multiplier"] == 1 and gwm["cells"]["operating"]["page"] == 148
    assert len(filing_peers.peer_snapshot(db_session)["companies"]) == 3
    assert all(
        "cells" not in c for c in filing_peers.peer_snapshot(db_session, "auto")["companies"]
    )
