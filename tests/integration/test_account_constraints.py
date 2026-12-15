from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal, engine
from app.models.account import Account, AccountStatusAudit
from app.models.user import User
from app.models.wallet import Wallet


@pytest_asyncio.fixture(autouse=True)
async def dispose_database_engine():
    yield
    await engine.dispose()


async def _add_user(session: AsyncSession) -> User:
    user = User(
        email=f"{uuid4().hex}@example.com",
        first_name="Test",
        last_name="Customer",
        password_hash="test-hash",
    )
    session.add(user)
    await session.flush()
    return user


async def _add_account(session: AsyncSession) -> Account:
    user = await _add_user(session)
    account = Account(user=user)
    session.add(account)
    await session.flush()
    return account


@pytest.mark.asyncio
async def test_user_can_have_multiple_accounts():
    async with SessionLocal() as session:
        user = await _add_user(session)
        session.add_all([Account(user=user), Account(user=user)])

        await session.flush()

        accounts = await session.scalars(
            select(Account).where(Account.user_id == user.id)
        )
        account_rows = list(accounts)
        assert len(account_rows) == 2
        assert {account.status for account in account_rows} == {"PENDING"}
        await session.rollback()


@pytest.mark.asyncio
async def test_account_rejects_unsupported_status():
    async with SessionLocal() as session:
        user = await _add_user(session)
        session.add(Account(user=user, status="INVALID"))

        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


@pytest.mark.asyncio
async def test_wallet_rejects_duplicate_account_currency():
    async with SessionLocal() as session:
        account = await _add_account(session)
        session.add(Wallet(account=account, currency_code="EUR"))
        await session.flush()
        session.add(Wallet(account=account, currency_code="EUR"))

        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


@pytest.mark.asyncio
async def test_wallet_rejects_unsupported_currency():
    async with SessionLocal() as session:
        account = await _add_account(session)
        session.add(Wallet(account=account, currency_code="USD"))

        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


@pytest.mark.asyncio
async def test_wallet_rejects_negative_balance():
    async with SessionLocal() as session:
        account = await _add_account(session)
        session.add(
            Wallet(
                account=account,
                currency_code="EUR",
                balance_minor_units=-1,
            )
        )

        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


@pytest.mark.asyncio
async def test_wallet_defaults_to_zero_eur():
    async with SessionLocal() as session:
        account = await _add_account(session)
        wallet = Wallet(account=account)
        session.add(wallet)
        await session.flush()

        assert wallet.currency_code == "EUR"
        assert wallet.balance_minor_units == 0
        await session.rollback()


@pytest.mark.asyncio
async def test_initial_status_audit_fields_are_persisted():
    async with SessionLocal() as session:
        account = await _add_account(session)
        audit = AccountStatusAudit(
            account=account,
            previous_status=None,
            new_status="PENDING",
            actor_type="SYSTEM",
            actor_id=None,
            reason="ACCOUNT_CREATED",
        )
        session.add(audit)
        await session.flush()

        assert audit.previous_status is None
        assert audit.new_status == "PENDING"
        assert audit.actor_type == "SYSTEM"
        assert audit.actor_id is None
        assert audit.reason == "ACCOUNT_CREATED"
        assert audit.changed_at.tzinfo is not None
        await session.rollback()


@pytest.mark.asyncio
async def test_user_deletion_is_restricted_when_account_exists():
    async with SessionLocal() as session:
        user = await _add_user(session)
        session.add(Account(user=user))
        await session.flush()
        await session.delete(user)

        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


@pytest.mark.asyncio
async def test_account_deletion_is_restricted_when_financial_records_exist():
    async with SessionLocal() as session:
        account = await _add_account(session)
        session.add(Wallet(account=account))
        session.add(
            AccountStatusAudit(
                account=account,
                previous_status=None,
                new_status="PENDING",
                actor_type="SYSTEM",
                actor_id=None,
                reason="ACCOUNT_CREATED",
            )
        )
        await session.flush()
        await session.delete(account)

        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


@pytest.mark.asyncio
async def test_status_audit_rejects_unsupported_status():
    async with SessionLocal() as session:
        account = await _add_account(session)
        session.add(
            AccountStatusAudit(
                account=account,
                previous_status=None,
                new_status="INVALID",
                actor_type="SYSTEM",
            )
        )

        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()
