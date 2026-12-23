from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import (
    Account,
    AccountStatus,
    AccountStatusAudit,
    AccountStatusAuditActorType,
    AccountStatusAuditReason,
)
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
async def test_user_cannot_have_multiple_accounts(db_session: AsyncSession) -> None:
    user = await _add_user(db_session)
    db_session.add(Account(user=user))
    await db_session.flush()
    db_session.add(Account(user=user))

    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_database_rejects_unsupported_account_status(
    db_session: AsyncSession,
) -> None:
    user = await _add_user(db_session)

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO accounts (id, user_id, status) "
                "VALUES (:id, :user_id, :status)"
            ),
            {"id": uuid4(), "user_id": user.id, "status": "INVALID"},
        )
    await db_session.rollback()


@pytest.mark.asyncio
async def test_wallet_rejects_duplicate_account_currency(
    db_session: AsyncSession,
) -> None:
    account = await _add_account(db_session)
    db_session.add(Wallet(account=account, currency_code="EUR"))
    await db_session.flush()
    db_session.add(Wallet(account=account, currency_code="EUR"))

    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_wallet_rejects_unsupported_currency(db_session: AsyncSession) -> None:
    account = await _add_account(db_session)
    db_session.add(Wallet(account=account, currency_code="USD"))

    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_wallet_rejects_negative_balance(db_session: AsyncSession) -> None:
    account = await _add_account(db_session)
    db_session.add(
        Wallet(
            account=account,
            currency_code="EUR",
            balance_minor_units=-1,
        )
    )

    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_wallet_defaults_to_zero_eur(db_session: AsyncSession) -> None:
    account = await _add_account(db_session)
    wallet = Wallet(account=account)
    db_session.add(wallet)
    await db_session.flush()

    assert wallet.currency_code == "EUR"
    assert wallet.balance_minor_units == 0


@pytest.mark.asyncio
async def test_initial_status_audit_fields_are_persisted(
    db_session: AsyncSession,
) -> None:
    account = await _add_account(db_session)
    audit = AccountStatusAudit(
        account=account,
        previous_status=None,
        new_status=AccountStatus.PENDING,
        actor_type=AccountStatusAuditActorType.SYSTEM,
        actor_id=None,
        reason=AccountStatusAuditReason.ACCOUNT_CREATED,
    )
    db_session.add(audit)
    await db_session.flush()

    assert audit.previous_status is None
    assert audit.new_status is AccountStatus.PENDING
    assert audit.actor_type is AccountStatusAuditActorType.SYSTEM
    assert audit.actor_id is None
    assert audit.reason is AccountStatusAuditReason.ACCOUNT_CREATED
    assert audit.changed_at.tzinfo is not None


@pytest.mark.asyncio
async def test_database_rejects_unsupported_audit_actor_type(
    db_session: AsyncSession,
) -> None:
    account = await _add_account(db_session)

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO account_status_audits "
                "(id, account_id, new_status, actor_type) "
                "VALUES (:id, :account_id, :status, :actor_type)"
            ),
            {
                "id": uuid4(),
                "account_id": account.id,
                "status": AccountStatus.PENDING.value,
                "actor_type": "INVALID",
            },
        )
    await db_session.rollback()


@pytest.mark.asyncio
async def test_user_deletion_is_restricted_when_account_exists(
    db_session: AsyncSession,
) -> None:
    user = await _add_user(db_session)
    db_session.add(Account(user=user))
    await db_session.flush()
    await db_session.delete(user)

    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_account_deletion_is_restricted_when_financial_records_exist(
    db_session: AsyncSession,
) -> None:
    account = await _add_account(db_session)
    db_session.add(Wallet(account=account))
    db_session.add(
        AccountStatusAudit(
            account=account,
            previous_status=None,
            new_status=AccountStatus.PENDING,
            actor_type=AccountStatusAuditActorType.SYSTEM,
            actor_id=None,
            reason=AccountStatusAuditReason.ACCOUNT_CREATED,
        )
    )
    await db_session.flush()
    await db_session.delete(account)

    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_status_audit_rejects_unsupported_status(
    db_session: AsyncSession,
) -> None:
    account = await _add_account(db_session)

    with pytest.raises(IntegrityError):
        await db_session.execute(
            text(
                "INSERT INTO account_status_audits "
                "(id, account_id, new_status, actor_type) "
                "VALUES (:id, :account_id, :status, :actor_type)"
            ),
            {
                "id": uuid4(),
                "account_id": account.id,
                "status": "INVALID",
                "actor_type": AccountStatusAuditActorType.SYSTEM.value,
            },
        )
    await db_session.rollback()


@pytest.mark.asyncio
async def test_account_status_values_load_as_enum(db_session: AsyncSession) -> None:
    account = await _add_account(db_session)
    loaded_account = await db_session.scalar(
        select(Account).where(Account.id == account.id)
    )

    assert loaded_account is not None
    assert loaded_account.status is AccountStatus.PENDING
