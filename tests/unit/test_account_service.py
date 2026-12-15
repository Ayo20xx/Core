from uuid import UUID, uuid4

import pytest

from app.exceptions.account import (
    AccountAlreadyProvisioned,
    AccountProvisioningUserNotFound,
)
from app.models.account import Account, AccountStatusAudit
from app.models.user import User
from app.models.wallet import Wallet
from app.services.account_service import AccountService


class RecordingSession:
    def __init__(self) -> None:
        self.flush_count = 0
        self.commit_count = 0

    async def flush(self) -> None:
        self.flush_count += 1

    async def commit(self) -> None:
        self.commit_count += 1


class UserRepositoryStub:
    def __init__(self, user: User | None) -> None:
        self.user = user

    async def get_for_update(
        self,
        _session: RecordingSession,
        _user_id: UUID,
    ) -> User | None:
        return self.user


class AccountRepositoryStub:
    def __init__(self, already_exists: bool = False) -> None:
        self.already_exists = already_exists
        self.added: list[Account] = []

    async def exists_for_user(
        self,
        _session: RecordingSession,
        _user_id: UUID,
    ) -> bool:
        return self.already_exists

    async def add(
        self,
        _session: RecordingSession,
        account: Account,
    ) -> Account:
        account.id = uuid4()
        self.added.append(account)
        return account


class WalletRepositoryStub:
    def __init__(self) -> None:
        self.added: list[Wallet] = []

    async def add(
        self,
        _session: RecordingSession,
        wallet: Wallet,
    ) -> None:
        self.added.append(wallet)


class AuditRepositoryStub:
    def __init__(self) -> None:
        self.added: list[AccountStatusAudit] = []

    async def add(
        self,
        _session: RecordingSession,
        audit: AccountStatusAudit,
    ) -> None:
        self.added.append(audit)


def _make_service(
    *,
    user: User | None,
    already_exists: bool = False,
) -> tuple[
    AccountService,
    AccountRepositoryStub,
    WalletRepositoryStub,
    AuditRepositoryStub,
]:
    account_repository = AccountRepositoryStub(already_exists)
    wallet_repository = WalletRepositoryStub()
    audit_repository = AuditRepositoryStub()
    service = AccountService(
        account_repository=account_repository,
        wallet_repository=wallet_repository,
        audit_repository=audit_repository,
        user_repository=UserRepositoryStub(user),
    )
    return service, account_repository, wallet_repository, audit_repository


@pytest.mark.asyncio
async def test_provision_account_builds_records_without_committing() -> None:
    user_id = uuid4()
    user = User(id=user_id)
    service, accounts, wallets, audits = _make_service(user=user)
    session = RecordingSession()

    account = await service.provision_account(session, user_id)

    assert account is accounts.added[0]
    assert account.user_id == user_id
    assert account.status == "PENDING"
    assert len(wallets.added) == 1
    assert wallets.added[0].account_id == account.id
    assert wallets.added[0].currency_code == "EUR"
    assert wallets.added[0].balance_minor_units == 0
    assert len(audits.added) == 1
    assert audits.added[0].account_id == account.id
    assert audits.added[0].previous_status is None
    assert audits.added[0].new_status == "PENDING"
    assert audits.added[0].actor_type == "SYSTEM"
    assert audits.added[0].actor_id is None
    assert audits.added[0].reason == "ACCOUNT_CREATED"
    assert session.flush_count == 1
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_provision_account_rejects_an_existing_account() -> None:
    user_id = uuid4()
    service, accounts, wallets, audits = _make_service(
        user=User(id=user_id),
        already_exists=True,
    )
    session = RecordingSession()

    with pytest.raises(AccountAlreadyProvisioned):
        await service.provision_account(session, user_id)

    assert accounts.added == []
    assert wallets.added == []
    assert audits.added == []
    assert session.flush_count == 0
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_provision_account_rejects_a_missing_user() -> None:
    service, accounts, wallets, audits = _make_service(user=None)
    session = RecordingSession()

    with pytest.raises(AccountProvisioningUserNotFound):
        await service.provision_account(session, uuid4())

    assert accounts.added == []
    assert wallets.added == []
    assert audits.added == []
    assert session.commit_count == 0
