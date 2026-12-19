# PriceWatch

Track product prices over time and get alerted when they drop.

[![CI](https://github.com/hamzashafqat123/pricewatch/actions/workflows/ci.yml/badge.svg)](https://github.com/hamzashafqat123/pricewatch/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

![PriceWatch demo page](docs/screenshot.png)

## What it does

- You add a product URL and a target price. PriceWatch reads the price from the page's schema.org `Product` JSON-LD (`offers.price`, `priceCurrency`) and falls back to OpenGraph `product:price:amount` tags.
- A background scheduler checks every active product every N minutes and stores each result in a price history table.
- When a price reaches your target, or drops by at least X% since the last check, it creates an alert and sends it through the configured notifiers (log by default; webhook and SMTP are optional).
- A built-in demo store serves fake product pages whose prices change over time, so the whole flow works offline.
- A single-page dashboard shows each product's current price, target, a 30-day chart and the alert feed.

## Why it's interesting

- **Pluggable extraction (strategy pattern).** Each extractor implements one `extract(soup)` method; `ExtractorChain` tries them in order. Adding microdata or a site-specific parser means adding one class. The JSON-LD extractor handles `@graph`, lists, `@type` arrays, `AggregateOffer.lowPrice`, `priceSpecification`, broken JSON blocks and both `1,299.00` and `1.299,00` formats.
- **Polite fetching.** It checks robots.txt before every fetch and caches it per origin with a TTL. A missing robots.txt allows everything; a 401/403, 5xx or network error blocks fetching, as major crawlers do. It sends a clear `PriceWatch/1.0 (+portfolio demo)` User-Agent and spaces out requests to the same domain with a per-domain rate limiter.
- **Alerts without duplicates.** The rules are pure functions and easy to test. Target alerts fire when the price crosses the target, not on every check below it. Each alert has a unique dedupe key `(product, rule, previous price point, new price)`, so processing the same price change twice is a no-op. A per-product lock stops a manual check and a scheduled check from racing.
- **Failures stay small.** In a check cycle, each product gets its own DB session and runs concurrently (bounded by a semaphore). One broken site cannot stop the rest. A notifier that fails is recorded on the alert (`delivery_error`), and the alert is still kept.
- **Deterministic demo data.** The demo store's price is a function of the product and the current time window. The seed command uses the same function to build 30 days of history, so the chart and live checks match.

## Architecture

```mermaid
flowchart LR
    UI["Dashboard (/)"] --> API
    Client["API clients (/docs)"] --> API
    subgraph App["FastAPI app"]
        API["API layer<br/>routes + problem+json errors"]
        Sched["PriceScheduler<br/>(asyncio loop)"]
        Checker["PriceChecker"]
        Fetcher["PageFetcher<br/>robots.txt + rate limit + UA"]
        Extract["ExtractorChain<br/>JSON-LD -> OpenGraph"]
        Alerts["AlertService<br/>rules + dedupe"]
        Notify["Notifiers<br/>log / webhook / SMTP"]
        Demo["Demo store<br/>/demo-store/products/{slug}"]
    end
    API --> Checker
    Sched --> Checker
    Checker --> Fetcher --> Web["Product pages<br/>(demo store or real sites)"]
    Fetcher -.->|"same app over HTTP"| Demo
    Checker --> Extract
    Checker --> Alerts --> Notify
    Checker --> DB[("SQLite / PostgreSQL<br/>products, price_points, alerts")]
    API --> DB
```

The API layer (`app/api`) only parses requests and shapes responses. All behaviour is in `app/services`, and the data layer is SQLAlchemy 2.0 async models (`app/models.py`). Everything is wired together once in `app/container.py` and injected with FastAPI `Depends`. Tests use the same composition but swap in an `httpx.MockTransport` and a spy notifier. A manual check (`POST /api/products/{id}/check`) and the scheduler use the same `PriceChecker`.

## Tech stack

Python 3.12, FastAPI, SQLAlchemy 2.0 (async), aiosqlite / asyncpg, httpx (async), BeautifulSoup, pydantic-settings, pytest + pytest-asyncio + respx, ruff, Chart.js (CDN) for the dashboard, Docker + PostgreSQL 16 for deployment.

## API overview

All errors return `application/problem+json` (RFC 7807). Interactive docs are at `/docs`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Health check (DB connectivity, scheduler settings) |
| GET | `/api/products` | List products (`?active=true/false`) |
| POST | `/api/products` | Track a product (`url`, `target_price`, optional `name`) |
| GET | `/api/products/{id}` | Get one product |
| PATCH | `/api/products/{id}` | Update target price, name or active flag |
| DELETE | `/api/products/{id}` | Stop tracking (deletes history and alerts) |
| GET | `/api/products/{id}/history` | Price points for the last `?days=30` |
| POST | `/api/products/{id}/check` | Check one product now; returns `ok`, `blocked` or `failed` |
| POST | `/api/checks/run` | Check all active products now |
| GET | `/api/alerts` | Recent alerts (`?product_id=`, `?limit=`) |
| GET | `/demo-store/products/{slug}` | Demo product page with time-varying JSON-LD / OpenGraph price |
| GET | `/robots.txt` | The demo store's robots.txt |

## Run locally

Windows, PowerShell, Python 3.12. No Docker or database server needed (SQLite is used by default).

```powershell
cd pricewatch
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m app.seed
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8102
```

- Dashboard: http://127.0.0.1:8102/
- API docs: http://127.0.0.1:8102/docs
- Demo store: http://127.0.0.1:8102/demo-store/

The seed adds 6 demo products with 30 days of history (one point every 6 hours) and the alerts that history produces. Run it again to reset the demo products. The scheduler starts 10 seconds after startup and then runs every 15 minutes. Demo prices change every 10 minutes, and roughly one day in seven a product is on sale. Settings are in `.env.example`; copy it to `.env` to change them.

## Run tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check .
```

66 tests cover JSON-LD and OpenGraph extraction (HTML fixtures in `tests/fixtures`), robots.txt handling and caching, the rate limiter, alert rules and deduplication, notifiers (webhook, SMTP with a fake server, composite), the checker, the scheduler cycle and loop, the demo store and seed, and every API endpoint. No test touches the network: all HTTP goes through `httpx.MockTransport` or `respx`.

## Run with Docker

```bash
docker compose up --build
```

This starts PostgreSQL 16 and the app, which uses `postgresql+asyncpg`. The app seeds the demo products and serves on http://localhost:8102.

## Project structure

```
pricewatch/
  app/
    main.py            app factory, lifespan, routers
    config.py          settings (env / .env, prefix PRICEWATCH_)
    container.py       composition root (dependency wiring)
    db.py, models.py   SQLAlchemy engine and models
    schemas.py         Pydantic request/response models
    errors.py          domain errors and problem+json handlers
    seed.py            python -m app.seed
    api/               routes.py (JSON API), demo_store.py, deps.py
    services/
      extractors.py    JSON-LD / OpenGraph strategies + chain
      fetcher.py       robots.txt policy, rate limiter, page fetcher
      checker.py       one product check end to end
      alerts.py        alert rules, dedupe, delivery
      notifiers.py     Notifier interface: log, webhook, SMTP
      scheduler.py     check cycle + asyncio scheduler
      products.py      queries used by the API
      demo_catalog.py  demo products and deterministic prices
    static/index.html  dashboard (no build step)
  tests/               pytest suite + HTML fixtures
  Dockerfile, docker-compose.yml, .github/workflows/ci.yml
```

## What I'd add next

- Alembic migrations instead of `create_all` on startup.
- SSRF protection for user-supplied URLs (block private IP ranges except for the demo host).
- Users and authentication, so each person has their own watch list and notification settings.
- Conditional requests (ETag / Last-Modified) and exponential backoff for sites that keep failing.
- A persistent job queue (for example, arq with Redis) when one process is no longer enough.

---

Hamza Shafqat · https://hamza-shafqat.pages.dev
