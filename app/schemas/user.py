from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.schemas.common import NormalizedEmail

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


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
