from sqlalchemy.ext.asyncio import AsyncSession

from app.models.wallet import Wallet


class WalletRepository:
    async def add(self, session: AsyncSession, wallet: Wallet) -> None:
        session.add(wallet)
