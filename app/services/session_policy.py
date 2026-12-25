"""Session lifetime is anchored to authentication, not token rotation."""

from datetime import UTC, datetime, timedelta

from app.config import auth_settings


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def limits(role: str) -> tuple[int, int]:
    if role == "admin":
        return auth_settings.ADMIN_IDLE_MINUTES, auth_settings.ADMIN_MAX_HOURS
    return auth_settings.SESSION_IDLE_MINUTES, auth_settings.SESSION_MAX_HOURS


def deadline(session, role: str) -> datetime:
    idle, hours = limits(role)
    origin = utc(session.created_at)
    last = utc(session.last_interaction_at or session.created_at)
    return min(
        utc(session.expires_at), origin + timedelta(hours=hours), last + timedelta(minutes=idle)
    )
