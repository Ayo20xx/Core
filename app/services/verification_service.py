import hashlib
import hmac
import secrets
from datetime import UTC, datetime

from redis.asyncio import Redis as RedisClient
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import auth_setting
from app.models.user import User
from app.repositories.auth_repository import AuthRepository
from app.services.mail_service import MailDeliveryError, MailService

CODE_TTL_SECONDS = 900
MAX_VERIFICATION_ATTEMPTS = 5


def verification_code_digest(code: str) -> str:
    key = auth_setting.jwt_secret_key.get_secret_value().encode("utf-8")
    message = b"core:email-verification-code:" + code.encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


class VerificationUnavailable(Exception):
    pass


class VerificationEmailUnavailable(Exception):
    pass


class VerificationCodeNotFound(Exception):
    pass


class VerificationCodeAlreadyUsed(Exception):
    pass


class VerificationCodeInvalid(Exception):
    pass


class VerificationAttemptsExceeded(Exception):
    pass


class VerificationUserNotFound(Exception):
    pass


class EmailAlreadyVerified(Exception):
    pass


class VerificationService:
    def __init__(
        self,
        redis: RedisClient,
        repository: AuthRepository | None = None,
        mail_service: MailService | None = None,
    ) -> None:
        self.redis = redis
        self.repository = repository or AuthRepository()
        self.mail_service = mail_service or MailService()

    async def send_code(self, email: str) -> None:
        code = f"{secrets.randbelow(1_000_000):06d}"
        key = f"verification:code:{email}"
        try:
            await self.redis.setex(
                key,
                CODE_TTL_SECONDS,
                verification_code_digest(code),
            )
        except RedisError as exc:
            raise VerificationUnavailable from exc

        try:
            await self.mail_service.send_verification_code(email, code)
        except MailDeliveryError as exc:
            try:
                await self.redis.delete(key)
            except RedisError as redis_exc:
                raise VerificationUnavailable from redis_exc
            raise VerificationEmailUnavailable from exc

    async def verify(self, session: AsyncSession, email: str, code: str) -> User:
        key = f"verification:code:{email}"
        attempts_key = f"verification:attempts:{email}"

        try:
            code_hash = await self.redis.get(key)
            if code_hash is None:
                raise VerificationCodeNotFound

            attempts = await self.redis.incr(attempts_key)
            await self.redis.expire(attempts_key, CODE_TTL_SECONDS, nx=True)  
            if attempts >= MAX_VERIFICATION_ATTEMPTS:
                await self.redis.delete(key)
                raise VerificationAttemptsExceeded

            if not secrets.compare_digest(code_hash, verification_code_digest(code)):
                attempts = await self.redis.incr(attempts_key)
                await self.redis.expire(attempts_key, CODE_TTL_SECONDS)
                if attempts >= MAX_VERIFICATION_ATTEMPTS:
                    await self.redis.delete(key)
                    raise VerificationAttemptsExceeded
                raise VerificationCodeInvalid

            consumed_hash = await self.redis.getdel(key)
            if consumed_hash != code_hash:
                raise VerificationCodeAlreadyUsed
            await self.redis.delete(attempts_key)
        except RedisError as exc:
            raise VerificationUnavailable from exc

        user = await self.repository.verify_email(session, email)
        if user is None:
            raise VerificationUserNotFound

        await session.commit()
        await session.refresh(user)
        return user

    async def resend(self, session: AsyncSession, email: str) -> None:
        user = await self.repository.get_by_email(session, email=email)
        if user is None:
            raise VerificationUserNotFound
        if user.email_verified_at is not None:
            raise EmailAlreadyVerified

        try:
            await self.redis.delete(
                f"verification:code:{email}",
                f"verification:attempts:{email}",
            )
        except RedisError as exc:
            raise VerificationUnavailable from exc

        await self.send_code(email)
