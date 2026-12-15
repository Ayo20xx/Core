from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account


class AccountRepository:
    async def exists_for_user(
        self,
        session: AsyncSession,
        user_id: UUID,
    ) -> bool:
        result = await session.execute(
            select(Account.id).where(Account.user_id == user_id).limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def add(self, session: AsyncSession, account: Account) -> Account:
        session.add(account)
        await session.flush()
        return account
