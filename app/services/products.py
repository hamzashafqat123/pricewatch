"""Product, history and alert queries used by the API layer."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import utcnow
from app.errors import ConflictError, NotFoundError
from app.models import Alert, PricePoint, Product
from app.schemas import ProductCreate, ProductUpdate


async def list_products(session: AsyncSession, active: bool | None = None) -> list[Product]:
    query = select(Product).order_by(Product.id)
    if active is not None:
        query = query.where(Product.active.is_(active))
    return list(await session.scalars(query))


async def get_product(session: AsyncSession, product_id: int) -> Product:
    product = await session.get(Product, product_id)
    if product is None:
        raise NotFoundError(f"Product {product_id} does not exist.")
    return product


async def create_product(session: AsyncSession, data: ProductCreate) -> Product:
    url = str(data.url)
    if await session.scalar(select(Product.id).where(Product.url == url)):
        raise ConflictError("This URL is already being tracked.")
    product = Product(url=url, name=data.name, target_price=data.target_price, active=data.active)
    session.add(product)
    await session.commit()
    return product


async def update_product(session: AsyncSession, product_id: int, data: ProductUpdate) -> Product:
    product = await get_product(session, product_id)
    for field, value in data.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(product, field, value)
    await session.commit()
    return product


async def delete_product(session: AsyncSession, product_id: int) -> None:
    product = await get_product(session, product_id)
    await session.delete(product)
    await session.commit()


async def price_history(session: AsyncSession, product_id: int, days: int) -> list[PricePoint]:
    await get_product(session, product_id)
    since = utcnow() - timedelta(days=days)
    return list(
        await session.scalars(
            select(PricePoint)
            .where(PricePoint.product_id == product_id, PricePoint.checked_at >= since)
            .order_by(PricePoint.checked_at, PricePoint.id)
        )
    )


async def list_alerts(session: AsyncSession, product_id: int | None = None, limit: int = 50) -> list[Alert]:
    query = select(Alert).order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit)
    if product_id is not None:
        query = query.where(Alert.product_id == product_id)
    return list(await session.scalars(query))
