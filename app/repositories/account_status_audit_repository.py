from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import AccountStatusAudit


class AccountStatusAuditRepository:
    async def add(
        self,
        session: AsyncSession,
        audit: AccountStatusAudit,
    ) -> None:
        session.add(audit)
