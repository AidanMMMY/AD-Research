"""Small, explicit US equity pilot. No remote calls during page reads."""

import json
import math
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.us_calendar import is_closed
from app.models.etf import ETFInfo, InstrumentDailyBar
from app.schemas.etf import USProfile
from app.services.venues import PILOT, SNAPSHOT, STOCKS, names

NY = ZoneInfo("America/New_York")
INSTRUMENTS = PILOT["instruments"]
ADS = {code for code, item in INSTRUMENTS.items() if item["kind"] == "ADS"}
REVIEW = json.loads(Path(__file__).with_name("us_profile_review.json").read_text())
REVIEWED_AT = datetime.fromisoformat(REVIEW["reviewed_at"])
CHECKS = REVIEW["checks"]
CANDIDATES = REVIEW["candidates"]


def eligible(code: str, now: datetime) -> dict:
    candidate = INSTRUMENTS.get(code)
    if code in CANDIDATES:
        if (
            candidate
            or code not in CHECKS
            or CHECKS[code].get("hold")
            or now < REVIEWED_AT
            or REVIEW["directory"] != PILOT["as_of"]
            or CANDIDATES[code]["kind"] != "COMMON"
        ):
            raise ValueError("candidate_not_cleared")
        candidate = CANDIDATES[code]
    if not candidate or PILOT["files"] != SNAPSHOT["files"] or PILOT["as_of"] != SNAPSHOT["as_of"]:
        raise ValueError("unreviewed_directory")
    if candidate["kind"] == "COMMON":
        # The curated local short name and the quote's legal name differ for many US stocks.
        # Verify both against the same reviewed stock/venue. Never fuzzy-match issuers.
        venue = candidate["venue"]
        suffix = " - Common Stock" if venue == "NASDAQ" else " Common Stock"
        if (
            code not in STOCKS
            or STOCKS[code][0] != venue
            or candidate["security"].removesuffix(suffix).strip() != candidate["name"]
            or not candidate["security"].endswith(suffix)
        ):
            raise ValueError("unreviewed_directory")
    directory = datetime.fromisoformat(PILOT["as_of"]).date()
    if not 0 <= (now.astimezone(NY).date() - directory).days <= 31:
        raise ValueError("refresh_directory")
    return candidate


def verify(code: str, q: dict, now: datetime) -> USProfile:
    row = eligible(code, now)
    if (
        q.get("symbol") != code.removesuffix(".US")
        or q.get("longName") != row["name"]
        or q.get("quoteType") != "EQUITY"
        or q.get("currency") != "USD"
        or q.get("exchange") != {"NASDAQ": "NMS", "NYSE": "NYQ"}[row["venue"]]
    ):
        raise ValueError("identity_mismatch")
    stamp, price = q.get("regularMarketTime"), q.get("regularMarketPrice")
    if type(stamp) is not int or not 0 < stamp <= now.timestamp():
        raise ValueError("invalid_timestamp")
    at = datetime.fromtimestamp(stamp, UTC)
    if is_closed(at.astimezone(NY).date()) or now - at > timedelta(days=5):
        raise ValueError("stale_or_closed")
    if type(price) not in (int, float) or not 0 < price < 1e8 or not math.isfinite(price):
        raise ValueError("invalid_price")
    cap = shares = None
    if row["kind"] == "COMMON":
        cap, shares = q.get("marketCap"), q.get("sharesOutstanding")
        if type(cap) is not int or not 0 < cap < 10**14:
            raise ValueError("invalid_cap")
        if type(shares) is not int or not 0 < shares < 10**14:
            raise ValueError("invalid_shares")
        # A consistency gate only. The stored cap is always the provider's direct value.
        if abs(shares * price / cap - 1) > 0.02:
            raise ValueError("basis_mismatch")
        if code in CHECKS and now >= REVIEWED_AT:
            check = CHECKS[code]
            if (
                check.get("hold")
                or not date.fromisoformat(check["as_of"])
                <= date.fromisoformat(check["filed"])
                <= at.astimezone(NY).date()
                or shares != check["shares"]
            ):
                raise ValueError("sec_shares_mismatch")
            split = q.get("lastSplitDate")
            if split is not None and (
                type(split) is not int
                or not 0 < split <= stamp
                or datetime.fromtimestamp(split, UTC).date() >= date.fromisoformat(check["as_of"])
            ):
                raise ValueError("split_needs_review")
    return USProfile(
        source="yfinance",
        kind=row["kind"],
        issuer=row["name"],
        observed_at=now,
        quote_at=at,
        price_usd=price,
        shares_outstanding=shares,
        market_cap_usd=cap,
    )


def _existing(code: str, row: ETFInfo | None) -> USProfile | None:
    if (
        not row
        or row.market != "US"
        or row.instrument_type != "STOCK"
        or row.currency != "USD"
        or row.status != "active"
        or row.name not in names(code)
    ):
        raise ValueError("unverified_existing_instrument")
    old = USProfile.model_validate(row.us_profile) if row.us_profile else None
    if old and (
        old.kind != "COMMON"
        or old.issuer != (INSTRUMENTS.get(code) or CANDIDATES[code])["name"]
        or old.quote_at.tzinfo is None
        or not old.market_cap_usd
    ):
        raise ValueError("unverified_prior_profile")
    if row.market_cap != (old.market_cap_usd if old else None):
        raise ValueError("unmanaged_cap")
    return old


def plan_common(db: Session, now: datetime) -> dict:
    """Local evidence only. Exclude ADS and preserve a four-symbol manual batch."""
    codes = sorted(code for code, data in INSTRUMENTS.items() if data["kind"] == "COMMON")
    held = {}
    if now >= REVIEWED_AT:
        for code in sorted(CANDIDATES):
            check = CHECKS.get(code)
            if not check or check.get("hold"):
                held[code] = check["hold"] if check else "missing_evidence"
            else:
                codes.append(code)
    rows = {row.code: row for row in db.scalars(select(ETFInfo).where(ETFInfo.code.in_(codes)))}
    pending, blocked, quoted = [], [], {}
    for code in codes:
        try:
            eligible(code, now)
            prior = _existing(code, rows.get(code))
        except ValueError:
            blocked.append(code)
            continue
        if prior:
            quoted[code] = prior.quote_at.astimezone(UTC).isoformat()
        else:
            pending.append(code)
    return {
        "directory_date": PILOT["as_of"],
        "reviewed_common": len(codes),
        "blocked": blocked,
        "held": held,
        "quote_times": quoted,
        "missing": pending,
        "next_missing_batch": pending[:4],
    }


CORE = ("AAPL.US", "MSFT.US", "NVDA.US", "TSLA.US")


def rotating_batch(plan, day: date):
    """Prioritize gaps. Allow one new entrant, protect stale incumbents and skip same-day work."""
    if is_closed(day):
        return []
    allowed = {code for code, item in INSTRUMENTS.items() if item["kind"] == "COMMON"} - set(CORE)
    entrants = {code for code in CANDIDATES if code in CHECKS and not CHECKS[code].get("hold")}
    stamps = plan["quote_times"]
    missing = set(plan["missing"]) - stamps.keys()
    start = REVIEWED_AT.astimezone(NY).date()
    if day < start:
        entrants.clear()
    # Use trading sessions, not calendar days: Friday→Monday must not skip three turns.
    turns = sum(not is_closed(start + timedelta(days=i)) for i in range((day - start).days))

    def rotate(group):
        codes = sorted(group)
        offset = turns % len(codes) if codes else 0
        return codes[offset:] + codes[:offset]

    prior = {
        c: datetime.fromisoformat(stamp).astimezone(NY)
        for c, stamp in stamps.items()
        if c in allowed | entrants
    }
    refresh = [c for c in sorted(prior, key=prior.get) if prior[c].date() < day]
    stale = [c for c in refresh if (day - prior[c].date()).days >= 5]
    reserve = int(bool(stale))
    if stale:
        # A permanently rejected oldest quote must not block every stale peer.
        protected = stale[turns % len(stale)]
        refresh.remove(protected)
        refresh.insert(0, protected)
    extra = rotate(missing & entrants)[:1]
    batch = rotate(missing & allowed)[: 4 - reserve - len(extra)] + extra
    return (batch + refresh)[:4]


def apply_batch(
    db: Session,
    quotes: dict[str, dict],
    now: datetime,
    *,
    admit_ads=False,
    observations: dict[str, datetime] | None = None,
    rotation_day: date | None = None,
) -> dict:
    """Transactional, bounded and safe to repeat. Caller commits after all checks pass."""
    if not 1 <= len(quotes) <= (3 if admit_ads else 4):
        raise ValueError("batch_limit")
    if any((code in ADS) != admit_ads for code in quotes):
        raise ValueError("separate_admission_required")
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(798360128)"))
    profiles = {}
    for code, q in quotes.items():
        seen = observations[code] if observations else now
        if not timedelta() <= now - seen <= timedelta(minutes=10):
            raise ValueError("expired_batch")
        profiles[code] = verify(code, q, seen)
    if admit_ads:
        recent = (
            db.query(ETFInfo)
            .filter(ETFInfo.code.in_(ADS), ETFInfo.created_at >= now - timedelta(hours=1))
            .count()
        )
    result = {}
    for code, profile in profiles.items():
        row = db.scalar(select(ETFInfo).filter_by(code=code).with_for_update())
        if admit_ads:
            if row:
                result[code] = "already_listed_untouched"
                continue
            if recent >= 3:
                raise ValueError("hourly_admission_limit")
            recent += 1
            db.add(
                ETFInfo(
                    code=code,
                    name=profile.issuer,
                    exchange=INSTRUMENTS[code]["venue"],
                    market="US",
                    instrument_type="STOCK",
                    currency="USD",
                    status="active",
                    us_profile=profile.model_dump(mode="json"),
                )
            )
            result[code] = "admitted_ads_no_cap"
            continue
        old = _existing(code, row)
        snapshot = profile.model_dump(mode="json")
        checked = code in CHECKS and profile.observed_at >= REVIEWED_AT
        local_quote = profile.quote_at.astimezone(NY)
        if rotation_day:
            if local_quote.date() != rotation_day:
                raise ValueError("wrong_quote_session")
            if not time(9, 30) <= local_quote.time() <= time(16, 5):
                raise ValueError("outside_regular_quote")
        if old and (
            profile.quote_at <= old.quote_at
            or (rotation_day and old.quote_at.astimezone(NY).date() >= rotation_day)
        ):
            result[code] = "no_newer_quote"
            continue
        if checked:
            bar = db.get(InstrumentDailyBar, (code, local_quote.date()))
            if (
                not bar
                or bar.is_synthetic
                or not bar.close
                or not math.isfinite(bar.close)
                or bar.close <= 0
            ):
                raise ValueError("missing_daily_close")
            if abs(Decimal(str(bar.close)) - Decimal(str(profile.price_usd))) >= Decimal("0.005"):
                raise ValueError("close_conflict")
            snapshot["sec_check"] = CHECKS[code]
        row.us_profile = snapshot
        row.market_cap = profile.market_cap_usd
        result[code] = ("refreshed" if old else "created") if rotation_day else "updated"
    return result
