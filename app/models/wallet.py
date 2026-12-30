from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin

if TYPE_CHECKING:
    from app.models.account import Account


class Wallet(CreatedAtMixin, Base):
    __tablename__ = "wallets"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "currency_code",
            name="uq_wallets_account_id_currency_code",
        ),
        CheckConstraint(
            "currency_code = 'EUR'",
            name="ck_wallets_currency_code_eur",
        ),
        CheckConstraint(
            "balance_minor_units >= 0",
            name="ck_wallets_balance_minor_units_nonnegative",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    account_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "accounts.id",
            name="fk_wallets_account_id_accounts",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    currency_code: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="EUR",
        server_default="EUR",
    )
    balance_minor_units: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default="0",
    )

    account: Mapped["Account"] = relationship(back_populates="wallets")
