"""Authentication-related Pydantic schemas."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DisplayName(BaseModel):
    nickname: str | None = Field(None, max_length=32)

    @field_validator("nickname")
    @classmethod
    def clean_nickname(cls, value):
        if value is None:
            return None
        if not value.isprintable():
            raise ValueError("昵称不能包含控制字符")
        return value.strip() or None


class ProfileUpdate(DisplayName):
    model_config = ConfigDict(extra="forbid")
    nickname: str | None = Field(..., max_length=32)


class UserResponse(BaseModel):
    nickname: str | None = None
    id: int
    username: str
    role: str
    # True ⇒ the frontend forces a redirect to /change-password until the
    # user sets a new password. Defaults False for backward compatibility
    # with older rows/clients.
    must_change_password: bool = False


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str = Field(..., description="Short-lived JWT (15 min)")
    refresh_token: str = Field(..., description="Long-lived token for renewal (30 days)")
    token_type: str = "bearer"
    user: UserResponse


class RefreshRequest(BaseModel):
    refresh_token: str


# ── Self-service registration (2026-10-25 design §3.2) ──
# Field formats (email regex / username ^[a-zA-Z0-9_]{3,30}$ / password
# policy) are enforced in the endpoints via app.services.password_policy
# and app.services.registration_service so all paths share one rule.


class RegisterRequest(BaseModel):
    email: str
    username: str
    password: str


class VerifyRegistrationRequest(BaseModel):
    email: str
    code: str


class ResendVerificationRequest(BaseModel):
    email: str


# ── Password reset (2026-10-25, reuses the registration OTP machinery) ──


class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    """Proof of mailbox ownership + the new password.

    Two mutually exclusive proof modes:
      * code mode — ``email`` + ``code`` (typed from the email body);
      * token mode — ``token`` (the JWT carried by the email's primary
        button via GET /auth/reset-link → /reset-password?token=…), no code
        needed. The password policy is enforced in the endpoint via
        app.services.password_policy like every other password path.
    """

    new_password: str
    email: str | None = None
    code: str | None = None
    token: str | None = None


class CheckUsernameResponse(BaseModel):
    available: bool
    suggestions: list[str] | None = None


class ChangePasswordRequest(BaseModel):
    """Self-service password change for the logged-in user."""

    old_password: str = Field(..., min_length=1)
    # Policy (>=12 chars, letter + digit) is enforced in the endpoint via
    # app.services.password_policy so all password paths share one rule.
    new_password: str


class ChangePasswordResponse(BaseModel):
    """New session tokens keep the current session alive after rotation."""

    detail: str
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshResponse(BaseModel):
    access_token: str
    refresh_token: str = Field(..., description="Rotated refresh token; the old one is revoked")
    token_type: str = "bearer"


class RegisterDeviceRequest(BaseModel):
    device_name: str = Field(..., description="e.g. 'iPhone 16 Pro'")
    platform: str = Field(default="ios", description="ios / android / web")
    push_token: str | None = Field(default=None, description="APNs or FCM device token")


class DeviceResponse(BaseModel):
    id: int
    device_name: str
    platform: str
    last_active_at: datetime
    created_at: datetime

    class Config:
        from_attributes = True
