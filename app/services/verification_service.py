import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime

from redis.asyncio import Redis as RedisClient
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import setting
from app.exceptions.verification import (
    EmailAlreadyVerified,
    VerificationAttemptsExceeded,
    VerificationCodeAlreadyUsed,
    VerificationCodeInvalid,
    VerificationCodeNotFound,
    VerificationEmailUnavailable,
    VerificationResendTooSoon,
    VerificationUnavailable,
    VerificationUserNotFound,
)
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.services.mail_service import MailDeliveryError, MailService

CODE_TTL_SECONDS = 900
RESEND_COOLDOWN_SECONDS = 60
MAX_VERIFICATION_ATTEMPTS = 5
logger = logging.getLogger(__name__)


def verification_code_digest(code: str) -> str:
    key = setting.jwt_secret_key.get_secret_value().encode("utf-8")
    message = b"core:email-verification-code:" + code.encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


class VerificationService:
    def __init__(
        self,
        redis: RedisClient,
        repository: UserRepository | None = None,
        mail_service: MailService | None = None,
    ) -> None:
        self.redis = redis
        self.repository = (
            repository if repository is not None else UserRepository()
        )
        self.mail_service = (
            mail_service if mail_service is not None else MailService()
        )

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

    async def send_registration_code(self, email: str) -> None:
        try:
            await self.send_code(email)
        except VerificationUnavailable:
            logger.warning(
                "Could not issue or send a verification code after registration; "
                "the user can request another code.",
                exc_info=True,
            )

    async def verify(self, session: AsyncSession, email: str, code: str) -> User:
        key = f"verification:code:{email}"
        attempts_key = f"verification:attempts:{email}"

        try:
            code_hash = await self.redis.get(key)
            if code_hash is None:
                raise VerificationCodeNotFound

            attempts = await self.redis.incr(attempts_key)
            await self.redis.expire(attempts_key, CODE_TTL_SECONDS, nx=True)

            if not secrets.compare_digest(code_hash, verification_code_digest(code)):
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
        cooldown_key = f"verification:cooldown:{email}"
        try:
            acquired = await self.redis.set(
                cooldown_key,
                "1",
                ex=RESEND_COOLDOWN_SECONDS,
                nx=True,
            )
            if not acquired:
                retry_after = await self.redis.ttl(cooldown_key)
                raise VerificationResendTooSoon(max(retry_after, 1))
        except RedisError as exc:
            raise VerificationUnavailable from exc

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
