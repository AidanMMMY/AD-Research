"""Low-cardinality events. Never persist paths, query strings, text, IPs or tokens."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint

from app.core.database import Base


class UserActivity(Base):
    __tablename__ = "user_activity"
    __table_args__ = (
        Index("ix_activity_actor_time", "user_id", "at"),
        Index("ix_activity_time", "at"),
        UniqueConstraint("user_id", "event", "bucket", name="uq_activity_sample"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    at = Column(DateTime(timezone=True), nullable=False)
    event = Column(String(32), nullable=False)
    area = Column(String(32), nullable=False)
    bucket = Column(Integer, nullable=True)
