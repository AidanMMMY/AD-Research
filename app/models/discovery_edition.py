"""Append-only, one frozen research edition per market and completed week."""

from sqlalchemy import JSON, Column, Date, DateTime, String

from app.core.database import Base


class DiscoveryEdition(Base):
    __tablename__ = "discovery_edition"
    market = Column(String(8), primary_key=True)
    week = Column(Date, primary_key=True)
    published_at = Column(DateTime(timezone=True), nullable=False)
    content = Column(JSON, nullable=False)
