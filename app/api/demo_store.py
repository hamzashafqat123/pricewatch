"""Built-in demo store: product pages whose JSON-LD / OpenGraph prices change over time.

It lets the whole fetch -> extract -> alert flow run offline, against this same app.
"""

import json
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.db import utcnow
from app.errors import NotFoundError
from app.services.demo_catalog import BY_SLUG, CATALOG, DemoProduct, demo_price

router = APIRouter(tags=["demo store"])

ROBOTS_TXT = """User-agent: *
Disallow: /api/
Disallow: /demo-store/private/
Allow: /demo-store/
"""


@router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
async def robots_txt() -> str:
    return ROBOTS_TXT


def _page(product: DemoProduct, price: str, request: Request) -> str:
    url = str(request.url)
    if product.markup == "json-ld":
        data = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": product.name,
            "description": product.description,
            "sku": product.slug,
            "offers": {
                "@type": "Offer",
                "url": url,
                "price": price,
                "priceCurrency": product.currency,
                "availability": "https://schema.org/InStock",
            },
        }
        head = f'<script type="application/ld+json">{json.dumps(data)}</script>'
    else:
        head = (
            f'<meta property="og:type" content="product">'
            f'<meta property="og:title" content="{escape(product.name)}">'
            f'<meta property="product:price:amount" content="{price}">'
            f'<meta property="product:price:currency" content="{product.currency}">'
        )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>{escape(product.name)} - PriceWatch demo store</title>{head}
<style>body{{font-family:system-ui;background:#f1eee8;color:#0b0b0b;max-width:640px;
margin:48px auto;padding:0 20px}}
.price{{font-size:2rem;color:#0e4f4a}} small{{color:#666}}</style></head>
<body><p><a href="/demo-store/">Demo store</a></p><h1>{escape(product.name)}</h1>
<p>{escape(product.description)}</p><p class="price">{price} {product.currency}</p>
<small>Fictional product. Price is generated from the current time and uses {product.markup} markup.</small>
</body></html>"""


@router.get("/demo-store/", response_class=HTMLResponse, summary="Demo store index")
async def demo_index(request: Request) -> str:
    step = request.app.state.container.settings.demo_price_step_minutes
    now = utcnow()
    rows = "".join(
        f'<li><a href="/demo-store/products/{p.slug}">{escape(p.name)}</a> '
        f"- {demo_price(p, now, step)} {p.currency}</li>"
        for p in CATALOG
    )
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>PriceWatch demo store</title>"
        "</head><body style='font-family:system-ui;background:#f1eee8;max-width:640px;margin:48px auto'>"
        f"<h1>Demo store</h1><ul>{rows}</ul></body></html>"
    )


@router.get(
    "/demo-store/products/{slug}",
    response_class=HTMLResponse,
    summary="Demo product page",
    description="HTML page with a schema.org Product JSON-LD block (or OpenGraph price tags). "
    "The price is deterministic for the current time window.",
    responses={404: {"description": "Unknown product", "content": {"application/problem+json": {}}}},
)
async def demo_product(slug: str, request: Request) -> str:
    product = BY_SLUG.get(slug)
    if product is None:
        raise NotFoundError(f"No demo product called '{slug}'.")
    step = request.app.state.container.settings.demo_price_step_minutes
    return _page(product, str(demo_price(product, utcnow(), step)), request)
