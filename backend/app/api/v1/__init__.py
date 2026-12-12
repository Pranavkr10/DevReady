"""Version 1 API routes."""

from fastapi import APIRouter

from app.api.v1.analyses import router as analyses_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.profiles import router as profiles_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(jobs_router)
api_v1_router.include_router(analyses_router)
api_v1_router.include_router(profiles_router)
