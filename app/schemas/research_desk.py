"""Inputs for private research. Never accept an owner from a request."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SourceLine(Input):
    report_id: int = Field(gt=0)
    quote: str = Field(min_length=4, max_length=320)


class TrackingTarget(SourceLine):
    keyword: str = Field(min_length=2, max_length=40)


class NewCase(Input):
    target: TrackingTarget | None = None
    symbol: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,19}$")
    thesis: str = Field(min_length=1, max_length=1200)
    contrary: str = Field(min_length=1, max_length=600)
    due_on: date


class Review(Input):
    acknowledge_id: int | None = Field(default=None, gt=0)
    citation: SourceLine | None = None
    outcome: Literal["met", "partial", "missed", "unclear", "changed"] | None = None
    version: int = Field(ge=1)
    verdict: Literal["keep", "revise", "uncertain", "close"]
    evidence: str = Field(min_length=1, max_length=1500)
    due_on: date | None = None
    report_id: int | None = Field(default=None, gt=0)


class Invite(Input):
    username: str = Field(min_length=1, max_length=50)
    question: str = Field(min_length=1, max_length=400)


class Reply(Input):
    answer: str = Field(min_length=1, max_length=1000)


class MailChoice(Input):
    enabled: bool = Field(strict=True)


class ReminderAddress(Input):
    email: str = Field(min_length=3, max_length=255)


class ReminderProof(ReminderAddress):
    code: str = Field(pattern=r"^[0-9]{6}$")
