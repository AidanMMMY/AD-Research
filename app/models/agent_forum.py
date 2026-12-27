"""Frozen public references, private discussions and their append-only activity log."""

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)

from app.core.database import Base


class ForumTopic(Base):
    __tablename__ = "agent_forum_topic"
    id = Column(String(32), primary_key=True)
    owner = Column(Integer, nullable=False)
    source = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False)
    shared = Column(Boolean, nullable=False, index=True)
    # A single non-null unique value serializes forum rounds across all processes.
    active = Column(Integer, unique=True)
    updated = Column(DateTime(timezone=True), nullable=False)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class ForumEntry(Base):
    __tablename__ = "agent_forum_entry"
    topic = Column(String(32), ForeignKey("agent_forum_topic.id"), primary_key=True)
    seq = Column(Integer, primary_key=True)
    kind = Column(String(20), nullable=False)
    at = Column(DateTime(timezone=True), nullable=False)
    data = Column(JSON, nullable=False)
    # A slot belongs to a single attempt, including rejected and uncertain calls.
    day = Column(Date)
    slot = Column(Integer)
    __table_args__ = (UniqueConstraint("day", "slot", name="uq_forum_budget"),)
