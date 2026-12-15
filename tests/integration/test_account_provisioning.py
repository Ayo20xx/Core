import asyncio
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal, engine
from app.exceptions.account import AccountAlreadyProvisioned
from app.models.account import Account, AccountStatusAudit
from app.models.user import User
from app.models.wallet import Wallet
from app.repositories.account_status_audit_repository import (
    AccountStatusAuditRepository,
)
from app.services.account_service import AccountService


@pytest_asyncio.fixture
async def provisioning_user_id() -> AsyncIterator[UUID]:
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


async def _account_count(session: AsyncSession, user_id: UUID) -> int:
    result = await session.scalars(
        select(Account.id).where(Account.user_id == user_id)
    )
    return len(list(result))


@pytest.mark.asyncio
async def test_provision_account_persists_initial_account_wallet_and_audit(
    provisioning_user_id: UUID,
) -> None:
    async with SessionLocal() as session:
        account = await AccountService().provision_account(
            session,
            provisioning_user_id,
        )
        wallets = list(
            await session.scalars(
                select(Wallet).where(Wallet.account_id == account.id)
            )
        )
        audits = list(
            await session.scalars(
                select(AccountStatusAudit).where(
                    AccountStatusAudit.account_id == account.id
                )
            )
        )

        assert account.status == "PENDING"
        assert len(wallets) == 1
        assert wallets[0].currency_code == "EUR"
        assert wallets[0].balance_minor_units == 0
        assert len(audits) == 1
        assert audits[0].previous_status is None
        assert audits[0].new_status == "PENDING"
        assert audits[0].actor_type == "SYSTEM"
        assert audits[0].actor_id is None
        assert audits[0].reason == "ACCOUNT_CREATED"
        await session.commit()


@pytest.mark.asyncio
async def test_second_provisioning_attempt_is_rejected(
    provisioning_user_id: UUID,
) -> None:
    service = AccountService()
    async with SessionLocal() as session:
        await service.provision_account(session, provisioning_user_id)
        await session.commit()

    async with SessionLocal() as session:
        with pytest.raises(AccountAlreadyProvisioned):
            await service.provision_account(session, provisioning_user_id)
        await session.rollback()

    async with SessionLocal() as session:
        assert await _account_count(session, provisioning_user_id) == 1


class FailingAuditRepository(AccountStatusAuditRepository):
    async def add(
        self,
        session: AsyncSession,
        audit: AccountStatusAudit,
    ) -> None:
        await super().add(session, audit)
        await session.flush()
        raise RuntimeError("simulated initial audit failure")


@pytest.mark.asyncio
async def test_provisioning_failure_rolls_back_all_records(
    provisioning_user_id: UUID,
) -> None:
    service = AccountService(audit_repository=FailingAuditRepository())
    async with SessionLocal() as session:
        with pytest.raises(RuntimeError, match="simulated initial audit failure"):
            await service.provision_account(session, provisioning_user_id)

        account = await session.scalar(
            select(Account).where(Account.user_id == provisioning_user_id)
        )
        assert account is not None
        assert await session.scalar(
            select(Wallet.id).where(Wallet.account_id == account.id)
        )
        assert await session.scalar(
            select(AccountStatusAudit.id).where(
                AccountStatusAudit.account_id == account.id
            )
        )
        await session.rollback()

    async with SessionLocal() as session:
        assert await _account_count(session, provisioning_user_id) == 0
        assert (
            await session.scalar(
                select(Wallet.id)
                .join(Account)
                .where(Account.user_id == provisioning_user_id)
            )
            is None
        )
        assert (
            await session.scalar(
                select(AccountStatusAudit.id)
                .join(Account)
                .where(Account.user_id == provisioning_user_id)
            )
            is None
        )


@pytest.mark.asyncio
async def test_provisioning_remains_uncommitted_until_caller_commits_or_rolls_back(
    provisioning_user_id: UUID,
) -> None:
    async with SessionLocal() as session:
        account = await AccountService().provision_account(
            session,
            provisioning_user_id,
        )
        async with SessionLocal() as observer:
            assert await _account_count(observer, provisioning_user_id) == 0
        await session.rollback()

    async with SessionLocal() as observer:
        assert await _account_count(observer, provisioning_user_id) == 0


@pytest.mark.asyncio
async def test_concurrent_provisioning_creates_only_one_account(
    provisioning_user_id: UUID,
) -> None:
    service = AccountService()
    barrier = asyncio.Barrier(2)

    async def provision_and_commit() -> str:
        async with SessionLocal() as session:
            await barrier.wait()
            try:
                await service.provision_account(session, provisioning_user_id)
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
        assert await _account_count(session, provisioning_user_id) == 1
