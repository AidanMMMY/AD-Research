"""Offline arithmetic, edition and layout counterexamples. No service or database calls."""

import base64
import hashlib
import json
from dataclasses import replace

import pytest

from app.services import atlas_depth_cash as parser
from scripts import audit_atlas_cash_pages as audit


def test_real_transcriptions_match_frozen_net_and_reconcile_to_cents():
    result = audit.audit()
    assert not result["publication_allowed"] and not result["pdf_reopened"]
    assert not result["snapshot_and_image_hashes_checked"]
    assert sum(r["populated_component_cells"] for r in result["reviews"]) == 42
    water, jin, kou = result["reviews"]
    assert water["current_minus_prior"]["net"] == "-1367927818.94"
    assert water["current_minus_prior"]["purchases"] == "254495842.51"
    assert jin["current_minus_prior"]["customer_loans_net_increase"] == "1022655.86"
    assert (kou["sales_receipts_page"], kou["remaining_lines_page"]) == (80, 81)
    assert kou["current_minus_prior"]["tax_paid"] == "-416691932.61"


def test_negative_cash_outflow_component_is_signed_and_blank_cells_are_omitted():
    _, jin, kou = audit.REVIEWS
    assert "tax_refunds" not in kou.inflows
    wrong = jin.outflows | {"customer_loans_net_increase": ("1566664.36", "-2589320.22")}
    with pytest.raises(ValueError, match="component_sum"):
        audit.reconcile(replace(jin, outflows=wrong))
    with pytest.raises(ValueError, match="net"):
        audit.reconcile(replace(jin, net=jin.net[::-1]))
    with pytest.raises(ValueError, match="precision"):
        audit.reconcile(replace(jin, paid=("10515153468.16", "9685246632.1")))


def test_footnote_digits_cannot_inflate_both_sides_even_when_net_still_matches():
    review = audit.REVIEWS[0]
    header = "合并现金流量表 2025年1—12月 单位：元 币种：人民币 项目 附注 2025年度 2024年度 一、经营活动产生的现金流量："
    body = (
        "经营活动现金流入小计 3,319,300,129.02 5,456,651,989.65 "
        "经营活动现金流出小计 3,943,609,155.75 4,713,033,197.44 "
        "经营活动产生的现金流量净额 -624,309,026.73 743,618,792.21 二、投资活动"
    )
    pages = [""] * (review.header - 1)
    correct = parser.cash([*pages, header + body], 2025, "annual")
    audit.reconcile(review, correct)
    # The same note added to both subtotals leaves the net unchanged.
    with pytest.raises(ValueError, match="cash_columns_incoming"):
        parser.cash([*pages, header + body.replace("小计 ", "小计 1 ")], 2025, "annual")
    inflated = {
        **correct,
        "incoming": ["13,319,300,129.02", correct["incoming"][1]],
        "paid": ["13,943,609,155.75", correct["paid"][1]],
    }
    assert parser.reconcile(inflated) == parser.reconcile(correct)
    with pytest.raises(ValueError, match="transcription"):
        audit.reconcile(review, inflated)


@pytest.fixture
def water():
    r = audit.REVIEWS[0]
    peer = json.loads((audit.DATA / "filing_peers.json").read_text())[0]
    atlas = json.loads((audit.DATA / "atlas_verified.json").read_text())[r.code]
    company = peer | {
        "report_id": r.report_id,
        "title": r.title,
        "source": "cninfo",
        "url": f"https://static.cninfo.com.cn/finalpage/{r.date}/{r.announcement}.PDF",
    }
    return r, peer, atlas, audit.SCOPE | {"companies": [company]}


@pytest.mark.parametrize(
    "key,value",
    [
        ("unit", "千元"),
        ("currency", "USD"),
        ("scope", "母公司"),
        ("year", 2024),
        ("as_of", "2026-01-01T00:00:00+08:00"),
    ],
)
def test_snapshot_requires_same_scope_and_cutoff(water, key, value):
    r, peer, atlas, snapshot = water
    audit.verify_identity(*water)
    with pytest.raises(ValueError, match="scope"):
        audit.verify_identity(r, peer, atlas, snapshot | {key: value})


@pytest.mark.parametrize(
    "key,value",
    [
        ("source", "eastmoney"),
        ("report_id", 8),
        ("title", "更正水井坊2025年年度报告"),
        ("date", "2026-04-29"),
        ("announcement", "1225259501"),
        ("sha256", "1" * 64),
        ("url", "https://example.invalid/document"),
        ("pages", 81),
    ],
)
def test_rejects_another_or_conflicting_edition(water, key, value):
    snapshot = water[-1]
    snapshot["companies"][0][key] = value
    with pytest.raises(ValueError, match="snapshot_edition"):
        audit.verify_identity(*water)


def test_same_day_duplicate_and_wrong_page_are_not_evidence(water):
    snapshot = water[-1]
    snapshot["companies"] *= 2
    with pytest.raises(ValueError, match="ambiguous_version"):
        audit.verify_identity(*water)
    snapshot["companies"].pop()
    snapshot["companies"][0]["cells"]["operating"]["header"] = 81
    with pytest.raises(ValueError, match="cell"):
        audit.verify_identity(*water)


def test_snapshot_checks_each_physical_page_once(monkeypatch):
    sample = audit.REVIEWS[2]
    hashes = tuple(hashlib.sha256(v).hexdigest() for v in (b"header", b"table"))
    monkeypatch.setattr(audit, "REVIEWS", (replace(sample, page_images=hashes),))
    first = b"603589 80 " + base64.b64encode(b"header")
    second = b"603589 81 " + base64.b64encode(b"table")
    raw = b"SNAP {}\n" + first + b"\n" + second
    assert audit.read_snapshot(raw) == {}
    for damaged in (
        raw.replace(b"80", b"81"),
        raw + b"\n" + first,
        raw.split(second)[0],
        raw.replace(b"{}", b'{"year":2024,"year":2025}'),
        b"0" * (audit.MAX_SNAPSHOT + 1),
    ):
        with pytest.raises(ValueError):
            audit.read_snapshot(damaged)


def test_amount_tokens_must_survive_raw_page_boundaries():
    header = "合并现金流量表 2025年1—12月 单位：元 币种：人民币 项目 附注 2025年度 2024年度 一、经营活动产生的现金流量："
    incoming = "经营活动现金流入小计\n14,567.21\n21,345.70\n"
    paid = "经营活动现金流出小计\n18,778.22\n20,345.70\n"
    net = "经营活动产生的现金流量净额\n-4,211.01\n1,000.00\n二、投资活动"
    assert parser.cash([header + incoming, paid + net], 2025, "annual")["end"] == 2
    for receipt in [
        incoming.replace("14,", "1\n4,"),
        incoming.replace(".21\n21", ".2121"),
        incoming.replace("小计\n", "小计"),
    ]:
        with pytest.raises(ValueError, match="cash_columns_incoming"):
            parser.cash([header + receipt, paid + net], 2025, "annual")
    with pytest.raises(ValueError, match="cash_columns_paid"):
        parser.cash([header + incoming, paid.replace("18,", "1 8,") + net], 2025, "annual")
    with pytest.raises(ValueError, match="cash_columns_net"):
        parser.cash([header + incoming, paid + net.replace("-4,", "- 4,")], 2025, "annual")
