"""Games that were marked as game currency.

Migration 0013 retyped a whole product when any one supplier record looked like currency, so games ended up as
"game currency" with cash cards and gold bars among their records, sold under the game's name. `plan` lists
those products; `repair` gives the game its type back and moves the currency records to draft products.
Nothing is deleted: a variant left without records is simply no longer listed.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalogue import sku
from app.catalogue.amounts import move_records
from app.catalogue.normalize import base_title, looks_like_currency, match_key
from app.catalogue.repositories import ProductRepository
from app.db.models import Product, ProductVariant, SupplierProduct


async def _sorted_records(
    db: AsyncSession, product_id: Any
) -> tuple[list[SupplierProduct], list[tuple[SupplierProduct, str]]]:
    """(currency records, [(other record, how it is delivered)])."""
    rows = (
        await db.execute(
            select(SupplierProduct, ProductVariant.activation_type)
            .outerjoin(ProductVariant, ProductVariant.id == SupplierProduct.variant_id)
            .where(SupplierProduct.product_id == product_id)
            .order_by(SupplierProduct.created_at)
        )
    ).all()
    currency: list[SupplierProduct] = []
    other: list[tuple[SupplierProduct, str]] = []
    for sp, delivery in rows:
        if delivery != "account" and looks_like_currency(sp.original_title):
            currency.append(sp)
        else:
            other.append((sp, delivery or "key"))
    return currency, other


async def plan(db: AsyncSession, product: Any) -> dict[str, Any] | None:
    """None when the product is not a mistyped one."""
    if product.product_type != "game_currency":
        return None
    currency, other = await _sorted_records(db, product.id)
    if not other:
        return None
    return {
        "id": str(product.id),
        "title": product.canonical_title,
        "status": product.product_status,
        "becomes": "game_account" if all(d == "account" for _, d in other) else "game",
        "stays": len(other),
        "stays_examples": [sp.original_title for sp, _ in other[:3]],
        "moves": len(currency),
        "moves_examples": sorted({sp.original_title for sp in currency})[:6],
    }


async def repair(db: AsyncSession, product: Any) -> dict[str, Any] | None:
    found = await plan(db, product)
    if found is None:
        return None
    currency, _ = await _sorted_records(db, product.id)
    groups: dict[str, list[SupplierProduct]] = {}
    for sp in currency:
        groups.setdefault(match_key(base_title(sp.original_title)), []).append(sp)
    repo = ProductRepository(db)
    created = []
    for key, sps in groups.items():
        title = base_title(sps[0].original_title)[:300]
        existing = await repo.find_by_match_key(key, "game_currency")
        if existing is not None and existing.id != product.id and existing.product_status == "draft":
            new = existing
        else:
            new = Product(
                canonical_title=title,
                slug=await repo.unique_slug(title),
                match_key=key,
                product_type="game_currency",
                product_status="draft",
                developer=product.developer,
                publisher=product.publisher,
            )
            db.add(new)
            await sku.assign_product(db, new)
            await db.flush()
        await move_records(db, new, sps)
        created.append(new.canonical_title)
    product.product_type = found["becomes"]
    await db.flush()
    await sku.refresh_product(db, product)
    return {**found, "created": created}
