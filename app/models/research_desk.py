"""Private, append-only research decisions and revocable two-person exchanges."""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from app.core.database import Base


def utcnow():
    return datetime.now(UTC)


class ResearchCase(Base):
    __tablename__ = "research_cases"
    __table_args__ = (Index("ix_cases_owner_due", "owner_id", "due_on"),)

    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    symbol = Column(String(20), nullable=False)
    thesis = Column(Text, nullable=False)
    target = Column(JSON(none_as_null=True))
    contrary = Column(Text, nullable=False)
    due_on = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    archived = Column(Boolean, nullable=False, default=False)
    report_cursor = Column(Integer, nullable=False, default=0)
    version = Column(Integer, nullable=False, default=1)


class ResearchReview(Base):
    __tablename__ = "research_reviews"
    id = Column(Integer, primary_key=True)
    case_id = Column(
        Integer, ForeignKey("research_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    verdict = Column(String(16), nullable=False)
    citation = Column(JSON(none_as_null=True))
    outcome = Column(String(16))
    evidence = Column(Text, nullable=False)
    original_due = Column(Date, nullable=False)
    report_id = Column(Integer, nullable=True)
    report_title = Column(String(512))
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class ResearchExchange(Base):
    __tablename__ = "research_exchanges"
    __table_args__ = (UniqueConstraint("case_id", "recipient_id", name="uq_case_recipient"),)
    id = Column(Integer, primary_key=True)
    case_id = Column(Integer, ForeignKey("research_cases.id", ondelete="CASCADE"), nullable=False)
    recipient_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    question = Column(Text, nullable=False)
    answer = Column(Text)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    answered_at = Column(DateTime(timezone=True))


class DeskPreference(Base):
    __tablename__ = "desk_preferences"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email_enabled = Column(Boolean, default=False, nullable=False)
    verified_address = Column(String(255))
    verification_hash = Column(String(64))
    verification_expires = Column(DateTime(timezone=True))
    remaining_attempts = Column(Integer)
    last_attempt = Column(Date)
    last_success = Column(Date)
