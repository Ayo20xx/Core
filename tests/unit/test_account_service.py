from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions.account import (
    AccountAlreadyProvisioned,
    AccountProvisioningUserNotFound,
)
from app.models.account import (
    Account,
    AccountStatus,
    AccountStatusAuditActorType,
    AccountStatusAuditReason,
)
from app.models.user import User
from app.repositories.account_repository import AccountRepository
from app.repositories.user_repository import UserRepository
from app.services.account_service import AccountService


class RecordingSession(AsyncSession):
    def __init__(self) -> None:
        super().__init__()
        self.flush_count = 0
        self.commit_count = 0

    async def flush(self) -> None:
        self.flush_count += 1

    async def commit(self) -> None:
        self.commit_count += 1


class UserRepositoryStub(UserRepository):
    def __init__(self, user: User | None) -> None:
        self.user = user

    async def get_for_update(
        self,
        _session: AsyncSession,
        _user_id: UUID,
    ) -> User | None:
        del _session, _user_id
        return self.user


class AccountRepositoryStub(AccountRepository):
    def __init__(self, already_exists: bool = False) -> None:
        self.already_exists = already_exists
        self.added: list[Account] = []

    async def exists_for_user(
        self,
        _session: AsyncSession,
        _user_id: UUID,
    ) -> bool:
        del _session, _user_id
        return self.already_exists

    async def add(
        self,
        _session: AsyncSession,
        account: Account,
    ) -> Account:
        del _session
        self.added.append(account)
        return account


def _make_service(
    *,
    user: User | None,
    already_exists: bool = False,
) -> tuple[AccountService, AccountRepositoryStub]:
    account_repository = AccountRepositoryStub(already_exists)
    service = AccountService(
        account_repository=account_repository,
        user_repository=UserRepositoryStub(user),
    )
    return service, account_repository


@pytest.mark.asyncio
async def test_provision_account_builds_initial_records_without_committing() -> None:
    user_id = uuid4()
    user = User(id=user_id)
    service, accounts = _make_service(user=user)
    session = RecordingSession()

    account = await service.provision_account(session, user_id)

    assert account is accounts.added[0]
    assert account.id is not None
    assert account.user_id == user_id
    assert len(account.wallets) == 1
    wallet = account.wallets[0]
    assert wallet.account is account
    assert len(account.status_audits) == 1
    audit = account.status_audits[0]
    assert audit.account is account
    assert audit.previous_status is None
    assert audit.new_status is AccountStatus.PENDING
    assert audit.actor_type is AccountStatusAuditActorType.SYSTEM
    assert audit.actor_id is None
    assert audit.reason is AccountStatusAuditReason.ACCOUNT_CREATED
    assert session.flush_count == 0
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_provision_account_rejects_an_existing_account() -> None:
    user_id = uuid4()
    service, accounts = _make_service(
        user=User(id=user_id),
        already_exists=True,
    )
    session = RecordingSession()

    with pytest.raises(AccountAlreadyProvisioned):
        await service.provision_account(session, user_id)

    assert accounts.added == []
    assert session.flush_count == 0
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_provision_account_rejects_a_missing_user() -> None:
    service, accounts = _make_service(user=None)
    session = RecordingSession()

    with pytest.raises(AccountProvisioningUserNotFound):
        await service.provision_account(session, uuid4())

    assert accounts.added == []
    assert session.commit_count == 0
