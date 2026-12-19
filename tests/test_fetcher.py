import httpx
import pytest
import respx

from app.services.fetcher import (
    DomainRateLimiter,
    FetchError,
    PageFetcher,
    RobotsDisallowed,
    RobotsPolicy,
    make_http_client,
)

UA = "PriceWatch/1.0 (+portfolio demo)"


def robots_client(status: int = 200, body: str = "", exc: Exception | None = None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if exc:
            raise exc
        return httpx.Response(status, text=body)

    return make_http_client(UA, 5, httpx.MockTransport(handler)), calls


async def test_robots_rules_allow_and_disallow():
    client, _ = robots_client(body="User-agent: *\nDisallow: /checkout/\nAllow: /\n")
    robots = RobotsPolicy(client, UA)
    assert await robots.allowed("https://shop.example/products/kettle")
    assert not await robots.allowed("https://shop.example/checkout/cart")


async def test_robots_rule_for_our_user_agent():
    body = "User-agent: PriceWatch\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    client, _ = robots_client(body=body)
    assert not await RobotsPolicy(client, UA).allowed("https://shop.example/products/kettle")


@pytest.mark.parametrize(("status", "allowed"), [(404, True), (410, True), (403, False), (503, False)])
async def test_robots_status_codes(status, allowed):
    client, _ = robots_client(status=status)
    assert await RobotsPolicy(client, UA).allowed("https://shop.example/p") is allowed


async def test_robots_network_error_is_disallow():
    client, _ = robots_client(exc=httpx.ConnectError("down"))
    assert not await RobotsPolicy(client, UA).allowed("https://shop.example/p")


async def test_robots_is_cached_per_origin_with_ttl():
    clock = [0.0]
    client, calls = robots_client(body="User-agent: *\nAllow: /\n")
    robots = RobotsPolicy(client, UA, ttl_seconds=60, clock=lambda: clock[0])
    await robots.allowed("https://a.example/1")
    await robots.allowed("https://a.example/2")
    await robots.allowed("https://b.example/1")
    assert len(calls) == 2
    clock[0] = 61
    await robots.allowed("https://a.example/3")
    assert len(calls) == 3


async def test_rate_limiter_spaces_requests_per_domain():
    clock = [100.0]
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    limiter = DomainRateLimiter(2.0, clock=lambda: clock[0], sleep=fake_sleep)
    await limiter.wait("a.example")  # first request: immediate
    await limiter.wait("b.example")  # other domain: immediate
    await limiter.wait("a.example")  # must wait 2s
    clock[0] += 5
    await limiter.wait("a.example")  # interval already passed: immediate
    assert sleeps == [2.0]


@respx.mock
async def test_fetcher_checks_robots_first_and_sends_user_agent():
    respx.get("https://shop.example/robots.txt").respond(200, text="User-agent: *\nDisallow: /private/\n")
    page = respx.get("https://shop.example/products/kettle").respond(200, text="<html>ok</html>")
    blocked = respx.get("https://shop.example/private/item").respond(200, text="secret")

    async with make_http_client(UA, 5) as client:
        fetcher = PageFetcher(client, RobotsPolicy(client, UA), DomainRateLimiter(0))
        assert await fetcher.fetch("https://shop.example/products/kettle") == "<html>ok</html>"
        with pytest.raises(RobotsDisallowed):
            await fetcher.fetch("https://shop.example/private/item")

    assert page.calls.last.request.headers["user-agent"] == UA
    assert respx.calls[0].request.url.path == "/robots.txt"
    assert not blocked.called


@respx.mock
async def test_fetcher_http_errors_raise_fetch_error():
    respx.get("https://shop.example/robots.txt").respond(404)
    respx.get("https://shop.example/gone").respond(500)
    respx.get("https://shop.example/big").respond(200, text="x" * 200)
    respx.get("https://shop.example/timeout").mock(side_effect=httpx.ReadTimeout("slow"))

    async with make_http_client(UA, 5) as client:
        fetcher = PageFetcher(client, RobotsPolicy(client, UA), DomainRateLimiter(0), max_bytes=100)
        with pytest.raises(FetchError, match="HTTP 500"):
            await fetcher.fetch("https://shop.example/gone")
        with pytest.raises(FetchError, match="too large"):
            await fetcher.fetch("https://shop.example/big")
        with pytest.raises(FetchError, match="ReadTimeout"):
            await fetcher.fetch("https://shop.example/timeout")
