"""Price extraction from product pages (strategy pattern).

Each extractor implements ``PriceExtractor``; ``ExtractorChain`` tries them in order and returns
the first hit. Adding a new source (microdata, a site-specific parser...) means adding one class.
"""

import json
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from bs4 import BeautifulSoup

CENT = Decimal("0.01")


@dataclass(frozen=True)
class ExtractedPrice:
    price: Decimal
    currency: str | None
    name: str | None
    source: str


class PriceExtractor(Protocol):
    name: str

    def extract(self, soup: BeautifulSoup) -> ExtractedPrice | None: ...


def parse_price(value: Any) -> Decimal | None:
    """Parse '1,299.00', '12,99', '$ 45', 19.9 ... into a 2-dp Decimal; None if not a price."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float | Decimal):
        text = str(value)
    else:
        text = re.sub(r"[^\d.,]", "", str(value))
        if not text:
            return None
        if "," in text and "." in text:
            # Whichever separator comes last is the decimal separator.
            if text.rfind(",") > text.rfind("."):
                text = text.replace(".", "").replace(",", ".")
            else:
                text = text.replace(",", "")
        elif "," in text:
            head, _, tail = text.rpartition(",")
            text = f"{head.replace(',', '')}.{tail}" if len(tail) == 2 else text.replace(",", "")
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number.is_finite() or number < 0:
        return None
    return number.quantize(CENT)


def _currency(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z]{3}", value.strip()):
        return value.strip().upper()
    return None


class JsonLdExtractor:
    """Reads schema.org Product JSON-LD: offers.price / offers.lowPrice + priceCurrency."""

    name = "json-ld"

    def extract(self, soup: BeautifulSoup) -> ExtractedPrice | None:
        for tag in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
            try:
                data = json.loads(tag.string or tag.get_text() or "")
            except (json.JSONDecodeError, TypeError):
                continue  # one broken block must not hide a valid one
            for node in self._nodes(data):
                if self._is_product(node) and (result := self._from_product(node)):
                    return result
        return None

    def _nodes(self, data: Any) -> Iterator[dict]:
        if isinstance(data, list):
            for item in data:
                yield from self._nodes(item)
        elif isinstance(data, dict):
            yield data
            if "@graph" in data:
                yield from self._nodes(data["@graph"])

    @staticmethod
    def _is_product(node: dict) -> bool:
        types = node.get("@type")
        types = types if isinstance(types, list) else [types]
        return any(isinstance(t, str) and t.split("/")[-1] == "Product" for t in types)

    def _from_product(self, node: dict) -> ExtractedPrice | None:
        offers = node.get("offers")
        offers = offers if isinstance(offers, list) else [offers]
        for offer in offers:
            if not isinstance(offer, dict):
                continue
            spec = offer.get("priceSpecification")
            spec = spec[0] if isinstance(spec, list) and spec else spec
            spec = spec if isinstance(spec, dict) else {}
            price = (
                parse_price(offer.get("price"))
                or parse_price(offer.get("lowPrice"))
                or parse_price(spec.get("price"))
            )
            if price is not None:
                currency = _currency(offer.get("priceCurrency") or spec.get("priceCurrency"))
                name = node.get("name") if isinstance(node.get("name"), str) else None
                return ExtractedPrice(price, currency, name, self.name)
        return None


class OpenGraphExtractor:
    """Fallback: <meta property="product:price:amount"> and product:price:currency."""

    name = "opengraph"

    def extract(self, soup: BeautifulSoup) -> ExtractedPrice | None:
        price = parse_price(self._meta(soup, "product:price:amount") or self._meta(soup, "og:price:amount"))
        if price is None:
            return None
        currency = _currency(
            self._meta(soup, "product:price:currency") or self._meta(soup, "og:price:currency")
        )
        return ExtractedPrice(price, currency, self._meta(soup, "og:title"), self.name)

    @staticmethod
    def _meta(soup: BeautifulSoup, prop: str) -> str | None:
        tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        content = tag.get("content") if tag else None
        return content.strip() if isinstance(content, str) and content.strip() else None


class ExtractorChain:
    def __init__(self, extractors: Sequence[PriceExtractor]):
        self.extractors = list(extractors)

    def extract(self, html: str) -> ExtractedPrice | None:
        soup = BeautifulSoup(html, "html.parser")
        for extractor in self.extractors:
            if result := extractor.extract(soup):
                return result
        return None


def default_extractor() -> ExtractorChain:
    return ExtractorChain([JsonLdExtractor(), OpenGraphExtractor()])
