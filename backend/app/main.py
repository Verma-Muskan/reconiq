import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.api import api_router
from app.core.config import get_settings
from app.core.database import session_factory_dependency
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.services import investigation, processing

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    factory = app.dependency_overrides.get(session_factory_dependency, session_factory_dependency)
    try:
        with factory()() as session:
            recovered = processing.recover_interrupted(session)
            recovered += investigation.recover_interrupted(session)
        if recovered:
            logger.warning("Marked %d interrupted batch(es) as failed", recovered)
    except SQLAlchemyError:
        # The health check reports the database; startup should not crash on it.
        logger.exception("Could not check for interrupted processing")
    yield


def create_app() -> FastAPI:
    configure_logging(get_settings().log_level)
    app = FastAPI(
        title="ReconIQ API",
        version=__version__,
        description="Reconciles invoices, purchase orders and goods receipt notes.",
        lifespan=lifespan,
    )
    register_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
