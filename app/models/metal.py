"""Append-only, per-source observations, separate from the continuous series."""

from sqlalchemy import JSON, Column, Date, DateTime, String, func

from app.core.database import Base


class MetalObservation(Base):
    __tablename__ = "metal_observation"
    code = Column(String(4), primary_key=True)
    trade_date = Column(Date, primary_key=True)
    dataset = Column(String(24), primary_key=True)
    digest = Column(String(64), primary_key=True)
    observed = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    payload = Column(JSON, nullable=False)
