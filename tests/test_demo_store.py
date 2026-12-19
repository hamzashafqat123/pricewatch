from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.models import Alert, PricePoint, Product
from app.seed import seed_demo
from app.services.demo_catalog import BY_SLUG, CATALOG, default_target, demo_price
from app.services.extractors import default_extractor

LAMP = BY_SLUG["walnut-desk-lamp"]
T0 = datetime(2026, 11, 1, 12, 0)


def test_demo_price_is_deterministic_within_a_step():
    assert demo_price(LAMP, T0) == demo_price(LAMP, T0 + timedelta(minutes=5))
    assert demo_price(LAMP, T0) == demo_price(LAMP, T0)


def test_demo_price_moves_over_time_and_has_sales():
    prices = {demo_price(LAMP, T0 + timedelta(hours=6 * i)) for i in range(120)}
    assert len(prices) > 10
    assert min(prices) <= default_target(LAMP)  # a sale pushes it to/below the target
    assert all(str(p).endswith(".99") for p in prices)


def test_demo_store_pages_are_extractable(client):
    for product in CATALOG:
        response = client.get(f"/demo-store/products/{product.slug}")
        assert response.status_code == 200
        extracted = default_extractor().extract(response.text)
        assert extracted is not None, product.slug
        assert extracted.source == product.markup
        assert extracted.currency == product.currency
        assert extracted.name == product.name


def test_demo_store_unknown_product_and_robots(client):
    assert client.get("/demo-store/products/nope").status_code == 404
    robots = client.get("/robots.txt").text
    assert "Disallow: /api/" in robots and "Allow: /demo-store/" in robots
    assert client.get("/demo-store/").status_code == 200


async def test_seed_creates_30_days_of_history_and_alerts(session_factory, settings):
    async with session_factory() as session:
        counts = await seed_demo(session, settings, days=30, every_hours=6, now=T0)
        again = await seed_demo(session, settings, days=30, every_hours=6, now=T0)  # idempotent
        products = list(await session.scalars(select(Product)))
        points = await session.scalar(select(func.count(PricePoint.id)))
        alerts = await session.scalar(select(func.count(Alert.id)))

    assert counts == again
    assert counts["products"] == len(CATALOG) == len(products)
    assert counts["price_points"] == len(CATALOG) * 121 == points
    assert alerts == counts["alerts"] > 0
    assert all(p.url.startswith("http://demo.test/demo-store/products/") for p in products)
    assert all(isinstance(p.current_price, Decimal) for p in products)
