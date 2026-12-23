from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions.account import (
    AccountAlreadyProvisioned,
    AccountProvisioningUserNotFound,
)
from app.models.account import (
    Account,
    AccountStatus,
    AccountStatusAudit,
    AccountStatusAuditActorType,
    AccountStatusAuditReason,
)
from app.models.wallet import Wallet
from app.repositories.account_repository import AccountRepository
from app.repositories.user_repository import UserRepository


class AccountService:
    def __init__(
        self,
        account_repository: AccountRepository | None = None,
        user_repository: UserRepository | None = None,
    ) -> None:
        self.account_repository = account_repository or AccountRepository()
        self.user_repository = user_repository or UserRepository()

    async def provision_account(
        self,
        session: AsyncSession,
        user_id: UUID,
    ) -> Account:
        user = await self.user_repository.get(session, user_id)
        if user is None:
            raise AccountProvisioningUserNotFound

        account = Account(
            id=uuid4(),
            user_id=user_id,
        )
        account.wallets.append(Wallet())
        account.status_audits.append(
            AccountStatusAudit(
                previous_status=None,
                new_status=AccountStatus.PENDING,
                actor_type=AccountStatusAuditActorType.SYSTEM,
                actor_id=None,
                reason=AccountStatusAuditReason.ACCOUNT_CREATED,
            )
        )
        try:
            return await self.account_repository.add(session, account)
        except IntegrityError as error:
            original_error: BaseException | None = error.orig
            constraint_name = None
            while original_error is not None:
                constraint_name = getattr(
                    original_error,
                    "constraint_name",
                    None,
                )
                if constraint_name is None:
                    diagnostic = getattr(original_error, "diag", None)
                    constraint_name = getattr(
                        diagnostic,
                        "constraint_name",
                        None,
                    )
                if constraint_name is not None:
                    break
                original_error = (
                    original_error.__cause__ or original_error.__context__
                )
            if constraint_name != "uq_accounts_user_id":
                raise
            raise AccountAlreadyProvisioned from error
