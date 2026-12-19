"""Seed demo products with ~30 days of history.

    python -m app.seed [--days 30] [--every-hours 6]

History is generated from the same deterministic price function the demo store serves, and is
run through the real alert rules, so the alert feed is populated too. Re-running replaces the
demo products (other products are left alone).
"""

import argparse
import asyncio
from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import init_db, make_engine, make_session_factory, utcnow
from app.models import PricePoint, Product
from app.services.alerts import AlertService
from app.services.demo_catalog import CATALOG, default_target, demo_price
from app.services.notifiers import LogNotifier


def demo_url(settings: Settings, slug: str) -> str:
    return f"{settings.public_base_url.rstrip('/')}/demo-store/products/{slug}"


async def seed_demo(
    session: AsyncSession,
    settings: Settings,
    days: int = 30,
    every_hours: int = 6,
    now: datetime | None = None,
) -> dict[str, int]:
    now = now or utcnow()
    alert_service = AlertService(LogNotifier(), settings.drop_alert_percent)
    counts = {"products": 0, "price_points": 0, "alerts": 0}

    for item in CATALOG:
        url = demo_url(settings, item.slug)
        await session.execute(delete(Product).where(Product.url == url))
        product = Product(url=url, name=item.name, target_price=default_target(item), currency=item.currency)
        session.add(product)
        await session.flush()

        previous: PricePoint | None = None
        at = now - timedelta(days=days)
        while at <= now:
            point = PricePoint(
                product_id=product.id,
                price=demo_price(item, at, settings.demo_price_step_minutes),
                currency=item.currency,
                source=item.markup,
                checked_at=at,
            )
            session.add(point)
            await session.flush()
            alerts = await alert_service.create_alerts(session, product, previous, point, created_at=at)
            counts["alerts"] += len(alerts)
            counts["price_points"] += 1
            previous = point
            at += timedelta(hours=every_hours)

        product.current_price = previous.price if previous else None
        product.last_checked_at = previous.checked_at if previous else None
        counts["products"] += 1

    await session.commit()
    return counts


async def _main(days: int, every_hours: int) -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    await init_db(engine)
    async with make_session_factory(engine)() as session:
        counts = await seed_demo(session, settings, days, every_hours)
    await engine.dispose()
    print(
        f"Seeded {counts['products']} demo products, {counts['price_points']} price points, "
        f"{counts['alerts']} alerts into {settings.database_url}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed PriceWatch demo data")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--every-hours", type=int, default=6)
    args = parser.parse_args()
    asyncio.run(_main(args.days, args.every_hours))
