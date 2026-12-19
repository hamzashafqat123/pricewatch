from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import func, select

from app.models import Alert, PricePoint, Product
from app.services.alerts import AlertKind, AlertService, evaluate_alerts
from app.services.notifiers import (
    CompositeNotifier,
    LogNotifier,
    Notification,
    NotificationError,
    SmtpNotifier,
    WebhookNotifier,
    build_notifier,
)


def kinds(current, previous, target="80", threshold=10):
    decisions = evaluate_alerts(
        current=D(current),
        previous=D(previous) if previous is not None else None,
        target=D(target),
        drop_threshold_percent=threshold,
    )
    return [d.kind for d in decisions]


class TestRules:
    def test_crossing_target_fires(self):
        assert kinds("79.99", "85") == [AlertKind.TARGET_REACHED]

    def test_exactly_at_target_fires(self):
        assert kinds("80", "85") == [AlertKind.TARGET_REACHED]

    def test_first_observation_below_target_fires(self):
        assert kinds("70", None) == [AlertKind.TARGET_REACHED]

    def test_staying_below_target_does_not_refire(self):
        assert kinds("75", "78") == []

    def test_rearms_after_going_back_above_target(self):
        assert kinds("90", "75") == []
        assert kinds("79", "90") == [AlertKind.TARGET_REACHED, AlertKind.PRICE_DROP]

    def test_drop_threshold_boundary(self):
        assert kinds("90", "100", target="50") == [AlertKind.PRICE_DROP]  # exactly 10%
        assert kinds("90.01", "100", target="50") == []  # 9.99%

    def test_price_increase_or_no_change_never_alerts(self):
        assert kinds("110", "100", target="50") == []
        assert kinds("100", "100", target="50") == []

    def test_drop_percent_is_calculated(self):
        (decision,) = evaluate_alerts(
            current=D("75"), previous=D("100"), target=D("10"), drop_threshold_percent=20
        )
        assert decision.drop_percent == D("25.00")


async def _product_with_points(session, prices):
    product = Product(url="https://shop.example/p", name="Kettle", target_price=D("80"))
    session.add(product)
    await session.flush()
    points = []
    for price in prices:
        point = PricePoint(product_id=product.id, price=D(price), currency="USD", source="json-ld")
        session.add(point)
        await session.flush()
        points.append(point)
    return product, points


async def test_same_transition_never_creates_duplicate_alerts(session_factory):
    service = AlertService(LogNotifier(), drop_threshold_percent=10)
    async with session_factory() as session:
        product, (prev, cur) = await _product_with_points(session, ["100", "75"])
        first = await service.create_alerts(session, product, prev, cur)
        await session.commit()
        again = await service.create_alerts(session, product, prev, cur)
        await session.commit()
        total = await session.scalar(select(func.count(Alert.id)))
    assert {a.kind for a in first} == {"target_reached", "price_drop"}
    assert again == []
    assert total == 2


async def test_deliver_marks_alerts_and_records_failures(session_factory):
    class Broken:
        async def send(self, notification):
            raise RuntimeError("smtp down")

    async with session_factory() as session:
        product, (prev, cur) = await _product_with_points(session, ["100", "70"])
        service = AlertService(Broken(), 10)
        alerts = await service.create_alerts(session, product, prev, cur)
        await session.commit()
        await service.deliver(session, product, alerts)
    assert all(not a.delivered and a.delivery_error == "smtp down" for a in alerts)


async def test_webhook_notifier_posts_json():
    received = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await WebhookNotifier(client, "https://hooks.example/x").send(
            Notification("subj", "body", {"price": 9.5})
        )
    assert received[0].method == "POST"
    assert b'"price":9.5' in received[0].content.replace(b" ", b"")


async def test_smtp_notifier_builds_message(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent["server"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            sent["tls"] = True

        def login(self, user, password):
            sent["login"] = user

        def send_message(self, message):
            sent["message"] = message

    monkeypatch.setattr("app.services.notifiers.smtplib.SMTP", FakeSMTP)
    notifier = SmtpNotifier("smtp.example", 587, "pw@example.com", ["me@example.com"], "user", "secret")
    await notifier.send(Notification("Price drop", "Kettle is cheaper"))
    assert sent["server"] == ("smtp.example", 587) and sent["tls"] and sent["login"] == "user"
    assert sent["message"]["To"] == "me@example.com"
    assert sent["message"]["Subject"] == "Price drop"


async def test_composite_tries_every_channel_then_reports():
    calls = []

    class Ok:
        async def send(self, n):
            calls.append("ok")

    class Bad:
        async def send(self, n):
            raise RuntimeError("nope")

    with pytest.raises(NotificationError, match="Bad: nope"):
        await CompositeNotifier([Bad(), Ok()]).send(Notification("s", "b"))
    assert calls == ["ok"]


def test_build_notifier_from_settings(settings):
    client = httpx.AsyncClient()
    assert [type(n) for n in build_notifier(settings, client).notifiers] == [LogNotifier]
    configured = settings.model_copy(
        update={
            "webhook_url": "https://hooks.example/x",
            "smtp_host": "smtp.example",
            "smtp_from": "a@example.com",
            "smtp_to": "b@example.com, c@example.com",
        }
    )
    types = [type(n) for n in build_notifier(configured, client).notifiers]
    assert types == [LogNotifier, WebhookNotifier, SmtpNotifier]
