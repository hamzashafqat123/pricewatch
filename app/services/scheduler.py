"""Periodic checking of all active products (a small asyncio loop, no extra infrastructure)."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Product
from app.services.checker import CheckOutcome, CheckStatus, PriceChecker

logger = logging.getLogger(__name__)


@dataclass
class CycleSummary:
    outcomes: list[CheckOutcome] = field(default_factory=list)

    def count(self, status: CheckStatus) -> int:
        return sum(1 for o in self.outcomes if o.status is status)

    @property
    def alerts_created(self) -> int:
        return sum(len(o.alerts) for o in self.outcomes)


async def run_check_cycle(
    session_factory: async_sessionmaker[AsyncSession],
    checker: PriceChecker,
    concurrency: int = 4,
) -> CycleSummary:
    """Check every active product. Each product gets its own session, so one failure is isolated.

    Products are checked concurrently; the fetcher's per-domain rate limiter still serialises
    requests to the same site.
    """
    async with session_factory() as session:
        ids = list(
            await session.scalars(select(Product.id).where(Product.active.is_(True)).order_by(Product.id))
        )
    semaphore = asyncio.Semaphore(concurrency)

    async def check_one(product_id: int) -> CheckOutcome | None:
        async with semaphore, session_factory() as session:
            product = await session.get(Product, product_id)
            if product is None or not product.active:
                return None
            try:
                return await checker.check(session, product)
            except Exception as exc:  # noqa: BLE001 - one bad product must not stop the cycle
                logger.exception("Unexpected error checking product %s", product_id)
                return CheckOutcome(product_id, CheckStatus.FAILED, error=f"Internal error: {exc}")

    results = await asyncio.gather(*(check_one(pid) for pid in ids))
    summary = CycleSummary([r for r in results if r is not None])
    logger.info(
        "Check cycle done: %d checked, %d ok, %d alerts",
        len(summary.outcomes),
        summary.count(CheckStatus.OK),
        summary.alerts_created,
    )
    return summary


class PriceScheduler:
    def __init__(
        self,
        job: Callable[[], Awaitable[object]],
        interval_seconds: float,
        initial_delay_seconds: float = 0,
    ):
        self._job = job
        self._interval = interval_seconds
        self._initial_delay = initial_delay_seconds
        self._task: asyncio.Task | None = None
        self.runs = 0

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._loop(), name="pricewatch-scheduler")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(self._initial_delay)
        while True:
            try:
                await self._job()
            except Exception:  # noqa: BLE001 - keep the scheduler alive
                logger.exception("Scheduled check cycle failed")
            self.runs += 1
            await asyncio.sleep(self._interval)
