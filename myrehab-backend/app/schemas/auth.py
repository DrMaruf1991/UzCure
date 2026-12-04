"""
Auth Schemas
============
Pydantic models for authentication endpoint validation.
"""

import re
from datetime import datetime
from typing import Optional, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ResendOTPRequest(BaseModel):
    """Request to resend OTP for a specific auth flow."""

    flow: Literal["register", "password_reset"] = Field(...)
    registration_id: Optional[str] = Field(default=None, min_length=8, max_length=64)
    phone: Optional[str] = Field(
        default=None, min_length=9, max_length=20, description="Phone number"
    )

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        cleaned = re.sub(r"[\s()+-]", "", v)
        if not cleaned.isdigit():
            raise ValueError("Phone number must contain only digits")
        if len(cleaned) < 9 or len(cleaned) > 15:
            raise ValueError("Phone number must be 9-15 digits")
        return v

    @model_validator(mode="after")
    def validate_flow_payload(self):
        if self.flow == "register" and not self.registration_id:
            raise ValueError("registration_id is required when flow=register")
        if self.flow == "password_reset" and not self.phone:
            raise ValueError("phone is required when flow=password_reset")
        return self


class LoginRequest(BaseModel):
    """Login request — phone number and password."""

    phone: str = Field(..., min_length=9, max_length=20, description="Phone number")
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        v = v.strip()
        cleaned = re.sub(r"[\s()+-]", "", v)
        if not cleaned.isdigit() or not (9 <= len(cleaned) <= 15):
            raise ValueError("Phone number must be 9-15 digits")
        return v


class WorkspaceAccessRequest(BaseModel):
    """Select an explicitly configured clinical reviewer account."""

    # Role-only (owner, 2026-10-09): the per-language doctor workspace option
    # was removed end to end; an unknown field is refused, never ignored.
    model_config = ConfigDict(extra="forbid")

    role: Literal[
        "doctor",
        "clinic_admin",
        "nurse",
        "patient",
        "caregiver",
        "system_admin",  # Endpoint requires the explicit staging-only capability.
        # Family doctor. Distinct from "doctor": a specialist reaches patients
        # through a DoctorPatient assignment, a GP through territorial
        # responsibility for the community they serve.
        "gp",
    ]


class RegisterRequest(BaseModel):
    """Registration request — phone-based."""

    phone: str = Field(..., min_length=9, max_length=20)
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    full_name: str = Field(..., min_length=2, max_length=100)
    role: Literal["patient", "doctor"] = Field(default="patient")

    @field_validator("password", "confirm_password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if not any(c.isupper() for c in v):
            raise ValueError("Password must contain at least one uppercase letter")
        if not any(c.islower() for c in v):
            raise ValueError("Password must contain at least one lowercase letter")
        if not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one digit")
        return v

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        cleaned = re.sub(r"[\s()+-]", "", v)
        if not cleaned.isdigit() or not (9 <= len(cleaned) <= 15):
            raise ValueError("Phone number must be 9-15 digits")
        return v

    @model_validator(mode="after")
    def validate_registration(self):
        if self.confirm_password and self.password != self.confirm_password:
            raise ValueError("password and confirm_password must match")
        return self


class RegisterVerifyRequest(BaseModel):
    """Finalize registration using OTP from /register step."""

    registration_id: str = Field(..., min_length=8, max_length=64)
    otp: str = Field(..., min_length=6, max_length=6)

    @field_validator("otp")
    @classmethod
    def validate_otp(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError("OTP must contain only digits")
        return v


class TokenResponse(BaseModel):
    """Token response.

    The bearer tokens are present only for a service whose clients store them (the
    mobile service). The web service answers token_type="cookie" without them (W-11):
    its session lives in HttpOnly cookies only.
    """

    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in: int = Field(
        ...,
        ge=60,
        description="Access-token lifetime in seconds, derived from server configuration.",
    )
    user_id: int
    role: str
    current_clinic_id: Optional[int] = None
    current_clinic_slug: Optional[str] = None
    phone_verified: bool = False
    workspace_read_only: bool = False
    must_change_password: bool = False
    # Browser clients on a separate origin cannot read the API-domain cookie.
    # Returning the same non-secret double-submit token lets the SPA echo it.
    csrf_token: Optional[str] = None


class WorkspaceSessionResponse(BaseModel):
    """Cookie-authenticated web session: the bearer tokens live ONLY in HttpOnly cookies.

    Root (external audit 2026-10-10): /auth/workspace-access set HttpOnly cookies
    AND echoed access_token/refresh_token in the JSON body, so any script that
    could read the response (XSS, an extension, a logging proxy) obtained the
    credentials HttpOnly exists to hide. The web reads only the fields below.
    """

    token_type: str = "cookie"
    expires_in: int = Field(..., ge=60)
    user_id: int
    role: str
    current_clinic_id: Optional[int] = None
    current_clinic_slug: Optional[str] = None
    phone_verified: bool = False
    workspace_read_only: bool = False
    must_change_password: bool = False
    csrf_token: Optional[str] = None


class RefreshTokenRequest(BaseModel):
    """Refresh token request.

    The token is optional in the body so web clients can omit it and let
    the server read it from the httpOnly ``mr_rt`` cookie. Mobile clients
    keep posting it in the body as before.
    """

    refresh_token: Optional[str] = None


class ForgotPasswordRequest(BaseModel):
    """Request OTP for password reset (phone-only)."""

    phone: str = Field(..., min_length=9, max_length=20)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        cleaned = re.sub(r"[\s()+-]", "", v)
        if not cleaned.isdigit() or not (9 <= len(cleaned) <= 15):
            raise ValueError("Phone number must be 9-15 digits")
        return v


class VerifyPasswordResetOTPRequest(BaseModel):
    """Verify the SMS OTP before allowing a password change."""

    phone: str = Field(..., min_length=9, max_length=20)
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        cleaned = re.sub(r"[\s()+-]", "", v)
        if not cleaned.isdigit() or not (9 <= len(cleaned) <= 15):
            raise ValueError("Phone number must be 9-15 digits")
        return v


class TemporaryCredentialsResponse(BaseModel):
    """Shown once. There is no endpoint that returns it again."""

    login: str
    temporary_password: str
    password_expires_at: datetime
    must_change_password: bool = True


class ResetPasswordRequest(BaseModel):
    """Set a new password using the proof returned after OTP verification."""

    reset_token: str = Field(..., min_length=32, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password", "confirm_new_password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if not any(c.isupper() for c in v):
            raise ValueError("Password must contain at least one uppercase letter")
        if not any(c.islower() for c in v):
            raise ValueError("Password must contain at least one lowercase letter")
        if not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one digit")
        return v

    @model_validator(mode="after")
    def validate_passwords_match(self):
        if self.new_password != self.confirm_new_password:
            raise ValueError("new_password and confirm_new_password must match")
        return self
