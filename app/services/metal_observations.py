"""Verified SHFE month, mapping and warrant data. Never fill a continuous price."""

import hashlib
import json
import math
import re
from datetime import UTC, date, datetime

from sqlalchemy import select

from app.models.futures import FuturesDailyBar
from app.models.metal import MetalObservation as Obs

FIELDS = {
    "fut_daily": "ts_code,trade_date,open,high,low,close,settle,pre_settle,vol,amount,oi",
    "fut_mapping": "ts_code,trade_date,mapping_ts_code",
    "fut_wsr": "trade_date,symbol,fut_name,warehouse,wh_id,pre_vol,vol,vol_chg,unit,exchange",
}
METALS = ("AL0", "CU0")


def _num(value, *, signed=False, integer=False):
    if (
        type(value) not in (float, int)
        or not math.isfinite(value)
        or (integer and int(value) != value)
        or (not signed and value < 0)
    ):
        raise ValueError("number")


def prepare(code, day, dataset, rows):
    if code not in METALS or dataset not in FIELDS:
        raise ValueError("scope")
    metal = code[:-1]
    month = re.compile(metal + r"[0-9]{2}(?:0[1-9]|1[0-2])\.SHF")
    result = {}
    for r in rows:
        if dataset == "fut_wsr":
            if r["symbol"] != metal or r["exchange"] != "SHFE":
                continue
            # SHFE returns international bonded copper under CU as well.
            if metal == "CU" and r["fut_name"] in ("铜(BC)", "铜（BC）"):
                continue
            if r["fut_name"] != {"CU": "铜", "AL": "铝"}[metal]:
                raise ValueError("grade")
            key = (r["warehouse"] or "").strip()
            if not key or re.search("合计|小计|总计", key) or r["unit"] != "吨":
                raise ValueError("warehouse")
            _num(r["vol"], integer=True)
            if r["vol_chg"] is not None:
                _num(r["vol_chg"], signed=True, integer=True)
                if r["vol"] - r["vol_chg"] < 0:
                    raise ValueError("change")
            if r["pre_vol"] is not None:
                _num(r["pre_vol"], integer=True)
                if r["vol_chg"] is not None and r["vol"] != r["pre_vol"] + r["vol_chg"]:
                    raise ValueError("change")
        elif dataset == "fut_mapping":
            if r["ts_code"] != metal + ".SHF":
                continue
            key = r["ts_code"]
            if not month.fullmatch(r["mapping_ts_code"] or "") or r["mapping_ts_code"][
                2:6
            ] < day.strftime("%y%m"):
                raise ValueError("mapping")
        else:
            key = r["ts_code"]
            if not month.fullmatch(key or ""):
                continue
            if key[2:6] < day.strftime("%y%m"):
                raise ValueError("expired")
            for field in (
                "open",
                "high",
                "low",
                "close",
                "pre_settle",
                "settle",
                "vol",
                "oi",
                "amount",
            ):
                if r[field] is not None:
                    _num(r[field], integer=field in ("vol", "oi"))
                    if field not in ("vol", "oi", "amount") and not r[field]:
                        raise ValueError("price")
            if (
                r["low"]
                and r["high"]
                and any(
                    r[x] is not None and not r["low"] <= r[x] <= r["high"]
                    for x in ("open", "close")
                )
            ):
                raise ValueError("range")
        if r["trade_date"] != day.strftime("%Y%m%d") or key in result:
            raise ValueError("date_or_duplicate")
        result[key] = r
    return [result[k] for k in sorted(result)]


def record(db, day: date, datasets: dict, *, observed=None):
    counts = {}
    for code in METALS:
        for name, rows in datasets.items():
            key = f"{code}.{name}"
            try:
                payload = prepare(code, day, name, rows)
            except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
                counts[key] = "invalid"
                continue
            if not payload:
                counts[key] = "empty"
                continue
            digest = hashlib.sha256(
                json.dumps(payload, sort_keys=True, allow_nan=False).encode()
            ).hexdigest()
            if db.get(Obs, (code, day, name, digest)):
                counts[key] = "unchanged"
                continue
            db.add(
                Obs(
                    code=code,
                    trade_date=day,
                    dataset=name,
                    digest=digest,
                    observed=observed or datetime.now(UTC),
                    payload=payload,
                )
            )
            counts[key] = len(payload)
    db.flush()
    return counts


def evidence(db, code, day):
    """Show revisions known today for the selected trading date, never a nearest substitute."""
    if code not in METALS:
        raise ValueError("scope")
    previous = db.scalar(
        select(Obs.trade_date)
        .join(
            FuturesDailyBar,
            (FuturesDailyBar.code == Obs.code) & (FuturesDailyBar.trade_date == Obs.trade_date),
        )
        .where(Obs.code == code, Obs.trade_date < day, Obs.dataset == "fut_daily")
        .order_by(Obs.trade_date.desc())
        .limit(1)
    )
    current = {}
    sources = {}
    for obs in db.scalars(
        select(Obs)
        .where(Obs.code == code, Obs.trade_date == day)
        .order_by(Obs.observed, Obs.digest)
    ):
        sources[obs.dataset] = {
            "observed": obs.observed if obs.observed.tzinfo else obs.observed.replace(tzinfo=UTC),
            "digest": obs.digest,
            "versions": sources.get(obs.dataset, {}).get("versions", 0) + 1,
        }
        current[obs.dataset] = obs.payload
    months = current.get("fut_daily", [])
    mapped = next((x["mapping_ts_code"] for x in current.get("fut_mapping", [])), None)
    receipt = current.get("fut_wsr", [])
    bar = db.scalar(
        select(FuturesDailyBar).where(
            FuturesDailyBar.code == code, FuturesDailyBar.trade_date == day
        )
    )
    # This is a similarity check, never an attribution of a historical mapping.
    matches = []
    if bar:
        for r in months:
            if all(
                r[k] is not None and value is not None and float(r[k]) == float(value)
                for k, value in (
                    ("close", bar.close),
                    ("settle", bar.settle),
                    ("vol", bar.volume),
                    ("oi", bar.open_interest),
                )
            ):
                matches.append(r["ts_code"])
    return {
        "code": code,
        "trade_date": day,
        "sources": sources,
        "previous": previous,
        "months": months,
        "matched": matches,
        "mapped": mapped,
        "warrants": (
            {
                "count": len(receipt),
                "tonnes": sum(x["vol"] for x in receipt),
                "change": (
                    sum(x["vol_chg"] for x in receipt)
                    if all(x["vol_chg"] is not None for x in receipt)
                    else None
                ),
                "rows": [{k: r[k] for k in ("warehouse", "vol", "vol_chg")} for r in receipt],
            }
            if receipt
            else None
        ),
    }
