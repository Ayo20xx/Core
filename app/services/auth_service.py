
from redis.asyncio import Redis as RedisClient
from sqlalchemy import exc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, verify_password_hash
from app.exceptions.auth import (
    EmailAlreadyRegistered,
    InvalidCredentials,
    LoginAccountInactive,
    LoginEmailNotVerified,
)
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.user import UsersCreate
from app.services.account_service import AccountService
from app.services.login_rate_limiter import LoginRateLimiter


def _integrity_constraint_name(error: exc.IntegrityError) -> str | None:
    original_error: BaseException | None = error.orig
    while original_error is not None:
        constraint_name = getattr(original_error, "constraint_name", None)
        if constraint_name is None:
            diagnostic = getattr(original_error, "diag", None)
            constraint_name = getattr(diagnostic, "constraint_name", None)
        if constraint_name is not None:
            return constraint_name
        original_error = (
            original_error.__cause__ or original_error.__context__
        )
    return None


class AuthService:
    def __init__(
        self,
        repository: UserRepository | None = None,
        account_service: AccountService | None = None,
    ) -> None:
        self.repository = (
            repository if repository is not None else UserRepository()
        )
        self.account_service = (
            account_service
            if account_service is not None
            else AccountService()
        )

    async def register(self, session: AsyncSession, body: UsersCreate) -> User:
        existing_user = await self.repository.get_by_email(
            session,
            body.email,
        )
        if existing_user is not None:
            raise EmailAlreadyRegistered

        password_hash = hash_password(body.password)

        user = User(
            email=body.email,
            password_hash=password_hash,
            first_name=body.first_name,
            last_name=body.last_name,
        )

        try:
            user = await self.repository.add(session, user)
            await self.account_service.provision_account(session, user.id)
            await session.commit()
            return user
        except exc.IntegrityError as error:
            await session.rollback()
            if _integrity_constraint_name(error) in {
                "ix_users_email",
                "uq_users_email",
                "users_email_key",
            }:
                raise EmailAlreadyRegistered from error
            raise
        except BaseException:
            await session.rollback()
            raise


class LoginService:
    _DUMMY_PASSWORD_HASH = hash_password("core-auth-dummy-password")

    def __init__(
        self,
        redis: RedisClient,
        repository: UserRepository | None = None,
    ) -> None:
        self.repository = (
            repository if repository is not None else UserRepository()
        )
        self.login_rate_limiter = LoginRateLimiter(redis)

    async def authenticate(
        self,
        session: AsyncSession,
        email: str,
        password: str,
        ip: str | None,
    ) -> User:
        await self.login_rate_limiter.check(email, ip)
        user = await self.repository.get_by_email(session, email)
        password_hash = (
            user.password_hash if user is not None else self._DUMMY_PASSWORD_HASH
        )

        password_matches = verify_password_hash(password, password_hash)

        if user is None or not password_matches:
            await self.login_rate_limiter.record_failure(email, ip)
            raise InvalidCredentials

        if user.email_verified_at is None:
            raise LoginEmailNotVerified
        if not user.is_active:
            raise LoginAccountInactive

        await self.login_rate_limiter.reset(email, ip)
        return user
