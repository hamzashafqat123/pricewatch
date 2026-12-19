import asyncio
from decimal import Decimal as D

from sqlalchemy import func, select

from app.models import Alert, PricePoint, Product
from app.services.alerts import AlertService
from app.services.checker import CheckStatus, PriceChecker
from app.services.extractors import default_extractor
from app.services.fetcher import DomainRateLimiter, PageFetcher, RobotsPolicy, make_http_client
from app.services.scheduler import PriceScheduler, run_check_cycle

UA = "PriceWatch/1.0 (+portfolio demo)"


def make_checker(web, notifier):
    client = make_http_client(UA, 5, web.transport)
    fetcher = PageFetcher(client, RobotsPolicy(client, UA), DomainRateLimiter(0))
    return PriceChecker(fetcher, default_extractor(), AlertService(notifier, 10)), client


async def add_product(session_factory, url, target="80", active=True):
    async with session_factory() as session:
        product = Product(url=url, target_price=D(target), active=active)
        session.add(product)
        await session.commit()
        return product.id


async def test_check_records_price_point_and_alerts(session_factory, web, spy, jsonld_page):
    url = "https://shop.example/kettle"
    pid = await add_product(session_factory, url)
    checker, client = make_checker(web, spy)

    async with session_factory() as session:
        product = await session.get(Product, pid)
        web.page(url, jsonld_page("100.00"))
        first = await checker.check(session, product)
        web.page(url, jsonld_page("75.00"))
        second = await checker.check(session, product)
        web.page(url, jsonld_page("75.00"))
        third = await checker.check(session, product)

        points = await session.scalar(select(func.count(PricePoint.id)))
        alerts = list(await session.scalars(select(Alert).order_by(Alert.id)))
    await client.aclose()

    assert first.status is CheckStatus.OK and first.alerts == []
    assert {a.kind for a in second.alerts} == {"target_reached", "price_drop"}
    assert third.alerts == []  # same price again: no duplicate alert
    assert points == 3
    assert len(alerts) == 2 and all(a.delivered for a in alerts)
    assert len(spy.sent) == 2
    assert product.current_price == D("75.00") and product.name == "Test Kettle"
    assert product.currency == "USD" and product.last_error is None


async def test_check_blocked_by_robots(session_factory, web, spy, jsonld_page):
    url = "https://strict.example/item"
    web.robots["https://strict.example"] = (200, "User-agent: *\nDisallow: /\n")
    web.page(url, jsonld_page("10"))
    pid = await add_product(session_factory, url)
    checker, client = make_checker(web, spy)
    async with session_factory() as session:
        product = await session.get(Product, pid)
        outcome = await checker.check(session, product)
    await client.aclose()
    assert outcome.status is CheckStatus.BLOCKED
    assert product.last_error == "Blocked by robots.txt"
    assert all(r.url.path == "/robots.txt" for r in web.requests)


async def test_check_without_price_fails(session_factory, web, spy):
    url = "https://shop.example/about"
    web.page(url, "<html><body>no price here</body></html>")
    pid = await add_product(session_factory, url)
    checker, client = make_checker(web, spy)
    async with session_factory() as session:
        outcome = await checker.check(session, await session.get(Product, pid))
    await client.aclose()
    assert outcome.status is CheckStatus.FAILED and outcome.error == "No price found on page"


async def test_cycle_checks_only_active_and_isolates_failures(session_factory, web, spy, jsonld_page):
    web.page("https://a.example/1", jsonld_page("50"))
    web.page("https://b.example/2", jsonld_page("60"))
    web.raise_for.add("https://c.example/3")
    ids = [
        await add_product(session_factory, "https://a.example/1"),
        await add_product(session_factory, "https://b.example/2"),
        await add_product(session_factory, "https://c.example/3"),
        await add_product(session_factory, "https://d.example/4", active=False),
    ]
    checker, client = make_checker(web, spy)
    summary = await run_check_cycle(session_factory, checker, concurrency=2)
    await client.aclose()

    by_id = {o.product_id: o for o in summary.outcomes}
    assert set(by_id) == set(ids[:3])
    assert by_id[ids[0]].status is CheckStatus.OK
    assert by_id[ids[1]].status is CheckStatus.OK
    assert by_id[ids[2]].status is CheckStatus.FAILED
    assert summary.count(CheckStatus.OK) == 2
    assert summary.alerts_created == 2  # both first observations are below target 80
    assert not any("d.example" in str(r.url) for r in web.requests)


async def test_cycle_survives_unexpected_exception(session_factory):
    pid = await add_product(session_factory, "https://x.example/1")

    class ExplodingChecker:
        async def check(self, session, product):
            raise RuntimeError("bug")

    summary = await run_check_cycle(session_factory, ExplodingChecker())
    assert summary.outcomes[0].product_id == pid
    assert summary.outcomes[0].status is CheckStatus.FAILED


async def test_scheduler_runs_repeatedly_survives_errors_and_stops():
    runs = []

    async def job():
        runs.append(1)
        if len(runs) == 2:
            raise RuntimeError("transient")

    scheduler = PriceScheduler(job, interval_seconds=0.01, initial_delay_seconds=0)
    scheduler.start()
    for _ in range(100):
        if len(runs) >= 4:
            break
        await asyncio.sleep(0.01)
    assert scheduler.running
    await scheduler.stop()
    assert not scheduler.running
    assert len(runs) >= 4
    count = len(runs)
    await asyncio.sleep(0.05)
    assert len(runs) == count


async def test_concurrent_checks_of_same_product_are_serialised(session_factory, web, spy, jsonld_page):
    url = "https://shop.example/kettle"
    web.page(url, jsonld_page("70"))
    pid = await add_product(session_factory, url)
    checker, client = make_checker(web, spy)

    async def one():
        async with session_factory() as session:
            return await checker.check(session, await session.get(Product, pid))

    outcomes = await asyncio.gather(one(), one())
    await client.aclose()
    assert sum(len(o.alerts) for o in outcomes) == 1  # target crossing alerted exactly once
