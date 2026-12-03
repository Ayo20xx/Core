import hashlib

from redis.asyncio import Redis as RedisClient
from redis.exceptions import RedisError

LOGIN_FAILURE_WINDOW_SECONDS = 900
LOGIN_EMAIL_FAILURE_LIMIT = 5
LOGIN_IP_FAILURE_LIMIT = 30


class LoginRateLimitUnavailable(Exception):
    pass


class LoginAttemptsExceeded(Exception):
    pass


class LoginRateLimiter:
    def __init__(self, redis: RedisClient) -> None:
        self.redis = redis

    @staticmethod
    def _keys(email: str, client_ip: str | None) -> tuple[tuple[str, int], ...]:
        email_hash = hashlib.sha256(email.encode("utf-8")).hexdigest()
        ip_hash = hashlib.sha256((client_ip or "unknown").encode("utf-8")).hexdigest()
        return (
            (f"auth:login:email:{email_hash}", LOGIN_EMAIL_FAILURE_LIMIT),
            (f"auth:login:ip:{ip_hash}", LOGIN_IP_FAILURE_LIMIT),
        )

    async def check(self, email: str, client_ip: str | None) -> None:
        try:
            for key, limit in self._keys(email, client_ip):
                failures = int(await self.redis.get(key) or 0)
                if failures >= limit:
                    raise LoginAttemptsExceeded
        except RedisError as exc:
            raise LoginRateLimitUnavailable from exc

    async def record_failure(self, email: str, client_ip: str | None) -> None:
        try:
            for key, _limit in self._keys(email, client_ip):
                failures = await self.redis.incr(key)
                if failures == 1:
                    await self.redis.expire(key, LOGIN_FAILURE_WINDOW_SECONDS)
        except RedisError as exc:
            raise LoginRateLimitUnavailable from exc

    async def reset(self, email: str, client_ip: str | None) -> None:
        try:
            await self.redis.delete(
                *(key for key, _limit in self._keys(email, client_ip))
            )
        except RedisError as exc:
            raise LoginRateLimitUnavailable from exc
