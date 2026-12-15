from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal
from app.models.account import Account, AccountStatusAudit
from app.models.user import User
from app.models.wallet import Wallet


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

        assert len(user.accounts) == 2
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
