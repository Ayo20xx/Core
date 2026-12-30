from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.wallet import Wallet


class AccountStatus(StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    CLOSED = "CLOSED"


class AccountStatusAuditActorType(StrEnum):
    SYSTEM = "SYSTEM"


class AccountStatusAuditReason(StrEnum):
    ACCOUNT_CREATED = "ACCOUNT_CREATED"


def _enum_column(enum_class: type[StrEnum], name: str) -> SAEnum:
    return SAEnum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda members: [member.value for member in members],
    )


class Account(CreatedAtMixin, Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_accounts_user_id"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "users.id",
            name="fk_accounts_user_id_users",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    status: Mapped[AccountStatus] = mapped_column(
        _enum_column(AccountStatus, "ck_accounts_status"),
        nullable=False,
        default=AccountStatus.PENDING,
        server_default=AccountStatus.PENDING.value,
    )

    user: Mapped["User"] = relationship(back_populates="accounts")
    wallets: Mapped[list["Wallet"]] = relationship(
        back_populates="account",
        passive_deletes="all",
    )
    status_audits: Mapped[list["AccountStatusAudit"]] = relationship(
        back_populates="account",
        passive_deletes="all",
    )


class AccountStatusAudit(Base):
    __tablename__ = "account_status_audits"
    __table_args__ = (
        Index(
            "ix_account_status_audits_account_changed_at",
            "account_id",
            "changed_at",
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
            name="fk_account_status_audits_account_id_accounts",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    previous_status: Mapped[AccountStatus | None] = mapped_column(
        _enum_column(AccountStatus, "ck_account_status_audits_previous_status"),
        nullable=True,
    )
    new_status: Mapped[AccountStatus] = mapped_column(
        _enum_column(AccountStatus, "ck_account_status_audits_new_status"),
        nullable=False,
    )
    actor_type: Mapped[AccountStatusAuditActorType] = mapped_column(
        _enum_column(
            AccountStatusAuditActorType,
            "ck_account_status_audits_actor_type",
        ),
        nullable=False,
    )
    actor_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    reason: Mapped[AccountStatusAuditReason | None] = mapped_column(
        _enum_column(AccountStatusAuditReason, "ck_account_status_audits_reason"),
        nullable=True,
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )

    account: Mapped[Account] = relationship(back_populates="status_audits")
