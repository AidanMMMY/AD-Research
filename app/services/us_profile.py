"""Small, explicit US equity pilot. No remote calls during page reads."""

import math
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.us_calendar import is_closed
from app.models.etf import ETFInfo
from app.schemas.etf import USProfile
from app.services.venues import PILOT, SNAPSHOT, names

NY = ZoneInfo("America/New_York")
INSTRUMENTS = PILOT["instruments"]
ADS = {code for code, item in INSTRUMENTS.items() if item["kind"] == "ADS"}


def eligible(code: str, now: datetime) -> dict:
    candidate = INSTRUMENTS.get(code)
    if not candidate or PILOT["files"] != SNAPSHOT["files"] or PILOT["as_of"] != SNAPSHOT["as_of"]:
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


def apply_batch(
    db: Session,
    quotes: dict[str, dict],
    now: datetime,
    *,
    admit_ads=False,
    observations: dict[str, datetime] | None = None,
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
        if row.market_cap != (old.market_cap_usd if old else None):
            raise ValueError("unmanaged_cap")
        if old and profile.quote_at <= old.quote_at:
            result[code] = "no_newer_quote"
            continue
        row.us_profile = profile.model_dump(mode="json")
        row.market_cap = profile.market_cap_usd
        result[code] = "updated"
    return result
