from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.logger import setup_logging
from app.core.security import AdminAuthMiddleware
from app.db.init_db import init_db
from app.services.scheduler_service import SchedulerService
from app.web.routes import router
from app.web.youtube_routes import router as youtube_router

setup_logging()
scheduler_service = SchedulerService()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler_service.start()
    yield
    scheduler_service.shutdown()


app = FastAPI(title="idol-tweet-bili-sync", lifespan=lifespan)
app.add_middleware(AdminAuthMiddleware)
app.include_router(router)
app.include_router(youtube_router)
