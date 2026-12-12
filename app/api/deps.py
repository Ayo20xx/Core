from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import RedisDep
from app.core.tokens import decode_access_token
from app.db.session import get_session
from app.models.auth_session import UserSession
from app.models.user import User
from app.services.auth_service import LoginService
from app.services.session_service import SessionService

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_login_service(redis: RedisDep) -> LoginService:
    return LoginService(redis=redis)


LoginServiceDep = Annotated[LoginService, Depends(get_login_service)]

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthContext:
    user: User
    session: UserSession


async def get_auth_context(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: SessionDep,
) -> AuthContext:
    unauthorized = HTTPException(
        status_code=401,
        detail="Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized

    try:
        claims = decode_access_token(credentials.credentials)
        user_id = UUID(str(claims["sub"]))
        session_id = UUID(str(claims["sid"]))
    except (jwt.InvalidTokenError, KeyError, ValueError) as exc:
        raise unauthorized from exc

    now = datetime.now(UTC)
    active_session = await SessionService().get_active_session(
        db,
        session_id,
        user_id,
        now,
    )
    if active_session is None:
        raise unauthorized

    auth_session = active_session.session
    user = active_session.user

    return AuthContext(user=user, session=auth_session)


CurrentAuthDep = Annotated[AuthContext, Depends(get_auth_context)]
