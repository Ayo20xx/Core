from typing import Annotated

from fastapi import Depends
from redis.asyncio import Redis as RedisClient

from app.db.session import redis_client


def get_redis() -> RedisClient:
    return redis_client


async def close_redis() -> None:
    await redis_client.aclose()


RedisDep = Annotated[RedisClient, Depends(get_redis)]
