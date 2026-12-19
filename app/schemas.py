"""Pydantic request/response models (the API contract)."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, PlainSerializer


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


# Money is stored as Decimal but sent as a JSON number, which is what chart/UI clients expect.
Money = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]
UtcDateTime = Annotated[datetime, AfterValidator(_as_utc)]
PriceInput = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]


class ProductCreate(BaseModel):
    url: HttpUrl
    target_price: PriceInput
    name: str | None = Field(None, max_length=300)
    active: bool = True


class ProductUpdate(BaseModel):
    target_price: PriceInput | None = None
    name: str | None = Field(None, max_length=300)
    active: bool | None = None


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    url: str
    name: str | None
    target_price: Money
    currency: str | None
    current_price: Money | None
    active: bool
    last_checked_at: UtcDateTime | None
    last_error: str | None
    created_at: UtcDateTime


class PricePointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    price: Money
    currency: str | None
    source: str
    checked_at: UtcDateTime


class PriceHistoryOut(BaseModel):
    product_id: int
    days: int
    points: list[PricePointOut]


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    kind: str
    price: Money
    previous_price: Money | None
    target_price: Money
    drop_percent: Money | None
    message: str
    delivered: bool
    delivery_error: str | None
    created_at: UtcDateTime


class CheckResultOut(BaseModel):
    product_id: int
    status: str = Field(description="ok | blocked (robots.txt) | failed")
    price: Money | None = None
    currency: str | None = None
    error: str | None = None
    alerts_created: int = 0


class CheckRunOut(BaseModel):
    checked: int
    ok: int
    blocked: int
    failed: int
    alerts_created: int
    results: list[CheckResultOut]


class HealthOut(BaseModel):
    status: str
    version: str
    database: str
    scheduler_enabled: bool
    check_interval_minutes: float
