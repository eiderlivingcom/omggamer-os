"""Store health (listing audit) and search keywords API."""

import uuid
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select

from app.audit import service as svc
from app.audit.rules import CHECKS
from app.core.deps import DB, require
from app.core.errors import AppError
from app.db.models import StoreAuditFinding, User
from app.modules.audit.service import record
from app.publishing.connector import ConnectorClient, ConnectorError

router = APIRouter(tags=["store health"])


def _out(f: StoreAuditFinding) -> dict[str, Any]:
    return {
        "id": str(f.id),
        "external_id": f.external_id,
        "title": f.title,
        "url": f.url,
        "check": f.check_key,
        "label": CHECKS.get(f.check_key, (f.check_key, ""))[0],
        "severity": f.severity,
        "detail": f.detail,
        "status": f.status,
        "first_seen": f.first_seen.isoformat(),
        "last_seen": f.last_seen.isoformat(),
    }


@router.get("/store-audit", response_model=dict[str, Any])
async def overview(
    db: DB,
    status: str = Query(default="open", pattern="^(open|dismissed|resolved)$"),
    check: str = Query(default="", max_length=40),
    q: str = Query(default="", max_length=80),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: User = require("catalogue:read"),
) -> dict[str, Any]:
    where = [StoreAuditFinding.status == status]
    if check:
        where.append(StoreAuditFinding.check_key == check)
    if q.strip():
        where.append(StoreAuditFinding.title.ilike(f"%{q.strip()}%"))
    total = (await db.execute(select(func.count()).select_from(StoreAuditFinding).where(*where))).scalar_one()
    rows = (
        (
            await db.execute(
                select(StoreAuditFinding)
                .where(*where)
                .order_by(
                    case((StoreAuditFinding.severity == "bad", 0), else_=1),
                    StoreAuditFinding.first_seen.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    counts = (
        await db.execute(
            select(StoreAuditFinding.check_key, func.count())
            .where(StoreAuditFinding.status == "open")
            .group_by(StoreAuditFinding.check_key)
        )
    ).all()
    state = await svc.get_state(db)
    return {
        "items": [_out(r) for r in rows],
        "total": total,
        "by_check": {k: n for k, n in counts},
        "checks": {k: {"label": v[0], "severity": v[1]} for k, v in CHECKS.items()},
        "state": {
            k: state.get(k)
            for k in ("last_run", "last_error", "last_cycle", "checked", "total", "last_cycle_total")
        },
    }


@router.post("/store-audit/run", response_model=dict[str, Any])
async def run_now(db: DB, user: User = require("catalogue:write")) -> dict[str, Any]:
    res = await svc.run_batch(db)
    if not res.get("ok"):
        raise AppError(502, "audit_failed", str(res.get("message") or "The audit could not run."))
    return res


class StatusIn(BaseModel):
    status: str = Field(pattern="^(open|dismissed)$")


@router.patch("/store-audit/{finding_id}", response_model=dict[str, Any])
async def set_status(
    finding_id: uuid.UUID, body: StatusIn, db: DB, user: User = require("catalogue:write")
) -> dict[str, Any]:
    f = await db.get(StoreAuditFinding, finding_id)
    if f is None or f.status == "resolved":
        raise AppError(404, "not_found", "That finding is gone (it was fixed).")
    f.status = body.status
    await record(
        db, "store_audit.status", actor=user, summary=f"{body.status}: {f.title}", entity_id=str(f.id)
    )
    await db.commit()
    return _out(f)


@router.get("/store-audit/settings", response_model=dict[str, Any])
async def get_rules(db: DB, _: User = require("catalogue:read")) -> dict[str, Any]:
    return await svc.get_settings(db)


class RulesIn(BaseModel):
    enabled: dict[str, bool] | None = None
    min_description: int | None = Field(default=None, ge=0, le=5000)
    min_gallery: int | None = Field(default=None, ge=0, le=20)
    batch: int | None = Field(default=None, ge=10, le=100)


@router.put("/store-audit/settings", response_model=dict[str, Any])
async def put_rules(body: RulesIn, db: DB, user: User = require("catalogue:write")) -> dict[str, Any]:
    current = await svc.get_settings(db)
    changes = body.model_dump(exclude_none=True)
    if "enabled" in changes:
        changes["enabled"] = {k: v for k, v in changes["enabled"].items() if k in CHECKS}
        changes["enabled"] = {**current["enabled"], **changes["enabled"]}
    await record(db, "store_audit.rules", actor=user, summary="Changed the store audit rules", data=changes)
    cfg = await svc.save_settings(db, {**current, **changes}, user.id)
    await db.commit()
    return cfg


# ------------------------------------------------------------------ search keywords (stored on the store)


async def _store(db: DB) -> ConnectorClient:
    sf = await svc.active_storefront(db)
    if sf is None:
        raise AppError(409, "no_storefront", "Connect a store first (Storefront).")
    try:
        return ConnectorClient(sf, max_attempts=2, timeout=30)
    except ConnectorError as exc:
        raise AppError(409, "store_not_connected", str(exc)) from exc


@router.get("/store/searches", response_model=dict[str, Any])
async def searches(
    db: DB,
    q: str = Query(default="", max_length=100),
    order: str = Query(default="hits", pattern="^(hits|recent|term|empty)$"),
    no_results: bool = False,
    limit: int = Query(default=200, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    _: User = require("catalogue:read"),
) -> dict[str, Any]:
    from urllib.parse import urlencode

    client = await _store(db)
    qs = {"limit": limit, "offset": offset, "order": order, "q": q, "no_results": int(no_results)}
    try:
        return await client.ops("GET", "/searches", query="?" + urlencode(qs))
    except ConnectorError as exc:
        raise AppError(502, "store_error", f"The store did not answer: {exc}") from exc
    finally:
        await client.aclose()


class TermIn(BaseModel):
    term: str = Field(min_length=1, max_length=100)
    hits: int | None = Field(default=None, ge=0)


class DeleteIn(BaseModel):
    items: list[TermIn] = Field(default_factory=list, max_length=5000)
    all: bool = False


@router.post("/store/searches/delete", response_model=dict[str, Any])
async def delete_searches(body: DeleteIn, db: DB, user: User = require("catalogue:write")) -> dict[str, Any]:
    """Delete keywords. With `hits`, only the searches that were downloaded go (newer ones stay counted)."""
    if not body.all and not body.items:
        raise AppError(422, "validation_error", "Choose the keywords to delete.")
    client = await _store(db)
    try:
        res = await client.ops(
            "POST",
            "/searches/delete",
            {"all": True} if body.all else {"items": [i.model_dump(exclude_none=True) for i in body.items]},
        )
    except ConnectorError as exc:
        raise AppError(502, "store_error", f"The store did not answer: {exc}") from exc
    finally:
        await client.aclose()
    await record(
        db,
        "store_searches.delete",
        actor=user,
        summary="Deleted all search keywords" if body.all else f"Deleted {len(body.items)} search keywords",
    )
    await db.commit()
    return res


# ------------------------------------------------------------------ Google Merchant Center data per listing


class MerchantIn(BaseModel):
    listing: str = Field(default="", max_length=60)
    title: str = Field(default="", max_length=150)
    description: str = Field(default="", max_length=5000)
    brand: str = Field(default="", max_length=150)
    product_type: str = Field(default="", max_length=150)
    gpc: str = Field(default="", max_length=20)
    exclude: bool = False


async def _external_id(db: DB, product_id: uuid.UUID, listing: str) -> tuple[Any, str]:
    from app.db.models import StorefrontProductMapping

    sf = await svc.active_storefront(db)
    if sf is None:
        raise AppError(409, "no_storefront", "Connect a store first (Storefront).")
    m = (
        await db.execute(
            select(StorefrontProductMapping).where(
                StorefrontProductMapping.storefront_id == sf.id,
                StorefrontProductMapping.product_id == product_id,
                StorefrontProductMapping.listing == listing,
            )
        )
    ).scalar_one_or_none()
    if m is None or not m.external_product_id:
        raise AppError(409, "not_published", "Publish this listing to the store first.")
    return sf, str(m.external_product_id)


def draft_description(title: str, short: str | None, platform_note: str = "") -> str:
    """A plain, factual Merchant Center description: what it is, how it arrives. No sales wording."""
    first = " ".join((short or "").replace("\n", " ").split())
    if len(first) > 600:
        first = first[:600].rsplit(" ", 1)[0].rstrip(",;:") + "."
    parts = [title.rstrip(".") + "."]
    if first and first.lower() != title.lower():
        parts.append(first if first.endswith((".", "!", "?")) else first + ".")
    parts.append("Delivered digitally: the code is sent by email and shown in your account after payment.")
    if platform_note:
        parts.append(platform_note)
    return " ".join(parts)


@router.get("/merchant/{product_id}", response_model=dict[str, Any])
async def merchant_get(
    product_id: uuid.UUID,
    db: DB,
    listing: str = Query(default="", max_length=60),
    _: User = require("catalogue:read"),
) -> dict[str, Any]:
    """The Merchant Center values of this listing (empty = the website text), and a draft."""
    from app.db.models import ListingContent

    sf, ext = await _external_id(db, product_id, listing)
    content = (
        await db.execute(
            select(ListingContent).where(
                ListingContent.product_id == product_id, ListingContent.listing == listing
            )
        )
    ).scalar_one_or_none()
    client = ConnectorClient(sf, max_attempts=2, timeout=30)
    try:
        res = await client.ops("GET", "/merchant", query=f"?external_id={ext}")
    except ConnectorError as exc:
        raise AppError(502, "store_error", f"The store did not answer: {exc}") from exc
    finally:
        await client.aclose()
    title = content.title if content else ""
    return {
        "merchant": res.get("merchant") or {},
        "draft": {"description": draft_description(title, content.short_description if content else None)}
        if content
        else None,
    }


@router.put("/merchant/{product_id}", response_model=dict[str, Any])
async def merchant_put(
    product_id: uuid.UUID, body: MerchantIn, db: DB, user: User = require("catalogue:write")
) -> dict[str, Any]:
    """Send Merchant Center only data to the store. An empty field goes back to the website's value."""
    sf, ext = await _external_id(db, product_id, body.listing)
    fields = body.model_dump(exclude={"listing"})
    fields["exclude"] = "1" if body.exclude else ""
    client = ConnectorClient(sf, max_attempts=2, timeout=30)
    try:
        res = await client.ops("POST", "/merchant", {"items": [{"external_id": ext, "merchant": fields}]})
    except ConnectorError as exc:
        raise AppError(502, "store_error", f"The store did not accept it: {exc}") from exc
    finally:
        await client.aclose()
    if res.get("missing"):
        raise AppError(409, "not_on_store", "The store has no such product.")
    await record(
        db, "merchant.update", actor=user, entity_id=str(product_id), summary="Changed Google Merchant data"
    )
    await db.commit()
    return {"ok": True}
