"""Export and validate public CNINFO metadata. Import is opt-in and insert-only."""

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from app.data.providers.cninfo_provider import CninfoProvider
from app.models.cninfo_report import CninfoReport
from app.services.cninfo_report_service import (
    cninfo_values,
    get_all_org_id_universe,
    parse_announcement_time,
)
from app.services.filing_changes import title_year

_FIELDS = {
    "announcement_id",
    "announcement_title",
    "announcement_time",
    "org_id",
    "sec_code",
    "adjunct_type",
    "adjunct_url",
}
_QUARTER = {"q1": 1, "semi": 2, "q3": 3, "annual": 4}


def _validate(row, codes):
    if (
        not isinstance(row, dict)
        or row.keys() != _FIELDS | {"source", "ts_code"}
        or not all(isinstance(v, str) and v.strip() for v in row.values())
        or row["source"] != "cninfo"
        or row["adjunct_type"] not in _QUARTER
        or codes.get(row["sec_code"]) != row["ts_code"]
        or not re.fullmatch(r"[0-9]{6}", row["sec_code"])
        or not re.fullmatch(r"[0-9]{1,32}", row["announcement_id"])
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", row["org_id"])
        or len(row["announcement_title"]) > 512
        or "\x00" in row["announcement_title"]
    ):
        raise ValueError("invalid CNINFO metadata")
    when = parse_announcement_time(row["announcement_time"])
    url = row["adjunct_url"]
    if not re.fullmatch(
        rf"(?:https://static\.cninfo\.com\.cn/|/)?finalpage/{when.date()}/{row['announcement_id']}\.(?:PDF|pdf)",
        url,
    ):
        raise ValueError("invalid CNINFO PDF path, date or ID")


def export_snapshot(start, end, period, path):
    codes = {t.split(".")[0]: t for t in get_all_org_id_universe()}
    records = CninfoProvider().fetch_market_reports(start, end, period_type=period)
    rows = []
    for record in records:
        code = codes.get(str(record["sec_code"]))
        if not code:
            continue
        row = {k: record[k] for k in _FIELDS}
        when = parse_announcement_time(row["announcement_time"])
        if not start <= when.date() <= end:
            raise ValueError("out-of-window announcement")
        row.update(ts_code=code, source="cninfo", announcement_time=when.isoformat())
        _validate(row, codes)
        rows.append(row)
    if not rows:
        raise ValueError("no matching reports to export")
    with path.open("x", encoding="utf-8") as out:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=out)
    print(f"scanned={len(records)} outside_universe={len(records)-len(rows)}")
    return rows


def read_snapshot(path):
    codes = {t.split(".")[0]: t for t in get_all_org_id_universe()}
    rows = []
    seen = set()
    with path.open(encoding="utf-8") as stream:
        for index, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
                _validate(row, codes)
                if row["announcement_id"] in seen:
                    raise ValueError("duplicate ID")
                seen.add(row["announcement_id"])
                rows.append(row)
            except ValueError:
                raise ValueError(f"invalid or duplicate announcement on line {index}") from None
    if not rows:
        raise ValueError("empty snapshot")
    return rows


def insert_snapshot(db, rows):
    # The CLI validates every line before opening the database transaction.
    values = [
        cninfo_values(
            row | {"fiscal_quarter": _QUARTER[row["adjunct_type"]]},
            row["ts_code"],
            row["sec_code"],
            row["org_id"],
        )
        for row in rows
    ]
    count = 0
    with db.begin():
        for offset in range(0, len(values), 200):
            stmt = (
                insert(CninfoReport)
                .values(values[offset : offset + 200])
                .on_conflict_do_nothing(index_elements=["announcement_id"])
                .returning(CninfoReport.id)
            )
            count += len(db.execute(stmt).all())
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export")
    export.add_argument("--start", type=date.fromisoformat, required=True)
    export.add_argument("--end", type=date.fromisoformat, required=True)
    export.add_argument("--period", choices=["all", *_QUARTER], default="all")
    export.add_argument("--output", type=Path, required=True)
    sub.add_parser("validate").add_argument("--input", type=Path, required=True)
    load = sub.add_parser("import")
    load.add_argument("--input", type=Path, required=True)
    load.add_argument("--apply", action="store_true", required=True)
    args = parser.parse_args()
    if args.command == "export":
        rows = export_snapshot(args.start, args.end, args.period, args.output)
    else:
        rows = read_snapshot(args.input)
    print(
        f"rows={len(rows)} stocks={len({r['ts_code'] for r in rows})} periods={dict(Counter(r['adjunct_type'] for r in rows))}"
    )
    eligible = [r for r in rows if title_year(r["announcement_title"], r["adjunct_type"])]
    print(
        f"eligible_titles={len(eligible)} eligible_stocks={len({r['ts_code'] for r in eligible})} "
        f"excluded_titles={len(rows)-len(eligible)}"
    )
    if args.command == "import":
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            print(f"inserted={insert_snapshot(db, rows)}")


if __name__ == "__main__":
    main()
