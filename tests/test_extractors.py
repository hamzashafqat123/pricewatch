from decimal import Decimal

import pytest
from bs4 import BeautifulSoup

from app.services.extractors import (
    ExtractedPrice,
    ExtractorChain,
    JsonLdExtractor,
    OpenGraphExtractor,
    default_extractor,
    parse_price,
)
from tests.conftest import fixture_html


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("39.95", "39.95"),
        ("1,299.00", "1299.00"),
        ("1.299,00", "1299.00"),
        ("12,99", "12.99"),
        ("1,299", "1299.00"),
        ("$ 45", "45.00"),
        (19.9, "19.90"),
        (7, "7.00"),
        ("TBA", None),
        ("", None),
        (None, None),
        (True, None),
        ("1.2.3", None),
    ],
)
def test_parse_price(raw, expected):
    result = parse_price(raw)
    assert result == (Decimal(expected) if expected else None)


def test_jsonld_simple_product_wins_over_opengraph():
    result = default_extractor().extract(fixture_html("jsonld_simple.html"))
    assert result == ExtractedPrice(Decimal("39.95"), "USD", "Stainless Kettle 1.7L", "json-ld")


def test_jsonld_graph_skips_invalid_block_and_offers_without_price():
    result = default_extractor().extract(fixture_html("jsonld_graph.html"))
    assert result is not None
    assert (result.price, result.currency, result.name) == (Decimal("1299.00"), "EUR", "Espresso Grinder")


def test_jsonld_list_with_aggregate_offer_uses_low_price():
    result = default_extractor().extract(fixture_html("jsonld_aggregate.html"))
    assert result is not None
    assert (result.price, result.currency, result.source) == (Decimal("18.50"), "GBP", "json-ld")


def test_opengraph_fallback_when_no_product_jsonld():
    result = default_extractor().extract(fixture_html("opengraph_only.html"))
    assert result == ExtractedPrice(Decimal("1249.50"), "SEK", "Linen Throw Blanket", "opengraph")


def test_no_price_returns_none():
    assert default_extractor().extract(fixture_html("no_price.html")) is None


def test_jsonld_extractor_alone_ignores_opengraph():
    soup = BeautifulSoup(fixture_html("opengraph_only.html"), "html.parser")
    assert JsonLdExtractor().extract(soup) is None
    assert OpenGraphExtractor().extract(soup) is not None


def test_chain_is_pluggable_and_ordered():
    class FixedExtractor:
        name = "fixed"

        def extract(self, soup):
            return ExtractedPrice(Decimal("1.00"), None, None, self.name)

    chain = ExtractorChain([FixedExtractor(), JsonLdExtractor()])
    assert chain.extract(fixture_html("jsonld_simple.html")).source == "fixed"

    chain = ExtractorChain([JsonLdExtractor(), FixedExtractor()])
    assert chain.extract(fixture_html("jsonld_simple.html")).source == "json-ld"
    assert chain.extract(fixture_html("no_price.html")).source == "fixed"


def test_invalid_currency_is_dropped():
    html = (
        '<script type="application/ld+json">{"@type":"Product","offers":'
        '{"price":"10","priceCurrency":"dollars"}}</script>'
    )
    result = default_extractor().extract(html)
    assert result.price == Decimal("10.00") and result.currency is None
