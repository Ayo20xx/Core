from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


class UserRepository:
    async def add(self, session: AsyncSession, user: User) -> User:

        session.add(user)
        await session.flush()
        await session.refresh(user)
        return user

    async def get(self, session: AsyncSession, user_id: UUID) -> User | None:
        return await session.get(User, user_id)

    async def get_for_update(
        self,
        session: AsyncSession,
        user_id: UUID,
    ) -> User | None:
        result = await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_by_email(self, session: AsyncSession, email: str) -> User | None:

        statement = select(User).where(User.email == email)
        result = await session.execute(statement)
        return result.scalar_one_or_none()

    async def verify_email(self, session: AsyncSession, email: str) -> User | None:
        user = await self.get_by_email(session, email)
        if user is None:
            return None

        user.email_verified_at = datetime.now(UTC)
        session.add(user)
        return user

    