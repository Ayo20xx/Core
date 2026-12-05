from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from redis import RedisError

from app.api.v1 import router as v1_router
from app.core.redis import close_redis


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await close_redis()


app = FastAPI(title="CORE", lifespan=lifespan)

@app.exception_handler(RedisError)
async def redis_down(_req, _exc):
    return JSONResponse(status_code=503, content={"detail": "Service temporarily unavailable"})

app.include_router(v1_router, prefix="/api/v1")


