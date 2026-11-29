"""Daily deal and bundles: choosing, checking against the floor price, and sending them to the store."""

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import log
from app.db.models import (
    AppSetting,
    Bundle,
    Deal,
    OrderItem,
    Product,
    ProductVariant,
    Storefront,
    StorefrontProductMapping,
    VariantPrice,
)
from app.publishing.connector import ConnectorClient

CENT = Decimal("0.01")
DEFAULTS: dict[str, Any] = {
    "auto": True,  # OS picks a deal when none is running
    "duration_hours": 24,
    "quantity": 20,  # deal units per deal (0 = no limit)
    "min_discount": 20,  # % below the current store price, at least
    "max_discount": 60,  # % below the current store price, at most
    "min_profit": 15,  # % over supplier cost when an option has no floor price
    "show_counts": True,  # "x% sold, n left" bar under the deal
    "repeat_days": 14,  # an option is not picked again for this many days
}


def now() -> datetime:
    return datetime.now(UTC)


def q2(v: Decimal | float) -> Decimal:
    return Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP)


async def settings(db: AsyncSession) -> dict[str, Any]:
    row = await db.get(AppSetting, "promotions")
    return {**DEFAULTS, **(row.value if row else {})}


async def save_settings(db: AsyncSession, changes: dict[str, Any]) -> dict[str, Any]:
    row = await db.get(AppSetting, "promotions")
    value = {**DEFAULTS, **(row.value if row else {}), **changes}
    if row is None:
        db.add(AppSetting(key="promotions", value=value))
    else:
        row.value = value
    await db.commit()
    return value


async def storefront(db: AsyncSession, storefront_id: uuid.UUID | None = None) -> Storefront | None:
    stmt = select(Storefront).where(Storefront.status == "active")
    if storefront_id:
        stmt = stmt.where(Storefront.id == storefront_id)
    return (await db.execute(stmt.order_by(Storefront.created_at))).scalars().first()


# ------------------------------------------------------------------ store options and their prices


@dataclass
class Option:
    variant_id: uuid.UUID
    product_id: uuid.UUID
    title: str
    label: str
    currency: str
    price: Decimal | None  # what the store shows now (sale price when on sale)
    regular: Decimal | None
    floor: Decimal | None
    cost: Decimal | None  # supplier cost in store currency
    in_stock: bool
    wc_id: str | None

    def out(self) -> dict[str, Any]:
        return {
            "variant_id": str(self.variant_id),
            "product_id": str(self.product_id),
            "title": self.title,
            "label": self.label,
            "currency": self.currency,
            "price": str(self.price) if self.price is not None else None,
            "regular": str(self.regular) if self.regular is not None else None,
            "floor": str(self.floor) if self.floor is not None else None,
            "cost": str(self.cost) if self.cost is not None else None,
            "in_stock": self.in_stock,
        }


def _label(v: ProductVariant) -> str:
    parts = [v.platform, v.region, v.edition if v.edition and v.edition.lower() != "standard" else None]
    return " · ".join(p for p in parts if p)


async def options(
    db: AsyncSession,
    sf: Storefront,
    *,
    q: str = "",
    variant_ids: list[uuid.UUID] | None = None,
    in_stock_only: bool = False,
    limit: int = 50,
    min_profit: Decimal = Decimal("15"),
) -> list[Option]:
    """Options that are on the store, with their current store price, floor and supplier cost."""
    on_store = (
        select(StorefrontProductMapping.id)
        .where(
            StorefrontProductMapping.storefront_id == sf.id,
            StorefrontProductMapping.product_id == ProductVariant.product_id,
            StorefrontProductMapping.variant_map.op("?")(cast(ProductVariant.id, String)),
        )
        .exists()
    )
    stmt = (
        select(VariantPrice, ProductVariant, Product)
        .join(ProductVariant, ProductVariant.id == VariantPrice.variant_id)
        .join(Product, Product.id == ProductVariant.product_id)
        .where(VariantPrice.storefront_id == sf.id, on_store)
    )
    if q.strip():
        stmt = stmt.where(Product.canonical_title.ilike(f"%{q.strip()[:80]}%"))
    if variant_ids is not None:
        stmt = stmt.where(VariantPrice.variant_id.in_(variant_ids))
    if in_stock_only:
        stmt = stmt.where(VariantPrice.available.is_(True), VariantPrice.selling_price.is_not(None))
    rows = (await db.execute(stmt.order_by(Product.canonical_title).limit(limit))).tuples().all()
    maps: dict[str, str] = {}
    pids = {p.id for _, _, p in rows}
    if pids:
        for m in (
            await db.execute(
                select(StorefrontProductMapping).where(
                    StorefrontProductMapping.storefront_id == sf.id,
                    StorefrontProductMapping.product_id.in_(pids),
                )
            )
        ).scalars():
            for vid, wc in (m.variant_map or {}).items():
                maps[str(vid)] = str(wc)
    out = []
    for vp, v, p in rows:
        cost = q2(vp.cost * (vp.fx_rate or 1)) if vp.cost is not None else None
        floor = vp.floor_price
        if floor is None and cost is not None:
            floor = q2(cost * (1 + min_profit / 100))
        price = vp.sale_price if vp.sale_price is not None else vp.selling_price
        out.append(
            Option(
                variant_id=v.id,
                product_id=p.id,
                title=p.canonical_title,
                label=_label(v),
                currency=vp.currency,
                price=price,
                regular=vp.selling_price,
                floor=floor,
                cost=cost,
                in_stock=bool(vp.available and vp.selling_price is not None),
                wc_id=maps.get(str(v.id)),
            )
        )
    return out


def deal_price_for(o: Option, s: dict[str, Any]) -> Decimal | None:
    """The deepest allowed deal price: max discount, never under the floor, at least min discount off."""
    if o.price is None or o.floor is None or o.price <= 0:
        return None
    target = o.price * (1 - Decimal(str(s["max_discount"])) / 100)
    price = max(target, o.floor)
    if price >= 1:  # x.99, rounded up so it stays at or above the floor
        price = Decimal(math.ceil(price)) - CENT
        if price < o.floor:
            price = Decimal(math.ceil(price) + 1) - CENT
    price = q2(price)
    if price > o.price * (1 - Decimal(str(s["min_discount"])) / 100):
        return None
    return price


# ------------------------------------------------------------------ deals


def deal_out(d: Deal) -> dict[str, Any]:
    left = None if d.quantity is None else max(d.quantity - d.sold, 0)
    profit = q2(d.deal_price - d.cost) if d.cost is not None else None
    return {
        "id": str(d.id),
        "product_id": str(d.product_id),
        "variant_id": str(d.variant_id),
        "title": d.title,
        "currency": d.currency,
        "deal_price": str(d.deal_price),
        "compare_price": str(d.compare_price),
        "discount": str(q2((1 - d.deal_price / d.compare_price) * 100)) if d.compare_price else None,
        "floor_price": str(d.floor_price) if d.floor_price is not None else None,
        "cost": str(d.cost) if d.cost is not None else None,
        "profit": str(profit) if profit is not None else None,
        "quantity": d.quantity,
        "sold": d.sold,
        "left": left,
        "starts_at": d.starts_at.isoformat(),
        "ends_at": d.ends_at.isoformat(),
        "status": d.status,
        "source": d.source,
        "show_counts": d.show_counts,
    }


async def make_deal(
    db: AsyncSession,
    sf: Storefront,
    o: Option,
    price: Decimal,
    *,
    starts: datetime,
    ends: datetime,
    quantity: int | None,
    show_counts: bool,
    source: str,
    user_id: uuid.UUID | None = None,
) -> Deal:
    d = Deal(
        storefront_id=sf.id,
        product_id=o.product_id,
        variant_id=o.variant_id,
        title=f"{o.title}" + (f" ({o.label})" if o.label else ""),
        currency=o.currency,
        deal_price=price,
        compare_price=o.price or price,
        floor_price=o.floor,
        cost=o.cost,
        quantity=quantity or None,
        starts_at=starts,
        ends_at=ends,
        status="live" if starts <= now() else "scheduled",
        source=source,
        show_counts=show_counts,
        created_by=user_id,
    )
    db.add(d)
    await db.flush()
    return d


async def pick_auto(db: AsyncSession, sf: Storefront, s: dict[str, Any]) -> tuple[Option, Decimal] | None:
    """The in-stock option with the biggest discount the floor allows, not used for a deal recently."""
    recent = set(
        (
            await db.execute(
                select(Deal.variant_id).where(
                    Deal.storefront_id == sf.id,
                    Deal.created_at > now() - timedelta(days=int(s["repeat_days"])),
                )
            )
        ).scalars()
    )
    best: tuple[Decimal, Decimal, Option, Decimal] | None = None
    for o in await options(db, sf, in_stock_only=True, limit=5000, min_profit=Decimal(str(s["min_profit"]))):
        if o.variant_id in recent or o.price is None:
            continue
        price = deal_price_for(o, s)
        if price is None:
            continue
        discount = 1 - price / o.price
        profit = price - (o.cost or price)
        key = (discount, profit)
        if best is None or key > (best[0], best[1]):
            best = (discount, profit, o, price)
    return (best[2], best[3]) if best else None


async def tick(db: AsyncSession) -> dict[str, int]:
    """Start and end deals, pick one when none is running (if automatic), and keep the store in sync."""
    stats = {"started": 0, "ended": 0, "picked": 0, "pushed": 0}
    s = await settings(db)
    t = now()
    for d in (await db.execute(select(Deal).where(Deal.status.in_(("scheduled", "live"))))).scalars():
        if d.ends_at <= t or (d.quantity is not None and d.sold >= d.quantity):
            d.status = "ended"
            stats["ended"] += 1
        elif d.status == "scheduled" and d.starts_at <= t:
            d.status = "live"
            stats["started"] += 1
    await db.flush()
    for sf in (await db.execute(select(Storefront).where(Storefront.status == "active"))).scalars():
        live = await db.scalar(
            select(func.count()).select_from(Deal).where(Deal.storefront_id == sf.id, Deal.status == "live")
        )
        if not live and s["auto"]:
            picked = await pick_auto(db, sf, s)
            if picked:
                o, price = picked
                await make_deal(
                    db,
                    sf,
                    o,
                    price,
                    starts=t,
                    ends=t + timedelta(hours=int(s["duration_hours"])),
                    quantity=int(s["quantity"]) or None,
                    show_counts=bool(s["show_counts"]),
                    source="auto",
                )
                stats["picked"] += 1
        await db.commit()
        if await push(db, sf):
            stats["pushed"] += 1
    await db.commit()
    return stats


# ------------------------------------------------------------------ bundles


def bundle_out(b: Bundle) -> dict[str, Any]:
    return {
        "id": str(b.id),
        "name": b.name,
        "items": b.items,
        "discount_pct": str(b.discount_pct),
        "partial_pct": str(b.partial_pct),
        "status": b.status,
        "source": b.source,
        "sold": b.sold,
        "created_at": b.created_at.isoformat(),
    }


async def bundle_check(
    db: AsyncSession, sf: Storefront, variant_ids: list[uuid.UUID], discount: Decimal, partial: Decimal
) -> dict[str, Any]:
    """Prices, floors and profit of a bundle; `ok` is False when the discount would go under a floor."""
    opts = {o.variant_id: o for o in await options(db, sf, variant_ids=variant_ids, limit=10)}
    items = [opts[v].out() for v in variant_ids if v in opts]
    missing = [str(v) for v in variant_ids if v not in opts]
    total = sum((opts[v].price or Decimal(0) for v in variant_ids if v in opts), Decimal(0))
    floor = sum((opts[v].floor or Decimal(0) for v in variant_ids if v in opts), Decimal(0))
    cost = sum((opts[v].cost or Decimal(0) for v in variant_ids if v in opts), Decimal(0))
    price = q2(total * (1 - discount / 100))
    max_discount = q2((1 - floor / total) * 100) if total > 0 else Decimal(0)
    problems = []
    if missing:
        problems.append(f"{len(missing)} option(s) are not on the store.")
    if not all(opts[v].in_stock for v in variant_ids if v in opts):
        problems.append("Every item must be in stock.")
    if len(set(variant_ids)) != len(variant_ids) or not 2 <= len(variant_ids) <= 4:
        problems.append("Choose 2 to 4 different options.")
    if price < floor:
        problems.append(f"The discount goes under the floor price; the most it can be is {max_discount}%.")
    if partial > discount:
        problems.append("The partial discount must not be bigger than the full one.")
    return {
        "ok": not problems,
        "problems": problems,
        "items": items,
        "currency": next(iter(opts.values())).currency if opts else None,
        "total": str(q2(total)),
        "price": str(price),
        "floor": str(q2(floor)),
        "cost": str(q2(cost)),
        "profit": str(q2(price - cost)),
        "max_discount": str(max_discount),
    }


async def suggestions(db: AsyncSession, sf: Storefront, limit: int = 12) -> list[dict[str, Any]]:
    """Bundle ideas: options often bought in the same order, and a game with its DLCs."""
    existing = {
        frozenset(i["variant_id"] for i in b.items)
        for b in (await db.execute(select(Bundle).where(Bundle.storefront_id == sf.id))).scalars()
    }
    stock = {o.variant_id: o for o in await options(db, sf, in_stock_only=True, limit=5000)}
    ideas: list[dict[str, Any]] = []

    def add(vids: list[uuid.UUID], why: str) -> None:
        key = frozenset(str(v) for v in vids)
        if len(key) < 2 or key in existing or any(set(i["variant_ids"]) == set(key) for i in ideas):
            return
        if not all(v in stock for v in vids):
            return
        opts = [stock[v] for v in vids]
        ideas.append(
            {
                "variant_ids": [str(v) for v in vids],
                "names": [f"{o.title}" + (f" ({o.label})" if o.label else "") for o in opts],
                "why": why,
                "total": str(q2(sum((o.price or Decimal(0) for o in opts), Decimal(0)))),
                "max_discount": str(
                    q2(
                        (
                            1
                            - sum((o.floor or Decimal(0) for o in opts), Decimal(0))
                            / max(sum((o.price or Decimal(0) for o in opts), Decimal(0)), CENT)
                        )
                        * 100
                    )
                ),
            }
        )

    # Bought together: pairs of options in the same order.
    a, b = OrderItem.__table__.alias("a"), OrderItem.__table__.alias("b")
    pairs = (
        await db.execute(
            select(a.c.variant_id, b.c.variant_id, func.count().label("n"))
            .join(b, (a.c.order_id == b.c.order_id) & (a.c.variant_id < b.c.variant_id))
            .where(a.c.variant_id.is_not(None), b.c.variant_id.is_not(None))
            .group_by(a.c.variant_id, b.c.variant_id)
            .order_by(func.count().desc())
            .limit(30)
        )
    ).all()
    for va, vb, n in pairs:
        add([va, vb], f"Bought together in {n} order{'s' if n != 1 else ''}")

    # A game with its DLC: a DLC whose title starts with the game's title, same platform when possible.
    by_product: dict[uuid.UUID, list[Option]] = {}
    for o in stock.values():
        by_product.setdefault(o.product_id, []).append(o)
    products = {
        p.id: p for p in (await db.execute(select(Product).where(Product.id.in_(list(by_product))))).scalars()
    }
    games = sorted(
        (p for p in products.values() if p.product_type == "game"), key=lambda p: -len(p.canonical_title)
    )
    for dlc in (p for p in products.values() if p.product_type == "dlc"):
        base = next(
            (g for g in games if dlc.canonical_title.lower().startswith(g.canonical_title.lower() + " ")),
            None,
        )
        if base is None:
            continue
        d_opt = min(by_product[dlc.id], key=lambda o: o.price or Decimal("9e9"))
        g_opts = by_product[base.id]
        same = [o for o in g_opts if o.label.split(" · ")[0] == d_opt.label.split(" · ")[0]]
        g_opt = min(same or g_opts, key=lambda o: o.price or Decimal("9e9"))
        add([g_opt.variant_id, d_opt.variant_id], "Game and its DLC")
        if len(ideas) >= limit:
            break
    return ideas[:limit]


# ------------------------------------------------------------------ store sync


async def payload(db: AsyncSession, sf: Storefront) -> dict[str, Any]:
    t = now()
    deals = list(
        (
            await db.execute(
                select(Deal)
                .where(
                    Deal.storefront_id == sf.id,
                    Deal.status.in_(("scheduled", "live")),
                    Deal.starts_at < t + timedelta(hours=48),
                )
                .order_by(Deal.source.desc(), Deal.starts_at)  # manual before auto
            )
        ).scalars()
    )
    bundles = list(
        (
            await db.execute(select(Bundle).where(Bundle.storefront_id == sf.id, Bundle.status == "active"))
        ).scalars()
    )
    vids = [d.variant_id for d in deals] + [uuid.UUID(i["variant_id"]) for b in bundles for i in b.items]
    wc = {o.variant_id: o.wc_id for o in await options(db, sf, variant_ids=vids, limit=500)} if vids else {}
    return {
        "deals": [
            {
                "id": str(d.id),
                "variant_id": str(d.variant_id),
                "wc_id": wc.get(d.variant_id),
                "price": str(d.deal_price),
                "compare": str(d.compare_price),
                "floor": str(d.floor_price) if d.floor_price is not None else None,
                "quantity": d.quantity,
                "sold": d.sold,
                "starts_at": d.starts_at.isoformat(),
                "ends_at": d.ends_at.isoformat(),
                "show_counts": d.show_counts,
            }
            for d in deals
            if wc.get(d.variant_id)
        ],
        "bundles": [
            {
                "id": str(b.id),
                "name": b.name,
                "discount_pct": str(b.discount_pct),
                "partial_pct": str(b.partial_pct),
                "items": [
                    {"variant_id": i["variant_id"], "wc_id": wc.get(uuid.UUID(i["variant_id"]))}
                    for i in b.items
                ],
                "categories": b.categories or [],
            }
            for b in bundles
            if all(wc.get(uuid.UUID(i["variant_id"])) for i in b.items)
        ],
    }


async def push(db: AsyncSession, sf: Storefront, *, force: bool = False) -> bool:
    """Send live deals and active bundles to the store when they changed (or hourly, or forced)."""
    body = await payload(db, sf)
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    key = f"promotions_push:{sf.id}"
    row = await db.get(AppSetting, key)
    last = row.value if row else {}
    fresh = last.get("at") and datetime.fromisoformat(last["at"]) > now() - timedelta(hours=1)
    if not force and last.get("hash") == digest and fresh:
        return False
    try:
        await ConnectorClient(sf, max_attempts=2, timeout=30).request("POST", "/promotions", body)
    except Exception as exc:  # retried on the next tick
        log.warning("promotions_push_failed", storefront=sf.code, error=str(exc))
        return False
    value = {"hash": digest, "at": now().isoformat()}
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    await db.commit()
    return True
