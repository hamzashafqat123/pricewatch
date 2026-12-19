"""Composition root: builds every collaborator once and wires them together."""

from dataclasses import dataclass
from functools import partial

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import make_engine, make_session_factory
from app.services.alerts import AlertService
from app.services.checker import PriceChecker
from app.services.extractors import default_extractor
from app.services.fetcher import DomainRateLimiter, PageFetcher, RobotsPolicy, make_http_client
from app.services.notifiers import Notifier, build_notifier
from app.services.scheduler import PriceScheduler, run_check_cycle


@dataclass
class Container:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    http: httpx.AsyncClient
    checker: PriceChecker
    scheduler: PriceScheduler

    async def run_cycle(self):
        return await run_check_cycle(self.session_factory, self.checker, self.settings.check_concurrency)

    async def aclose(self) -> None:
        await self.scheduler.stop()
        await self.http.aclose()
        await self.engine.dispose()


def build_container(
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    notifier: Notifier | None = None,
) -> Container:
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)
    http = make_http_client(settings.user_agent, settings.request_timeout_seconds, transport)
    fetcher = PageFetcher(
        http,
        RobotsPolicy(http, settings.user_agent, settings.robots_cache_seconds),
        DomainRateLimiter(settings.rate_limit_seconds),
        settings.max_page_bytes,
    )
    alerts = AlertService(notifier or build_notifier(settings, http), settings.drop_alert_percent)
    checker = PriceChecker(fetcher, default_extractor(), alerts)
    container = Container(settings, engine, session_factory, http, checker, None)  # type: ignore[arg-type]
    container.scheduler = PriceScheduler(
        partial(Container.run_cycle, container),
        interval_seconds=settings.check_interval_minutes * 60,
        initial_delay_seconds=settings.scheduler_initial_delay_seconds,
    )
    return container
