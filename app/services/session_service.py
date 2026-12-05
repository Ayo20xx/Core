from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import secrets
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import auth_setting
from app.core.tokens import create_access_token
from app.exceptions.auth import InvalidRefreshToken, RefreshTokenReuseDetected
from app.models.auth_session import RefreshToken, UserSession
from app.models.user import User
from app.repositories.session_repository import SessionRepository


@dataclass(frozen=True)
class SessionCredentials:
    session: UserSession
    refresh_token: str
    access_token: str


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionService:
    def __init__(self, repository: SessionRepository | None = None) -> None:
        self.repository = repository or SessionRepository()

    async def create_session(
        self,
        db: AsyncSession,
        user: User,
        device_name: str | None,
        user_agent: str | None,
    ) -> SessionCredentials:
        now = datetime.now(UTC)
        expires_at = now + timedelta(days=auth_setting.refresh_token_ttl_days)
        session_row = UserSession(
            id=uuid4(),
            user_id=user.id,
            device_name=device_name,
            user_agent=user_agent,
            created_at=now,
            last_used_at=now,
            expires_at=expires_at,
        )
        raw_token = secrets.token_urlsafe(32)
        token_row = RefreshToken(
            id=uuid4(),
            session_id=session_row.id,
            token_hash=hash_refresh_token(raw_token),
            created_at=now,
            expires_at=expires_at,
        )
        await self.repository.add_session(db, session_row, token_row)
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
        if session_row is None:
            await db.rollback()
            raise InvalidRefreshToken

        if token_row.used_at is not None:
            await self.repository.revoke_session(db, session_row, now)
            await db.commit()
            raise RefreshTokenReuseDetected

        if (
            token_row.revoked_at is not None
            or session_row.revoked_at is not None
            or token_row.expires_at <= now
            or session_row.expires_at <= now
        ):
            await db.rollback()
            raise InvalidRefreshToken

        user = await self.repository.get_user(db, session_row.user_id)
        if user is None or not user.is_active or user.email_verified_at is None:
            await self.repository.revoke_session(db, session_row, now)
            await db.commit()
            raise InvalidRefreshToken

        new_raw_token = secrets.token_urlsafe(32)
        new_token_id = uuid4()
        new_token_row = RefreshToken(
            id=new_token_id,
            session_id=session_row.id,
            token_hash=hash_refresh_token(new_raw_token),
            created_at=now,
            expires_at=session_row.expires_at,
        )
        await self.repository.add_rotated_token(
            db,
            token_row,
            new_token_row,
            session_row,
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
