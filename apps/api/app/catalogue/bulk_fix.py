"""Run the currency repair and the split by amount over all draft products, in batches. Live products and
products with orders are never touched."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalogue import amounts, repair
from app.db.models import Product, SupplierProduct


async def _drafts(db: AsyncSession, types: tuple[str, ...]) -> list[uuid.UUID]:
    q = select(Product.id).where(Product.product_type.in_(types), Product.product_status == "draft")
    return list((await db.execute(q.order_by(Product.created_at))).scalars())


async def _mixed(db: AsyncSession) -> dict[uuid.UUID, int]:
    """{product: how many new products splitting it makes}."""
    rows = (
        await db.execute(
            select(
                Product.id,
                Product.product_type,
                SupplierProduct.original_title,
                SupplierProduct.original_description,
            )
            .join(SupplierProduct, SupplierProduct.product_id == Product.id)
            .where(Product.product_type.in_(amounts.SPLIT_TYPES), Product.product_status == "draft")
            .order_by(Product.created_at)
        )
    ).all()
    found: dict[uuid.UUID, set[str]] = {}
    for pid, kind, title, text in rows:
        a = amounts.amount_of(title, kind, text)
        if a:
            found.setdefault(pid, set()).add(amounts.key_part(a))
    return {pid: len(values) - 1 for pid, values in found.items() if len(values) > 1}


async def run(db: AsyncSession, step: str, apply: bool, limit: int, skip: set[uuid.UUID]) -> dict[str, Any]:
    extra: dict[uuid.UUID, int] = {}
    if step == "games":
        ids = []
        for pid in await _drafts(db, ("game_currency",)):
            product = await db.get(Product, pid)
            if product is not None and await repair.plan(db, product):
                ids.append(pid)
    else:
        extra = await _mixed(db)
        ids = list(extra)
    ids = [i for i in ids if i not in skip]
    out: dict[str, Any] = {
        "eligible": len(ids),
        "new_products": sum(extra.get(i, 0) for i in ids),
        "done": 0,
        "created": 0,
        "failed": [],
        "examples": [],
    }
    for pid in ids[:limit]:
        product = await db.get(Product, pid)
        if product is None:
            continue
        name = product.canonical_title
        try:
            if not apply:
                plan = await (repair.plan if step == "games" else amounts.plan)(db, product)
                out["examples"].append(plan)
                continue
            result = await (repair.repair if step == "games" else amounts.split)(db, product)
            await db.commit()
            out["done"] += 1
            out["created"] += len((result or {}).get("created", []))
        except Exception as exc:  # one bad product must not stop the batch
            await db.rollback()
            out["failed"].append({"id": str(pid), "product": name, "why": str(exc)[:200]})
    return out
