from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    AfterValidator,
    Field,
    StringConstraints,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
NormalizedEmail = Annotated[EmailStr, AfterValidator(lambda value: value.lower())]


class UsersCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: NormalizedEmail
    first_name: Name
    last_name: Name
    password: str = Field(min_length=12, max_length=128)

class UsersRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: EmailStr
    first_name: str
    last_name: str
    email_verified_at: datetime | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class VerificationCodeCreate(BaseModel):
    email: NormalizedEmail
    code: str = Field(pattern=r"^[0-9]{6}$")


class VerificationEmailRequest(BaseModel):
    email: NormalizedEmail


class LoginRequest(BaseModel):
    email: NormalizedEmail
    password: str = Field(min_length=1, max_length=128)
    device_name: str | None = Field(default=None, max_length=100)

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
