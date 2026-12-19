"""Demo store catalog with deterministic, time-based prices.

The same function produces the live page price and the seeded history, so the chart and
fresh checks always agree. Prices move on a slow and a fast wave, and roughly one day in
seven a product is "on sale" (18% off), which is what triggers alerts in the demo.
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal


@dataclass(frozen=True)
class DemoProduct:
    slug: str
    name: str
    base_price: Decimal
    currency: str
    description: str
    markup: str  # "json-ld" or "opengraph": which extractor the page exercises


CATALOG: tuple[DemoProduct, ...] = (
    DemoProduct(
        "walnut-desk-lamp",
        "Walnut Desk Lamp",
        Decimal("89"),
        "USD",
        "Solid walnut base, warm 2700K LED, dimmable.",
        "json-ld",
    ),
    DemoProduct(
        "pour-over-coffee-set",
        "Ceramic Pour-Over Coffee Set",
        Decimal("54"),
        "USD",
        "Hand-glazed dripper, carafe and two cups.",
        "json-ld",
    ),
    DemoProduct(
        "noise-cancelling-headphones",
        "Noise-Cancelling Headphones",
        Decimal("249"),
        "USD",
        "Over-ear, 30-hour battery, USB-C.",
        "json-ld",
    ),
    DemoProduct(
        "tenkeyless-keyboard",
        "Tenkeyless Mechanical Keyboard",
        Decimal("129"),
        "USD",
        "Hot-swap switches, PBT keycaps, aluminium case.",
        "opengraph",
    ),
    DemoProduct(
        "trail-running-shoes",
        "Trail Running Shoes",
        Decimal("139"),
        "EUR",
        "Lightweight, 6mm drop, grippy outsole.",
        "json-ld",
    ),
    DemoProduct(
        "cast-iron-skillet",
        "Cast Iron Skillet 26cm",
        Decimal("42"),
        "EUR",
        "Pre-seasoned, oven safe, lifetime durability.",
        "opengraph",
    ),
)

BY_SLUG = {p.slug: p for p in CATALOG}
SALE_MULTIPLIER = 0.82


def _hash(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:12], 16)


def on_sale(product: DemoProduct, day_index: int) -> bool:
    return _hash(f"{product.slug}:{day_index}") % 7 == 0


def demo_price(product: DemoProduct, at: datetime, step_minutes: int = 10) -> Decimal:
    at = at.replace(tzinfo=UTC) if at.tzinfo is None else at
    step = step_minutes * 60
    t = (int(at.timestamp()) // step) * step  # constant within one step
    days = t / 86400
    phase = (_hash(product.slug) % 1000) / 1000 * 2 * math.pi
    wave = 0.06 * math.sin(2 * math.pi * days / 11 + phase) + 0.025 * math.sin(
        2 * math.pi * days / 2.3 + phase * 1.7
    )
    price = float(product.base_price) * (1 + wave)
    if on_sale(product, int(days)):
        price *= SALE_MULTIPLIER
    return Decimal(math.floor(price)) + Decimal("0.99")


def default_target(product: DemoProduct) -> Decimal:
    return (product.base_price * Decimal("0.85")).quantize(Decimal("1")) + Decimal("0.00")
