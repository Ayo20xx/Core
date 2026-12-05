from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1 import router as v1_router
from app.core.redis import close_redis
from app.exceptions.handlers import register_exception_handlers
from app.services.mail_service import MailService


@asynccontextmanager
async def lifespan(_app: FastAPI):
    MailService()
    yield
    await close_redis()


app = FastAPI(title="CORE", lifespan=lifespan)
register_exception_handlers(app)
app.include_router(v1_router, prefix="/api/v1")


