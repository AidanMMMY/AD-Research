import hashlib
from datetime import date

import pytest

from scripts.plan_us_profile_candidates import review

DAY = date(2026, 12, 30)
NASDAQ = """Symbol|Security Name|Market Category|Test Issue|Financial Status|ETF|NextShares
EBAY|eBay Inc. - Common Stock|Q|N|N|N|N
KLAC|KLA Corporation  - Common Stock|Q|N|N|N|N
"""
OTHER = """ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Test Issue|NASDAQ Symbol
ABT|Abbott Laboratories Common Stock|N|ABT|N|N|ABT
CVX|Chevron Corporation Common Stock|N|CVX|N|N|CVX
"""


def directory(path, nasdaq=NASDAQ, other=OTHER):
    files = {}
    for name, data in (("nasdaqlisted", nasdaq), ("otherlisted", other)):
        (path / f"{name}.txt").write_bytes(data.encode())
        files[name] = hashlib.sha256(data.encode()).hexdigest()
    stocks = {
        "ABT.US": ["NYSE", "Abbott Laboratories"],
        "CVX.US": ["NYSE", "Chevron Corporation"],
        "EBAY.US": ["NASDAQ", "eBay Inc."],
        "KLAC.US": ["NASDAQ", "KLA Corporation"],
    }
    metadata = {"files": files, "as_of": "2026-12-24"}
    return metadata | {"stocks": stocks}, metadata | {"instruments": {"AAPL.US": {}}}


def test_review_is_isolated(tmp_path):
    snapshot, pilot = directory(tmp_path)
    result = review(tmp_path, DAY, snapshot, pilot)
    assert result["pending_quote_verification"].keys() == snapshot["stocks"].keys()
    assert pilot["instruments"] == {"AAPL.US": {}}
    pilot["instruments"]["ABT.US"] = {}
    with pytest.raises(ValueError, match="duplicate_or_enrolled"):
        review(tmp_path, DAY, snapshot, pilot)


def test_unreviewed_and_expired(tmp_path):
    snapshot, pilot = directory(tmp_path)
    for day in (date(2026, 12, 23), date(2027, 1, 25)):
        with pytest.raises(ValueError, match="refresh_directory"):
            review(tmp_path, day, snapshot, pilot)
    (tmp_path / "nasdaqlisted.txt").write_bytes(b"unreviewed")
    with pytest.raises(ValueError, match="unreviewed_file"):
        review(tmp_path, DAY, snapshot, pilot)


@pytest.mark.parametrize(
    "nasdaq,other",
    [
        (NASDAQ.replace("Q|N", "G|N"), OTHER),
        (NASDAQ.replace("Q|N", "Q|Y"), OTHER),
        (NASDAQ.replace("eBay Inc.", "eBay"), OTHER),
        (NASDAQ.replace("Common Stock", "Class A Common Stock"), OTHER),
        (NASDAQ.replace("Common Stock", "American Depositary Shares"), OTHER),
        (NASDAQ, OTHER.replace("|N|CVX|", "|A|CVX|")),
        (NASDAQ, OTHER.replace("|CVX|N|N|", "|CVX|Y|N|")),
        (NASDAQ, OTHER + OTHER.splitlines()[-1]),
        (NASDAQ, OTHER.splitlines()[0]),
    ],
)
def test_excludes_unverified_symbols(tmp_path, nasdaq, other):
    with pytest.raises(ValueError, match="identity_mismatch|duplicate_or_enrolled|missing_symbol"):
        review(tmp_path, DAY, *directory(tmp_path, nasdaq, other))
