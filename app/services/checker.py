"""Checks one product: fetch -> extract -> store price point -> evaluate and deliver alerts."""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import utcnow
from app.models import Alert, PricePoint, Product
from app.services.alerts import AlertService
from app.services.extractors import ExtractorChain
from app.services.fetcher import FetchError, PageFetcher, RobotsDisallowed

logger = logging.getLogger(__name__)


class CheckStatus(StrEnum):
    OK = "ok"
    BLOCKED = "blocked"
    FAILED = "failed"


@dataclass
class CheckOutcome:
    product_id: int
    status: CheckStatus
    price: Decimal | None = None
    currency: str | None = None
    error: str | None = None
    alerts: list[Alert] = field(default_factory=list)


async def latest_point(session: AsyncSession, product_id: int) -> PricePoint | None:
    return await session.scalar(
        select(PricePoint)
        .where(PricePoint.product_id == product_id)
        .order_by(PricePoint.checked_at.desc(), PricePoint.id.desc())
        .limit(1)
    )


class PriceChecker:
    def __init__(self, fetcher: PageFetcher, extractor: ExtractorChain, alerts: AlertService):
        self._fetcher = fetcher
        self._extractor = extractor
        self._alerts = alerts
        # One check at a time per product, so a manual check and a scheduled one cannot race.
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def check(
        self, session: AsyncSession, product: Product, now: datetime | None = None
    ) -> CheckOutcome:
        async with self._locks[product.id]:
            now = now or utcnow()
            try:
                html = await self._fetcher.fetch(product.url)
            except RobotsDisallowed as exc:
                return await self._fail(session, product, CheckStatus.BLOCKED, str(exc), now)
            except FetchError as exc:
                return await self._fail(session, product, CheckStatus.FAILED, str(exc), now)

            extracted = self._extractor.extract(html)
            if extracted is None:
                return await self._fail(session, product, CheckStatus.FAILED, "No price found on page", now)

            previous = await latest_point(session, product.id)
            point = PricePoint(
                product_id=product.id,
                price=extracted.price,
                currency=extracted.currency,
                source=extracted.source,
                checked_at=now,
            )
            session.add(point)
            await session.flush()

            product.current_price = extracted.price
            product.currency = extracted.currency or product.currency
            product.name = product.name or extracted.name
            product.last_checked_at = now
            product.last_error = None

            alerts = await self._alerts.create_alerts(session, product, previous, point)
            await session.commit()
            await self._alerts.deliver(session, product, alerts)
            logger.info("Checked %s: %s %s", product.url, extracted.price, extracted.currency or "")
            return CheckOutcome(product.id, CheckStatus.OK, extracted.price, extracted.currency, None, alerts)

    async def _fail(
        self, session: AsyncSession, product: Product, status: CheckStatus, error: str, now: datetime
    ) -> CheckOutcome:
        logger.warning("Check failed for %s: %s", product.url, error)
        product.last_checked_at = now
        product.last_error = error[:500]
        await session.commit()
        return CheckOutcome(product.id, status, error=error)
