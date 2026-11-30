from fastapi import FastAPI

from app import __version__
from app.api import api_router
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    configure_logging(get_settings().log_level)
    app = FastAPI(
        title="ReconIQ API",
        version=__version__,
        description="Reconciles invoices, purchase orders and goods receipt notes.",
    )
    register_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
