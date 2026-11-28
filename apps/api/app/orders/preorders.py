"""Pre-orders and the staff notification centre.

A customer can pre-order an out-of-stock OMGGamer product for 10% of its last store price (the price is
locked). The deposit order is never fulfilled: when a supplier has stock again, staff press Notify and
the store creates a balance order for the rest, which is bought and delivered like any other order. The
customer can instead move the deposit to their OMG balance or take a gift code. Seven days after being
notified without paying, the deposit moves to their balance automatically.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import DB, require
from app.core.errors import AppError
from app.core.logging import log
from app.db.models import (
    Notification,
    Order,
    OrderItem,
    Preorder,
    Storefront,
    SupplierOffer,
    User,
)
from app.modules.audit.service import record
from app.orders.fulfil import event
from app.orders.notify import notify, ref_of
from app.pricing.engine import PricingEngine, PricingError
from app.publishing.connector import ConnectorClient, ConnectorError
from app.sync.router import verify_storefront

router = APIRouter(tags=["orders"])

PAY_DAYS = 7
CENT = Decimal("0.01")
OPEN = ("waiting", "stock_available", "notified")


def now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------ notifications


@router.get("/notifications", response_model=dict[str, Any])
async def list_notifications(
    db: DB,
    limit: int = Query(default=30, ge=1, le=200),
    unread: bool = False,
    user: User = require("orders:read"),
) -> dict[str, Any]:
    me = [str(user.id)]
    stmt = select(Notification)
    if unread:
        stmt = stmt.where(~Notification.read_by.contains(me))
    rows = (await db.execute(stmt.order_by(Notification.created_at.desc()).limit(limit))).scalars()
    count = await db.scalar(
        select(func.count()).select_from(Notification).where(~Notification.read_by.contains(me))
    )
    return {
        "unread": int(count or 0),
        "items": [
            {
                "id": str(n.id),
                "kind": n.kind,
                "title": n.title,
                "body": n.body,
                "link": n.link,
                "tone": n.tone,
                "read": str(user.id) in (n.read_by or []),
                "created_at": n.created_at.isoformat(),
            }
            for n in rows
        ],
    }


class ReadIn(BaseModel):
    ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    all: bool = False


@router.post("/notifications/read", response_model=dict[str, Any])
async def read_notifications(body: ReadIn, db: DB, user: User = require("orders:read")) -> dict[str, Any]:
    me = json.dumps([str(user.id)])
    where = "NOT read_by @> CAST(:me AS jsonb)"
    params: dict[str, Any] = {"me": me}
    if not body.all:
        if not body.ids:
            return {"ok": True, "updated": 0}
        where += " AND id = ANY(:ids)"
        params["ids"] = body.ids
    res = await db.execute(
        text(f"UPDATE notifications SET read_by = read_by || CAST(:me AS jsonb) WHERE {where}"),  # noqa: S608 (fixed clauses, bound values)
        params,
    )
    await db.commit()
    return {"ok": True, "updated": res.rowcount}  # type: ignore[attr-defined]


# ------------------------------------------------------------------ pre-order records


def preorder_out(p: Preorder) -> dict[str, Any]:
    full = p.full_price * p.quantity
    paid = p.deposit * p.quantity
    return {
        "id": str(p.id),
        "order_id": str(p.order_id),
        "order_item_id": str(p.order_item_id),
        "status": p.status,
        "quantity": p.quantity,
        "currency": p.currency,
        "full_price": str(p.full_price),
        "deposit": str(p.deposit),
        "total": str(full.quantize(CENT)),
        "paid": str(paid.quantize(CENT)),
        "balance": str((full - paid).quantize(CENT)),
        "balance_order_id": str(p.balance_order_id) if p.balance_order_id else None,
        "balance_external_id": p.balance_external_id,
        "pay_url": p.pay_url,
        "gift_code": p.gift_code,
        "stock_seen_at": p.stock_seen_at.isoformat() if p.stock_seen_at else None,
        "notified_at": p.notified_at.isoformat() if p.notified_at else None,
        "due_at": p.due_at.isoformat() if p.due_at else None,
        "resolved_at": p.resolved_at.isoformat() if p.resolved_at else None,
        "note": p.note,
        "created_at": p.created_at.isoformat(),
    }


async def record_preorder(
    db: AsyncSession, order: Order, item: OrderItem, raw: dict[str, Any]
) -> Preorder | None:
    """Store the pre-order of one item: `raw` is the item's `preorder` block from the store (per unit, in
    the order currency): {"full_price": "31.20", "deposit": "3.12"}."""
    try:
        full = Decimal(str(raw.get("full_price"))).quantize(CENT)
        deposit = Decimal(str(raw.get("deposit"))).quantize(CENT)
    except Exception:
        return None
    if full <= 0 or deposit <= 0 or deposit > full:
        return None
    res = await db.execute(
        pg_insert(Preorder)
        .values(
            id=uuid.uuid4(),
            order_id=order.id,
            order_item_id=item.id,
            variant_id=item.variant_id,
            product_id=item.product_id,
            status="waiting",
            quantity=item.quantity,
            currency=order.currency,
            full_price=full,
            deposit=deposit,
        )
        .on_conflict_do_nothing(index_elements=["order_id", "order_item_id"])
        .returning(Preorder.id)
    )
    pid = res.scalar_one_or_none()
    return await db.get(Preorder, pid) if pid else None


async def link_balance(db: AsyncSession, sf: Storefront, balance: Order, original_external_id: str) -> int:
    """A balance order arrived: close the pre-orders of the deposit order it pays for."""
    original = (
        await db.execute(
            select(Order).where(
                Order.storefront_id == sf.id, Order.external_order_id == original_external_id[:80]
            )
        )
    ).scalar_one_or_none()
    if original is None:
        return 0
    pres = list(
        (
            await db.execute(
                select(Preorder).where(Preorder.order_id == original.id, Preorder.status.in_(OPEN))
            )
        ).scalars()
    )
    for p in pres:
        p.status = "balance_paid"
        p.balance_order_id = balance.id
        p.balance_external_id = balance.external_order_id
        p.resolved_at = now()
    if pres:
        event(
            db,
            original,
            "preorder_paid",
            f"Balance paid in order {balance.order_number}; it is fulfilled there.",
        )
        event(db, balance, "preorder_paid", f"Pays the balance of pre-order {original.order_number}.")
        await notify(
            db,
            "preorder_paid",
            f"Pre-order #{original.order_number}: balance paid",
            f"Order #{balance.order_number} pays the rest; the key is bought and delivered there.",
            link=f"/orders/{balance.id}",
            tone="ok",
            ref=ref_of("preorder-paid", original.id, balance.id),
        )
    return len(pres)


async def _cost_now(db: AsyncSession, p: Preorder) -> tuple[Decimal | None, SupplierOffer | None]:
    """Cheapest in-stock supplier offer for the pre-order, per unit in the order currency."""
    offer = (
        await db.execute(
            select(SupplierOffer)
            .where(
                SupplierOffer.variant_id == p.variant_id,
                SupplierOffer.availability_status == "in_stock",
                SupplierOffer.available_quantity >= p.quantity,
            )
            .order_by(SupplierOffer.supplier_price)
            .limit(1)
        )
    ).scalar_one_or_none()
    if offer is None:
        return None, None
    try:
        rates = await PricingEngine(db).rates()
        rate = rates.get(offer.currency, p.currency)
    except PricingError:
        return None, offer
    return (offer.supplier_price * rate).quantize(CENT), offer


async def check_stock(db: AsyncSession) -> int:
    """Waiting pre-orders whose product a supplier has again: tell staff, with cost and profit."""
    found = 0
    pres = list((await db.execute(select(Preorder).where(Preorder.status == "waiting").limit(500))).scalars())
    for p in pres:
        if p.variant_id is None:
            continue
        cost, offer = await _cost_now(db, p)
        if offer is None:
            continue
        order = await db.get(Order, p.order_id)
        item = await db.get(OrderItem, p.order_item_id)
        if order is None or item is None:
            continue
        p.status = "stock_available"
        p.stock_seen_at = now()
        found += 1
        sold = p.full_price * p.quantity
        profit = (sold - cost * p.quantity).quantize(CENT) if cost is not None else None
        money = (
            f"Cost about {cost * p.quantity:.2f} {p.currency}, customer pays {sold:.2f} {p.currency} "
            f"(profit {profit:.2f})."
            if cost is not None and profit is not None
            else "Cost could not be converted; check the order."
        )
        event(db, order, "preorder_stock", f"{item.name}: back in stock at a supplier. {money}")
        await notify(
            db,
            "preorder_stock",
            f"Back in stock: {item.name or 'pre-ordered product'}",
            f"Pre-order #{order.order_number}. {money} Open the order and press Notify customer.",
            link=f"/orders/{order.id}",
            tone="bad" if profit is not None and profit < 0 else "ok",
            ref=ref_of("preorder-stock", p.id, p.stock_seen_at.date()),
        )
    await db.commit()
    return found


async def _client(db: AsyncSession, order: Order) -> ConnectorClient:
    sf = await db.get(Storefront, order.storefront_id)
    if sf is None:
        raise AppError(409, "no_storefront", "The order's store is not connected.")
    return ConnectorClient(sf, max_attempts=2, timeout=30)


async def _load(db: AsyncSession, preorder_id: uuid.UUID) -> tuple[Preorder, Order, OrderItem]:
    p = await db.get(Preorder, preorder_id)
    if p is None:
        raise AppError(404, "not_found", "Pre-order not found.")
    order = await db.get(Order, p.order_id)
    item = await db.get(OrderItem, p.order_item_id)
    assert order is not None and item is not None
    return p, order, item


async def to_wallet(
    db: AsyncSession, p: Preorder, order: Order, item: OrderItem, reason: str
) -> dict[str, Any]:
    res = await (await _client(db, order)).preorder_wallet(
        order.external_order_id, item.external_item_id, reason
    )
    p.status = "wallet"
    p.resolved_at = now()
    p.note = reason[:500]
    amount = f"{p.deposit * p.quantity:.2f} {p.currency}"
    event(
        db, order, "preorder_wallet", f"Deposit of {amount} moved to the customer's OMG balance ({reason})."
    )
    return res


async def expire(db: AsyncSession) -> int:
    """Notified pre-orders not paid within PAY_DAYS: the deposit moves to the customer's balance."""
    done = 0
    pres = list(
        (
            await db.execute(
                select(Preorder).where(Preorder.status == "notified", Preorder.due_at < now()).limit(100)
            )
        ).scalars()
    )
    for p in pres:
        _p, order, item = await _load(db, p.id)
        try:
            await to_wallet(db, p, order, item, f"balance not paid within {PAY_DAYS} days")
        except ConnectorError as exc:
            log.warning("preorder_expire_failed", preorder=str(p.id), error=str(exc))
            continue
        done += 1
        await notify(
            db,
            "preorder_expired",
            f"Pre-order #{order.order_number}: deposit moved to balance",
            f"The customer did not pay the balance within {PAY_DAYS} days.",
            link=f"/orders/{order.id}",
            tone="warn",
            ref=ref_of("preorder-expired", p.id),
        )
        await db.commit()
    return done


# ------------------------------------------------------------------ staff actions


@router.get("/preorders", response_model=list[dict[str, Any]])
async def list_preorders(
    db: DB,
    status: str | None = Query(default=None, max_length=20),
    _: User = require("orders:read"),
) -> list[dict[str, Any]]:
    stmt = (
        select(Preorder, Order.order_number, OrderItem.name)
        .join(Order, Order.id == Preorder.order_id)
        .join(OrderItem, OrderItem.id == Preorder.order_item_id)
    )
    if status == "open":
        stmt = stmt.where(Preorder.status.in_(OPEN))
    elif status:
        stmt = stmt.where(Preorder.status == status)
    rows = (await db.execute(stmt.order_by(Preorder.created_at.desc()).limit(300))).tuples()
    return [{**preorder_out(p), "order_number": num, "name": name} for p, num, name in rows]


@router.post("/preorders/check-stock", response_model=dict[str, Any])
async def check_stock_now(db: DB, _: User = require("orders:manage")) -> dict[str, Any]:
    return {"ok": True, "found": await check_stock(db)}


@router.post("/preorders/{preorder_id}/notify", response_model=dict[str, Any])
async def notify_customer(
    preorder_id: uuid.UUID, db: DB, user: User = require("orders:manage")
) -> dict[str, Any]:
    p, order, item = await _load(db, preorder_id)
    if p.status not in ("waiting", "stock_available", "notified"):
        raise AppError(409, "not_open", f"This pre-order is {p.status.replace('_', ' ')}.")
    due = now() + timedelta(days=PAY_DAYS)
    try:
        res = await (await _client(db, order)).preorder_balance(
            order.external_order_id, item.external_item_id, due.isoformat()
        )
    except ConnectorError as exc:
        raise AppError(502, "store_error", f"The store could not create the balance payment: {exc}") from exc
    p.status = "notified"
    p.notified_at = now()
    p.due_at = due
    p.balance_external_id = str(res.get("balance_order_id") or "")[:80] or None
    p.pay_url = str(res.get("pay_url") or "")[:600] or None
    mailed = "emailed" if res.get("emailed") else "not emailed (the store could not send mail)"
    event(
        db,
        order,
        "preorder_notified",
        f"Customer told the product is available; balance order {p.balance_external_id} created, {mailed}. "
        f"Pay by {due:%d %b %Y}, else the deposit moves to their balance.",
    )
    await record(
        db,
        "preorder.notify",
        actor=user,
        entity_type="preorder",
        entity_id=str(p.id),
        summary=f"Order {order.order_number}",
    )
    await db.commit()
    return {**preorder_out(p), "emailed": bool(res.get("emailed"))}


@router.post("/preorders/{preorder_id}/wallet", response_model=dict[str, Any])
async def wallet(preorder_id: uuid.UUID, db: DB, user: User = require("orders:manage")) -> dict[str, Any]:
    p, order, item = await _load(db, preorder_id)
    if p.status not in OPEN:
        raise AppError(409, "not_open", f"This pre-order is {p.status.replace('_', ' ')}.")
    try:
        await to_wallet(db, p, order, item, f"moved by {user.email}")
    except ConnectorError as exc:
        raise AppError(502, "store_error", f"The store could not credit the balance: {exc}") from exc
    await record(
        db,
        "preorder.wallet",
        actor=user,
        entity_type="preorder",
        entity_id=str(p.id),
        summary=f"Order {order.order_number}",
    )
    await db.commit()
    return preorder_out(p)


@router.post("/preorders/{preorder_id}/gift-card", response_model=dict[str, Any])
async def gift_card(preorder_id: uuid.UUID, db: DB, user: User = require("orders:manage")) -> dict[str, Any]:
    p, order, item = await _load(db, preorder_id)
    if p.status not in OPEN:
        raise AppError(409, "not_open", f"This pre-order is {p.status.replace('_', ' ')}.")
    try:
        res = await (await _client(db, order)).preorder_gift(order.external_order_id, item.external_item_id)
    except ConnectorError as exc:
        raise AppError(502, "store_error", f"The store could not create the gift code: {exc}") from exc
    p.status = "gift_card"
    p.resolved_at = now()
    p.gift_code = str(res.get("code") or "")[-4:] or None  # last 4 only: the code itself is the customer's
    event(
        db, order, "preorder_gift", f"Deposit turned into a gift code ending {p.gift_code} for the customer."
    )
    await record(
        db,
        "preorder.gift",
        actor=user,
        entity_type="preorder",
        entity_id=str(p.id),
        summary=f"Order {order.order_number}",
    )
    await db.commit()
    return preorder_out(p)


class CloseIn(BaseModel):
    note: str = Field(default="", max_length=500)


@router.post("/preorders/{preorder_id}/close", response_model=dict[str, Any])
async def close(
    preorder_id: uuid.UUID, body: CloseIn, db: DB, user: User = require("orders:manage")
) -> dict[str, Any]:
    """Close without moving money (e.g. refunded by hand in WooCommerce)."""
    p, order, _item = await _load(db, preorder_id)
    if p.status not in OPEN:
        raise AppError(409, "not_open", f"This pre-order is {p.status.replace('_', ' ')}.")
    p.status = "closed"
    p.resolved_at = now()
    p.note = body.note or None
    event(db, order, "preorder_closed", f"Pre-order closed by {user.email}. {body.note}".strip())
    await record(
        db,
        "preorder.close",
        actor=user,
        entity_type="preorder",
        entity_id=str(p.id),
        summary=f"Order {order.order_number}",
    )
    await db.commit()
    return preorder_out(p)


# ------------------------------------------------------------------ customer choices from the store


@router.post("/webhooks/storefronts/{code}/preorders", response_model=dict[str, Any])
async def preorder_webhook(code: str, request: Request, db: DB) -> dict[str, Any]:
    """The customer chose on their account: {"order_id", "item_id", "action": "wallet" | "gift_card"}."""
    sf, body = await verify_storefront(request, db, code)
    try:
        data = json.loads(body)
        ext, item_ext, action = str(data["order_id"]), str(data["item_id"]), str(data["action"])
        assert action in ("wallet", "gift_card")
    except Exception as exc:
        raise AppError(422, "validation_error", "Send order_id, item_id and action.") from exc
    row = (
        (
            await db.execute(
                select(Preorder, Order)
                .join(Order, Order.id == Preorder.order_id)
                .join(OrderItem, OrderItem.id == Preorder.order_item_id)
                .where(
                    Order.storefront_id == sf.id,
                    Order.external_order_id == ext[:80],
                    OrderItem.external_item_id == item_ext[:80],
                )
            )
        )
        .tuples()
        .first()
    )
    if row is None:
        return {"ok": True, "known": False}
    p, order = row
    if p.status in OPEN:
        p.status = action
        p.resolved_at = now()
        what = "OMG balance" if action == "wallet" else "a gift code"
        event(db, order, f"preorder_{action}", f"The customer moved the deposit to {what}.")
        await notify(
            db,
            f"preorder_{action}",
            f"Pre-order #{order.order_number}: customer chose {what}",
            f"Deposit of {p.deposit * p.quantity:.2f} {p.currency}.",
            link=f"/orders/{order.id}",
            ref=ref_of("preorder-choice", p.id),
        )
        await db.commit()
    return {"ok": True, "known": True, "status": p.status}
