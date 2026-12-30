"""Offline study of four existing stocks. No quote, admission, scheduler or DB access.

Run with a local directory containing the two original Nasdaq Trader files.
The output is only a directory identity check. Recheck live inventory, quote
identity, shares, price and direct cap independently before any promotion.
"""

import argparse
import csv
import hashlib
import io
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SERVICES = Path(__file__).resolve().parents[1] / "app" / "services"
REVIEW = {
    "ABT.US": ["NYSE", "Abbott Laboratories"],
    "CVX.US": ["NYSE", "Chevron Corporation"],
    "EBAY.US": ["NASDAQ", "eBay Inc."],
    "KLAC.US": ["NASDAQ", "KLA Corporation"],
}


def review(directory: Path, day_ny: date, snapshot: dict, pilot: dict) -> dict:
    if any(snapshot[key] != pilot[key] for key in ("files", "as_of")):
        raise ValueError("directory_mismatch")
    if not 0 <= (day_ny - date.fromisoformat(snapshot["as_of"])).days <= 31:
        raise ValueError("refresh_directory")
    matches = {}
    for source, field in (("nasdaqlisted", "Symbol"), ("otherlisted", "ACT Symbol")):
        payload = (directory / f"{source}.txt").read_bytes()
        if hashlib.sha256(payload).hexdigest() != snapshot["files"][source]:
            raise ValueError("unreviewed_file")
        for row in csv.DictReader(io.StringIO(payload.decode("utf-8")), delimiter="|"):
            code = row[field] + ".US"
            if code not in REVIEW:
                continue
            if code in matches or code in pilot["instruments"]:
                raise ValueError(f"duplicate_or_enrolled:{code}")
            venue, issuer = REVIEW[code]
            if source == "nasdaqlisted":
                eligible = (
                    venue == "NASDAQ"
                    and row["Market Category"] == "Q"
                    and row["Financial Status"] == row["NextShares"] == "N"
                )
                suffix = " - Common Stock"
            else:
                eligible = (
                    venue == "NYSE"
                    and row["Exchange"] == "N"
                    and row["CQS Symbol"] == row["NASDAQ Symbol"] == row[field]
                )
                suffix = " Common Stock"
            security = row["Security Name"]
            if not (
                eligible
                and snapshot["stocks"].get(code) == REVIEW[code]
                and row["ETF"] == row["Test Issue"] == "N"
                and security.endswith(suffix)
                and security.removesuffix(suffix).strip() == issuer
            ):
                raise ValueError(f"identity_mismatch:{code}")
            matches[code] = {"venue": venue, "security": security}
    if matches.keys() != REVIEW.keys():
        raise ValueError("missing_symbol")
    return {"directory_date": snapshot["as_of"], "pending_quote_verification": matches}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    result = review(
        args.directory,
        datetime.now(ZoneInfo("America/New_York")).date(),
        json.loads((SERVICES / "venue_snapshot.json").read_text()),
        json.loads((SERVICES / "us_profile_candidates.json").read_text()),
    )
    print(json.dumps(result, indent=2, sort_keys=True))
