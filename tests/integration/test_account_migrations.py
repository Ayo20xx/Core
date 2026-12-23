import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import setting
from app.models.user import User

APPROVED_MIGRATION_DATABASE_NAME = "core_migration_test"
MIGRATION_DATABASE_URL = os.getenv("MIGRATION_TEST_DATABASE_URL")
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _validate_disposable_database_url(
    database_url: str, application_database_url: str
) -> None:
    try:
        url = make_url(database_url)
        application_url = make_url(application_database_url)
    except ArgumentError:
        pytest.fail("Migration test database URL is invalid.", pytrace=False)

    if (
        url.get_backend_name() != "postgresql"
        or url.host not in {"127.0.0.1", "localhost"}
        or url.database != APPROVED_MIGRATION_DATABASE_NAME
    ):
        pytest.fail(
            "Migration tests require PostgreSQL on localhost with the approved "
            "disposable database name; the test resets its schema.",
            pytrace=False,
        )

    def database_identity(parsed_url):
        host = parsed_url.host.lower() if parsed_url.host else None
        if host in {"localhost", "127.0.0.1", "::1"}:
            host = "localhost"
        return host, parsed_url.port or 5432, parsed_url.database

    if database_identity(url) == database_identity(application_url):
        pytest.fail(
            "Migration tests must not target the configured application database.",
            pytrace=False,
        )


def _run_alembic(database_url: str, *arguments: str) -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = database_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"Alembic {' '.join(arguments)} failed.\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )


async def _create_existing_user(database_url: str) -> User:
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            user = User(
                email=f"{uuid4().hex}@example.com",
                first_name="Migration",
                last_name="Customer",
                password_hash="test-hash",
            )
            session.add(user)
            await session.commit()
            return user
    finally:
        await engine.dispose()


async def _user_exists(database_url: str, user_id) -> bool:
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine) as session:
            result = await session.scalar(
                select(User.id).where(User.id == user_id)
            )
            return result is not None
    finally:
        await engine.dispose()


async def _schema_snapshot(database_url: str) -> dict[str, object]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            def read_schema(sync_connection):
                inspector = inspect(sync_connection)
                tables = set(inspector.get_table_names())
                new_tables = {
                    "accounts",
                    "wallets",
                    "account_status_audits",
                } & tables
                return {
                    "tables": tables,
                    "columns": {
                        table: {
                            column["name"]
                            for column in inspector.get_columns(table)
                        }
                        for table in new_tables
                    },
                    "indexes": {
                        table: {
                            index["name"]
                            for index in inspector.get_indexes(table)
                        }
                        for table in new_tables
                    },
                    "unique_constraints": {
                        table: {
                            constraint["name"]
                            for constraint in inspector.get_unique_constraints(table)
                        }
                        for table in new_tables
                    },
                    "check_constraints": {
                        table: {
                            constraint["name"]
                            for constraint in inspector.get_check_constraints(table)
                        }
                        for table in new_tables
                    },
                    "foreign_keys": {
                        table: {
                            foreign_key["name"]: foreign_key
                            for foreign_key in inspector.get_foreign_keys(table)
                        }
                        for table in new_tables
                    },
                }

            return await connection.run_sync(read_schema)
    finally:
        await engine.dispose()


def test_migration_database_guard_accepts_approved_disposable_database():
    _validate_disposable_database_url(
        "postgresql+asyncpg://127.0.0.1:55432/core_migration_test",
        "postgresql+asyncpg://localhost:5442/core_db",
    )


def test_migration_database_guard_rejects_development_database():
    with pytest.raises(pytest.fail.Exception):
        _validate_disposable_database_url(
            "postgresql+asyncpg://localhost:5442/core_db",
            "postgresql+asyncpg://localhost:5442/core_db",
        )


def test_migration_database_guard_rejects_non_loopback_database():
    with pytest.raises(pytest.fail.Exception):
        _validate_disposable_database_url(
            "postgresql+asyncpg://db.example.test:55432/core_migration_test",
            "postgresql+asyncpg://localhost:5442/core_db",
        )


def test_migration_database_guard_rejects_non_postgresql_database():
    with pytest.raises(pytest.fail.Exception):
        _validate_disposable_database_url(
            "mysql://localhost:55432/core_migration_test",
            "postgresql+asyncpg://localhost:5442/core_db",
        )


def test_migration_database_guard_rejects_incorrect_database_name():
    with pytest.raises(pytest.fail.Exception):
        _validate_disposable_database_url(
            "postgresql+asyncpg://localhost:55432/not_the_approved_database",
            "postgresql+asyncpg://localhost:5442/core_db",
        )


def test_migration_database_guard_rejects_configured_application_database():
    configured_database_url = (
        "postgresql+asyncpg://127.0.0.1:55432/core_migration_test"
    )
    with pytest.raises(pytest.fail.Exception):
        _validate_disposable_database_url(
            "postgresql+asyncpg://localhost:55432/core_migration_test",
            configured_database_url,
        )


@pytest.mark.asyncio
@pytest.mark.skipif(
    MIGRATION_DATABASE_URL is None,
    reason="MIGRATION_TEST_DATABASE_URL must point to a disposable database",
)
async def test_account_migration_upgrade_downgrade_and_reupgrade():
    """Run on an approved disposable DB, resetting it to base before setup."""
    database_url = MIGRATION_DATABASE_URL
    assert database_url is not None
    _validate_disposable_database_url(database_url, setting.database_url)

    _run_alembic(database_url, "downgrade", "base")
    _run_alembic(database_url, "upgrade", "8c4e0cf1621a")
    existing_user = await _create_existing_user(database_url)

    _run_alembic(database_url, "upgrade", "head")
    upgraded = await _schema_snapshot(database_url)

    assert {
        "users",
        "user_sessions",
        "refresh_tokens",
        "accounts",
        "wallets",
        "account_status_audits",
    }.issubset(upgraded["tables"])
    assert {
        "id",
        "user_id",
        "status",
        "created_at",
    }.issubset(upgraded["columns"]["accounts"])
    assert {
        "id",
        "account_id",
        "currency_code",
        "balance_minor_units",
        "created_at",
    }.issubset(upgraded["columns"]["wallets"])
    assert {
        "id",
        "account_id",
        "previous_status",
        "new_status",
        "actor_type",
        "actor_id",
        "reason",
        "changed_at",
    }.issubset(upgraded["columns"]["account_status_audits"])

    assert (
        "ix_account_status_audits_account_changed_at"
        in upgraded["indexes"]["account_status_audits"]
    )
    assert "uq_accounts_user_id" in upgraded["unique_constraints"]["accounts"]
    assert (
        "uq_wallets_account_id_currency_code"
        in upgraded["unique_constraints"]["wallets"]
    )
    assert {
        "ck_accounts_status",
    }.issubset(upgraded["check_constraints"]["accounts"])
    assert {
        "ck_wallets_currency_code_eur",
        "ck_wallets_balance_minor_units_nonnegative",
    }.issubset(upgraded["check_constraints"]["wallets"])
    assert {
        "ck_account_status_audits_previous_status",
        "ck_account_status_audits_new_status",
        "ck_account_status_audits_actor_type",
        "ck_account_status_audits_reason",
    }.issubset(upgraded["check_constraints"]["account_status_audits"])

    expected_foreign_keys = {
        "accounts": "fk_accounts_user_id_users",
        "wallets": "fk_wallets_account_id_accounts",
        "account_status_audits": (
            "fk_account_status_audits_account_id_accounts"
        ),
    }
    for table, constraint_name in expected_foreign_keys.items():
        foreign_key = upgraded["foreign_keys"][table][constraint_name]
        assert foreign_key["options"]["ondelete"] == "RESTRICT"

    assert await _user_exists(database_url, existing_user.id)

    _run_alembic(database_url, "downgrade", "8c4e0cf1621a")
    downgraded = await _schema_snapshot(database_url)
    assert not {
        "accounts",
        "wallets",
        "account_status_audits",
    } & downgraded["tables"]
    assert {
        "users",
        "user_sessions",
        "refresh_tokens",
    }.issubset(downgraded["tables"])
    assert await _user_exists(database_url, existing_user.id)

    _run_alembic(database_url, "upgrade", "head")
    upgraded_again = await _schema_snapshot(database_url)
    assert {
        "accounts",
        "wallets",
        "account_status_audits",
    }.issubset(upgraded_again["tables"])
    assert await _user_exists(database_url, existing_user.id)
