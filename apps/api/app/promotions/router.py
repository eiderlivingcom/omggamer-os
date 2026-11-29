"""Promotions API: the cart's daily deal and product-page bundles (OMGGamer OS > Promotions)."""

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.deps import DB, require
from app.core.errors import AppError
from app.db.models import Bundle, Deal, ProductCategory, Storefront, User
from app.modules.audit.service import record
from app.promotions import service as svc

router = APIRouter(tags=["promotions"])


async def _sf(db: DB) -> Storefront:
    sf = await svc.storefront(db)
    if sf is None:
        raise AppError(409, "no_storefront", "Connect a store first (Storefront).")
    return sf


class SettingsIn(BaseModel):
    auto: bool | None = None
    duration_hours: int | None = Field(default=None, ge=1, le=24 * 14)
    quantity: int | None = Field(default=None, ge=0, le=100000)
    min_discount: float | None = Field(default=None, ge=0, le=90)
    max_discount: float | None = Field(default=None, ge=1, le=95)
    min_profit: float | None = Field(default=None, ge=0, le=500)
    show_counts: bool | None = None
    repeat_days: int | None = Field(default=None, ge=0, le=365)


@router.get("/promotions/settings", response_model=dict[str, Any])
async def get_settings(db: DB, _: User = require("pricing:read")) -> dict[str, Any]:
    return await svc.settings(db)


@router.put("/promotions/settings", response_model=dict[str, Any])
async def put_settings(body: SettingsIn, db: DB, user: User = require("pricing:manage")) -> dict[str, Any]:
    changes = body.model_dump(exclude_none=True)
    current = await svc.settings(db)
    if changes.get("min_discount", current["min_discount"]) >= changes.get(
        "max_discount", current["max_discount"]
    ):
        raise AppError(422, "validation_error", "The smallest discount must be below the biggest one.")
    await record(db, "promotions.settings", actor=user, summary="Changed deal settings", data=changes)
    return await svc.save_settings(db, changes)


@router.get("/promotions/options", response_model=list[dict[str, Any]])
async def list_options(
    db: DB,
    q: str = Query(default="", max_length=80),
    in_stock: bool = True,
    _: User = require("pricing:read"),
) -> list[dict[str, Any]]:
    sf = await _sf(db)
    s = await svc.settings(db)
    out = []
    for o in await svc.options(
        db, sf, q=q, in_stock_only=in_stock, limit=40, min_profit=Decimal(str(s["min_profit"]))
    ):
        best = svc.deal_price_for(o, s)
        out.append({**o.out(), "suggested_deal_price": str(best) if best is not None else None})
    return out


# ------------------------------------------------------------------ deals


@router.get("/promotions/deals", response_model=dict[str, Any])
async def list_deals(db: DB, _: User = require("pricing:read")) -> dict[str, Any]:
    rows = list((await db.execute(select(Deal).order_by(Deal.starts_at.desc()).limit(60))).scalars())
    return {
        "live": [svc.deal_out(d) for d in rows if d.status == "live"],
        "scheduled": sorted(
            (svc.deal_out(d) for d in rows if d.status == "scheduled"), key=lambda d: d["starts_at"]
        ),
        "past": [svc.deal_out(d) for d in rows if d.status in ("ended", "cancelled")][:30],
    }


class DealIn(BaseModel):
    variant_id: uuid.UUID
    deal_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    starts_at: datetime | None = None
    hours: int = Field(default=24, ge=1, le=24 * 14)
    quantity: int | None = Field(default=None, ge=1, le=100000)
    show_counts: bool = True


@router.post("/promotions/deals", response_model=dict[str, Any])
async def create_deal(body: DealIn, db: DB, user: User = require("pricing:manage")) -> dict[str, Any]:
    sf = await _sf(db)
    opts = await svc.options(db, sf, variant_ids=[body.variant_id], limit=1)
    if not opts:
        raise AppError(404, "not_on_store", "That option is not on the store.")
    o = opts[0]
    if not o.in_stock:
        raise AppError(409, "out_of_stock", "That option is out of stock at every supplier.")
    if o.floor is not None and body.deal_price < o.floor:
        raise AppError(
            422, "below_floor", f"The deal price is under the floor price ({o.floor} {o.currency})."
        )
    if o.price is not None and body.deal_price >= o.price:
        raise AppError(
            422, "no_discount", f"The deal price must be below the store price ({o.price} {o.currency})."
        )
    starts = body.starts_at or svc.now()
    ends = starts + timedelta(hours=body.hours)
    # A deal you set replaces the automatic one running at the same time.
    for d in (
        await db.execute(
            select(Deal).where(
                Deal.storefront_id == sf.id,
                Deal.source == "auto",
                Deal.status.in_(("live", "scheduled")),
                Deal.starts_at < ends,
                Deal.ends_at > starts,
            )
        )
    ).scalars():
        d.status = "cancelled"
    d = await svc.make_deal(
        db,
        sf,
        o,
        body.deal_price,
        starts=starts,
        ends=ends,
        quantity=body.quantity,
        show_counts=body.show_counts,
        source="manual",
        user_id=user.id,
    )
    await record(db, "deal.create", actor=user, entity_type="deal", entity_id=str(d.id), summary=d.title)
    await db.commit()
    await svc.push(db, sf, force=True)
    return svc.deal_out(d)


@router.post("/promotions/deals/{deal_id}/end", response_model=dict[str, Any])
async def end_deal(deal_id: uuid.UUID, db: DB, user: User = require("pricing:manage")) -> dict[str, Any]:
    d = await db.get(Deal, deal_id)
    if d is None:
        raise AppError(404, "not_found", "Deal not found.")
    if d.status in ("live", "scheduled"):
        d.status = "ended" if d.status == "live" else "cancelled"
        d.ends_at = min(d.ends_at, svc.now())
        await record(db, "deal.end", actor=user, entity_type="deal", entity_id=str(d.id), summary=d.title)
        await db.commit()
        sf = await db.get(Storefront, d.storefront_id)
        if sf:
            await svc.push(db, sf, force=True)
    return svc.deal_out(d)


@router.post("/promotions/deals/pick", response_model=dict[str, Any])
async def pick_now(db: DB, user: User = require("pricing:manage")) -> dict[str, Any]:
    """Let OS choose a deal now (ends any automatic deal that is running)."""
    sf = await _sf(db)
    s = await svc.settings(db)
    for d in (
        await db.execute(
            select(Deal).where(Deal.storefront_id == sf.id, Deal.source == "auto", Deal.status == "live")
        )
    ).scalars():
        d.status = "ended"
        d.ends_at = svc.now()
    picked = await svc.pick_auto(db, sf, s)
    if picked is None:
        await db.commit()
        raise AppError(
            409, "nothing_to_pick", "No in-stock option can reach the smallest discount above its floor."
        )
    o, price = picked
    t = svc.now()
    d = await svc.make_deal(
        db,
        sf,
        o,
        price,
        starts=t,
        ends=t + timedelta(hours=int(s["duration_hours"])),
        quantity=int(s["quantity"]) or None,
        show_counts=bool(s["show_counts"]),
        source="auto",
        user_id=user.id,
    )
    await db.commit()
    await svc.push(db, sf, force=True)
    return svc.deal_out(d)


# ------------------------------------------------------------------ bundles


@router.get("/promotions/bundles", response_model=list[dict[str, Any]])
async def list_bundles(db: DB, _: User = require("pricing:read")) -> list[dict[str, Any]]:
    sf = await _sf(db)
    out = []
    for b in (await db.execute(select(Bundle).order_by(Bundle.created_at.desc()))).scalars():
        check = await svc.bundle_check(
            db, sf, [uuid.UUID(i["variant_id"]) for i in b.items], b.discount_pct, b.partial_pct
        )
        out.append({**svc.bundle_out(b), "check": check})
    return out


class CategoryRef(BaseModel):
    slug: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=160)


class BundleIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    variant_ids: list[uuid.UUID] = Field(min_length=2, max_length=4)
    discount_pct: Decimal = Field(gt=0, le=90, max_digits=5, decimal_places=2)
    partial_pct: Decimal = Field(default=Decimal("0"), ge=0, le=90, max_digits=5, decimal_places=2)
    status: str = Field(default="active", pattern="^(draft|active|paused)$")
    source: str = Field(default="manual", pattern="^(manual|suggested)$")
    categories: list[CategoryRef] = Field(default_factory=list, max_length=30)


class CheckIn(BaseModel):
    variant_ids: list[uuid.UUID] = Field(min_length=1, max_length=4)
    discount_pct: Decimal = Field(default=Decimal("10"), ge=0, le=90)
    partial_pct: Decimal = Field(default=Decimal("0"), ge=0, le=90)


@router.post("/promotions/bundles/check", response_model=dict[str, Any])
async def check_bundle(body: CheckIn, db: DB, _: User = require("pricing:read")) -> dict[str, Any]:
    return await svc.bundle_check(db, await _sf(db), body.variant_ids, body.discount_pct, body.partial_pct)


@router.get("/promotions/bundles/suggestions", response_model=list[dict[str, Any]])
async def bundle_suggestions(db: DB, _: User = require("pricing:read")) -> list[dict[str, Any]]:
    return await svc.suggestions(db, await _sf(db))


async def _save_bundle(db: DB, b: Bundle, body: BundleIn) -> None:
    sf = await _sf(db)
    check = await svc.bundle_check(db, sf, body.variant_ids, body.discount_pct, body.partial_pct)
    if not check["ok"] and body.status == "active":
        raise AppError(422, "bundle_invalid", " ".join(check["problems"]))
    b.storefront_id = sf.id
    b.name = body.name
    b.items = [{"variant_id": i["variant_id"], "product_id": i["product_id"]} for i in check["items"]]
    b.discount_pct = svc.q2(body.discount_pct)
    b.partial_pct = svc.q2(body.partial_pct)
    b.status = body.status
    b.source = body.source
    b.categories = [c.model_dump() for c in body.categories]


@router.post("/promotions/bundles", response_model=dict[str, Any])
async def create_bundle(body: BundleIn, db: DB, user: User = require("pricing:manage")) -> dict[str, Any]:
    b = Bundle(created_by=user.id)
    await _save_bundle(db, b, body)
    db.add(b)
    await db.flush()
    await record(db, "bundle.create", actor=user, entity_type="bundle", entity_id=str(b.id), summary=b.name)
    await db.commit()
    await svc.push(db, await _sf(db), force=True)
    return svc.bundle_out(b)


@router.put("/promotions/bundles/{bundle_id}", response_model=dict[str, Any])
async def update_bundle(
    bundle_id: uuid.UUID, body: BundleIn, db: DB, user: User = require("pricing:manage")
) -> dict[str, Any]:
    b = await db.get(Bundle, bundle_id)
    if b is None:
        raise AppError(404, "not_found", "Bundle not found.")
    await _save_bundle(db, b, body)
    await record(db, "bundle.update", actor=user, entity_type="bundle", entity_id=str(b.id), summary=b.name)
    await db.commit()
    await svc.push(db, await _sf(db), force=True)
    return svc.bundle_out(b)


@router.delete("/promotions/bundles/{bundle_id}", response_model=dict[str, Any])
async def delete_bundle(
    bundle_id: uuid.UUID, db: DB, user: User = require("pricing:manage")
) -> dict[str, Any]:
    b = await db.get(Bundle, bundle_id)
    if b is None:
        raise AppError(404, "not_found", "Bundle not found.")
    await record(db, "bundle.delete", actor=user, entity_type="bundle", entity_id=str(b.id), summary=b.name)
    await db.delete(b)
    await db.commit()
    await svc.push(db, await _sf(db), force=True)
    return {"ok": True}


@router.get("/promotions/categories", response_model=list[dict[str, Any]])
async def store_categories(db: DB, _: User = require("pricing:read")) -> list[dict[str, Any]]:
    """Store categories a bundle can be shown on (with their parent path for display)."""
    cats = {c.id: c for c in (await db.execute(select(ProductCategory))).scalars()}
    out = []
    for c in cats.values():
        path: list[str] = []
        cur: ProductCategory | None = c
        guard = 0
        while cur is not None and guard < 10:
            path.insert(0, cur.name)
            cur = cats.get(cur.parent_id) if cur.parent_id else None
            guard += 1
        out.append({"slug": c.slug, "name": c.name, "path": " / ".join(path)})
    return sorted(out, key=lambda x: x["path"].lower())


@router.post("/promotions/push", response_model=dict[str, Any])
async def push_now(db: DB, _: User = require("pricing:manage")) -> dict[str, Any]:
    return {"ok": await svc.push(db, await _sf(db), force=True)}
