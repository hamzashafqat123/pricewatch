from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import init_db, make_engine, make_session_factory
from app.main import create_app
from app.services.notifiers import Notification

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeWeb:
    """A tiny offline internet for httpx.MockTransport. Tests set pages and robots per origin."""

    def __init__(self) -> None:
        self.pages: dict[str, tuple[int, str]] = {}
        self.robots: dict[str, tuple[int, str]] = {}
        self.requests: list[httpx.Request] = []
        self.raise_for: set[str] = set()

    def page(self, url: str, html: str, status: int = 200) -> None:
        self.pages[url] = (status, html)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url in self.raise_for:
            raise httpx.ConnectError("boom", request=request)
        if request.url.path == "/robots.txt":
            origin = f"{request.url.scheme}://{request.url.host}"
            status, body = self.robots.get(origin, (200, "User-agent: *\nAllow: /\n"))
            return httpx.Response(status, text=body)
        status, body = self.pages.get(url, (404, "not found"))
        return httpx.Response(status, text=body, headers={"content-type": "text/html"})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


class SpyNotifier:
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    async def send(self, notification: Notification) -> None:
        self.sent.append(notification)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        scheduler_enabled=False,
        rate_limit_seconds=0,
        drop_alert_percent=10,
        public_base_url="http://demo.test",
        log_level="WARNING",
    )


@pytest.fixture
def web() -> FakeWeb:
    return FakeWeb()


@pytest.fixture
def spy() -> SpyNotifier:
    return SpyNotifier()


@pytest.fixture
def client(settings, web, spy) -> TestClient:
    app = create_app(settings, transport=web.transport, notifier=spy)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
async def session_factory(settings):
    engine = make_engine(settings.database_url)
    await init_db(engine)
    yield make_session_factory(engine)
    await engine.dispose()


@pytest.fixture
def jsonld_page() -> Callable[[str, str], str]:
    def build(price: str, currency: str = "USD", name: str = "Test Kettle") -> str:
        return (
            '<html><head><script type="application/ld+json">'
            f'{{"@context":"https://schema.org","@type":"Product","name":"{name}",'
            f'"offers":{{"@type":"Offer","price":"{price}","priceCurrency":"{currency}"}}}}'
            "</script></head><body></body></html>"
        )

    return build
