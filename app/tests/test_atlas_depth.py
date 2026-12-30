"""Synthetic local originals test the gate, not the contents of real filings."""

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import event

from app.models.cninfo_report import CninfoReport
from app.models.etf import ETFInfo
from app.models.sec_filing import SecFiling
from app.services import atlas_depth as atlas

CODE = "688200.SH"
STUB = b"%PDF-1.7\nreviewed\n%%EOF"
FIELDS = {"title", "detail", "limit", "label", "date", "url", "basis"}


@pytest.fixture(autouse=True)
def as_of(monkeypatch):
    class Snapshot(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 30, 23, 59, tzinfo=atlas._CN).astimezone(tz)

    monkeypatch.setattr(atlas, "datetime", Snapshot)


def _report(code, **overrides):
    attrs = {
        "ts_code": code,
        "stock_code": code[:6],
        "sec_code": code[:6],
        "announcement_id": "1225240540",
        "announcement_title": "华峰测控2025年年度报告",
        "announcement_time": datetime(2026, 4, 29),
        "adjunct_type": "annual",
        "is_periodic": True,
        "fiscal_year": 2025,
        "source": "cninfo",
        "adjunct_url": "finalpage/2026-04-29/1225240540.PDF",
    }
    return CninfoReport(**(attrs | overrides))


@pytest.fixture
def reviewed(db_session, tmp_path, monkeypatch):
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(STUB)
    monkeypatch.setattr(atlas, "_DEFAULT_PDF_DIR", tmp_path)
    monkeypatch.setitem(atlas._VERIFIED[CODE], "sha256", hashlib.sha256(STUB).hexdigest())
    row = _report(CODE, file_path=str(pdf), file_size=len(STUB))
    db_session.add_all([ETFInfo(code=CODE, name="华峰测控", instrument_type="STOCK"), row])
    db_session.flush()
    return row


def test_manifest_identity_and_existing_peer_hashes():
    book = atlas._VERIFIED
    assert len(book) == len({v["announcement"] for v in book.values()}) == 18
    assert len({v["sha256"] for v in book.values()}) == 18
    for code, v in book.items():
        assert re.fullmatch(r"[0-9]{6}\.(SH|SZ)", code)
        assert re.fullmatch(r"[0-9a-f]{64}", v["sha256"])
        assert re.fullmatch(r"[0-9]{10}", v["announcement"])
        assert v["year"] == 2025 and date.fromisoformat(v["date"]).year == 2026
        assert v["page"] > 0 and all(v[k] for k in ("name", "title", "detail", "limit"))
    for file in ("filing_peers.json", "auto_peers.json"):
        for row in json.loads(Path(atlas.__file__).with_name(file).read_text()):
            if row["symbol"] in book:
                assert all(
                    book[row["symbol"]][k] == row[k]
                    for k in ("name", "date", "announcement", "sha256")
                )
    assert "千元" in book["300750.SZ"]["detail"]
    assert "万元" in book["000977.SZ"]["detail"]
    assert "0.01 元" in book["603501.SH"]["limit"]


def test_version_bound_excerpt_and_replacement(db_session, reviewed):
    db_session.add(
        _report(
            CODE,
            announcement_id="123",
            announcement_title="2026年半年度报告",
            adjunct_type="semi",
            adjunct_url="finalpage/2026-08-30/123.PDF",
            announcement_time=datetime(2026, 8, 30),
        )
    )
    db_session.flush()
    excerpt, latest = atlas.depth(db_session, CODE)
    assert set(excerpt) == set(latest) == FIELDS
    assert excerpt["basis"] == "verified" and latest["basis"] == "directory"
    assert (
        excerpt["url"] == "https://static.cninfo.com.cn/finalpage/2026-04-29/1225240540.PDF#page=25"
    )
    assert "1,187,358,211.20 元" in excerpt["detail"]
    assert latest["date"] == "2026-08-30"
    pdf = Path(reviewed.file_path)
    replacement = pdf.with_suffix(".new")
    replacement.write_bytes(STUB.replace(b"reviewed", b"replaced"))
    replacement.replace(pdf)
    assert all(i["basis"] == "directory" for i in atlas.depth(db_session, CODE))
    pdf.unlink()
    assert all(i["basis"] == "directory" for i in atlas.depth(db_session, CODE))


@pytest.mark.parametrize(
    "override",
    [
        {"stock_code": "688201"},
        {"sec_code": "688202"},
        {"source": "sse"},
        {"announcement_id": "101"},
        {"announcement_time": datetime(2026, 4, 30)},
        {"adjunct_url": "finalpage/2026-04-29/101.PDF"},
        {"file_size": 1},
        {"file_path": None},
        {"fiscal_year": 2026},
        {"is_periodic": False},
        {"announcement_title": "华峰测控2025年年度报告（修订稿）"},
        {"announcement_title": "华峰测控2025年年度报告摘要"},
        {"adjunct_type": "q3"},
    ],
)
def test_mismatch_never_uses_curated_claim(db_session, reviewed, override):
    for key, value in override.items():
        setattr(reviewed, key, value)
    db_session.flush()
    assert all(i["basis"] == "directory" for i in atlas.depth(db_session, CODE))


def test_issuer_name_and_symlink_fail_closed(db_session, reviewed):
    issuer = db_session.get(ETFInfo, CODE)
    issuer.name = "其他公司"
    db_session.flush()
    assert atlas.depth(db_session, CODE)[0]["basis"] == "directory"
    issuer.name = "华峰测控"
    link = Path(reviewed.file_path).with_suffix(".link")
    link.symlink_to(reviewed.file_path)
    reviewed.file_path = str(link)
    db_session.flush()
    assert atlas.depth(db_session, CODE)[0]["basis"] == "directory"


@pytest.mark.parametrize(
    "title",
    [
        "关于2025年年度报告的更正公告",
        "2025年年度报告（修订版）",
        "2025年年度报告",
        "关于2025年报补充说明",
    ],
)
def test_other_version_or_nonperiodic_notice_with_wrong_year_blocks_excerpt(
    db_session, reviewed, title
):
    db_session.add(
        _report(
            CODE,
            announcement_id="222",
            announcement_title=title,
            is_periodic=False,
            adjunct_type="other",
            fiscal_year=2026,
            announcement_time=datetime(2026, 5, 20),
        )
    )
    db_session.flush()
    assert atlas.depth(db_session, CODE)[0]["basis"] == "directory"


def test_directory_only_is_bounded_and_avoids_text_and_pdf(db_session, monkeypatch):
    code = "600519.SH"
    db_session.add(ETFInfo(code=code, name="贵州茅台", instrument_type="STOCK"))
    for n in range(1, 7):
        db_session.add(
            _report(
                code,
                announcement_id=str(n),
                announcement_title="年报",
                adjunct_url="https://invalid.test/1",
                announcement_time=datetime(2026, 4, n),
            )
        )
    db_session.flush()
    monkeypatch.setattr(atlas, "physical", lambda *_: pytest.fail("unreviewed PDF accessed"))
    queries = []
    event.listen(
        db_session.get_bind(),
        "before_cursor_execute",
        lambda conn, cursor, statement, *_: queries.append(statement),
    )
    rows = atlas.depth(db_session, code)
    assert len(queries) == 1 and not re.search("raw_payload|extracted_text", queries[0])
    assert [r["date"] for r in rows] == ["2026-04-06", "2026-04-05", "2026-04-04"]
    assert all(r["url"] is None and r["basis"] == "directory" for r in rows)
    assert atlas.depth(db_session, "600519.HK") == []


def test_sec_issuer_reuse_same_day_amendments_and_safe_link(db_session, monkeypatch):
    mapping = {"BLK": "0002012383"}
    monkeypatch.setattr(atlas.SecEdgarProvider, "cached_tickers", lambda: mapping)
    for n in range(4):
        db_session.add(
            SecFiling(
                ticker="BLK",
                cik="0001364742" if n == 0 else mapping["BLK"],
                accession_number=f"0000950170-25-00000{n}" if n < 3 else "../foo",
                filing_date=date(2025, 2, 20),
                report_period=date(2024, 12, 31),
                filing_url="https://invalid.test/",
                form_type="10-K/A" if n == 2 else "10-K",
                source="sec_edgar",
            )
        )
    db_session.flush()
    bad, revision, original = atlas.depth(db_session, "BLK.US")
    assert bad["url"] is None
    assert "10-K/A" in revision["title"] and "10-K ·" in original["title"]
    assert (
        original["url"]
        == "https://www.sec.gov/Archives/edgar/data/2012383/0000950170-25-000001-index.html"
    )
    assert set(original) == FIELDS and original["basis"] == "directory"
    mapping.clear()
    assert atlas.depth(db_session, "BLK.US") == []


@pytest.mark.parametrize("code", sorted(atlas._VERIFIED))
def test_curated_excerpt_contract_by_issuer(db_session, tmp_path, monkeypatch, code):
    sample = atlas._VERIFIED[code]
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(STUB)
    monkeypatch.setattr(atlas, "_DEFAULT_PDF_DIR", tmp_path)
    monkeypatch.setitem(sample, "sha256", hashlib.sha256(STUB).hexdigest())
    ann = sample["announcement"]
    published = sample["date"]
    row = _report(
        code,
        file_path=str(pdf),
        file_size=len(STUB),
        announcement_id=ann,
        announcement_time=datetime.fromisoformat(published),
        announcement_title=f"{sample['name']}2025年年度报告",
        adjunct_url=f"finalpage/{published}/{ann}.PDF",
    )
    db_session.add_all([row, ETFInfo(code=code, name=sample["name"], instrument_type="STOCK")])
    db_session.flush()
    (item,) = atlas.depth(db_session, code)
    assert item["basis"] == "verified"
    assert item["date"] == published and item["title"] == sample["title"]
    assert item["url"].endswith(f"/{ann}.PDF#page={sample['page']}")


def test_incomplete_version_window_and_future_notices(db_session, reviewed, monkeypatch):
    db_session.add(
        _report(
            CODE,
            announcement_time=datetime(2099, 1, 1),
            announcement_title="2025年年报更正公告",
            announcement_id="222",
        )
    )
    db_session.flush()
    assert atlas.depth(db_session, CODE)[0]["basis"] == "verified"
    monkeypatch.setattr(atlas, "_VERSION_LIMIT", 1)
    db_session.add(
        _report(
            CODE,
            announcement_time=datetime(2025, 1, 1),
            announcement_title="2024年年度报告",
            announcement_id="223",
        )
    )
    db_session.flush()
    assert all(item["basis"] == "directory" for item in atlas.depth(db_session, CODE))


def test_exchange_url_bound_to_stock_and_date(db_session):
    code = "600519.SH"
    base = "https://static.sse.com.cn/disclosure/listedinfo/announcement/c/new/2026-04-29/"
    row = _report(
        code,
        source="sse",
        announcement_title="2025年年度报告",
        adjunct_url=base + "600519_20260429_note.pdf",
    )
    db_session.add_all([ETFInfo(code=code, name="贵州茅台", instrument_type="STOCK"), row])
    db_session.flush()
    assert atlas.depth(db_session, code)[0]["url"] == row.adjunct_url
    row.adjunct_url = base + "600518_20260429_note.pdf"
    db_session.flush()
    assert atlas.depth(db_session, code)[0]["url"] is None
