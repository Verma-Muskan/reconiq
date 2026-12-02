"""HTTP routes. Business logic belongs in services."""

from fastapi import APIRouter

from app.api import agent, batches, dashboard, documents, health, results

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(agent.router)
api_router.include_router(batches.router)
api_router.include_router(documents.router)
api_router.include_router(results.router)
api_router.include_router(dashboard.router)
