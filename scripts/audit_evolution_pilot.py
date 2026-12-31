"""Read-only issuer revisions and dated research edges. No account or AI access."""

import json
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.database import SessionLocal
from app.services import atlas_depth as atlas
from app.services.atlas_evolution import _events
from app.services.news.compute_updates import _reviewed

ISSUERS = {
    "000932.SZ": "华菱钢铁",
    "002216.SZ": "三全食品",
    "300549.SZ": "优德精密",
    "002687.SZ": "乔治白",
}
NY = ZoneInfo("America/New_York")
NOV = "0000783325-26-000109"
DEC = "0000783325-26-000117"
EXHIBITS = {
    NOV: "https://www.sec.gov/Archives/edgar/data/783325/000078332526000109/a112026november.htm",
    DEC: "https://www.sec.gov/Archives/edgar/data/783325/000078332526000117/a122026decemberupdatedfi.htm",
}


def close(day):
    return datetime.combine(day, time.max, atlas._CN)


def revisions(rows, symbol, day):
    """Ignore mutable payloads after as-of. A paired directory cannot prove a numeric change."""
    if (
        symbol not in ISSUERS
        or len(rows) > atlas._VERSION_LIMIT
        or any(r.ts_code != symbol for r in rows)
    ):
        raise ValueError("issuer_or_window")
    visible = list(_events(rows, {"name": ISSUERS[symbol]}, [], close(day), date(2026, 7, 1), True))
    groups = {}
    for event in visible:
        if event["edition"] == "unknown" or not event["period"]:
            continue
        groups.setdefault(event["period"], []).append(event)
    unknown = sum(e["edition"] == "unknown" for e in visible)
    pairs = []
    for period, bucket in groups.items():
        orig = [e for e in bucket if e["edition"] == "filing"]
        changes = [e for e in bucket if e["edition"] == "revision"]
        if not changes:
            continue
        pair = not unknown and len(changes) == len(orig) == 1
        if pair:
            a, b = orig[0], changes[0]
            pair = bool(
                a["published"] < b["published"]
                and a["url"]
                and b["url"]
                and a["announcement"] != b["announcement"]
            )
        pairs.append(
            {
                "period": period,
                "ids": sorted(e["announcement"] for e in bucket),
                "state": "catalogue_pair" if pair else "review",
                "urls": [a["url"], b["url"]] if pair else [],
                "financial_delta": None,
            }
        )
    return {
        "symbol": symbol,
        "as_of": str(day),
        "events": len(visible),
        "unknown_versions": unknown,
        "pairs": pairs,
    }


def research_edges(day, records):
    """Public-document replay, not a reconstruction of when the system first knew each fact."""
    local = close(day).astimezone(NY).date()
    nodes = []
    if local > date(2026, 11, 6):
        nodes.append((NOV, 12, "微软相关区域", "区域负荷预测", "3.2 GW"))
    if local > date(2026, 12, 4) and any(
        r.get("symbol") == "WEC.US"
        and r.get("kind") == "exhibit"
        and r.get("date") == "2026-12-04"
        and r.get("version") == DEC
        and r.get("url") == EXHIBITS[DEC]
        for r in records
    ):
        nodes.extend(
            [
                (DEC, 12, "微软相关区域", "区域负荷预测", "3.2 GW"),
                (DEC, 13, "Port Washington", "Ozaukee 输电许可", "材料齐备"),
            ]
        )
    forecasts = [v for _, _, _, rel, v in nodes if rel == "区域负荷预测"]
    return {
        "day": str(day),
        "edges": [
            {
                "issuer": "WEC.US",
                "version": v,
                "page": p,
                "subject": s,
                "relation": k,
                "value": x,
                "source": EXHIBITS[v],
            }
            for v, p, s, k, x in nodes
        ],
        "distinct_sources": int(bool(nodes)),
        "forecast_changed": forecasts[0] != forecasts[-1] if len(forecasts) > 1 else None,
        "permit_approved": None,
        "connected_gw": None,
        "wafer_test_orders": None,
    }


def main():
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        db.execute(text("SET LOCAL statement_timeout='4s'"))
        for symbol in ISSUERS:
            for day in (date(2026, 9, 5), date(2026, 9, 22), date(2026, 12, 30)):
                rows = atlas._catalogue(db, symbol, versions=True, cutoff=close(day))
                print(json.dumps(revisions(rows, symbol, day), ensure_ascii=False))
        for day in (date(2026, 11, 7), date(2026, 12, 4), date(2026, 12, 5)):
            items = list(_reviewed(db, date(2026, 11, 7), close(day)))
            print(json.dumps(research_edges(day, items), ensure_ascii=False))


if __name__ == "__main__":
    main()
