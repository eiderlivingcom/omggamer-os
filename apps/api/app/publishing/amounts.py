"""The amount a gift card or currency listing delivers, read from the titles its suppliers use."""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalogue.normalize import shared_value
from app.db.models import Product, SupplierProduct


async def listing_amounts(
    db: AsyncSession, product_id: uuid.UUID, variant_ids: Iterable[uuid.UUID]
) -> list[str]:
    """The amount ("CAD 5", "1720 Coins") all supplier records of these variants agree on, if they do."""
    ids = list(variant_ids)
    if not ids:
        return []
    records = (
        await db.execute(
            select(SupplierProduct.original_title, SupplierProduct.original_description)
            .where(SupplierProduct.product_id == product_id, SupplierProduct.variant_id.in_(ids))
            .order_by(SupplierProduct.created_at)
        )
    ).all()
    product = await db.get(Product, product_id)
    kind = product.product_type if product else ""
    return shared_value([t for t, _ in records], kind, [d for _, d in records])
