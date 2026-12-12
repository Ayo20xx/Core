from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from app.api.v1 import router as v1_router
from app.core.redis import close_redis
from app.db.session import engine
from app.exceptions.handlers import register_exception_handlers


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with AsyncExitStack() as stack:
        stack.push_async_callback(engine.dispose)
        stack.push_async_callback(close_redis)
        yield


app = FastAPI(title="CORE", lifespan=lifespan)
register_exception_handlers(app)
app.include_router(v1_router, prefix="/api/v1")


