"""add accounts, wallets, and account status audits

Revision ID: d49c7120ae63
Revises: 8c4e0cf1621a
Create Date: 2026-12-15 19:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "d49c7120ae63"
down_revision = "8c4e0cf1621a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'ACTIVE', 'SUSPENDED', 'CLOSED')",
            name="ck_accounts_status",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_accounts_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_accounts_user_id", "accounts", ["user_id"])

    op.create_table(
        "wallets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column(
            "currency_code",
            sa.String(length=3),
            server_default="EUR",
            nullable=False,
        ),
        sa.Column(
            "balance_minor_units",
            sa.BigInteger(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "balance_minor_units >= 0",
            name="ck_wallets_balance_minor_units_nonnegative",
        ),
        sa.CheckConstraint(
            "currency_code = 'EUR'",
            name="ck_wallets_currency_code_eur",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_wallets_account_id_accounts",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "account_id",
            "currency_code",
            name="uq_wallets_account_id_currency_code",
        ),
    )

    op.create_table(
        "account_status_audits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("previous_status", sa.String(length=20), nullable=True),
        sa.Column("new_status", sa.String(length=20), nullable=False),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "new_status IN ('PENDING', 'ACTIVE', 'SUSPENDED', 'CLOSED')",
            name="ck_account_status_audits_new_status",
        ),
        sa.CheckConstraint(
            "previous_status IS NULL OR previous_status IN "
            "('PENDING', 'ACTIVE', 'SUSPENDED', 'CLOSED')",
            name="ck_account_status_audits_previous_status",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_account_status_audits_account_id_accounts",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_account_status_audits_account_changed_at",
        "account_status_audits",
        ["account_id", "changed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_account_status_audits_account_changed_at",
        table_name="account_status_audits",
    )
    op.drop_table("account_status_audits")
    op.drop_table("wallets")
    op.drop_index("ix_accounts_user_id", table_name="accounts")
    op.drop_table("accounts")
