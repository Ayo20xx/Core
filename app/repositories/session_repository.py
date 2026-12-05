from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auth_session import RefreshToken, UserSession
from app.models.user import User


class SessionRepository:
    async def add_session(
        self,
        session: AsyncSession,
        session_row: UserSession,
        token_row: RefreshToken,
    ) -> None:
        if session_row.user_agent is not None:
            session_row.user_agent = session_row.user_agent[:512]
        session.add(session_row)
        await session.flush()
        session.add(token_row)

    async def get_refresh_token_for_update(
        self,
        session: AsyncSession,
        token_hash: str,
    ) -> RefreshToken | None:
        result = await session.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_session_for_update(
        self,
        session: AsyncSession,
        session_id: UUID,
    ) -> UserSession | None:
        result = await session.execute(
            select(UserSession)
            .where(UserSession.id == session_id)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_session(
        self,
        session: AsyncSession,
        session_id: UUID,
    ) -> UserSession | None:
        return await session.get(UserSession, session_id)

    async def get_user(
        self,
        session: AsyncSession,
        user_id: UUID,
    ) -> User | None:
        return await session.get(User, user_id)

    async def add_rotated_token(
        self,
        session: AsyncSession,
        current_token: RefreshToken,
        new_token: RefreshToken,
        session_row: UserSession,
        now: datetime,
    ) -> None:
        session.add(new_token)
        await session.flush()
        current_token.used_at = now
        current_token.replaced_by_id = new_token.id
        session_row.last_used_at = now

    async def list_user_sessions(
        self,
        session: AsyncSession,
        user_id: UUID,
    ) -> list[UserSession]:
        result = await session.execute(
            select(UserSession)
            .where(UserSession.user_id == user_id)
            .order_by(UserSession.last_used_at.desc())
        )
        return list(result.scalars().all())

    async def get_user_session_for_update(
        self,
        session: AsyncSession,
        session_id: UUID,
        user_id: UUID,
    ) -> UserSession | None:
        result = await session.execute(
            select(UserSession)
            .where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def revoke_session(
        self,
        session: AsyncSession,
        session_row: UserSession,
        now: datetime,
    ) -> None:
        session_row.revoked_at = now
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.session_id == session_row.id)
            .values(revoked_at=now)
        )
