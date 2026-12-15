from sqlalchemy import BigInteger, CheckConstraint, UniqueConstraint

from app.models.account import Account, AccountStatus, AccountStatusAudit
from app.models.wallet import Wallet


def test_account_status_values_and_default():
    assert {status.value for status in AccountStatus} == {
        "PENDING",
        "ACTIVE",
        "SUSPENDED",
        "CLOSED",
    }
    assert Account.__table__.c.status.default.arg == "PENDING"
    assert Account.__table__.c.status.server_default.arg == "PENDING"


def test_wallet_uses_bigint_and_has_database_invariants():
    assert isinstance(Wallet.__table__.c.balance_minor_units.type, BigInteger)

    constraints = Wallet.__table__.constraints
    unique_constraint = next(
        constraint
        for constraint in constraints
        if isinstance(constraint, UniqueConstraint)
    )
    assert tuple(unique_constraint.columns.keys()) == ("account_id", "currency_code")

    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert checks["ck_wallets_currency_code_eur"] == "currency_code = 'EUR'"
    assert checks["ck_wallets_balance_minor_units_nonnegative"] == (
        "balance_minor_units >= 0"
    )


def test_status_audit_supports_initial_event_and_restricts_account_deletion():
    account_fk = next(iter(AccountStatusAudit.__table__.c.account_id.foreign_keys))

    assert account_fk.ondelete == "RESTRICT"
    assert AccountStatusAudit.__table__.c.previous_status.nullable
    assert AccountStatusAudit.__table__.c.actor_id.nullable
    assert AccountStatusAudit.__table__.c.changed_at.type.timezone
