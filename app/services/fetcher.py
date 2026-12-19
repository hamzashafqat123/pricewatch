"""Polite page fetching: robots.txt check, per-domain rate limit, clear User-Agent."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

logger = logging.getLogger(__name__)


class FetchError(Exception):
    """The page could not be fetched."""


class RobotsDisallowed(FetchError):
    """robots.txt does not allow us to fetch this URL."""


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


class RobotsPolicy:
    """Fetches and caches robots.txt per origin.

    Missing robots.txt (404 etc.) means everything is allowed. 401/403, 5xx or a network error
    mean we cannot know, so we stay out (the conservative reading used by major crawlers).
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        user_agent: str,
        ttl_seconds: float = 3600,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._client = client
        self._user_agent = user_agent
        self._ttl = ttl_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, RobotFileParser]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def allowed(self, url: str) -> bool:
        origin = _origin(url)
        lock = self._locks.setdefault(origin, asyncio.Lock())
        async with lock:
            cached = self._cache.get(origin)
            if cached is None or self._clock() - cached[0] > self._ttl:
                cached = (self._clock(), await self._load(origin))
                self._cache[origin] = cached
        return cached[1].can_fetch(self._user_agent, url)

    async def _load(self, origin: str) -> RobotFileParser:
        parser = RobotFileParser(f"{origin}/robots.txt")
        try:
            response = await self._client.get(f"{origin}/robots.txt", follow_redirects=True)
        except httpx.HTTPError as exc:
            logger.warning("robots.txt for %s unreachable (%s); treating as disallowed", origin, exc)
            parser.disallow_all = True
            return parser
        status = response.status_code
        if status in (401, 403) or status >= 500:
            parser.disallow_all = True
        elif status >= 400:
            parser.allow_all = True
        else:
            parser.parse(response.text.splitlines())
        return parser


class DomainRateLimiter:
    """Guarantees at least ``min_interval`` seconds between requests to the same domain."""

    def __init__(
        self,
        min_interval: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._next_slot: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def wait(self, domain: str) -> None:
        lock = self._locks.setdefault(domain, asyncio.Lock())
        async with lock:
            now = self._clock()
            slot = self._next_slot.get(domain, now)
            if slot > now:
                await self._sleep(slot - now)
            self._next_slot[domain] = max(now, slot) + self._interval


class PageFetcher:
    def __init__(
        self,
        client: httpx.AsyncClient,
        robots: RobotsPolicy,
        limiter: DomainRateLimiter,
        max_bytes: int = 2_000_000,
    ):
        self._client = client
        self._robots = robots
        self._limiter = limiter
        self._max_bytes = max_bytes

    async def fetch(self, url: str) -> str:
        if not await self._robots.allowed(url):
            raise RobotsDisallowed("Blocked by robots.txt")
        await self._limiter.wait(urlsplit(url).netloc.lower())
        try:
            response = await self._client.get(
                url, follow_redirects=True, headers={"Accept": "text/html,application/xhtml+xml"}
            )
        except httpx.HTTPError as exc:
            raise FetchError(f"Request failed: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise FetchError(f"HTTP {response.status_code}")
        if len(response.content) > self._max_bytes:
            raise FetchError("Page too large")
        return response.text


def make_http_client(
    user_agent: str, timeout: float, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"User-Agent": user_agent}, timeout=timeout, transport=transport)
