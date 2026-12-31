"""No queue, account, external PDF or Redis access. In-memory candidate and cache."""

import hashlib
import json
import subprocess
from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from redis.exceptions import RedisError

from app.models.cninfo_report import CninfoReport
from app.models.etf import ETFInfo
from app.services import atlas_depth as atlas
from app.services import atlas_depth_cash as parser
from app.services import atlas_depth_jobs as jobs

HEADER = "合并现金流量表 2025年1—12月 单位：元 币种：人民币 项目 附注 2025年度 2024年度 一、经营活动产生的现金流量："
IN = "经营活动现金流入小计 14,567.21 21,345.70 "
OUT = "经营活动现金流出小计 18,778.22 20,345.70 "
NET = "经营活动产生的现金流量净额 -4,211.01 1,000.00 二、投资活动"
SAMPLE = HEADER + IN + OUT + NET


@pytest.mark.parametrize(
    "body",
    [
        SAMPLE.replace("合并", "母公司"),
        SAMPLE.replace("元", "万元"),
        SAMPLE.replace("人民币", "美元"),
        SAMPLE.replace("12月", "6月"),
        SAMPLE.replace("2024年度", "2023年度"),
        SAMPLE.replace("2025年度 2024年度", "2024年度 2025年度"),
        SAMPLE.replace(IN, IN + IN),
        SAMPLE.replace(NET, "母公司现金流量表" + NET),
        SAMPLE.replace("-4,211.01", "4,211.01"),
        SAMPLE.replace("1,000.00", "1,000.01"),
        SAMPLE.replace(OUT, OUT + "合并利润表"),
        SAMPLE.replace(IN, IN + "二、投资活动"),
        SAMPLE.replace(IN, OUT).replace(OUT, IN),
        SAMPLE + SAMPLE,
    ],
)
def test_no_invented_cash_cells(body):
    with pytest.raises(ValueError):
        parser.cash([body], 2025, "annual")


def test_two_columns_allow_continuation_but_not_row_splice():
    cells = parser.cash(["cover", HEADER + IN + OUT, NET], 2025, "annual")
    assert cells["header"] == 2 and cells["end"] == 3 and cells["net"] == ["-4,211.01", "1,000.00"]
    with pytest.raises(ValueError, match="split_row"):
        parser.cash([HEADER + IN + OUT + NET[:19], NET[19:]], 2025, "annual")
    with pytest.raises(ValueError):
        parser.cash([HEADER + IN, OUT, NET], 2025, "annual")


def test_prefix_recovery_only_tracks_locators_and_hash():
    old = "x" * 200000
    summary = jobs.tail(old, [old + "abc", "end"])
    assert summary["first_page"] == 1 and summary["missing"] == 7
    assert summary["old_sha256"] == hashlib.sha256(old.encode()).hexdigest()
    assert len(json.dumps(summary)) < 400
    assert jobs.tail(old, [old])["status"] == "not_exact_cut"
    assert jobs.tail(old, ["y" + old])["status"] == "not_exact_cut"


class Cache:
    def __init__(self):
        self.data = {}
        self.ttls = {}

    def get(self, k):
        return self.data.get(k)

    def mget(self, keys):
        return [self.get(k) for k in keys]

    def set(self, k, v, *, ex, nx):
        assert nx
        if k in self.data:
            return False
        self.data[k] = v
        self.ttls[k] = ex
        return True


@pytest.fixture
def cache(monkeypatch):
    target = Cache()
    for module in (jobs, parser):
        monkeypatch.setattr(
            module, "get_settings", lambda: SimpleNamespace(cache_redis_url="isolated")
        )
        monkeypatch.setattr(module, "get_cache_redis_client", lambda: target)
    return target


@pytest.fixture
def example(tmp_path, monkeypatch, db_session):
    code = "688200.SH"
    pdf = tmp_path / "original.pdf"
    contents = b"%PDF-1.7\nexample\n%%EOF"
    pdf.write_bytes(contents)
    digest = hashlib.sha256(contents).hexdigest()
    monkeypatch.setattr(atlas, "_DEFAULT_PDF_DIR", tmp_path)
    monkeypatch.setitem(atlas._VERIFIED[code], "sha256", digest)
    sample = next(s for s in jobs.queue() if s["code"] == code)
    day = sample["date"]
    aid = sample["announcement"]
    db_session.add_all(
        [
            ETFInfo(code=code, name=sample["name"], instrument_type="STOCK"),
            CninfoReport(
                ts_code=code,
                stock_code=code[:6],
                announcement_id=aid,
                announcement_title="2025年年度报告",
                announcement_time=datetime.fromisoformat(day),
                adjunct_url=f"finalpage/{day}/{aid}.PDF",
                adjunct_type="annual",
                fiscal_year=2025,
                is_periodic=True,
                source="cninfo",
                file_path=str(pdf),
                extracted_text="retained",
            ),
        ]
    )
    db_session.flush()
    stats = {
        "sha256": digest,
        "page_engine": "fixture",
        "repaired": False,
        "no_text": [],
        "images": [],
        "sparse": [],
        "unreadable": [],
    }
    monkeypatch.setattr(jobs, "describe_pdf", lambda path: (stats, ["cover", SAMPLE]))
    monkeypatch.setattr(jobs, "SessionLocal", lambda: nullcontext(db_session))
    monkeypatch.setattr(jobs, "queue", lambda: [sample])
    monkeypatch.setattr(jobs, "_isolated", jobs.inspect)
    return sample, stats, pdf


def test_publish_once_then_live_fail_closed(db_session, example, cache):
    sample, _, pdf = example
    code = sample["code"]
    key = parser.key(sample)
    assert jobs.refresh()["written"] == 1 and cache.ttls[key] == 30 * 86400
    assert jobs.refresh()["skipped"]
    original, extra = atlas.depth(db_session, code)
    assert original["title"] == sample["title"]
    assert extra["basis"] == "verified" and extra["url"].endswith(".PDF#page=2")
    assert "-4,211.01" in extra["title"]
    record = json.loads(cache.data[key])
    for change in (
        {"original": "wrong"},
        {"code": "other"},
        {"report_id": -1},
        {"issues": ["risk"]},
        {"cells": record["cells"] | {"net": ["8,000.00", "1,000.00"]}},
    ):
        cache.data[key] = json.dumps(record | change)
        assert len(atlas.depth(db_session, code)) == 1
    cache.data[key] = json.dumps(record)
    db_session.add(
        CninfoReport(
            ts_code=code,
            stock_code=code[:6],
            announcement_id="11",
            announcement_title="关于2025年年报更正公告",
            announcement_time=datetime(2026, 5, 1),
            adjunct_type="other",
            adjunct_url="",
        )
    )
    db_session.flush()
    assert all(v["basis"] == "directory" for v in atlas.depth(db_session, code))
    with pytest.raises(ValueError, match="version_conflict"):
        jobs.inspect(sample)
    assert pdf.read_bytes() == b"%PDF-1.7\nexample\n%%EOF"
    assert (
        db_session.query(CninfoReport)
        .filter_by(announcement_id=sample["announcement"])
        .one()
        .extracted_text
        == "retained"
    )


@pytest.mark.parametrize("issue", ["no_text", "unreadable", "images", "sparse", "repaired"])
def test_held_receipts_have_no_cells(db_session, example, cache, issue):
    sample, stats, _ = example
    stats[issue] = True if issue == "repaired" else [2]
    result = jobs.refresh()
    assert result["written"] == 0 and result["partial_reason"] == "manual_review"
    receipt = result["per_source"][sample["announcement"]]
    assert receipt["status"] == "review" and "cells" not in receipt
    assert len(atlas.depth(db_session, sample["code"])) == 1
    assert cache.ttls[parser.key(sample)] == 7 * 86400


def test_queue_budget_cooldown_and_failure_isolation(cache, monkeypatch):
    samples = jobs.queue()
    assert len({s["announcement"] for s in samples}) == len(samples) == 22
    assert [s["tail_id"] for s in samples[:5]] == [13988, 176227, 562727, 562742, 562743]
    run = MagicMock(side_effect=subprocess.TimeoutExpired("secret body", 60))
    monkeypatch.setattr(jobs, "_isolated", run)
    result = jobs.refresh(batch_size=200)
    assert run.call_count == 2 and result["failed"] == ["__job__"]
    assert "secret" not in str(result) and set(cache.ttls.values()) == {86400}
    jobs.refresh()
    assert run.call_args.args[0]["tail_id"] == 562727
    monkeypatch.setattr(cache, "mget", MagicMock(side_effect=RedisError("private")))
    assert jobs.refresh()["error"] == "cache_error"
    assert run.call_count == 3


def test_cache_required(monkeypatch):
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(cache_redis_url=""))
    monkeypatch.setattr(jobs, "_isolated", lambda *_: pytest.fail("unexpected work"))
    assert jobs.refresh()["skip_reason"] == "dedicated_cache_missing"


def test_instrument_entry_never_parses_a_pdf_on_read(db_session, monkeypatch, example, cache):
    from fastapi import Response

    from app.api.v1 import company_atlas as api

    sample, _, pdf = example
    stock = db_session.get(ETFInfo, sample["code"])
    stock.market = "A股"
    db_session.flush()
    jobs.refresh()
    monkeypatch.setattr(jobs, "describe_pdf", lambda *_: pytest.fail("unexpected parse"))
    monkeypatch.setattr(api, "signals", lambda *_: [])
    monkeypatch.setattr(api, "profile", lambda *_: None)
    before = api.read_atlas(sample["code"], Response(), db_session)
    assert len(before["depth"]) == 2 and before["depth"][1]["basis"] == "verified"
    pdf.unlink()
    after = api.read_atlas(sample["code"], Response(), db_session)
    assert all(r["basis"] == "directory" for r in after["depth"])


def test_mirror_even_with_good_arithmetic_is_not_published(example, monkeypatch, cache):
    sample, stats, pdf = example
    sample["period"] = "semi"
    sample["tail_id"] = 1
    old = "x" * 200000
    pages = [old, SAMPLE.replace("12月", "6月").replace("年度", "年半年度")]
    monkeypatch.setattr(
        jobs, "_source", lambda *_: (SimpleNamespace(id=1, file_path=str(pdf)), [1, 2], old)
    )
    monkeypatch.setattr(jobs, "describe_pdf", lambda *_: (stats, pages))
    receipt = jobs.inspect(sample)
    assert receipt["issues"] == ["mirror_identity_unresolved"]
    assert receipt["status"] == "review" and "cells" not in receipt
    assert receipt["tail"]["status"] == "exact_prefix" and receipt["cash_pages"] == [2, 2]


def test_combined_correction_also_blocks_annual():
    assert atlas._annual_version(
        SimpleNamespace(announcement_title="2025年年度报告及2026年半年度报告更正公告"), 2025
    )
    assert not atlas._annual_version(
        SimpleNamespace(announcement_title="2025年半年度报告更正公告"), 2025
    )


COMBINED = """2025年度合并及公司现金流量表(除特别注明外，金额单位为人民币千元)
项目附注2025年度2024年度2025年度2024年度 合并 合并 公司 公司 一、经营活动产生/(使用)的现金流量
经营活动现金流入小计 449,542,460 412,775,133 1,047,622 6,563,018
经营活动现金流出小计 (396,196,530) (352,263,561) (12,675,680) (1,917,143)
经营活动产生/(使用)的现金流量净额 四(64)(h) 53,345,930 60,511,572 (11,628,058) 4,645,875
二、投资活动产生/(使用)的现金流量"""
SPLIT = """5、合并现金流量表单位：元项目2025年度2024年度一、经营活动产生的现金流量：
经营活动现金流入小计 28,520,870,603.68 41,014,285,259.97
经营活动现金流出小计 21,397,651,925.80 21,832,516,896.32
经营活动产生的现金流量净额 7,123,218,677.88 19,181,768,363.65
二、投资活动产生的现金流量："""


def pinned(code):
    return next(s for s in jobs.queue() if s["code"] == code)


def test_combined_annual_scope_and_version_isolation(cache):
    s = pinned("000333.SZ")
    pages = [""] * 136 + [COMBINED]
    c = parser.inspect_cash(pages, s)
    assert c["net"] == ["53,345,930,000.00", "60,511,572,000.00"]
    assert parser.evidence_pages(c, s) == {137}
    assert sum(not parser.key(x).startswith(parser.PREFIX) for x in jobs.queue()) == 2
    for mutation in (
        {"code": "000568.SZ"},
        {"period": "semi"},
        {"year": 2024},
        {"sha256": "a" * 64},
        {"announcement": "0"},
    ):
        with pytest.raises(ValueError):
            parser.inspect_cash(pages, s | mutation)
    record = s | {
        "status": "checked",
        "report_id": 1,
        "versions": [1],
        "original": s["sha256"],
        "pages": 140,
        "repaired": False,
        "issues": [],
        "no_text": [],
        "unreadable": [],
        "cells": c,
        "cash_pages": [137, 137],
    }
    cache.data[parser.key(s)] = json.dumps(record)
    entry = parser.entry(s, "test", s["code"], 1)
    assert "人民币千元" in entry["detail"] and "11,628" not in str(entry)
    assert entry["url"].endswith("#page=137")
    c.update(header=136, end=136)
    cache.data[parser.key(s)] = json.dumps(record | {"cash_pages": [136, 136]})
    assert parser.entry(s, "test", s["code"], 1) is None


@pytest.mark.parametrize(
    "old,new",
    [
        ("合并 合并 公司 公司", "公司 公司 合并 合并"),
        ("人民币千元", "人民币元"),
        ("1,047,622", "1,047,622 1,000"),
        ("4,645,875", "4,645,876"),
        ("二、投资活动", ""),
        ("四(64)(h)", "四(64)"),
        ("(396,196,530)", "396,196,530"),
        ("流入小计", "流入小计 经营活动现金流入小计"),
        ("53,345,930", "53,345,931"),
        ("2024年度", "2023年度"),
    ],
)
def test_ambiguous_combined_rows(old, new):
    with pytest.raises(ValueError):
        parser.inspect_cash([""] * 136 + [COMBINED.replace(old, new)], pinned("000333.SZ"))


def test_separate_currency_page_required():
    pages = [""] * 98
    pages[81], pages[82] = SPLIT, "母公司现金流量表" + SPLIT
    s = pinned("000568.SZ")
    for text in ("", "4、记账本位币以美元为记账本位币。"):
        pages[97] = text
        with pytest.raises(ValueError, match="cash_currency"):
            parser.inspect_cash(pages, s)
    pages[97] = "4、记账本位币以人民币为记账本位币。"
    c = parser.inspect_cash(pages, s)
    assert c["net"] == ["7,123,218,677.88", "19,181,768,363.65"]
    assert parser.evidence_pages(c, s) == {82, 98}
