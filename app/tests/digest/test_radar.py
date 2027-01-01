from datetime import UTC, date, datetime, timedelta

from app.models.digest import OpportunityEdition
from app.services.digest import radar
from app.services.news._model_loader import NewsArticle
from app.tests.news.evidence_sample import checked_story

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
    db.add(checked_story(row))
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


def test_overview_tracks_only_its_own_subjects_without_dropping_other_checks(
    db_session, monkeypatch
):
    from app.services.digest import review

    _add(db_session, 10, "BYD assembly in Malaysia")
    _add(db_session, 11, "GWM Malaysia opens a showroom")
    _add(db_session, 12, "BYD receives a patent in Malaysia")
    _add(db_session, 13, "BYD announces deliveries in India")
    monkeypatch.setattr(radar, "annotation", lambda *_: {"basis": "原始资料", "text": "待核"})
    item = radar._snapshot(db_session, CUTOFF)
    assert item["focus"] == "马来西亚"
    assert set(item["overview_keys"]) == {"比亚迪/马来西亚/本地制造", "长城汽车/马来西亚/渠道建设"}
    calls = []

    def capture(rows, *, indexed):
        calls.append(rows)
        return {"status": "held"}

    monkeypatch.setattr(review, "verify", capture)
    assert review.review_radar(item)["status"] == "held"
    (rows,) = calls
    assert [r[0] for r in rows] == ["T1", "T2", "T3", "T4", "OVERVIEW"]
    assert "patent" in str(rows[:-1]) and "India" in str(rows[:-1])
    overview = rows[-1][1]
    assert "assembly" in overview and "showroom" in overview
    assert "patent" not in overview and "India" not in overview
    for bad in ([], 13, [None], ["unmatched"], [item["overview_keys"][0]] * 2):
        assert review.review_radar({**item, "overview_keys": bad}) == {
            "status": "pending",
            "stage": "prepare",
            "reason": "overview_scope",
        }
    assert len(calls) == 1


def test_single_and_regional_overview_membership(db_session):
    _add(db_session, 1, "BYD assembly in Malaysia")
    _add(db_session, 2, "BYD opens a showroom in Malaysia")
    single = radar._snapshot(db_session, CUTOFF)
    assert single["overview_keys"] == [single["topics"][0]["key"]]
    _add(db_session, 3, "GWM Malaysia opens a showroom")
    _add(db_session, 4, "BYD factory in Thailand")
    regional = radar._snapshot(db_session, CUTOFF)
    assert len(regional["topics"]) == 4
    assert len(regional["overview_keys"]) == 3
    assert all("/马来西亚/" in key for key in regional["overview_keys"])


def test_empty_failure_list_does_not_mask_review_hold_or_error():
    from app.core.etl_log_helper import _resolve_status

    logged = {"written": 1, "failed": [], "partial_reason": "review_held"}
    assert _resolve_status(logged) == "partial"
    assert _resolve_status({**logged, "error": "failed"}) == "failed"
    assert _resolve_status({**logged, "failed": ["__job__"]}) == "failed"
    assert _resolve_status({**logged, "skipped": True}) == "skipped"
    assert _resolve_status({"failed": []}) == "success"
    assert _resolve_status({"failed": ["scan_cap"]}) == "partial"


def test_passed_review_with_missing_days_is_not_an_unqualified_success(db_session, monkeypatch):
    from app.core.etl_log_helper import _resolve_status
    from app.services.digest import delivery, review

    _add(db_session, 1, "BYD assembly in Malaysia")
    monkeypatch.setattr(review, "verify", lambda _, *, indexed: {"status": "passed"})
    monkeypatch.setattr(delivery, "enqueue", lambda *_: (_ for _ in ()).throw(AssertionError()))
    result = radar.publish_edition(db_session, NOW)
    assert result["written"] == 1 and result["partial_reason"] == "coverage_gaps"
    assert _resolve_status(result) == "partial"


def test_audit_reports_effective_version_without_replaying_or_emitting_content(db_session):
    from app.models.digest import ReportDelivery
    from scripts.audit_opportunity_radar import audit, review_counts

    check = {"status": "pass", "quote": "private", "finding": "private", "reason": "private"}
    checks = [{**check, "key": k} for k in ("T1", "P2", "OVERVIEW")]
    review = {"status": "passed", "total": 3, "models": ["alpha", "beta"], "checks": checks}
    payload = {
        "topics": [{"key": "private"}],
        "lookback": [{"new": []}, {"new": ["private"]}],
        "days": 7,
        "calendar_days": 7,
        "summary": "private",
        "review": review,
    }
    assert review_counts(payload)["review_pass_confirmed"]
    for diff in (
        {"checks": checks[:2]},
        {"checks": [checks[0], checks[0], checks[2]]},
        {"models": ["alpha", " Alpha "]},
        {"checks": [checks[0], checks[1], {**checks[2], "status": "unknown"}]},
    ):
        assert not review_counts({**payload, "review": {**review, **diff}})["review_pass_confirmed"]
    for name, state in (("week", "held"), ("week_v2", "pending")):
        data = {**payload, "review": {**review, "status": state}}
        db_session.add(OpportunityEdition(period=name, cutoff=CUTOFF, payload=data))
    db_session.add(
        ReportDelivery(
            period="week", cutoff=CUTOFF, uid=7, address_hash="private", status="accepted"
        )
    )
    db_session.flush()
    out = audit(db_session, "week", CUTOFF)
    assert out["week"]["selected"] and not out["week_v2"]["selected"]
    assert out["delivery"] == {"accepted": 1}
    assert "private" not in str(out)
    assert "week" not in audit(db_session, "week", CUTOFF - radar.WEEK)


def test_indexed_radar_keeps_exact_sources_and_never_replays_pending(db_session, monkeypatch):
    from app.services.digest import delivery, review

    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("RADAR_INDEXED_EVIDENCE", "1")
    monkeypatch.setenv("REPORT_KIMI_ENABLED", "0")
    monkeypatch.setattr(delivery, "enqueue", lambda *_: (_ for _ in ()).throw(AssertionError()))
    _add(db_session, 1, 'BYD assembly in Malaysia "pilot"')
    calls = []

    def call(kind, system, data, models):
        calls.append(kind)
        assert set(data) == {"T1", "OVERVIEW"}
        assert data["T1"].startswith("[1] ") and data["OVERVIEW"].startswith("[2] ")
        # Identical headline text does not grant permission to borrow another item's ID.
        return {key: {"source": 1, "finding": "试点计划尚未落地"} for key in data}

    monkeypatch.setattr(review, "_call", call)
    result = radar.publish_edition(db_session, NOW)
    assert result["partial_reason"] == "review_pending"
    saved = db_session.get(OpportunityEdition, ("week", CUTOFF)).payload
    verdict = saved["review"]
    assert verdict["evidence_format"] == "source_span_v1"
    assert verdict["stage"] == "evidence" and verdict["failed_batch"] == 1
    assert verdict["reason"] == "quote" and verdict["completed"] == 0
    assert radar.publish_edition(db_session, NOW) == {
        "skipped": True, "skip_reason": "review_pending", "written": 0
    }
    assert calls == ["report_evidence"]


def test_thirteen_radar_items_keep_final_overview_separate_and_honor_veto(monkeypatch):
    from app.services.digest import review

    monkeypatch.setenv("REPORT_DUAL_REVIEW", "1")
    monkeypatch.setenv("RADAR_INDEXED_EVIDENCE", "1")
    monkeypatch.setenv("REPORT_KIMI_ENABLED", "0")
    payload = {
        "days": 30, "calendar_days": 30, "truncated": False, "archive": True,
        "topics": [
            {
                "key": f"主题{i}", "question": "有订单吗", "risk": "仅为意向",
                "evidence": [{"source": "press", "published": "2026-11-26",
                              "title": f'公司{i} 发布 "合作意向"'}],
            }
            for i in range(12)
        ],
        "overview_keys": ["主题0"], "headline": "公司0签订订单", "summary": "拟合作",
    }
    calls = []

    def call(kind, system, data, models):
        calls.append(kind)
        if kind == "report_evidence":
            return {
                key: {"source": i, "finding": "目前仅有合作意向"}
                for i, key in enumerate(data, 1)
            }
        for key, item in data.items():
            assert item["独立核对"]["quote"] == item["原料"]
            if key == "OVERVIEW":
                assert item["原料"] == '2026-11-26 公司0 发布 "合作意向"'
        return {
            key: {"status": "conflict" if key == "OVERVIEW" else "pass", "reason": "仅有合作意向"}
            for key in data
        }

    monkeypatch.setattr(review, "_call", call)
    value = review.review_radar(payload)
    assert calls == ["report_evidence", "report_review"] * 4
    assert value["status"] == "held" and len(value["checks"]) == 13
    assert value["checks"][-1]["status"] == "conflict" and "third" not in value
