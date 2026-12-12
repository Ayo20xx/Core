from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.schemas.common import NormalizedEmail


class VerificationCodeCreate(BaseModel):
    email: NormalizedEmail
    code: str = Field(pattern=r"^[0-9]{6}$")


class VerificationEmailRequest(BaseModel):
    email: NormalizedEmail


class LoginRequest(BaseModel):
    email: NormalizedEmail
    password: str = Field(min_length=1, max_length=128)
    device_name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=100),
    ] | None = None

    @field_validator("device_name", mode="before")
    @classmethod
    def empty_device_name_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class UserSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    device_name: str | None
    user_agent: str | None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    is_current: bool = False
