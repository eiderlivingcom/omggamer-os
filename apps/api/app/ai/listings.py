"""Store listings of a game and the AI content written for each one."""

import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ListingContent, Product, ProductVariant
from app.publishing import titles
from app.publishing.amounts import listing_amounts
from app.publishing.runner import Group, listing_groups, variant_group_key


async def listing_specs(db: AsyncSession, product: Product) -> list[tuple[str, Group, str, set[uuid.UUID]]]:
    """[(listing key, group, store title, variant ids)] for a game sold as separate listings; else []."""
    groups = await listing_groups(db, product)
    variants = list(
        (await db.execute(select(ProductVariant).where(ProductVariant.product_id == product.id))).scalars()
    )
    out = []
    for key, group in groups:
        if group is None:
            continue
        ids = {v.id for v in variants if variant_group_key(v) == group.key()}
        title = titles.listing_title(
            product.canonical_title,
            group.edition_label if group.edition else "",
            group.region,
            group.platform,
            group.type,
            product.product_type,
            await listing_amounts(db, product.id, ids),
        )
        out.append((key, group, title, ids))
    return out


def instructions(title: str, group: Group) -> str:
    """Closes the user message so everything the AI writes is about this one listing."""
    edition = group.edition_label if group.edition else "Standard"
    return (
        f'\n\nWrite for this single store listing only: "{title}".\n'
        f"Edition: {edition}. Region: {group.region}. Platform: {group.platform}. Delivery: {group.type}.\n"
        "Every field (title, short and long description, SEO title, meta description, focus keyword, store "
        "sections, FAQ questions and answers, image alt text) must describe exactly this listing. Never "
        "mention another edition, region or platform as if it were this product. Use this title as the title."
    )


async def get(db: AsyncSession, product_id: uuid.UUID, locale: str, listing: str) -> ListingContent | None:
    return (
        await db.execute(
            select(ListingContent).where(
                ListingContent.product_id == product_id,
                ListingContent.locale == locale,
                ListingContent.listing == listing,
            )
        )
    ).scalar_one_or_none()


async def replace(
    db: AsyncSession, product_id: uuid.UUID, locale: str, listing: str, values: dict[str, Any]
) -> None:
    """A rewrite is a new row (new id), which is how publishing knows the store's copy is out of date."""
    await db.execute(
        delete(ListingContent).where(
            ListingContent.product_id == product_id,
            ListingContent.locale == locale,
            ListingContent.listing == listing,
        )
    )
    db.add(ListingContent(product_id=product_id, locale=locale, listing=listing, **values))
