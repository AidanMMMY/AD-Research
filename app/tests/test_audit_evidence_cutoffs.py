from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts.audit_evidence_cutoffs import (
    CUTOFF,
    available,
    extract,
    inspect,
    tail_candidate,
    versions,
)

HEADER = "2026年1—3月编制单位：隔离股份有限公司单位：元币种:人民币审计类型：未经审计项目2026年第一季度2025年第一季度"
PAGES = [
    "合并利润表" + HEADER + "其中：营业收入1,234.562,345.67",
    "合并现金流量表" + HEADER + "销售商品、提供劳务收到的现金3,000.002,000.00",
    "经营活动现金流入小计3,500.002,100.00经营活动现金流出小计2,000.004,000.00支付的各项税费1,000.001,200.00经营活动产生的现金流量净额1,500.00-1,900.00",
]


def test_cny_and_continuation():
    cells = extract(PAGES, 1, 2)
    assert cells["revenue"]["delta"] == Decimal("-1111.11")
    assert cells["net"]["page"] == 3
    assert cells["net"]["delta"] == Decimal("3400.00")
    assert cells["receipts"]["page"] == 2


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("单位：元", "单位：万元"),
        ("人民币", "美元"),
        ("合并现金流量表", "母公司现金流量表"),
        ("项目2026", "项目2025"),
        ("1,500.00", "1,500.01"),
        ("支付的各项税费", "母公司支付的各项税费"),
        ("其中：营业收入", "营业总收入"),
    ],
)
def test_reject_mixed_scopes_or_unbalanced(old, new):
    with pytest.raises(ValueError):
        extract([p.replace(old, new) for p in PAGES], 1, 2)


def test_known_by_cutoff():
    after = CUTOFF + timedelta(seconds=1)
    row = SimpleNamespace(
        ts_code="600779.SH",
        adjunct_type="q1",
        announcement_title="2026年第一季度报告",
        announcement_time=CUTOFF,
        created_at=after,
        extracted_at=after,
        extraction_status="extracted",
    )
    assert available(row, CUTOFF) == "not_catalogued"
    assert available(row, CUTOFF - timedelta(seconds=1)) == "not_disclosed"
    assert not versions([row], row.ts_code, "q1", CUTOFF)
    row.created_at = CUTOFF
    assert available(row, CUTOFF) == "catalogue_only"
    assert available(row, after) == "extraction_timestamp_present"
    other = SimpleNamespace(**vars(row))
    other.announcement_title += "（修订）"
    other.created_at = after
    assert versions([row, other], row.ts_code, "q1", CUTOFF) == [row]
    other.created_at = CUTOFF
    with pytest.raises(ValueError, match="competing_version"):
        inspect([row, other], row.ts_code)


def test_prefix_first_page_and_no_body():
    old = "文" * 200000
    result = tail_candidate(old, [" " + old, "附注"])
    assert result["first_affected_page"] == 2 and result["missing"] == 3
    assert old not in str(result)
    with pytest.raises(ValueError, match="changed_or_not"):
        tail_candidate(old, ["前" + old, "附注"])
    with pytest.raises(ValueError, match="empty_page"):
        tail_candidate(old, [old, " ", "附注"])
