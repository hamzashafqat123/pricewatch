"""JSON API: products, price history, checks, alerts, health."""

from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import text

from app import __version__
from app.api.deps import ContainerDep, SessionDep
from app.errors import problem
from app.schemas import (
    AlertOut,
    CheckResultOut,
    CheckRunOut,
    HealthOut,
    PriceHistoryOut,
    PricePointOut,
    ProductCreate,
    ProductOut,
    ProductUpdate,
)
from app.services import products as svc
from app.services.checker import CheckOutcome, CheckStatus

router = APIRouter(prefix="/api")

PROBLEM = {"description": "Problem details (RFC 7807)", "content": {"application/problem+json": {}}}


def _result(outcome: CheckOutcome) -> CheckResultOut:
    return CheckResultOut(
        product_id=outcome.product_id,
        status=outcome.status.value,
        price=outcome.price,
        currency=outcome.currency,
        error=outcome.error,
        alerts_created=len(outcome.alerts),
    )


@router.get("/health", response_model=HealthOut, tags=["health"])
async def health(session: SessionDep, container: ContainerDep):
    try:
        await session.execute(text("SELECT 1"))
        database = "ok"
    except Exception:  # noqa: BLE001
        database = "unavailable"
    body = HealthOut(
        status="ok" if database == "ok" else "degraded",
        version=__version__,
        database=database,
        scheduler_enabled=container.settings.scheduler_enabled,
        check_interval_minutes=container.settings.check_interval_minutes,
    )
    if database != "ok":
        return problem(503, "Service Unavailable", "Database is unreachable.", "/api/health")
    return body


@router.get("/products", response_model=list[ProductOut], tags=["products"])
async def list_products(session: SessionDep, active: bool | None = None):
    return await svc.list_products(session, active)


@router.post(
    "/products",
    response_model=ProductOut,
    status_code=status.HTTP_201_CREATED,
    tags=["products"],
    responses={409: PROBLEM, 422: PROBLEM},
)
async def create_product(data: ProductCreate, session: SessionDep):
    return await svc.create_product(session, data)


@router.get("/products/{product_id}", response_model=ProductOut, tags=["products"], responses={404: PROBLEM})
async def get_product(product_id: int, session: SessionDep):
    return await svc.get_product(session, product_id)


@router.patch(
    "/products/{product_id}",
    response_model=ProductOut,
    tags=["products"],
    responses={404: PROBLEM, 422: PROBLEM},
)
async def update_product(product_id: int, data: ProductUpdate, session: SessionDep):
    return await svc.update_product(session, product_id, data)


@router.delete(
    "/products/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["products"],
    responses={404: PROBLEM},
)
async def delete_product(product_id: int, session: SessionDep):
    await svc.delete_product(session, product_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/products/{product_id}/history",
    response_model=PriceHistoryOut,
    tags=["products"],
    responses={404: PROBLEM},
)
async def product_history(
    product_id: int, session: SessionDep, days: Annotated[int, Query(ge=1, le=365)] = 30
):
    points = await svc.price_history(session, product_id, days)
    return PriceHistoryOut(
        product_id=product_id,
        days=days,
        points=[PricePointOut.model_validate(p) for p in points],
    )


@router.post(
    "/products/{product_id}/check",
    response_model=CheckResultOut,
    tags=["checks"],
    responses={404: PROBLEM},
    summary="Check one product now",
    description="Fetches the page (respecting robots.txt and rate limits), stores a price "
    "point and creates alerts. Fetch problems are reported in `status`.",
)
async def check_product(product_id: int, session: SessionDep, container: ContainerDep):
    product = await svc.get_product(session, product_id)
    return _result(await container.checker.check(session, product))


@router.post(
    "/checks/run", response_model=CheckRunOut, tags=["checks"], summary="Check all active products now"
)
async def run_checks(container: ContainerDep):
    summary = await container.run_cycle()
    return CheckRunOut(
        checked=len(summary.outcomes),
        ok=summary.count(CheckStatus.OK),
        blocked=summary.count(CheckStatus.BLOCKED),
        failed=summary.count(CheckStatus.FAILED),
        alerts_created=summary.alerts_created,
        results=[_result(o) for o in summary.outcomes],
    )


@router.get("/alerts", response_model=list[AlertOut], tags=["alerts"])
async def list_alerts(
    session: SessionDep,
    product_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
):
    return await svc.list_alerts(session, product_id, limit)
