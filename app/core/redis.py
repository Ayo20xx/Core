from typing import Annotated

from fastapi import Depends
from redis.asyncio import Redis as RedisClient

from app.core.config import setting

redis_client = RedisClient.from_url(setting.redis_url, decode_responses=True)


def get_redis() -> RedisClient:
    return redis_client


async def close_redis() -> None:
    await redis_client.aclose()


RedisDep = Annotated[RedisClient, Depends(get_redis)]
