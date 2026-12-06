"""The face value of a gift card listing, read from the titles its suppliers use."""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalogue.normalize import denominations
from app.db.models import SupplierProduct


async def listing_amounts(
    db: AsyncSession, product_id: uuid.UUID, variant_ids: Iterable[uuid.UUID]
) -> list[str]:
    """Face values ("$20", "20 EUR") named by the supplier records of these variants."""
    ids = list(variant_ids)
    if not ids:
        return []
    titles = (
        await db.execute(
            select(SupplierProduct.original_title)
            .where(SupplierProduct.product_id == product_id, SupplierProduct.variant_id.in_(ids))
            .order_by(SupplierProduct.created_at)
        )
    ).scalars()
    return denominations(list(titles))
