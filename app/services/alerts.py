"""Alert rules (pure functions) and the service that persists and delivers alerts.

Rules
- target_reached: fires when the price crosses to <= target (or the first observation is already
  at/below target). It does not fire again while the price stays below target; it re-arms once the
  price goes back above target.
- price_drop: fires when the price fell by >= X% compared with the previous check.

Dedupe: every alert has a key built from (product, rule, previous price point, new price). The
column is unique, so re-processing the same transition can never create a second alert.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Alert, PricePoint, Product
from app.services.notifiers import Notification, Notifier

logger = logging.getLogger(__name__)


class AlertKind(StrEnum):
    TARGET_REACHED = "target_reached"
    PRICE_DROP = "price_drop"


@dataclass(frozen=True)
class AlertDecision:
    kind: AlertKind
    price: Decimal
    previous_price: Decimal | None
    target_price: Decimal
    drop_percent: Decimal | None


def evaluate_alerts(
    *,
    current: Decimal,
    previous: Decimal | None,
    target: Decimal,
    drop_threshold_percent: float,
) -> list[AlertDecision]:
    decisions: list[AlertDecision] = []
    if current <= target and (previous is None or previous > target):
        decisions.append(AlertDecision(AlertKind.TARGET_REACHED, current, previous, target, None))
    if previous is not None and previous > 0 and current < previous:
        drop = ((previous - current) / previous * 100).quantize(Decimal("0.01"))
        if drop >= Decimal(str(drop_threshold_percent)):
            decisions.append(AlertDecision(AlertKind.PRICE_DROP, current, previous, target, drop))
    return decisions


def dedupe_key(product_id: int, kind: str, previous_point_id: int | None, price: Decimal) -> str:
    return f"{product_id}:{kind}:{previous_point_id or 'first'}:{price}"


def describe(decision: AlertDecision, product_name: str, currency: str | None) -> str:
    cur = f" {currency}" if currency else ""
    if decision.kind is AlertKind.TARGET_REACHED:
        return (
            f"{product_name} is now {decision.price}{cur}, "
            f"at or below your target of {decision.target_price}{cur}."
        )
    return (
        f"{product_name} dropped {decision.drop_percent}% "
        f"from {decision.previous_price}{cur} to {decision.price}{cur}."
    )


class AlertService:
    def __init__(self, notifier: Notifier, drop_threshold_percent: float):
        self._notifier = notifier
        self._threshold = drop_threshold_percent

    async def create_alerts(
        self,
        session: AsyncSession,
        product: Product,
        previous: PricePoint | None,
        current: PricePoint,
        created_at: datetime | None = None,
    ) -> list[Alert]:
        decisions = evaluate_alerts(
            current=current.price,
            previous=previous.price if previous else None,
            target=product.target_price,
            drop_threshold_percent=self._threshold,
        )
        created: list[Alert] = []
        for decision in decisions:
            key = dedupe_key(product.id, decision.kind, previous.id if previous else None, current.price)
            if await session.scalar(select(Alert.id).where(Alert.dedupe_key == key)):
                continue
            alert = Alert(
                product_id=product.id,
                kind=decision.kind.value,
                price=decision.price,
                previous_price=decision.previous_price,
                target_price=decision.target_price,
                drop_percent=decision.drop_percent,
                message=describe(decision, product.name or product.url, current.currency),
                dedupe_key=key,
            )
            if created_at is not None:
                alert.created_at = created_at
            session.add(alert)
            created.append(alert)
        return created

    async def deliver(self, session: AsyncSession, product: Product, alerts: list[Alert]) -> None:
        for alert in alerts:
            notification = Notification(
                subject=f"PriceWatch: {product.name or 'product'} - {alert.kind.replace('_', ' ')}",
                body=alert.message,
                payload={
                    "alert_id": alert.id,
                    "product_id": product.id,
                    "url": product.url,
                    "kind": alert.kind,
                    "price": float(alert.price),
                    "target_price": float(alert.target_price),
                },
            )
            try:
                await self._notifier.send(notification)
                alert.delivered = True
                alert.delivery_error = None
            except Exception as exc:  # noqa: BLE001 - a delivery failure must not lose the alert
                alert.delivery_error = str(exc)[:300]
        if alerts:
            await session.commit()
