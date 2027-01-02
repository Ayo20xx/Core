from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions.account import AccountAlreadyProvisioned
from app.exceptions.auth import EmailAlreadyRegistered
from app.models.account import (
    Account,
    AccountStatus,
    AccountStatusAudit,
)
from app.models.user import User
from app.models.wallet import Wallet
from app.repositories.user_repository import UserRepository
from app.schemas.user import UsersCreate
from app.services.account_service import AccountService
from app.services.auth_service import AuthService


class RecordingSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class UserRepositoryStub(UserRepository):
    def __init__(
        self,
        existing: User | None = None,
        integrity_error: IntegrityError | None = None,
    ) -> None:
        self.existing = existing
        self.integrity_error = integrity_error
        self.added: User | None = None

    async def get_by_email(
        self,
        _session: AsyncSession,
        email: str,
    ) -> User | None:
        del email
        return self.existing

    async def add(
        self,
        _session: AsyncSession,
        user: User,
    ) -> User:
        del _session
        if self.integrity_error is not None:
            raise self.integrity_error
        self.added = user
        return user


class AccountServiceStub(AccountService):
    def __init__(
        self,
        error: BaseException | None = None,
    ) -> None:
        self.error = error
        self.user_ids: list[UUID] = []

    async def provision_account(
        self,
        _session: AsyncSession,
        user_id: UUID,
    ) -> Account:
        del _session
        self.user_ids.append(user_id)
        if self.error is not None:
            raise self.error
        account = Account(id="00000000-0000-0000-0000-000000000001", user_id=user_id)
        account.wallets.append(Wallet())
        account.status_audits.append(
            AccountStatusAudit(
                previous_status=None,
                new_status=AccountStatus.PENDING,
            )
        )
        return account


def _body() -> UsersCreate:
    return UsersCreate(
        email="customer@example.com",
        first_name="Test",
        last_name="Customer",
        password="correct horse battery staple",
    )


@pytest.mark.asyncio
async def test_registration_commits_user_and_account_once() -> None:
    repository = UserRepositoryStub()
    account_service = AccountServiceStub()
    service = AuthService(
        repository=repository,
        account_service=account_service,
    )
    session = RecordingSession()

    user = await service.register(session, _body())  # type: ignore[arg-type]

    assert repository.added is user
    assert account_service.user_ids == [user.id]
    assert session.commits == 1
    assert session.rollbacks == 0


@pytest.mark.asyncio
async def test_registration_rejects_existing_email_without_provisioning() -> None:
    existing = User(
        email="customer@example.com",
        first_name="Existing",
        last_name="Customer",
        password_hash="hash",
    )
    repository = UserRepositoryStub(existing=existing)
    account_service = AccountServiceStub()
    service = AuthService(
        repository=repository,
        account_service=account_service,
    )

    with pytest.raises(EmailAlreadyRegistered):
        await service.register(RecordingSession(), _body())  # type: ignore[arg-type]

    assert account_service.user_ids == []


@pytest.mark.asyncio
async def test_registration_rolls_back_when_provisioning_fails() -> None:
    repository = UserRepositoryStub()
    account_service = AccountServiceStub(error=RuntimeError("provision failed"))
    service = AuthService(
        repository=repository,
        account_service=account_service,
    )
    session = RecordingSession()

    with pytest.raises(RuntimeError, match="provision failed"):
        await service.register(session, _body())  # type: ignore[arg-type]

    assert session.commits == 0
    assert session.rollbacks == 1


@pytest.mark.asyncio
async def test_registration_maps_only_email_unique_violation() -> None:
    class UniqueViolation(Exception):
        constraint_name = "ix_users_email"

    error = IntegrityError("insert", {}, UniqueViolation())
    service = AuthService(
        repository=UserRepositoryStub(integrity_error=error),
        account_service=AccountServiceStub(),
    )

    with pytest.raises(EmailAlreadyRegistered) as raised:
        await service.register(  # type: ignore[arg-type]
            RecordingSession(),
            _body(),
        )

    assert raised.value.__cause__ is error


@pytest.mark.asyncio
async def test_registration_preserves_unrelated_integrity_error() -> None:
    class OtherViolation(Exception):
        constraint_name = "ck_accounts_status"

    error = IntegrityError("insert", {}, OtherViolation())
    service = AuthService(
        repository=UserRepositoryStub(integrity_error=error),
        account_service=AccountServiceStub(),
    )

    with pytest.raises(IntegrityError) as raised:
        await service.register(  # type: ignore[arg-type]
            RecordingSession(),
            _body(),
        )

    assert raised.value is error


@pytest.mark.asyncio
async def test_registration_rolls_back_account_unique_violation() -> None:
    account_service = AccountServiceStub(error=AccountAlreadyProvisioned())
    service = AuthService(
        repository=UserRepositoryStub(),
        account_service=account_service,
    )
    session = RecordingSession()

    with pytest.raises(AccountAlreadyProvisioned):
        await service.register(session, _body())  # type: ignore[arg-type]

    assert session.commits == 0
    assert session.rollbacks == 1
