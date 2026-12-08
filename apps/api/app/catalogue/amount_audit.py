"""Does every gift card and currency listing get an amount in its title? Read only.

Uses the same rules as the titles themselves (`face_values`, `shared_value`), over every product at once."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalogue.normalize import record_values, shared_value
from app.db.models import Product, ProductVariant, SupplierProduct
from app.publishing.runner import variant_group_key


async def audit(db: AsyncSession) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(
                Product, ProductVariant, SupplierProduct.original_title, SupplierProduct.original_description
            )
            .join(SupplierProduct, SupplierProduct.product_id == Product.id)
            .join(ProductVariant, ProductVariant.id == SupplierProduct.variant_id)
            .where(
                Product.product_type.in_(("gift_card", "game_currency")), Product.product_status != "merged"
            )
        )
    ).all()
    listings: dict[tuple[Any, ...], tuple[Product, list[tuple[str, str | None]]]] = {}
    for product, variant, title, text in rows:
        key = (product.id, *variant_group_key(variant))
        listings.setdefault(key, (product, []))[1].append((title, text))

    out: dict[str, Any] = {}
    for product, records in listings.values():
        kind = product.product_type
        titles = [t for t, _ in records]
        r = out.setdefault(
            kind,
            {
                "listings": 0,
                "with_amount": 0,
                "mixed": 0,
                "unread": 0,
                "mixed_examples": [],
                "unread_examples": [],
                "published_without": [],
            },
        )
        r["listings"] += 1
        if record_values(product.canonical_title, None, kind) or shared_value(
            titles, kind, [d for _, d in records]
        ):
            r["with_amount"] += 1
            continue
        found = list(dict.fromkeys(v for t, d in records for v in record_values(t, d, kind)))
        why = "mixed" if found else "unread"
        r[why] += 1
        example = {"product": product.canonical_title, "titles": titles[:3], "amounts": found[:6]}
        if len(r[f"{why}_examples"]) < 40 and all(
            e["product"] != example["product"] for e in r[f"{why}_examples"]
        ):
            r[f"{why}_examples"].append(example)
        if product.product_status == "published" and len(r["published_without"]) < 20:
            r["published_without"].append(example)
    return out
