import asyncio
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal, engine
from app.exceptions.account import AccountAlreadyProvisioned
from app.exceptions.auth import EmailAlreadyRegistered
from app.models.account import (
    Account,
    AccountStatus,
    AccountStatusAudit,
    AccountStatusAuditActorType,
    AccountStatusAuditReason,
)
from app.models.user import User
from app.models.wallet import Wallet
from app.repositories.account_repository import AccountRepository
from app.schemas.user import UsersCreate
from app.services.account_service import AccountService
from app.services.auth_service import AuthService


@pytest_asyncio.fixture
async def committed_provisioning_user_id() -> AsyncIterator[UUID]:
    async with SessionLocal() as session:
        user = User(
            email=f"{uuid4().hex}@example.com",
            first_name="Provisioning",
            last_name="Customer",
            password_hash="test-hash",
        )
        session.add(user)
        await session.commit()
        user_id = user.id

    try:
        yield user_id
    finally:
        async with SessionLocal() as session:
            account_ids = list(
                await session.scalars(
                    select(Account.id).where(Account.user_id == user_id)
                )
            )
            if account_ids:
                await session.execute(
                    delete(AccountStatusAudit).where(
                        AccountStatusAudit.account_id.in_(account_ids)
                    )
                )
                await session.execute(
                    delete(Wallet).where(Wallet.account_id.in_(account_ids))
                )
                await session.execute(
                    delete(Account).where(Account.id.in_(account_ids))
                )
            await session.execute(delete(User).where(User.id == user_id))
            await session.commit()
        await engine.dispose()


async def _add_user(session: AsyncSession) -> User:
    user = User(
        email=f"{uuid4().hex}@example.com",
        first_name="Provisioning",
        last_name="Customer",
        password_hash="test-hash",
    )
    session.add(user)
    await session.flush()
    return user


async def _account_count(session: AsyncSession, user_id: UUID) -> int:
    result = await session.scalars(
        select(Account.id).where(Account.user_id == user_id)
    )
    return len(list(result))


@pytest.mark.asyncio
async def test_provision_account_persists_initial_account_wallet_and_audit(
    db_session: AsyncSession,
) -> None:
    user = await _add_user(db_session)
    account = await AccountService().provision_account(db_session, user.id)
    wallets = list(
        await db_session.scalars(
            select(Wallet).where(Wallet.account_id == account.id)
        )
    )
    audits = list(
        await db_session.scalars(
            select(AccountStatusAudit).where(
                AccountStatusAudit.account_id == account.id
            )
        )
    )

    assert account.status is AccountStatus.PENDING
    assert len(wallets) == 1
    assert wallets[0].currency_code == "EUR"
    assert wallets[0].balance_minor_units == 0
    assert len(audits) == 1
    assert audits[0].previous_status is None
    assert audits[0].new_status is AccountStatus.PENDING
    assert audits[0].actor_type is AccountStatusAuditActorType.SYSTEM
    assert audits[0].actor_id is None
    assert audits[0].reason is AccountStatusAuditReason.ACCOUNT_CREATED


@pytest.mark.asyncio
async def test_second_provisioning_attempt_is_rejected(
    db_session: AsyncSession,
) -> None:
    user = await _add_user(db_session)
    user_id = user.id
    service = AccountService()
    await service.provision_account(db_session, user_id)
    await db_session.commit()

    with pytest.raises(AccountAlreadyProvisioned):
        await service.provision_account(db_session, user_id)

    await db_session.rollback()
    assert await _account_count(db_session, user_id) == 1


class FailingAccountRepository(AccountRepository):
    async def add(self, session: AsyncSession, account: Account) -> Account:
        await super().add(session, account)
        raise RuntimeError("simulated account persistence failure")


@pytest.mark.asyncio
async def test_provisioning_failure_rolls_back_all_records(
    db_session: AsyncSession,
) -> None:
    user = await _add_user(db_session)
    service = AccountService(account_repository=FailingAccountRepository())

    with pytest.raises(RuntimeError, match="simulated account persistence failure"):
        await service.provision_account(db_session, user.id)

    account = await db_session.scalar(
        select(Account).where(Account.user_id == user.id)
    )
    assert account is not None
    assert await db_session.scalar(
        select(Wallet.id).where(Wallet.account_id == account.id)
    )
    assert await db_session.scalar(
        select(AccountStatusAudit.id).where(
            AccountStatusAudit.account_id == account.id
        )
    )
    await db_session.rollback()
    assert await _account_count(db_session, user.id) == 0


@pytest.mark.asyncio
async def test_provisioning_remains_uncommitted_until_caller_commits_or_rolls_back(
    db_session: AsyncSession,
) -> None:
    user = await _add_user(db_session)
    await AccountService().provision_account(db_session, user.id)

    async with SessionLocal() as observer:
        assert await _account_count(observer, user.id) == 0

    await db_session.rollback()
    assert await _account_count(db_session, user.id) == 0


@pytest.mark.asyncio
async def test_concurrent_provisioning_creates_only_one_account(
    committed_provisioning_user_id: UUID,
) -> None:
    service = AccountService()
    barrier = asyncio.Barrier(2)

    async def provision_and_commit() -> str:
        async with SessionLocal() as session:
            await barrier.wait()
            try:
                await service.provision_account(
                    session,
                    committed_provisioning_user_id,
                )
            except AccountAlreadyProvisioned:
                await session.rollback()
                return "already_provisioned"
            await session.commit()
            return "created"

    outcomes = await asyncio.gather(
        provision_and_commit(),
        provision_and_commit(),
    )

    assert sorted(outcomes) == ["already_provisioned", "created"]
    async with SessionLocal() as session:
        assert (
            await _account_count(session, committed_provisioning_user_id) == 1
        )


@pytest.mark.asyncio
async def test_registration_persists_user_account_wallet_and_audit(
    db_session: AsyncSession,
) -> None:
    email = f"{uuid4().hex}@example.com"
    body = UsersCreate(
        email=email,
        first_name="Registration",
        last_name="Customer",
        password="correct horse battery staple",
    )

    user = await AuthService().register(db_session, body)

    accounts = list(
        await db_session.scalars(
            select(Account).where(Account.user_id == user.id)
        )
    )
    assert len(accounts) == 1
    account = accounts[0]
    assert account.status is AccountStatus.PENDING

    wallet = await db_session.scalar(
        select(Wallet).where(Wallet.account_id == account.id)
    )
    assert wallet is not None
    assert wallet.currency_code == "EUR"
    assert wallet.balance_minor_units == 0

    audit = await db_session.scalar(
        select(AccountStatusAudit).where(
            AccountStatusAudit.account_id == account.id
        )
    )
    assert audit is not None
    assert audit.previous_status is None
    assert audit.new_status is AccountStatus.PENDING
    assert audit.actor_type is AccountStatusAuditActorType.SYSTEM
    assert audit.actor_id is None
    assert audit.reason is AccountStatusAuditReason.ACCOUNT_CREATED


@pytest.mark.asyncio
async def test_registration_duplicate_email_rolls_back_without_provisioning(
    db_session: AsyncSession,
) -> None:
    email = f"{uuid4().hex}@example.com"
    existing = await _add_user(db_session)
    existing.email = email
    await db_session.flush()
    body = UsersCreate(
        email=email,
        first_name="Duplicate",
        last_name="Customer",
        password="correct horse battery staple",
    )

    with pytest.raises(EmailAlreadyRegistered):
        await AuthService().register(db_session, body)

    account_count = await db_session.scalar(
        select(Account.id).where(Account.user_id == existing.id)
    )
    assert account_count is None


@pytest.mark.asyncio
async def test_registration_provisioning_failure_rolls_back_all_records(
    db_session: AsyncSession,
) -> None:
    email = f"{uuid4().hex}@example.com"
    body = UsersCreate(
        email=email,
        first_name="Rollback",
        last_name="Customer",
        password="correct horse battery staple",
    )
    service = AuthService(
        account_service=AccountService(
            account_repository=FailingAccountRepository(),
        )
    )

    with pytest.raises(RuntimeError, match="simulated account persistence failure"):
        await service.register(db_session, body)

    assert await db_session.scalar(
        select(User.id).where(User.email == email)
    ) is None
