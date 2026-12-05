from argon2.exceptions import VerifyMismatchError
from redis.asyncio import Redis as RedisClient
from sqlalchemy import exc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, verify_password_hash
from app.exceptions.auth import (
    EmailException,
    InvalidCredentials,
    LoginAccountInactive,
    LoginEmailNotVerified,
)
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.user import UsersCreate
from app.services.login_rate_limiter import LoginRateLimiter


class AuthService:
    _DUMMY_PASSWORD_HASH = hash_password("core-auth-dummy-password")

    def __init__(
        self,
        repository: UserRepository | None = None,
        redis: RedisClient | None = None,
    ) -> None:
        self.repository = repository or UserRepository()
        self.login_rate_limiter = LoginRateLimiter(redis) if redis is not None else None

    async def authenticate(
        self,
        session: AsyncSession,
        email: str,
        password: str,
        ip: str | None,
    ) -> User:
        if self.login_rate_limiter is None:
            raise RuntimeError("Redis is required for authentication")

        await self.login_rate_limiter.check(email, ip)
        user = await self.repository.get_by_email(session, email)
        password_hash = (
            user.password_hash if user is not None else self._DUMMY_PASSWORD_HASH
        )
        try:
            password_matches = verify_password_hash(password, password_hash)
        except VerifyMismatchError:
            password_matches = False

        if user is None or not password_matches:
            await self.login_rate_limiter.record_failure(email, ip)
            raise InvalidCredentials

        if user.email_verified_at is None:
            raise LoginEmailNotVerified
        if not user.is_active:
            raise LoginAccountInactive

        await self.login_rate_limiter.reset(email, ip)
        return user

    async def register(self, session: AsyncSession, body: UsersCreate) -> User:
        # 2. Check if email already exists
        if await self.repository.get_by_email(session, body.email) is not None:
            raise EmailException("This email is already registered.")

        # 3. Hash password
        password_hash = hash_password(body.password)

        # 4. Build User model
        user = User(
            email=body.email,
            password_hash=password_hash,
            first_name=body.first_name,
            last_name=body.last_name,
            email_verified_at=None,
            is_active=True,
        )

        try:
            user = await self.repository.add(session, user)
            await session.commit()
            return user
        except exc.IntegrityError as error:
            await session.rollback()
            raise EmailException("Email already taken.") from error