from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from redis.asyncio import Redis as RedisClient

from app.core.config import setting

engine = create_async_engine(
    url=setting.database_url,
    echo=False,

)

redis_client = RedisClient.from_url(setting.redis_url, decode_responses=True)

SessionLocal= async_sessionmaker(
    bind= engine,
    class_= AsyncSession,
    expire_on_commit= False 
)

async def get_session():
    async with SessionLocal() as session:
        yield session 