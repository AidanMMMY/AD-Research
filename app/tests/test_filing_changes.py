from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.v1.cninfo_reports import get_current_user, get_db, router
from app.models.cninfo_report import CninfoReport


@pytest.fixture
def filings():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    CninfoReport.__table__.create(engine)
    api = FastAPI()
    api.include_router(router, prefix="/cninfo-reports")
    api.dependency_overrides[get_current_user] = lambda: object()
    with Session(engine) as db, TestClient(api) as client:
        api.dependency_overrides[get_db] = lambda: db

        def seed(i, year, text, suffix="", **kwargs):
            attrs = {
                "id": i,
                "announcement_id": str(i),
                "ts_code": "600519.SH",
                "stock_code": "600519",
                "announcement_title": f"示例{year}年年度报告{suffix}",
                "announcement_time": datetime(year + 1, 3, i),
                "adjunct_type": "annual",
                "is_periodic": True,
                "fiscal_year": year,
                "adjunct_url": f"finalpage/{year+1}-03-01/{i}.PDF",
                "extraction_status": "extracted",
                "extracted_text": text,
            }
            db.add(CninfoReport(**(attrs | kwargs)))
            db.commit()

        yield (
            seed,
            lambda **params: client.get(
                "/cninfo-reports/changes", params={"ts_code": "600519.SH", **params}
            ),
        )
    engine.dispose()


def test_latest_versions_and_topics(filings):
    seed, read = filings
    seed(1, 2024, "公司毛利率为10%。有客户流失风险。")
    seed(2, 2025, "旧版本。")
    seed(3, 2025, "公司毛利率为12%。有汇率风险。", "（修订版）", fiscal_year=2026)
    seed(4, 2025, "摘要。", "摘要")
    seed(5, 2025, "其他公司。", ts_code="000001.SZ")
    seed(6, 2025, "半年报。", adjunct_type="semi")
    result = read().json()
    assert [item["id"] for item in result["versions"]] == [3, 2, 1]
    assert result["current"]["fiscal_year"] == 2025
    assert (
        result["current"]["source_url"] == "https://static.cninfo.com.cn/finalpage/2026-03-01/3.PDF"
    )
    changed = result["changes"][0]
    assert changed["before"] == "公司毛利率为10%。" and changed["after"] == "公司毛利率为12%。"
    assert changed["kind"] == "numbers"
    assert {x["kind"] for x in read(topic="risk").json()["changes"]} == {"before", "after"}
    assert [x["before"] for x in read(topic="before").json()["changes"]] == ["有客户流失风险。"]
    assert [x["after"] for x in read(topic="after").json()["changes"]] == ["有汇率风险。"]
    assert read(current_id=2).json()["current"]["id"] == 2
    for invalid in ({"previous_id": 2}, {"current_id": 5}, {"current_id": 6}, {"topic": "bad"}):
        assert read(**invalid).status_code == 422


def test_missing_body_never_silently_uses_old_version(filings):
    seed, read = filings
    assert read().json()["status"] == "insufficient"
    seed(1, 2024, "公司营业收入100万元。")
    seed(2, 2025, "公司营业收入200万元。")
    seed(3, 2025, "  ", "（更新版）", adjunct_url="//other.example/item.pdf")
    result = read().json()
    assert result["status"] == "missing_text" and result["changes"] == []
    assert result["current"]["source_url"] is None and result["current"]["id"] == 3


def test_bounded_and_no_guessing_for_duplicate_metrics(filings):
    seed, read = filings
    seed(1, 2024, "主营毛利率10%。主营毛利率20%。" + "重复句子。" * 70000)
    seed(2, 2025, "主营毛利率30%。" + "".join(f"产品{n}产能增长。" for n in range(300)))
    result = read().json()
    assert result["previous"]["limited"]
    assert result["total"] > len(result["changes"]) == 60
    assert all(x["kind"] != "numbers" for x in result["changes"])


def test_long_markdown_and_tail_coverage(filings):
    seed, read = filings
    prefix = "公司年度报告。" * 60000
    seed(1, 2024, prefix + "公司毛利率提高1%。", extracted_format="md")
    seed(2, 2025, prefix + "公司毛利率提高2%。" + prefix, extracted_format="md")
    result = read(topic="finance").json()
    assert not result["previous"]["limited"]
    assert result["current"]["limited"]
    assert result["changes"][0]["kind"] == "numbers"


def test_empty_extraction_and_unit_mismatch(filings):
    seed, read = filings
    seed(1, 2024, "营业收入10万元。")
    seed(2, 2025, "营业收入12亿元。")
    seed(3, 2026, "----\n****")
    assert read().json()["status"] == "missing_text"
    assert read(current_id=2, topic="numbers").json()["total"] == 0


@pytest.mark.parametrize(
    ("period", "title"),
    [("semi", "年半年度报告"), ("q1", "年第一季度报告"), ("q3", "年第三季度报告")],
)
def test_other_periods(filings, period, title):
    seed, read = filings
    for i in (1, 2):
        seed(
            i,
            2023 + i,
            "公司在建产能保持不变。",
            adjunct_type=period,
            announcement_title=f"{2023+i}{title}",
        )
    result = read(adjunct_type=period).json()
    assert result["status"] == "compared" and result["changes"] == []


def test_keyword_searches_full_diff_before_return_cap(filings):
    seed, read = filings
    seed(1, 2024, "同期经营情况。")
    seed(2, 2025, "".join(f"新增产品{i}。" for i in range(90)) + "研发费用占比明显增加。")
    result = read(keyword="研发 费用").json()
    assert result["total"] == 1
    assert result["changes"][0]["after"] == "研发费用占比明显增加。"
    assert read(keyword="不存在的词").json()["total"] == 0
    assert read(keyword="x" * 49).status_code == 422


def test_list_numbers_are_not_financial_changes(filings):
    seed, read = filings
    seed(1, 2024, "6.结合历史数据评估毛利率。5.5%的收入来自海外。")
    seed(2, 2025, "7. 结合历史数据评估毛利率。6.5%的收入来自海外。")
    rows = read(topic="numbers").json()["changes"]
    assert len(rows) == 1
    assert rows[0]["before"] == "5.5%的收入来自海外。"


@pytest.mark.parametrize(
    ("title", "year"),
    [
        ("《中国软件2026年第三季度报告》", 2026),
        ("公告2026-044（中国第一重型机械股份公司2026年第三季度报告）", 2026),
        ("603262_技源集团_2026_三季度报告", 2026),
        ("公告2026-044（第三季度报告）", None),
        ("公告2026-044（公司2026年第三季度报告摘要）", None),
        ("《公司2026年第三季度报告》更正公告", None),
        ("亿华通  第三季度报告", None),
    ],
)
def test_title_wrappers_never_infer_year_from_notice_number(title, year):
    from app.services.filing_changes import title_year

    assert title_year(title, "q3") == year
