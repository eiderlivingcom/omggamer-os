"""Gift cards and currency packs of different amounts are different products.

A supplier lists "PlayStation Network Card" in 5 EUR, 30 CHF, 100 CHF, $10... Without the amount in the name
they all land in one product and one variant per platform and region: one page, one price, mixed pictures.
`plan` shows how a product would be split by face value; `split` does it. The biggest group keeps the product;
the others become new draft products with their own variants, supplier records, offers, pictures, categories.
"""

import json
import re
import uuid
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalogue import sku
from app.catalogue.normalize import match_key, record_values
from app.catalogue.repositories import ProductRepository
from app.core.errors import AppError
from app.db.models import (
    ListingContent,
    OrderItem,
    Product,
    ProductCategoryMapping,
    ProductMedia,
    ProductVariant,
    StorefrontProductMapping,
    SupplierOffer,
    SupplierProduct,
)

# One unit per currency, however the supplier writes it: "A$50" and "AUD 50" are the same card.
_SYMBOLS = {
    "£": "gbp",
    "$": "usd",
    "us$": "usd",
    "€": "eur",
    "a$": "aud",
    "au$": "aud",
    "c$": "cad",
    "ca$": "cad",
    "nz$": "nzd",
    "nzd$": "nzd",
    "hk$": "hkd",
    "s$": "sgd",
    "sg$": "sgd",
    "r$": "brl",
    "r": "zar",
    "₺": "try",
    "tl": "try",
    "₹": "inr",
    "₽": "rub",
    "\u0440\u0443\u0431": "rub",
    "₩": "krw",
    "₱": "php",
    "฿": "thb",
    "₫": "vnd",
    "rp": "idr",
}
SPLIT_TYPES = ("gift_card", "game_currency")


def key_part(amount: str) -> str:
    """ "£15" gives "gbp 15", "20 EUR" and "EUR 20" give "eur 20": the unit stays in the match key."""
    number = re.search(r"\d[\d,.]*", amount)
    assert number is not None
    unit = (amount[: number.start()] + amount[number.end() :]).strip()
    unit = unit.lower()
    return f"{_SYMBOLS.get(unit, unit)} {number.group(0).replace(',', '').rstrip('.')}"


def amount_of(title: str, product_type: str = "gift_card", description: str | None = None) -> str | None:
    found = record_values(title, description, product_type)
    return found[0] if found else None


def titled(base: str, amount: str) -> str:
    return base if amount.lower() in base.lower() else f"{base} {amount}"


async def _groups(db: AsyncSession, product: Product) -> tuple[dict[str, list[SupplierProduct]], int]:
    sps = list(
        (await db.execute(select(SupplierProduct).where(SupplierProduct.product_id == product.id))).scalars()
    )
    groups: dict[str, list[SupplierProduct]] = {}
    shown: dict[str, str] = {}  # "€25" and "EUR 25" are one amount
    unknown = 0
    for sp in sps:
        a = amount_of(sp.original_title, product.product_type, sp.original_description)
        if a is None:
            unknown += 1
            continue
        groups.setdefault(shown.setdefault(key_part(a), a), []).append(sp)
    return groups, unknown


async def plan(db: AsyncSession, product: Product) -> dict[str, Any]:
    groups, unknown = await _groups(db, product)
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return {
        "product": product.canonical_title,
        "type": product.product_type,
        "splittable": product.product_type in SPLIT_TYPES and len(ordered) > 1,
        "keeps": ordered[0][0] if ordered else None,
        "groups": [
            {
                "amount": a,
                "title": titled(product.canonical_title, a),
                "supplier_records": len(sps),
                "variants": len({sp.variant_id for sp in sps if sp.variant_id}),
            }
            for a, sps in ordered
        ],
        "without_amount": unknown,
    }


async def move_records(db: AsyncSession, new: Product, sps: list[SupplierProduct]) -> None:
    """Move supplier records and their offers to `new`, with copies of the variants they were on."""
    moved: dict[uuid.UUID, ProductVariant] = {}
    for sp in sps:
        if sp.variant_id is None:
            sp.product_id = new.id
            continue
        if sp.variant_id not in moved:
            old = await db.get(ProductVariant, sp.variant_id)
            assert old is not None
            v = ProductVariant(
                product_id=new.id,
                sku=await sku.new_variant_sku(db, new, old.platform, old.region, old.edition),
                platform=old.platform,
                edition=old.edition,
                region=old.region,
                activation_type=old.activation_type,
                language=old.language,
                variant_attributes=dict(old.variant_attributes or {}),
                variant_key=old.variant_key,
            )
            db.add(v)
            await db.flush()
            moved[sp.variant_id] = v
        nv = moved[sp.variant_id]
        await db.execute(
            update(SupplierOffer).where(SupplierOffer.supplier_product_id == sp.id).values(variant_id=nv.id)
        )
        sp.product_id, sp.variant_id = new.id, nv.id
    await db.flush()
    await sku.refresh_product(db, new)


async def split(db: AsyncSession, product: Product) -> dict[str, Any]:
    if product.product_type not in SPLIT_TYPES:
        raise AppError(422, "not_gift_card", "Only gift cards and game currency are split by amount.")
    groups, _ = await _groups(db, product)
    if len(groups) < 2:
        raise AppError(409, "nothing_to_split", "This product has one face value or none: nothing to split.")
    variant_ids = list(
        (await db.execute(select(ProductVariant.id).where(ProductVariant.product_id == product.id))).scalars()
    )
    if variant_ids and await db.scalar(
        select(func.count()).select_from(OrderItem).where(OrderItem.variant_id.in_(variant_ids))
    ):
        raise AppError(
            409, "has_orders", "Orders were placed on this product's variants; it cannot be split."
        )
    live = await db.scalar(
        select(func.count())
        .select_from(StorefrontProductMapping)
        .where(
            StorefrontProductMapping.product_id == product.id,
            StorefrontProductMapping.sync_status == "synced",
        )
    )
    if live:
        raise AppError(409, "is_live", "This product has listings live on the store; unpublish them first.")

    base = product.canonical_title
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    media = list(
        (await db.execute(select(ProductMedia).where(ProductMedia.product_id == product.id))).scalars()
    )
    cats = list(
        (
            await db.execute(
                select(ProductCategoryMapping).where(ProductCategoryMapping.product_id == product.id)
            )
        ).scalars()
    )
    payloads = {
        a: json.dumps([sp.raw_payload for sp in sps], ensure_ascii=False, default=str) for a, sps in ordered
    }
    repo = ProductRepository(db)
    created: list[Product] = []

    keep_amount = ordered[0][0]
    product.canonical_title = titled(base, keep_amount)[:300]
    product.match_key = match_key(base + " " + key_part(keep_amount))
    for amount, sps in ordered[1:]:
        title = titled(base, amount)
        new = Product(
            canonical_title=title[:300],
            slug=await repo.unique_slug(title),
            match_key=match_key(base + " " + key_part(amount)),
            product_type=product.product_type,
            product_status="draft",
            brand=product.brand,
            developer=product.developer,
            publisher=product.publisher,
            release_date=product.release_date,
            preorder_enabled=product.preorder_enabled,
        )
        db.add(new)
        await sku.assign_product(db, new)
        await db.flush()
        await move_records(db, new, sps)
        for cm in cats:
            db.add(
                ProductCategoryMapping(
                    product_id=new.id, category_id=cm.category_id, source=cm.source, confidence=cm.confidence
                )
            )
        mine = [m for m in media if m.source_url in payloads[amount]]
        for i, m in enumerate(mine):
            db.add(
                ProductMedia(product_id=new.id, source_url=m.source_url, media_type=m.media_type, position=i)
            )
        created.append(new)
    # Pictures that only belong to a moved group leave the original product.
    kept = payloads[keep_amount]
    others = "".join(p for a, p in payloads.items() if a != keep_amount)
    gone = [m.id for m in media if m.source_url in others and m.source_url not in kept]
    if gone:
        await db.execute(delete(ProductMedia).where(ProductMedia.id.in_(gone)))
    # Variants nothing is left on, and the per-listing AI text that described the mixed product.
    left = {
        v
        for (v,) in (
            await db.execute(
                select(SupplierProduct.variant_id).where(
                    SupplierProduct.product_id == product.id, SupplierProduct.variant_id.is_not(None)
                )
            )
        ).all()
    }
    empty = [v for v in variant_ids if v not in left]
    if empty:
        await db.execute(delete(ProductVariant).where(ProductVariant.id.in_(empty)))
    await db.execute(delete(ListingContent).where(ListingContent.product_id == product.id))
    await sku.refresh_product(db, product)
    await db.flush()
    return {
        "kept": {"id": str(product.id), "title": product.canonical_title},
        "created": [{"id": str(p.id), "title": p.canonical_title} for p in created],
    }
