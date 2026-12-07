"""Publish one queue item to its storefront through the Catalogue Connector.

The payload uses approved content only, the stored selling prices for that storefront (recalculated first)
and the product's category paths. An unchanged payload is not sent again. Every attempt is written to
sync_logs; the storefront product ID is saved in storefront_product_mappings.
"""

import html
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.ai import markup
from app.ai import settings as ai_settings
from app.catalogue import listing_facts, regions, sku
from app.catalogue.normalize import payload_checksum, slugify
from app.core.logging import log
from app.db.models import (
    AppSetting,
    ListingContent,
    Product,
    ProductCategory,
    ProductCategoryMapping,
    ProductContent,
    ProductMedia,
    ProductVariant,
    PublishingQueueItem,
    Storefront,
    StorefrontProductMapping,
    SupplierOffer,
    SupplierProduct,
    SyncLog,
)
from app.db.models.pricing import VariantPrice
from app.media import staging as media_staging
from app.pricing.engine import PricingEngine, preorder_price, preorder_sale_price
from app.publishing import titles
from app.publishing.amounts import listing_amounts
from app.publishing.connector import ConnectorClient, ConnectorError
from app.sync.service import mark_pushed

MAX_ATTEMPTS = 5


def now() -> datetime:
    return datetime.now(UTC)


class PublishError(Exception):
    """A problem in OMGGamer OS data that retrying will not fix."""


@dataclass
class PublishOutcome:
    state: str  # done | skipped | retry_later | failed | stopped
    delay: float = 0.0


async def category_paths(db: AsyncSession, product_id: uuid.UUID) -> list[list[str]]:
    cats = {c.id: c for c in (await db.execute(select(ProductCategory))).scalars()}
    mapped = (
        await db.execute(
            select(ProductCategoryMapping.category_id).where(ProductCategoryMapping.product_id == product_id)
        )
    ).scalars()
    paths = []
    for cid in mapped:
        path: list[str] = []
        cur, guard = cats.get(cid), 0
        while cur is not None and guard < 20:
            path.insert(0, cur.name)
            cur = cats.get(cur.parent_id) if cur.parent_id else None
            guard += 1
        if path:
            paths.append(path)
    return sorted(paths)


# Main listing (keeps the game's existing store page): the first of these platforms the game has, else the
# platform with the most options.
MAIN_PLATFORMS = ("Steam", "PC", "Epic Games", "GOG", "EA App", "Ubisoft Connect", "Battle.net", "Rockstar")


async def split_by_platform(db: AsyncSession, product: Product) -> bool:
    """One store listing per platform: off, for selected games ("selected"), or for every game ("all")."""
    row = await db.get(AppSetting, "publishing")
    cfg = (row.value if row else None) or {}
    mode = cfg.get("split_by_platform", "selected")
    if mode == "all":
        return True
    return mode == "selected" and str(product.id) in set(cfg.get("split_products") or [])


def edition_key(edition: str | None) -> str:
    """Standard edition and no edition are the same option."""
    e = (edition or "").strip().lower()
    return "" if e in ("", "standard", "standard edition") else e


@dataclass(frozen=True)
class Group:
    """One store listing: a platform, edition, region and delivery type (like driffle: one product each)."""

    platform: str
    edition: str  # "" = Standard
    region: str  # defined region name
    type: str  # key | gift | account ...
    edition_label: str = ""

    def key(self) -> tuple[str, str, str, str]:
        return (self.platform.lower(), self.edition, self.region, self.type)

    def __str__(self) -> str:
        bits = [self.platform, self.edition_label or "Standard", self.region]
        if self.type != "key":
            bits.append(listing_facts.DELIVERY_LABELS.get(self.type, self.type))
        return " / ".join(bits)


def variant_group_key(v: ProductVariant) -> tuple[str, str, str, str]:
    return (
        (regions.platform_name(v.platform) or "").lower(),
        edition_key(v.edition),
        regions.canonical(v.region),
        v.activation_type or "key",
    )


async def listing_groups(db: AsyncSession, product: Product) -> list[tuple[str, Group | None]]:
    """[(listing key, group)]. One listing: [("", None)].

    Separate listings (like driffle): one store product per platform + edition + region + type, all linked on
    the store. Each platform's main option (Standard, Key, Global else Europe else the most offers) keeps the
    URL that platform already had: the main platform's main option is the game's original listing (""), the
    other platforms' main options are "<platform>". Every other option gets its own key, e.g.
    "xbox-one-united-kingdom" or "steam-europe-gift".
    """
    if not await split_by_platform(db, product):
        return [("", None)]
    supplied = set(
        (
            await db.execute(
                select(SupplierProduct.variant_id).where(
                    SupplierProduct.product_id == product.id, SupplierProduct.variant_id.is_not(None)
                )
            )
        ).scalars()
    )
    variants = [
        v
        for v in (
            await db.execute(select(ProductVariant).where(ProductVariant.product_id == product.id))
        ).scalars()
        if v.id in supplied and (v.activation_type or "key") not in listing_facts.NOT_SOLD
    ]
    live = dict(
        (
            await db.execute(
                select(SupplierOffer.variant_id, func.count())
                .where(
                    SupplierOffer.variant_id.in_([v.id for v in variants]),
                    SupplierOffer.availability_status.in_(("in_stock", "preorder")),
                    SupplierOffer.available_quantity > 0,
                )
                .group_by(SupplierOffer.variant_id)
            )
        ).all()
    )
    groups: dict[tuple[str, str, str, str], Group] = {}
    offers: dict[tuple[str, str, str, str], int] = {}
    for v in variants:
        k = variant_group_key(v)
        platform = regions.platform_name(v.platform) or ""
        if not platform:
            continue
        groups.setdefault(k, Group(platform, k[1], k[2], k[3], (v.edition or "").strip() if k[1] else ""))
        offers[k] = offers.get(k, 0) + int(live.get(v.id, 0))
    if len(groups) <= 1:
        return [("", None)]

    def primary_rank(g: Group) -> tuple[int, int, int, int, str]:
        k = g.key()
        region_pref = 0 if g.region == "Global" else 1 if g.region == "Europe" else 2
        std = 0 if not g.edition else 1
        # In stock first: a new game's main page must be one it can sell, or nothing would go live.
        return (
            0 if offers.get(k, 0) else 1,
            std,
            0 if g.type == "key" else 1,
            region_pref,
            -offers.get(k, 0),
            g.region,
        )

    by_platform: dict[str, list[Group]] = {}
    for g in groups.values():
        by_platform.setdefault(g.platform, []).append(g)
    for gs in by_platform.values():
        gs.sort(key=primary_rank)
    # A live game keeps what its original page already sells (stock coming and going never swaps it).
    current = (
        await db.execute(
            select(StorefrontProductMapping.variant_map).where(
                StorefrontProductMapping.product_id == product.id,
                StorefrontProductMapping.listing == "",
                StorefrontProductMapping.sync_status == "synced",
            )
        )
    ).scalars().first() or {}
    sticky = next(
        (variant_group_key(v) for v in variants if str(v.id) in current and variant_group_key(v) in groups),
        None,
    )
    platforms = list(by_platform)
    stocked = [p for p in platforms if any(offers.get(g.key(), 0) for g in by_platform[p])] or platforms
    main = (
        next((p for p in MAIN_PLATFORMS if p in stocked), None)
        or sorted(stocked, key=lambda p: (-len(by_platform[p]), p))[0]
    )
    if sticky is not None and len(current) == 1:
        g0 = groups[sticky]
        main = g0.platform
        by_platform[main].remove(g0)
        by_platform[main].insert(0, g0)
    out: list[tuple[str, Group | None]] = [("", by_platform[main][0])]
    out += [(slugify(p)[:60], by_platform[p][0]) for p in sorted(platforms) if p != main]
    taken = {k for k, _ in out}
    for p in [main, *sorted(x for x in platforms if x != main)]:
        for g in by_platform[p][1:]:
            parts = [
                g.platform,
                g.edition_label if g.edition else "",
                g.region,
                g.type if g.type != "key" else "",
            ]
            base = slugify(" ".join(x for x in parts if x))[:56] or "option"
            key, n = base, 1
            while key in taken:
                n += 1
                key = f"{base}-{n}"
            taken.add(key)
            out.append((key, g))
    return out


def listing_external_id(product: Product, listing: str) -> str:
    return str(product.id) if not listing else f"{product.id}~{listing}"


async def build_payload(
    db: AsyncSession,
    product: Product,
    sf: Storefront,
    status: str,
    *,
    group: Group | None = None,
    listing: str = "",
) -> dict[str, Any]:
    variants = list(
        (
            await db.execute(
                select(ProductVariant)
                .where(ProductVariant.product_id == product.id)
                .order_by(ProductVariant.sku)
            )
        ).scalars()
    )
    # Options the store sells: not held-back delivery types (shared "access" accounts), and not options left
    # without any supplier record (after records were re-sorted to the region they really work in).
    supplied = set(
        (
            await db.execute(
                select(SupplierProduct.variant_id).where(
                    SupplierProduct.product_id == product.id, SupplierProduct.variant_id.is_not(None)
                )
            )
        ).scalars()
    )
    variants = [
        v for v in variants if v.id in supplied and (v.activation_type or "key") not in listing_facts.NOT_SOLD
    ]
    if not variants:
        raise PublishError("The product has no options the store can sell.")
    await PricingEngine(db).recalculate(variants, sf, reason="publish")
    prices = {
        vp.variant_id: vp
        for vp in (
            await db.execute(
                select(VariantPrice).where(
                    VariantPrice.storefront_id == sf.id, VariantPrice.variant_id.in_([v.id for v in variants])
                )
            )
        ).scalars()
    }
    # Suppliers name the same region many ways; the store only gets the defined region names. Variants that
    # end up identical (same platform, edition and region) are sent once: the in-stock one with the lowest
    # price.
    region_of = {v.id: regions.canonical(v.region) for v in variants}
    # Stores that suppliers list as a platform (GOG.com is a store like OMGGamer): the platform is PC and the
    # store is shown as where the key activates.
    platform_of = {v.id: regions.platform_name(v.platform) for v in variants}
    activates_on = sorted({s for s in (regions.store_of(v.platform) for v in variants) if s})

    def rank(v: ProductVariant) -> tuple[int, Decimal]:
        p = prices.get(v.id)
        ok = bool(p and p.available and p.selling_price is not None)
        price = p.selling_price if ok and p and p.selling_price is not None else Decimal("9e9")
        return (0 if ok else 1, price)

    best: dict[tuple[str, str, str, str], ProductVariant] = {}
    for v in sorted(variants, key=rank):
        best.setdefault(variant_group_key(v), v)
    keep = {v.id for v in best.values()}
    if group is not None:
        # Separate listings: only this platform + edition + region + type.
        group_ids = [v.id for v in variants if variant_group_key(v) == group.key()]
        keep &= set(group_ids)
    else:
        group_ids = [v.id for v in variants]
    variants = [v for v in variants if v.id in keep]
    platform = group.platform if group else None
    if not variants:
        raise PublishError(f"No options for {group or 'this game'}.")

    in_stock = await db.scalar(
        select(
            exists().where(
                SupplierOffer.variant_id.in_(group_ids),
                SupplierOffer.availability_status.in_(("in_stock", "preorder")),
                SupplierOffer.available_quantity > 0,
            )
        )
    )
    listed = await db.scalar(
        select(StorefrontProductMapping.id).where(
            StorefrontProductMapping.product_id == product.id,
            StorefrontProductMapping.storefront_id == sf.id,
            StorefrontProductMapping.listing == listing,
        )
    )
    # Out of stock everywhere: published as a pre-order (10% deposit) when an option has a pre-order price.
    bookable = any(preorder_price(prices.get(v.id), product.preorder_enabled) for v in variants)
    if status == "publish" and not in_stock and listed is None and not bookable:
        # A game nobody can supply, with no price to take pre-orders at, is never put live on the store.
        raise PublishError(
            "This game has 0 offers in stock from any supplier and no earlier price to take pre-orders at, "
            "so it was not published."
        )
    if status == "publish" and not bookable and not any(p.selling_price is not None for p in prices.values()):
        raise PublishError(
            "No variant has a selling price. Add a pricing rule (Pricing) and make sure an offer is in stock."
        )

    locale = str((await ai_settings.get_settings(db)).get("locale") or "en")
    content: Any = (
        await db.execute(
            select(ProductContent).where(
                ProductContent.product_id == product.id,
                ProductContent.locale == locale,
                ProductContent.is_current.is_(True),
                ProductContent.content_status == "approved",
            )
        )
    ).scalar_one_or_none()
    media = list(
        (
            await db.execute(
                select(ProductMedia)
                .where(
                    ProductMedia.product_id == product.id,
                    ProductMedia.media_type.in_(("cover", "screenshot")),
                    ProductMedia.hidden.is_(False),
                    ProductMedia.processing_status != "failed",
                )
                .order_by(ProductMedia.media_type != "cover", ProductMedia.position)
                .limit(8)
            )
        ).scalars()
    )
    ext_ids = list(
        (
            await db.execute(
                select(SupplierProduct.external_product_id).where(SupplierProduct.product_id == product.id)
            )
        ).scalars()
    )
    alt = (content.image_alt_text if content else {}) or {}
    info = (content.structured_info if content else {}) or {}
    # This listing's own AI content (its texts, FAQ, SEO and image alt text), once approved.
    own = None
    if group is not None:
        own = (
            await db.execute(
                select(ListingContent).where(
                    ListingContent.product_id == product.id,
                    ListingContent.locale == locale,
                    ListingContent.listing == listing,
                    ListingContent.content_status == "approved",
                )
            )
        ).scalar_one_or_none()
    if own is not None:
        content = own
        alt = own.image_alt_text or {}

    dims = {"Platform": "platform", "Edition": "edition", "Region": "region", "Type": "activation_type"}
    used = {name for name, attr in dims.items() if any(getattr(v, attr) for v in variants)}
    if len({v.activation_type or "key" for v in variants}) < 2:
        used.discard("Type")  # only shown when a listing sells more than one (e.g. Key and Gift)

    def v_attrs(v: ProductVariant) -> dict[str, str]:
        out = {}
        for name, attr in dims.items():
            if name in used:
                if attr == "region":
                    value = region_of[v.id]
                elif attr == "platform":
                    value = platform_of[v.id]
                elif attr == "activation_type":
                    value = listing_facts.DELIVERY_LABELS.get(v.activation_type or "key", "Key")
                else:
                    value = getattr(v, attr)
                out[name] = value or ("Standard" if attr == "edition" else "Any")
        return out

    display = []
    for name, value in (
        ("Developer", product.developer),
        ("Publisher", product.publisher),
        ("Genre", ", ".join(info.get("genres") or [])),
        (
            "Languages",
            ", ".join(
                info.get("languages")
                or ([] if product.product_type in ("hardware", "accessory") else ["English"])
            ),
        ),
        ("Activation", ", ".join(sorted({v.activation_type for v in variants if v.activation_type}))),
        ("Activates on", ", ".join(activates_on)),
    ):
        if value:
            display.append({"name": name, "options": [x.strip() for x in str(value).split(",") if x.strip()]})

    name = content.title if content and content.title else product.canonical_title
    if group is not None:
        # The game's own name plus this listing's options only (titles.py): AI copy describes one version.
        name = titles.listing_title(
            product.canonical_title,
            group.edition_label if group.edition else "",
            group.region,
            group.platform,
            group.type,
            product.product_type,
            await listing_amounts(db, product.id, group_ids),
        )
    if not listing:
        listing_sku = product.sku
    elif group is not None and listing == slugify(group.platform)[:60]:
        listing_sku = (
            f"{product.sku}-{sku.platform_code(group.platform)}"  # as when the platform had one listing
        )
    else:
        listing_sku = f"{variants[0].sku}-L"
    name = titles.no_top_up(name)
    short = content.short_description if content else ""
    seo = seo_payload(content)
    keyword: str | None = content.focus_keyword if content else None
    if group is not None and content is not None and own is None:
        # Without its own copy: search texts and the short line are built per listing, since the product's
        # AI text describes a single version.
        short = f"{name}. Delivered digitally to your email and account dashboard."
        seo = {
            "title": name,
            "description": f"Buy {name}. Check the platform and region before you buy. Delivered digitally.",
            "focus_keyword": game_keyword(product.canonical_title, group.platform),
        }
        if listing:
            keyword = titles.game_name(product.canonical_title)  # other listings: game + their own options
        else:
            keyword = seo["focus_keyword"]
    elif group is not None and own is not None:
        keyword = titles.game_name(product.canonical_title) if listing else own.focus_keyword
    if seo.get("title"):
        seo["title"] = titles.no_top_up(seo["title"])
    return {
        "external_id": listing_external_id(product, listing),
        "sku": listing_sku,
        "name": name,
        # The permalink is the SEO focus keyword (the title when there is none). The store only uses it when
        # it creates the product, so products already on the store keep their URL.
        # Gift cards and currency: the address carries the amount, as the title does.
        "slug": slugify(name)[:190]
        if product.product_type in ("gift_card", "game_currency")
        else store_slug(keyword, name, group, listing),
        # A per-platform listing only has its platform's options: the store drops any others it still has.
        # Options the OS no longer sends (re-sorted, another platform's listing, held back) leave the store.
        "prune_variations": True,
        "status": status,
        "short_description": markup.short_html(short or "") if content else "",
        # Markdown -> <h2>/<h3>, lists, tables; SEO metadata and writer notes are never published.
        "description": markup.to_html(markup.clean_description(content.long_description or ""))
        if content and content.long_description
        else "",
        "categories": await category_paths(db, product.id),
        "tags": list(content.tags) if content else [],
        "images": image_seo(
            content.title if content and content.title else product.canonical_title,
            product.product_type,
            variants,
            media,
            alt,
        ),
        "attributes": display,
        "variants": [
            {
                "variant_id": str(v.id),
                "sku": v.sku,
                "attributes": v_attrs(v),
                "regular_price": str(prices[v.id].selling_price)
                if v.id in prices and prices[v.id].selling_price is not None
                else None,
                "sale_price": str(prices[v.id].sale_price)
                if v.id in prices and prices[v.id].sale_price is not None
                else None,
                "floor_price": str(prices[v.id].floor_price)
                if v.id in prices and prices[v.id].floor_price is not None
                else None,
                "in_stock": bool(
                    v.id in prices and prices[v.id].available and prices[v.id].selling_price is not None
                ),
                "preorder_price": preorder_price(prices.get(v.id), product.preorder_enabled),
                "preorder_sale_price": preorder_sale_price(prices.get(v.id), product.preorder_enabled),
            }
            for v in variants
        ],
        "meta": {
            "kinguin_ids": ",".join(ext_ids),
            # Listings of one game share the group, so the store can link them (platform switcher).
            "listing_group": str(product.id),
            "listing_platform": platform or "",
            "listing_edition": (group.edition_label or "Standard") if group else "",
            "listing_region": group.region if group else "",
            "listing_type": listing_facts.DELIVERY_LABELS.get(group.type, group.type) if group else "",
            "product_type": product.product_type,
            # What each region on this product means, for the region note on the product page.
            "region_notes": {
                name: regions.definition(name) for name in sorted({region_of[v.id] for v in variants})
            },
        },
        "seo": seo,
        # Which approved content version this is (the runner decides whether a live product takes it).
        "content_version": str(content.id) if content else "",
        # Text edited by hand in the OS (not written by the AI): its title is sent to live products too.
        "title_edited": bool(content is not None and getattr(content, "origin", "") == "manual"),
        # Store page sections, in the meta keys the product page and its editor read. Sent only when the
        # content has them (content written before sections existed leaves the store's sections alone).
        **({"content_meta": section_meta(content.sections)} if content and content.sections else {}),
    }


class Publisher:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sm = async_sessionmaker(engine, expire_on_commit=False)

    async def run(self, item_id: uuid.UUID) -> PublishOutcome:
        product_id: uuid.UUID | None = None
        try:
            async with self.sm() as db:
                product_id = await db.scalar(
                    select(PublishingQueueItem.product_id).where(PublishingQueueItem.id == item_id)
                )
            return await self._run(item_id)
        finally:
            # The store has fetched the renamed images (or the run failed): the copies on OS are removed.
            if product_id is not None:
                media_staging.clear(product_id)

    async def _run(self, item_id: uuid.UUID) -> PublishOutcome:
        async with self.sm() as db:
            item = (
                await db.execute(
                    select(PublishingQueueItem)
                    .where(PublishingQueueItem.id == item_id)
                    .with_for_update(skip_locked=True)
                )
            ).scalar_one_or_none()
            if item is None or item.status not in ("queued", "running"):
                return PublishOutcome("stopped")
            if item.approval_status != "approved":
                return await self._fail(db, item, None, "The publishing request is not approved.")
            sf = await db.get(Storefront, item.storefront_id) if item.storefront_id else None
            product = await db.get(Product, item.product_id)
            if sf is None or product is None:
                return await self._fail(
                    db, item, sf.id if sf else None, "The product or storefront no longer exists."
                )
            if sf.status != "active":
                return await self._fail(
                    db, item, sf.id, f"Publishing to {sf.name} is switched off (Publishing → Storefronts)."
                )
            item.status = "running"
            item.attempts += 1
            await db.commit()
            # Plain values stay valid after a rollback expires the ORM objects.
            pid, sf_id, attempts = product.id, sf.id, item.attempts

            if item.action == "unpublish":
                return await self._unpublish(db, item, sf, product)
            try:
                if product.product_status not in ("approved", "published", "unpublished"):
                    raise PublishError(
                        f"The product is {product.product_status}; only approved products are published."
                    )
                groups = await listing_groups(db, product)
            except PublishError as exc:
                await db.rollback()
                return await self._fail(db, item, sf_id, str(exc), pid)

            published: list[str] = []
            skipped: list[str] = []
            unchanged = 0
            for listing, group in groups:
                mapping = (
                    await db.execute(
                        select(StorefrontProductMapping).where(
                            StorefrontProductMapping.storefront_id == sf.id,
                            StorefrontProductMapping.product_id == product.id,
                            StorefrontProductMapping.listing == listing,
                        )
                    )
                ).scalar_one_or_none()
                try:
                    payload = await build_payload(db, product, sf, "publish", group=group, listing=listing)
                except PublishError as exc:
                    if listing and len(groups) > 1:
                        # Another platform of the game can still go live; this one waits for an offer.
                        skipped.append(f"{group}: {exc}")
                        continue
                    await db.rollback()
                    return await self._fail(db, item, sf_id, str(exc), pid)

                digest = payload_checksum(payload)
                if (
                    mapping
                    and mapping.last_hash == digest
                    and mapping.sync_status == "synced"
                    and {v["variant_id"] for v in payload["variants"]} <= set(mapping.variant_map or {})
                ):
                    published.append(listing)  # the store already has exactly this version
                    unchanged += 1
                    db.add(
                        SyncLog(
                            storefront_id=sf.id,
                            product_id=product.id,
                            operation="update",
                            status="skipped",
                            response={"message": "unchanged since last sync", "listing": listing or "main"},
                        )
                    )
                    continue

                content_version = str(payload.get("content_version") or "")
                title_edited = bool(payload.pop("title_edited", False))
                if (
                    mapping is not None
                    and content_version
                    and str(mapping.pushed_content_id or "") != content_version
                ):
                    # A newer approved content version than the live product has: it replaces the store's
                    # texts, SEO and sections (otherwise a live product only takes prices and stock).
                    payload["replace_content"] = True
                    if not title_edited:
                        payload["keep_title"] = True  # existing products keep the title they are known by
                if mapping is None or mapping.sync_status != "synced":
                    # A new listing gets the images under their SEO names, served from OS for this run only.
                    payload["images"] = await media_staging.stage_images(product.id, payload["images"])
                try:
                    client = ConnectorClient(sf)
                except ConnectorError as exc:
                    await db.rollback()
                    return await self._fail(db, item, sf_id, str(exc), pid)
                try:
                    result = await client.upsert(payload, f"{item.id}:{listing}:{digest[:16]}")
                except ConnectorError as exc:
                    await db.rollback()
                    if exc.temporary and attempts < MAX_ATTEMPTS:
                        return await self._retry(db, item, sf_id, str(exc), pid)
                    return await self._fail(db, item, sf_id, str(exc), pid)
                finally:
                    await client.aclose()

                values = {
                    "external_product_id": str(result.get("product_id") or ""),
                    "sync_status": "synced",
                    "last_synced_at": now(),
                    "last_hash": digest,
                    "last_error": None,
                    "variant_map": {str(k): v for k, v in (result.get("variations") or {}).items()},
                    "pushed_content_id": uuid.UUID(content_version) if content_version else None,
                }
                stmt = pg_insert(StorefrontProductMapping).values(
                    storefront_id=sf.id, product_id=product.id, listing=listing, **values
                )
                await db.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["storefront_id", "product_id", "listing"], set_=values
                    )
                )
                await mark_pushed(db, sf_id, [uuid.UUID(v["variant_id"]) for v in payload["variants"]])
                published.append(listing)
                db.add(
                    SyncLog(
                        storefront_id=sf.id,
                        product_id=product.id,
                        operation="create" if result.get("created") else "update",
                        status="success",
                        response={
                            "listing": listing or "main",
                            "platform": str(group) if group else None,
                            **{
                                k: result.get(k)
                                for k in (
                                    "product_id",
                                    "created",
                                    "type",
                                    "status",
                                    "permalink",
                                    "warnings",
                                    "idempotent_replay",
                                    "locked",
                                )
                            },
                        },
                    )
                )
                log.info(
                    "published",
                    product_id=str(product.id),
                    listing=listing or "main",
                    storefront=sf.code,
                    wc_id=result.get("product_id"),
                )

            if not published:
                await db.rollback()
                return await self._fail(db, item, sf_id, "; ".join(skipped) or "Nothing was published.", pid)
            # Platform listings the game no longer has (or splitting switched off): take them off the store.
            stale = await self._draft_stale(db, item, sf, product, {k for k, _ in groups})
            if stale:
                skipped.append(stale)
            product.product_status = "published"
            item.status = "completed"
            item.last_error = "; ".join(skipped)[:2000] or None
            await db.commit()
            return PublishOutcome("skipped" if unchanged == len(published) and not stale else "done")

    async def _draft_stale(
        self, db: AsyncSession, item: PublishingQueueItem, sf: Storefront, product: Product, keep: set[str]
    ) -> str | None:
        """Draft extra listings that are not in the current listing groups. Returns a note on failure."""
        rows = list(
            (
                await db.execute(
                    select(StorefrontProductMapping).where(
                        StorefrontProductMapping.storefront_id == sf.id,
                        StorefrontProductMapping.product_id == product.id,
                        StorefrontProductMapping.listing != "",
                        StorefrontProductMapping.sync_status == "synced",
                    )
                )
            ).scalars()
        )
        rows = [m for m in rows if m.listing not in keep]
        if not rows:
            return None
        try:
            client = ConnectorClient(sf)
        except ConnectorError as exc:
            return f"Old platform listings not drafted: {exc}"
        try:
            for m in rows:
                await client.set_status(
                    listing_external_id(product, m.listing), "draft", f"{item.id}:retire:{m.listing}"
                )
                m.sync_status = "unpublished"
                m.last_hash = None
                m.last_synced_at = now()
        except ConnectorError as exc:
            return f"Old platform listings not drafted: {exc}"
        finally:
            await client.aclose()
        return None

    async def _unpublish(
        self,
        db: AsyncSession,
        item: PublishingQueueItem,
        sf: Storefront,
        product: Product,
    ) -> PublishOutcome:
        """Take every listing of the game off the store (draft)."""
        pid, sf_id, attempts = product.id, sf.id, item.attempts
        mappings = list(
            (
                await db.execute(
                    select(StorefrontProductMapping).where(
                        StorefrontProductMapping.storefront_id == sf.id,
                        StorefrontProductMapping.product_id == product.id,
                        StorefrontProductMapping.external_product_id.is_not(None),
                    )
                )
            ).scalars()
        )
        if not mappings:
            item.status = "completed"
            await db.commit()
            return PublishOutcome("skipped")
        try:
            client = ConnectorClient(sf)
        except ConnectorError as exc:
            return await self._fail(db, item, sf_id, str(exc), pid)
        try:
            for m in mappings:
                await client.set_status(
                    listing_external_id(product, m.listing), "draft", f"{item.id}:unpublish:{m.listing}"
                )
        except ConnectorError as exc:
            await db.rollback()
            if exc.temporary and attempts < MAX_ATTEMPTS:
                return await self._retry(db, item, sf_id, str(exc), pid)
            return await self._fail(db, item, sf_id, str(exc), pid)
        finally:
            await client.aclose()
        for m in mappings:
            m.sync_status = "unpublished"
            m.last_synced_at = now()
            m.last_hash = None
        others = await db.scalar(
            select(StorefrontProductMapping.id).where(
                StorefrontProductMapping.product_id == product.id,
                StorefrontProductMapping.sync_status == "synced",
                StorefrontProductMapping.storefront_id != sf.id,
            )
        )
        if not others and product.product_status == "published":
            product.product_status = "unpublished"
        item.status = "completed"
        db.add(
            SyncLog(
                storefront_id=sf.id,
                product_id=product.id,
                operation="unpublish",
                status="success",
                response={"listings": len(mappings)},
            )
        )
        await db.commit()
        return PublishOutcome("done")

    async def _record_failure(
        self,
        db: AsyncSession,
        sf_id: uuid.UUID | None,
        product_id: uuid.UUID | None,
        message: str,
        final: bool,
    ) -> None:
        if sf_id is None or product_id is None:
            return
        db.add(
            SyncLog(
                storefront_id=sf_id,
                product_id=product_id,
                operation="upsert",
                status="failed",
                response={"error": message[:2000], "final": final},
            )
        )
        if final:
            values = {"sync_status": "failed", "last_error": message[:2000]}
            # Recorded on the game's main listing.
            stmt = pg_insert(StorefrontProductMapping).values(
                storefront_id=sf_id, product_id=product_id, listing="", **values
            )
            await db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["storefront_id", "product_id", "listing"], set_=values
                )
            )

    async def _fail(
        self,
        db: AsyncSession,
        item: PublishingQueueItem,
        sf_id: uuid.UUID | None,
        message: str,
        product_id: uuid.UUID | None = None,
    ) -> PublishOutcome:
        await db.refresh(item)
        item.status = "failed"
        item.last_error = message[:4000]
        await self._record_failure(db, sf_id, product_id or item.product_id, message, True)
        await db.commit()
        log.warning("publish_failed", item_id=str(item.id), error=message)
        return PublishOutcome("failed")

    async def _retry(
        self,
        db: AsyncSession,
        item: PublishingQueueItem,
        sf_id: uuid.UUID,
        message: str,
        product_id: uuid.UUID,
    ) -> PublishOutcome:
        await db.refresh(item)
        item.status = "queued"
        item.last_error = message[:4000]
        await self._record_failure(db, sf_id, product_id, message, False)
        await db.commit()
        return PublishOutcome("retry_later", delay=float(min(900, 30 * 2 ** (item.attempts - 1))))


TYPE_WORDS = {
    "game": "Key",
    "dlc": "DLC Key",
    "software": "Software Key",
    "gift_card": "Gift Card",
    "game_currency": "Game Cash",
    "game_account": "Account",
    "subscription": "Subscription",
}


def _list_html(items: list[str], tag: str) -> str:
    """List items as the store keeps them: <ul>/<ol>, and "## Heading" items as <p><strong> group headings."""
    out: list[str] = []
    open_list = False
    for raw in items:
        item = str(raw).strip()
        if not item:
            continue
        if item.startswith("## "):
            if open_list:
                out.append(f"</{tag}>")
                open_list = False
            out.append(f"<p><strong>{html.escape(item[3:].strip())}</strong></p>")
            continue
        if not open_list:
            out.append(f"<{tag}>")
            open_list = True
        out.append(f"<li>{html.escape(item)}</li>")
    if open_list:
        out.append(f"</{tag}>")
    return "".join(out)


def store_slug(keyword: str | None, name: str, group: Any, listing: str) -> str:
    """ "red dead redemption 2 pc" -> red-dead-redemption-2-pc. Other listings of the same game add what sets
    them apart (edition, region, platform, delivery) so every listing has its own readable URL."""
    base = (keyword or "").strip()
    if not base:
        return slugify(name)[:190]
    if not listing or group is None:
        return slugify(base)[:190]
    words = set(slugify(base).split("-"))
    extra = []
    edition = group.edition_label if group.edition else ""
    delivery = "" if group.type == "key" else listing_facts.DELIVERY_LABELS.get(group.type, group.type)
    for part in (edition, group.region, group.platform, delivery):
        new = [w for w in slugify(part).split("-") if part and w not in words]
        words.update(new)
        extra += new
    return slugify(" ".join([base, *extra]))[:190]


def game_keyword(title: str, platform: str) -> str:
    """ "red dead redemption 2 pc": the game and the device this listing runs on."""
    device = titles.device(platform).split(" / ")[0]
    return " ".join(f"{titles.game_name(title)} {device}".lower().replace("|", " ").split())


def seo_payload(content: Any) -> dict[str, str]:
    """Rank Math values. Content written before the SEO fields were enforced may still hold them in a metadata
    block inside the description: those values fill any field left empty."""
    if content is None:
        return {"title": "", "description": ""}
    _, found = markup.split_seo(content.long_description or "")
    title = (content.meta_title or "").strip() or found.get("meta_title", "")
    desc = (content.meta_description or "").strip() or found.get("meta_description", "")
    keyword = (content.focus_keyword or "").strip() or found.get("focus_keyword", "")
    # The keyword only when there is one, so products without it keep their last-sync fingerprint.
    return {"title": title, "description": desc, **({"focus_keyword": keyword} if keyword else {})}


def faq_meta(items: Any) -> str:
    """FAQ tab items as JSON for the store ([] or nothing clears the tab)."""
    faq = [
        {"q": str(i.get("q") or "").strip(), "a": str(i.get("a") or "").strip()}
        for i in (items or [])
        if isinstance(i, dict) and str(i.get("q") or "").strip() and str(i.get("a") or "").strip()
    ]
    return json.dumps(faq, ensure_ascii=False) if faq else ""


def section_meta(sections: dict[str, Any]) -> dict[str, str]:
    """product_content.sections -> the store's meta keys (an empty value clears that section)."""
    s = sections or {}

    def items(key: str) -> list[str]:
        return [str(i) for i in (s.get(key) or []) if str(i).strip()]

    return {
        "omg_whats_included": _list_html(items("edition_includes"), "ul"),
        "omg_activation_steps": _list_html(items("activation_steps"), "ol"),
        "omg_system_requirements": _list_html(items("system_requirements"), "ul"),
        "omg_region_warning": str(s.get("region_warning") or "").strip(),
        "omg_delivery_note": str(s.get("delivery_note") or "").strip(),
        "omg_pills": ", ".join(items("product_pills")),
        "omg_metacritic": str(s.get("metacritic_score") or "").strip(),
        "omg_faq": faq_meta(s.get("faq")),
    }


def image_seo(
    title: str, product_type: str, variants: list[Any], media: list[Any], ai_alt: dict[str, str]
) -> list[dict[str, str]]:
    """SEO names for product images: file name, title and alt text describe the product.

    E.g. "age-of-empires-ii-mountain-royals-steam-key-cover.jpg" and "Age of Empires II: The Mountain Royals
    Steam Key cover". Alt text written in AI Studio (approved content) is used when there is one.
    """
    platforms = [v.platform for v in variants if getattr(v, "platform", None)]
    platform = max(set(platforms), key=platforms.count) if platforms else ""
    if platform and platform.lower() in title.lower():
        platform = ""
    kind = TYPE_WORDS.get(product_type, "")
    label = " ".join(x for x in (title, platform, kind) if x).strip()
    out: list[dict[str, str]] = []
    shot = 0
    used: set[str] = set()
    for m in media:
        if m.media_type == "cover" and not any(o["role"] == "cover" for o in out):
            role, suffix = "cover", "cover"
        else:
            shot += 1
            role, suffix = "screenshot", f"screenshot {shot}"
        ct = (getattr(m, "content_type", None) or "").lower()
        path = m.source_url.split("?")[0].lower()
        ext = next(
            (e for e in (".png", ".webp", ".gif", ".jpeg", ".jpg") if path.endswith(e) or ct.endswith(e[1:])),
            ".jpg",
        )
        alt = (ai_alt.get(m.source_url) or f"{label} {suffix}").strip()[:250]
        # The file name is the alt text written as a file name
        # ("american-truck-simulator-2026-pc-steam-key-cover").
        base = slugify(alt, 110) or slugify(f"{label} {suffix}", 110) or "image"
        name, n = base, 1
        while name in used:
            n += 1
            name = f"{base}-{n}"
        used.add(name)
        out.append(
            {
                "url": m.source_url,
                "source": m.source_url,
                "alt": alt,
                "title": f"{label} {suffix}"[:250],
                "filename": f"{name}{ext}",
                "role": role,
            }
        )
    return out
