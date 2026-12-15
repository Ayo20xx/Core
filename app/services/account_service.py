from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions.account import (
    AccountAlreadyProvisioned,
    AccountProvisioningUserNotFound,
)
from app.models.account import Account, AccountStatus, AccountStatusAudit
from app.models.wallet import Wallet
from app.repositories.account_repository import AccountRepository
from app.repositories.account_status_audit_repository import (
    AccountStatusAuditRepository,
)
from app.repositories.user_repository import UserRepository
from app.repositories.wallet_repository import WalletRepository


class AccountService:
    def __init__(
        self,
        account_repository: AccountRepository | None = None,
        wallet_repository: WalletRepository | None = None,
        audit_repository: AccountStatusAuditRepository | None = None,
        user_repository: UserRepository | None = None,
    ) -> None:
        self.account_repository = (
            account_repository
            if account_repository is not None
            else AccountRepository()
        )
        self.wallet_repository = (
            wallet_repository
            if wallet_repository is not None
            else WalletRepository()
        )
        self.audit_repository = (
            audit_repository
            if audit_repository is not None
            else AccountStatusAuditRepository()
        )
        self.user_repository = (
            user_repository
            if user_repository is not None
            else UserRepository()
        )

    async def provision_account(
        self,
        session: AsyncSession,
        user_id: UUID,
    ) -> Account:
        # Lock the User row to serialize provisioning without a permanent unique constraint.
        user = await self.user_repository.get_for_update(session, user_id)
        if user is None:
            raise AccountProvisioningUserNotFound

        if await self.account_repository.exists_for_user(session, user_id):
            raise AccountAlreadyProvisioned

        account = await self.account_repository.add(
            session,
            Account(
                user_id=user_id,
                status=AccountStatus.PENDING.value,
            ),
        )
        await self.wallet_repository.add(
            session,
            Wallet(
                account_id=account.id,
                currency_code="EUR",
                balance_minor_units=0,
            ),
        )
        await self.audit_repository.add(
            session,
            AccountStatusAudit(
                account_id=account.id,
                previous_status=None,
                new_status=AccountStatus.PENDING.value,
                actor_type="SYSTEM",
                actor_id=None,
                reason="ACCOUNT_CREATED",
            ),
        )
        await session.flush()
        return account
