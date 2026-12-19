"""FastAPI application factory. Run with: uvicorn app.main:app --port 8102"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse

from app import __version__
from app.api import demo_store, routes
from app.config import Settings, get_settings
from app.container import build_container
from app.db import init_db
from app.errors import register_error_handlers
from app.services.notifiers import Notifier

STATIC = Path(__file__).parent / "static"

DESCRIPTION = """Track product prices over time and get alerted when they drop.

Add a product URL and a target price. PriceWatch reads the page's schema.org Product JSON-LD
(falling back to OpenGraph price tags), respects robots.txt, rate-limits per domain, stores every
price point, and raises alerts when the price reaches the target or drops sharply.

Errors use `application/problem+json` (RFC 7807).
"""


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    notifier: Notifier | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        container = build_container(settings, transport=transport, notifier=notifier)
        await init_db(container.engine)
        app.state.container = container
        if settings.scheduler_enabled:
            container.scheduler.start()
        try:
            yield
        finally:
            await container.aclose()

    app = FastAPI(title="PriceWatch", version=__version__, description=DESCRIPTION, lifespan=lifespan)
    register_error_handlers(app)
    app.include_router(routes.router)
    app.include_router(demo_store.router)

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    return app


app = create_app()
