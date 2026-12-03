from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from redis.asyncio import Redis as RedisClient

from app.core.config import RedisSettings


@lru_cache
def get_redis() -> RedisClient:
    return RedisSettings().redis_client()


async def close_redis() -> None:
    if get_redis.cache_info().currsize:
        await get_redis().aclose()
        get_redis.cache_clear()


RedisDep = Annotated[RedisClient, Depends(get_redis)]
