"""User management Pydantic schemas."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field, field_validator

from app.schemas.auth import DisplayName
from app.services.registration_service import normalize_email, validate_email_format


class UserAdminResponse(BaseModel):
    """Full user response for admin management."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    nickname: str | None = None
    role: str
    is_active: bool
    must_change_password: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    email: str | None = None
    mail_tester: bool = False
    reset_notice: bool = False
    delivery: Literal["pending", "sending", "sent", "failed", "completed"] | None = Field(
        None, validation_alias="opening_status"
    )
    opening_version: int | None = None
    opening_attempted_at: datetime | None = None
    opening_expires_at: datetime | None = None

    @field_validator("opening_attempted_at", "opening_expires_at")
    @classmethod
    def normalize_time(cls, value):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value

    @computed_field
    @property
    def resend_after(self) -> datetime | None:
        if not self.opening_attempted_at or self.delivery in (None, "completed", "pending"):
            return None
        # Recover a worker crash without enabling a second in-flight submission.
        return self.opening_attempted_at + timedelta(
            seconds=300 if self.delivery == "sending" else 60
        )


class UserCreateRequest(DisplayName):
    """The server owns credential creation. Accept the old email field for stale tabs."""

    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=50)
    email: str = Field(validation_alias=AliasChoices("email", "notification_email"))
    role: Literal["admin", "user"] = "user"
    is_active: bool = True

    @field_validator("username")
    @classmethod
    def valid_username(cls, value: str) -> str:
        if not value.isprintable() or value.strip() != value or not value or "@" in value:
            raise ValueError("请核对用户名")
        return value

    @field_validator("email")
    @classmethod
    def valid_address(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("请核对邮箱")
        email = normalize_email(value)
        local, _, domain = email.partition("@")
        if (
            len(email) > 254
            or validate_email_format(email)
            or len(local) > 64
            or local.startswith(".")
            or local.endswith(".")
            or ".." in local
            or any(
                not part or len(part) > 63 or part.startswith("-") or part.endswith("-")
                for part in domain.split(".")
            )
        ):
            raise ValueError("请核对邮箱")
        return email


class OpeningResendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)


class UserUpdateRequest(DisplayName):
    """Request to update an existing user."""

    model_config = ConfigDict(extra="forbid")
    username: str | None = Field(None, min_length=1, max_length=50)
    email: str | None = None
    role: Literal["admin", "user"] | None = None
    is_active: bool | None = None
    expected_updated_at: datetime | None = None

    @field_validator("username")
    @classmethod
    def valid_username(cls, value):
        if value is None:
            raise ValueError("请输入用户名")
        return UserCreateRequest.valid_username(value)

    @field_validator("email")
    @classmethod
    def valid_address(cls, value):
        if value is None:
            raise ValueError("请输入邮箱")
        return UserCreateRequest.valid_address(value)


class PasswordResetRequest(BaseModel):
    """Bind confirmation to the identity shown by the administrator's browser."""

    model_config = ConfigDict(extra="forbid")
    email: str | None = None
    username: str | None = None
    version: int | None = Field(None, ge=0)


class MailSampleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int
    email: str
