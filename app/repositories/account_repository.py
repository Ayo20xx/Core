from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account


class AccountRepository:
    async def add(self, session: AsyncSession, account: Account) -> Account:
        session.add(account)
        await session.flush()
        return account
