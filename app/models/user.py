"""User account model."""

from datetime import UTC, datetime

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, false, func

from app.core.database import Base


class User(Base):
    """Platform user account."""

    __tablename__ = "users"
    # Unique *index* (not inline unique=True) so the constraint name stays
    # aligned with the Alembic migration; multiple NULL emails are allowed
    # in both PostgreSQL and SQLite.
    id = Column(Integer, primary_key=True, autoincrement=True, comment="User ID")
    username = Column(String(50), nullable=False, unique=True, comment="Login username")
    __table_args__ = (
        Index("uq_users_email", "email", unique=True),
        Index("uq_users_username_folded", func.lower(func.trim(username)), unique=True),
    )

    @classmethod
    def matches_name(cls, value: str):
        # Use the database's case mapping on both sides, including the unique index.
        return func.lower(func.trim(cls.username)) == func.lower(value.strip())

    @classmethod
    def matches_login(cls, value: str):
        name = cls.matches_name(value)
        if "@" not in value:
            return name
        # Legacy names may contain @. Never prefer one account over another.
        return name | (func.lower(func.trim(cls.email)) == value.strip().lower())

    nickname = Column(String(32), nullable=True)
    password_hash = Column(String(255), nullable=False, comment="Bcrypt password hash")
    role = Column(String(20), nullable=False, default="user", comment="User role")
    is_active = Column(Boolean, default=True, nullable=False, comment="Is active")
    # True ⇒ the user must set a new password on next login (set when an
    # admin creates the account or resets its password; cleared by
    # POST /auth/change-password). server_default keeps existing rows False.
    must_change_password = Column(
        Boolean,
        nullable=False,
        server_default=false(),
        comment="Must change password on next login",
    )
    # Self-registration (2026-10-25): email identity + verification gate.
    # NULL for legacy/admin-created accounts — the login gate only applies
    # when registration is enabled AND the row has an email whose
    # verified_at is still NULL.
    email = Column(
        String(255),
        nullable=True,
        comment="Account email (self-registration identity)",
    )
    email_verified_at = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the account email was verified",
    )
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="Creation time",
    )
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        comment="Last update time",
    )

    mail_tester = Column(Boolean, nullable=False, server_default=false(), default=False)
    reset_notice = Column(Boolean, nullable=False, server_default=false(), default=False)
    # Null identifies accounts without an invitation or reset. Version is
    # an optimistic concurrency marker, never a login proof.
    opening_status = Column(String(16), nullable=True)
    opening_version = Column(Integer, nullable=True)
    opening_attempted_at = Column(DateTime(timezone=True), nullable=True)
    opening_expires_at = Column(DateTime(timezone=True), nullable=True)

    @property
    def opening_pending(self) -> bool:
        return self.opening_status not in (None, "completed")

    @property
    def opening_allowed(self) -> bool:
        if not self.opening_pending:
            return True
        if (
            not self.must_change_password
            or self.opening_status != "sent"
            or not self.opening_expires_at
        ):
            return False
        expires = self.opening_expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return expires > datetime.now(UTC)
