"""add timestamp server defaults

Revision ID: 8c4e0cf1621a
Revises: bd78ef120a9c
Create Date: 2026-12-05 12:53:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "8c4e0cf1621a"
down_revision = "bd78ef120a9c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table_name, column_name in (
        ("users", "created_at"),
        ("users", "updated_at"),
        ("user_sessions", "created_at"),
        ("user_sessions", "last_used_at"),
        ("refresh_tokens", "created_at"),
    ):
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.DateTime(timezone=True),
            existing_nullable=False,
            server_default=sa.func.now(),
        )


def downgrade() -> None:
    for table_name, column_name in (
        ("refresh_tokens", "created_at"),
        ("user_sessions", "last_used_at"),
        ("user_sessions", "created_at"),
        ("users", "updated_at"),
        ("users", "created_at"),
    ):
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.DateTime(timezone=True),
            existing_nullable=False,
            server_default=None,
        )
