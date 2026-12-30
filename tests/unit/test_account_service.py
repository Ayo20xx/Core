from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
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

    async def get(
        self,
        _session: AsyncSession,
        _user_id: UUID,
    ) -> User | None:
        del _session, _user_id
        return self.user


class AccountRepositoryStub(AccountRepository):
    def __init__(self, error: IntegrityError | None = None) -> None:
        self.error = error
        self.added: list[Account] = []

    async def add(
        self,
        _session: AsyncSession,
        account: Account,
    ) -> Account:
        del _session
        if self.error is not None:
            raise self.error
        self.added.append(account)
        return account


def _make_service(
    *,
    user: User | None,
    error: IntegrityError | None = None,
) -> tuple[AccountService, AccountRepositoryStub]:
    account_repository = AccountRepositoryStub(error)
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
async def test_provision_account_translates_user_unique_violation() -> None:
    class UniqueViolation(Exception):
        constraint_name = "uq_accounts_user_id"

    user_id = uuid4()
    service, _accounts = _make_service(
        user=User(id=user_id),
        error=IntegrityError("insert", {}, UniqueViolation()),
    )
    session = RecordingSession()

    with pytest.raises(AccountAlreadyProvisioned):
        await service.provision_account(session, user_id)

    assert session.flush_count == 0
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_provision_account_does_not_translate_other_integrity_errors() -> None:
    class OtherConstraintViolation(Exception):
        constraint_name = "fk_accounts_user_id_users"

    error = IntegrityError("insert", {}, OtherConstraintViolation())
    service, _accounts = _make_service(
        user=User(id=uuid4()),
        error=error,
    )

    with pytest.raises(IntegrityError) as raised:
        await service.provision_account(RecordingSession(), uuid4())

    assert raised.value is error


@pytest.mark.asyncio
async def test_provision_account_rejects_a_missing_user() -> None:
    service, accounts = _make_service(user=None)
    session = RecordingSession()

    with pytest.raises(AccountProvisioningUserNotFound):
        await service.provision_account(session, uuid4())

    assert accounts.added == []
    assert session.commit_count == 0
