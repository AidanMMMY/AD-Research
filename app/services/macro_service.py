"""Macro indicator data service.

Wraps the ``MacroIndicator`` ORM model and provides:

* ``list_indicators`` — paginated, filtered list of observations.
* ``list_codes`` — distinct indicator codes for filter dropdowns.
* ``latest_snapshot`` — one row per (code, region) with the most
  recent value.
* ``upsert_observations`` — idempotent insert via the unique
  constraint on (code, region, period, source). Used by the
  scheduler / manual-refresh pipeline.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session

from app.models.macro import MacroIndicator


class MacroDataService:
    """Read/write helpers for macro indicator observations."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ── read-side ────────────────────────────────────────────────

    def list_indicators(
        self,
        region: str | None = None,
        code: str | None = None,
        start_period: date | None = None,
        end_period: date | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """Return a paginated, filtered list of macro observations."""
        if page < 1:
            page = 1
        if page_size < 1 or page_size > 200:
            page_size = 50

        stmt = select(MacroIndicator)
        count_stmt = select(func.count(MacroIndicator.id))

        if region:
            stmt = stmt.where(MacroIndicator.region == region)
            count_stmt = count_stmt.where(MacroIndicator.region == region)
        if code:
            stmt = stmt.where(MacroIndicator.code == code)
            count_stmt = count_stmt.where(MacroIndicator.code == code)
        if start_period:
            stmt = stmt.where(MacroIndicator.period >= start_period)
            count_stmt = count_stmt.where(MacroIndicator.period >= start_period)
        if end_period:
            stmt = stmt.where(MacroIndicator.period <= end_period)
            count_stmt = count_stmt.where(MacroIndicator.period <= end_period)

        stmt = stmt.order_by(
            MacroIndicator.period.desc(),
            MacroIndicator.code.asc(),
        )

        total = self.db.execute(count_stmt).scalar() or 0
        rows = (
            self.db.execute(stmt.offset((page - 1) * page_size).limit(page_size))
            .scalars()
            .all()
        )

        return {
            "items": [_to_out(row) for row in rows],
            "total": int(total),
            "page": page,
            "page_size": page_size,
        }

    def list_codes(self, region: str | None = None) -> list[dict[str, Any]]:
        """Return one entry per distinct (code, region) plus its latest value."""
        stmt = select(
            MacroIndicator.code,
            MacroIndicator.region,
            MacroIndicator.name_zh,
            MacroIndicator.name_en,
            MacroIndicator.unit,
            MacroIndicator.source,
        ).group_by(
            MacroIndicator.code,
            MacroIndicator.region,
            MacroIndicator.name_zh,
            MacroIndicator.name_en,
            MacroIndicator.unit,
            MacroIndicator.source,
        )
        if region:
            stmt = stmt.where(MacroIndicator.region == region)
        rows = self.db.execute(stmt).all()

        latest_period_subq = (
            select(
                MacroIndicator.code,
                MacroIndicator.region,
                MacroIndicator.source, MacroIndicator.unit,
                func.max(MacroIndicator.period).label("latest_period"),
            )
            .group_by(MacroIndicator.code, MacroIndicator.region, MacroIndicator.source, MacroIndicator.unit)
        )
        if region:
            latest_period_subq = latest_period_subq.where(MacroIndicator.region == region)
        latest_period_subq = latest_period_subq.subquery()

        latest_stmt = (
            select(MacroIndicator)
            .join(
                latest_period_subq,
                (MacroIndicator.code == latest_period_subq.c.code)
                & (MacroIndicator.region == latest_period_subq.c.region)
                & (MacroIndicator.source == latest_period_subq.c.source)
                & (MacroIndicator.unit == latest_period_subq.c.unit)
                & (MacroIndicator.period == latest_period_subq.c.latest_period),
            )
        )
        latest_rows = {
            (r.code, r.region, r.source, r.unit): r for r in self.db.execute(latest_stmt).scalars().all()
        }

        result: list[dict[str, Any]] = []
        for code, region_v, name_zh, name_en, unit, source in rows:
            latest = latest_rows.get((code, region_v, source, unit))
            result.append(
                {
                    "code": code,
                    "region": region_v,
                    "name_zh": name_zh,
                    "name_en": name_en,
                    "unit": unit,
                    "source": source,
                    "latest_period": latest.period if latest else None,
                    "latest_value": latest.value if latest else None,
                }
            )
        result.sort(key=lambda x: (x["region"], x["code"]))
        return result

    def latest_snapshot(self, region: str | None = None) -> dict[str, Any]:
        """Return one row per (code, region) — the most recent observation.

        Also surfaces ``prev_value`` (the second-most-recent observation
        for the same code) and ``change_pct`` so dashboard tiles can show
        day-over-day moves without a separate per-code series call.

        When multiple sources have data for the same code on the same day,
        the tie-breaker prefers ``yfinance``/``akshare`` over ``fred``
        alphabetically so the real-time pipeline wins over the slower
        FRED publication.
        """
        ranked = select(
            MacroIndicator,
            func.row_number()
            .over(
                partition_by=[
                    MacroIndicator.code, MacroIndicator.region,
                    MacroIndicator.source, MacroIndicator.unit,
                ],
                order_by=desc(MacroIndicator.period),
            )
            .label("period_rank"),
        )
        if region:
            ranked = ranked.where(MacroIndicator.region == region)
        ranked = ranked.cte("ranked")

        stmt = (
            select(ranked)
            .where(ranked.c.period_rank <= 2)
            .order_by(ranked.c.code, ranked.c.period.desc(), ranked.c.source.desc())
        )
        rows = self.db.execute(stmt).mappings().all()

        # Group the top-2 periods per code and compute the previous value.
        by_code: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in rows:
            key = (row["code"], row["region"])
            by_code.setdefault(key, []).append(row)

        items: list[dict[str, Any]] = []
        for key in sorted(by_code):
            group = sorted(by_code[key], key=lambda r: r["period"], reverse=True)
            latest = group[0]
            # Prior observations from another provider can represent a different instrument.
            prev = next((r for r in group[1:] if r["source"] == latest["source"]
                         and r["unit"] == latest["unit"]), None)
            prev_value = prev["value"] if prev else None
            change_pct = None
            if (
                latest["value"] is not None
                and prev_value is not None
                and prev_value != 0
            ):
                change_pct = round(
                    (latest["value"] - prev_value) / prev_value * 100.0, 6
                )
            items.append(_to_latest(latest, prev_value=prev_value, change_pct=change_pct))

        return {"items": items, "region": region}

    def recent_series(self, codes: list[str]) -> dict[str, dict[str, Any]]:
        """Read at most 30 periods per code in one query, without splicing sources."""
        m = MacroIndicator
        rank = func.row_number().over(
            partition_by=[m.code, m.region, m.source], order_by=m.period.desc()
        )
        ranked = select(m, rank.label("n")).where(m.code.in_(codes)).subquery()
        stmt = (
            select(ranked)
            .where(ranked.c.n <= 30)
            .order_by(
                ranked.c.code,
                ranked.c.period.desc(),
                ranked.c.source.desc(),
                ranked.c.region,
            )
        )
        result = {}
        for row in self.db.execute(stmt).mappings():
            code = row["code"]
            if code not in result:
                result[code] = {
                    k: row[k] for k in ("code", "name_zh", "name_en", "unit", "region", "source")
                }
                result[code]["points"] = []
            item = result[code]
            if (item["source"], item["region"], item["unit"]) == (
                row["source"], row["region"], row["unit"]
            ):
                item["points"].append({"period": row["period"], "value": row["value"]})
        for item in result.values():
            item["points"].reverse()
        return result

    def get_series(
        self,
        code: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 500,
        source: str | None = None,
        region: str | None = None,
    ) -> dict[str, Any] | None:
        """Read a single source, region and unit. Never substitute a missing selection."""
        candidates = self.db.query(MacroIndicator).filter(MacroIndicator.code == code)
        if source:
            candidates = candidates.filter(MacroIndicator.source == source)
        if region:
            candidates = candidates.filter(MacroIndicator.region == region)
        first_row = candidates.order_by(
            MacroIndicator.period.desc(), MacroIndicator.source.desc(), MacroIndicator.region
        ).first()
        if first_row is None:
            return None

        stmt = (
            select(MacroIndicator)
            .where(MacroIndicator.code == code)
            .where(MacroIndicator.region == first_row.region)
            .where(MacroIndicator.source == first_row.source)
            .where(MacroIndicator.unit == first_row.unit)
        )
        if start_date:
            stmt = stmt.where(MacroIndicator.period >= start_date)
        if end_date:
            stmt = stmt.where(MacroIndicator.period <= end_date)
        stmt = stmt.order_by(MacroIndicator.period.desc()).limit(limit)

        # Fetch the MOST RECENT `limit` points (callers render the tail and
        # compute day-over-day change from it), then present ascending.
        rows = list(reversed(self.db.execute(stmt).scalars().all()))
        return {
            "code": first_row.code,
            "region": first_row.region,
            "name_zh": first_row.name_zh,
            "name_en": first_row.name_en,
            "unit": first_row.unit or "",
            "source": first_row.source,
            "points": [
                {"period": r.period, "value": float(r.value)}
                for r in rows
                if r.period is not None and r.value is not None
            ],
        }

    # ── write-side ───────────────────────────────────────────────

    def upsert_observations(
        self,
        region: str,
        source: str,
        observations: list[dict[str, Any]],
    ) -> int:
        """Idempotent upsert of observations.

        Each observation dict must contain ``code``, ``period`` (date or
        ``YYYY-MM-DD`` string), ``value``, ``name_zh``, and optionally
        ``name_en`` / ``unit``.

        Returns the number of rows processed (upsert count from the DB).
        """
        if not observations:
            return 0

        rows: list[dict[str, Any]] = []
        for obs in observations:
            period = obs.get("period")
            if isinstance(period, str):
                period = datetime.strptime(period, "%Y-%m-%d").date()
            if period is None:
                continue
            rows.append(
                {
                    "code": obs["code"],
                    "region": region,
                    "name_zh": obs.get("name_zh", obs["code"]),
                    "name_en": obs.get("name_en"),
                    "unit": obs.get("unit", ""),
                    "period": period,
                    "value": float(obs["value"]),
                    "source": source,
                }
            )

        if not rows:
            return 0

        # MySQL ON DUPLICATE KEY UPDATE keeps the upsert atomic; for
        # SQLite (tests) we fall back to a merge-then-update so the
        # unique-constraint conflict is still handled.
        bind = self.db.get_bind()
        dialect = bind.dialect.name if bind is not None else ""
        if dialect.startswith("mysql"):
            stmt = mysql_insert(MacroIndicator).values(rows)
            upsert = stmt.on_duplicate_key_update(
                value=stmt.inserted.value,
                name_zh=stmt.inserted.name_zh,
                name_en=stmt.inserted.name_en,
                unit=stmt.inserted.unit,
                fetched_at=func.now(),
            )
            self.db.execute(upsert)
        else:
            # Generic dialect: read existing keys then insert/update per row.
            for row in rows:
                existing = (
                    self.db.query(MacroIndicator)
                    .filter(
                        MacroIndicator.code == row["code"],
                        MacroIndicator.region == row["region"],
                        MacroIndicator.period == row["period"],
                        MacroIndicator.source == row["source"],
                    )
                    .first()
                )
                if existing is None:
                    self.db.add(MacroIndicator(**row))
                else:
                    existing.value = row["value"]
                    existing.name_zh = row["name_zh"]
                    existing.name_en = row["name_en"]
                    existing.unit = row["unit"]
                    existing.fetched_at = datetime.utcnow()
        self.db.commit()
        return len(rows)


def _to_out(row: MacroIndicator) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "region": row.region,
        "name_zh": row.name_zh,
        "name_en": row.name_en,
        "unit": row.unit,
        "period": row.period.isoformat() if row.period else None,
        "value": row.value,
        "source": row.source,
        "fetched_at": row.fetched_at.isoformat() if row.fetched_at else None,
    }


def _to_latest(
    row: Any,
    prev_value: float | None = None,
    change_pct: float | None = None,
) -> dict[str, Any]:
    period_date: date | None = row["period"]
    fetched_at_dt: datetime | None = row["fetched_at"]
    freshness_hint = _compute_freshness_hint(
        source=row["source"],
        period=period_date,
        fetched_at=fetched_at_dt,
        code=row["code"],
    )
    return {
        "code": row["code"],
        "region": row["region"],
        "name_zh": row["name_zh"],
        "name_en": row["name_en"],
        "unit": row["unit"],
        "source": row["source"],
        "period": period_date.isoformat() if period_date else None,
        "value": row["value"],
        "prev_value": prev_value,
        "change_pct": change_pct,
        "fetched_at": fetched_at_dt.isoformat() if fetched_at_dt else None,
        "freshness_hint": freshness_hint,
    }


def _compute_freshness_hint(
    source: str | None,
    period: date | None,
    fetched_at: datetime | None,
    code: str = "",
) -> str | None:
    """Conservative observation-age checks. Re-fetching old records does not refresh them."""
    if not source or not period:
        return None
    days = (datetime.now(ZoneInfo("Asia/Shanghai")).date() - period).days
    if source.lower() in {"akshare", "eastmoney", "tushare", "nbs"}:
        if code.startswith("shibor_"):
            threshold = 14
        elif code in {"gdp_yoy", "gdp_ytd_yoy"}:
            threshold = 160
        elif code in {"cpi_yoy", "cpi_mom", "ppi_yoy", "m2_yoy", "pmi_manufacturing"}:
            threshold = 75
        else:
            return None  # Event-driven policy rates have no fixed publication interval.
    elif source.lower() == "fred" and code in {
        "global_usdjpy", "global_dxy", "usd_cny", "usd_eur",
        "global_wti", "global_brent", "global_sp500", "global_nasdaq", "global_dow",
        "us_vix", "us_dgs2", "us_dgs10", "us_dgs30",
    }:
        threshold = 14
    else:
        return None
    if days <= threshold:
        return None
    return f"最近记录 {period.isoformat()}，距今 {days} 天，已超过 {threshold} 天复核阈值。仅作历史参考。"
