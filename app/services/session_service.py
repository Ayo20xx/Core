import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import setting
from app.core.tokens import create_access_token
from app.exceptions.auth import InvalidRefreshToken, RefreshTokenReuseDetected
from app.models.auth_session import RefreshToken, UserSession
from app.models.user import User
from app.repositories.session_repository import SessionRepository
from app.repositories.user_repository import UserRepository


@dataclass(frozen=True)
class SessionCredentials:
    session: UserSession
    refresh_token: str
    access_token: str


@dataclass(frozen=True)
class ActiveSession:
    session: UserSession
    user: User


class SessionUsability(Enum):
    ACTIVE = auto()
    SESSION_INVALID = auto()
    USER_INVALID = auto()


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionService:
    def __init__(
        self,
        repository: SessionRepository | None = None,
        user_repository: UserRepository | None = None,
    ) -> None:
        self.repository = (
            repository if repository is not None else SessionRepository()
        )
        self.user_repository = (
            user_repository if user_repository is not None else UserRepository()
        )

    @staticmethod
    def _issue_token(
        session_row: UserSession,
        replacing_token: RefreshToken | None = None,
    ) -> str:
        raw_token = secrets.token_urlsafe(32)
        token_row = RefreshToken(
            token_hash=hash_refresh_token(raw_token),
            expires_at=session_row.expires_at,
        )
        token_row.session = session_row
        if replacing_token is not None:
            replacing_token.replaced_by = token_row
        return raw_token

    @staticmethod
    def _session_usability(
        session_row: UserSession,
        user: User | None,
        user_id: UUID,
        now: datetime,
    ) -> SessionUsability:
        if (
            session_row.user_id != user_id
            or session_row.revoked_at is not None
            or session_row.expires_at <= now
        ):
            return SessionUsability.SESSION_INVALID
        if (
            user is None
            or user.id != user_id
            or not user.is_active
            or user.email_verified_at is None
        ):
            return SessionUsability.USER_INVALID
        return SessionUsability.ACTIVE

    async def get_active_session(
        self,
        db: AsyncSession,
        session_id: UUID,
        user_id: UUID,
        now: datetime,
    ) -> ActiveSession | None:
        session_row = await self.repository.get_session(db, session_id)
        if session_row is None:
            return None

        user = await self.user_repository.get(db, user_id)
        if user is None:
            return None
        if (
            self._session_usability(session_row, user, user_id, now)
            is not SessionUsability.ACTIVE
        ):
            return None

        if session_row.last_used_at <= now - timedelta(minutes=5):
            session_row.last_used_at = now
            await db.commit()
        return ActiveSession(session=session_row, user=user)

    async def create_session(
        self,
        db: AsyncSession,
        user: User,
        device_name: str | None,
        user_agent: str | None,
    ) -> SessionCredentials:
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=setting.refresh_token_ttl_days)
        session_row = UserSession(
            user_id=user.id,
            device_name=device_name,
            user_agent=user_agent,
            expires_at=expires_at,
        )
        session_row.last_used_at = now
        raw_token = self._issue_token(session_row)
        await self.repository.add_session(db, session_row)
        await db.commit()
        return SessionCredentials(
            session=session_row,
            refresh_token=raw_token,
            access_token=create_access_token(user.id, session_row.id),
        )

    async def rotate_refresh_token(
        self,
        db: AsyncSession,
        raw_token: str,
    ) -> SessionCredentials:
        now = datetime.now(UTC)
        token_row = await self.repository.get_refresh_token_for_update(
            db,
            hash_refresh_token(raw_token),
        )
        if token_row is None:
            await db.rollback()
            raise InvalidRefreshToken

        session_row = await self.repository.get_session_for_update(
            db,
            token_row.session_id,
        )

        if token_row.used_at is not None:
            await self.repository.revoke_session(db, session_row, now)
            await db.commit()
            raise RefreshTokenReuseDetected

        if token_row.revoked_at is not None or token_row.expires_at <= now:
            await db.rollback()
            raise InvalidRefreshToken

        user = await self.user_repository.get(db, session_row.user_id)
        usability = self._session_usability(
            session_row,
            user,
            session_row.user_id,
            now,
        )
        if usability is SessionUsability.SESSION_INVALID:
            await db.rollback()
            raise InvalidRefreshToken
        if usability is SessionUsability.USER_INVALID:
            await self.repository.revoke_session(db, session_row, now)
            await db.commit()
            raise InvalidRefreshToken

        new_raw_token = self._issue_token(
            session_row,
            replacing_token=token_row,
        )
        session_row.last_used_at = now
        await self.repository.add_rotated_token(
            db,
            token_row,
            now,
        )
        await db.commit()

        return SessionCredentials(
            session=session_row,
            refresh_token=new_raw_token,
            access_token=create_access_token(
                session_row.user_id,
                session_row.id,
            ),
        )

    async def list_sessions(
        self,
        db: AsyncSession,
        user_id: UUID,
    ) -> list[UserSession]:
        return await self.repository.list_user_sessions(db, user_id)

    async def revoke_session(
        self,
        db: AsyncSession,
        session_id: UUID,
        user_id: UUID,
    ) -> bool:
        session_row = await self.repository.get_user_session_for_update(
            db,
            session_id,
            user_id,
        )
        if session_row is None:
            await db.rollback()
            return False
        await self.repository.revoke_session(
            db,
            session_row,
            datetime.now(UTC),
        )
        await db.commit()
        return True
