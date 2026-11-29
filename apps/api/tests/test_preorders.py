"""Pre-orders: 10% deposit for out-of-stock products, balance order, deposit to balance / gift code, and the
staff notification centre."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.models import Order, Preorder, VariantPrice
from app.db.session import get_sessionmaker
from app.orders.preorders import check_stock, expire
from app.pricing.engine import preorder_price, preorder_sale_price
from tests.conftest import MakeUser, login
from tests.test_orders import (  # noqa: F401  (fixtures)
    KeyStore,
    OrderingKinguin,
    fulfiller,
    kinguin,
    no_celery,
    setup,
    signed,
)


class PreorderStore(KeyStore):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        for name in ("balance", "wallet", "gift"):
            if path.endswith(f"/preorders/{name}"):
                body = json.loads(request.content)
                self.calls.append((name, body))
                if name == "balance":
                    return httpx.Response(
                        200,
                        json={
                            "ok": True,
                            "balance_order_id": "9900",
                            "pay_url": "https://store.test/checkout/order-pay/9900/?key=k",
                            "emailed": True,
                        },
                    )
                if name == "gift":
                    return httpx.Response(200, json={"ok": True, "code": "ABCD-EFGH-JKLM-NPQR"})
                return httpx.Response(200, json={"ok": True, "credited": "2.10", "currency": "EUR"})
        return super().handler(request)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> PreorderStore:
    from app.publishing import connector

    s = PreorderStore()
    monkeypatch.setattr(connector, "transport_override", httpx.MockTransport(s.handler))

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(connector, "_sleep", no_sleep)
    return s


async def post_webhook(
    client: AsyncClient, store: KeyStore, path: str, payload: dict[str, Any]
) -> dict[str, Any]:
    body, headers = signed(store, payload)
    jar = dict(client.cookies)
    client.cookies.clear()
    r = await client.post(
        f"/api/v1/webhooks/storefronts/omggamer-staging/{path}", content=body, headers=headers
    )
    client.cookies.update(jar)
    assert r.status_code == 200, r.text
    return r.json()


async def preorder(
    client: AsyncClient, store: KeyStore, ids: dict[str, uuid.UUID], order_id: str
) -> uuid.UUID:
    res = await post_webhook(
        client,
        store,
        "orders",
        {
            "order_id": order_id,
            "number": order_id,
            "status": "processing",
            "currency": "EUR",
            "total": "2.50",
            "preorder": True,
            "items": [
                {
                    "item_id": "21",
                    "name": "Hades Steam",
                    "variant_id": str(ids["Steam"]),
                    "product_external_id": str(ids["product"]),
                    "quantity": 1,
                    "line_total": "2.50",
                    "preorder": {"full_price": "25.00", "deposit": "2.50"},
                }
            ],
        },
    )
    return uuid.UUID(res["order_id"])


async def the_preorder(order_id: uuid.UUID) -> Preorder:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(Preorder).where(Preorder.order_id == order_id))).scalar_one()


async def test_preorder_waits_then_staff_notify_and_the_balance_order_is_fulfilled(
    client: AsyncClient,
    make_user: MakeUser,
    kinguin: OrderingKinguin,  # noqa: F811
    store: PreorderStore,
    no_celery: list[str],  # noqa: F811
) -> None:
    await make_user()
    await login(client)
    ids = await setup(client, store)
    oid = await preorder(client, store, ids, "9002")
    d = (await client.get(f"/api/v1/orders/{oid}")).json()
    assert d["status"] == "preorder" and d["preorders"][0]["status"] == "waiting"
    assert d["preorders"][0]["balance"] == "22.50"
    assert "orders.fulfil" not in no_celery  # the deposit order is never bought
    assert (await fulfiller().run(oid)).state == "stopped"

    async with get_sessionmaker()() as db:
        assert await check_stock(db) == 1  # Kinguin has the Steam key in stock
    p = await the_preorder(oid)
    assert p.status == "stock_available"
    notes = (await client.get("/api/v1/notifications")).json()
    kinds = [n["kind"] for n in notes["items"]]
    assert "preorder_stock" in kinds and "preorder_new" in kinds and notes["unread"] >= 2

    r = await client.post(f"/api/v1/preorders/{p.id}/notify")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "notified" and r.json()["pay_url"].endswith("key=k")
    assert store.calls[-1][0] == "balance" and store.calls[-1][1]["order_id"] == "9002"

    # The customer pays the balance: a normal order that says which pre-order it pays for.
    res = await post_webhook(
        client,
        store,
        "orders",
        {
            "order_id": "9900",
            "number": "9900",
            "status": "processing",
            "currency": "EUR",
            "total": "22.50",
            "preorder_balance_for": "9002",
            "items": [
                {
                    "item_id": "31",
                    "name": "Hades Steam",
                    "variant_id": str(ids["Steam"]),
                    "product_external_id": str(ids["product"]),
                    "quantity": 1,
                    "line_total": "22.50",
                }
            ],
        },
    )
    bid = uuid.UUID(res["order_id"])
    assert "orders.fulfil" in no_celery
    assert (await the_preorder(oid)).status == "balance_paid"
    b = (await client.get(f"/api/v1/orders/{bid}")).json()
    assert b["money"]["deposit"] == "2.50" and b["money"]["sold"] == "25.00"
    assert b["paid_by_preorder"][0]["order_id"] == str(oid)
    assert (await fulfiller().run(bid)).state == "done"

    r = await client.post("/api/v1/notifications/read", json={"all": True})
    assert r.status_code == 200
    assert (await client.get("/api/v1/notifications")).json()["unread"] == 0


async def test_unpaid_balance_moves_to_wallet_and_customer_can_choose_gift_code(
    client: AsyncClient,
    make_user: MakeUser,
    kinguin: OrderingKinguin,  # noqa: F811
    store: PreorderStore,
) -> None:
    await make_user()
    await login(client)
    ids = await setup(client, store)
    oid = await preorder(client, store, ids, "9003")
    p = await the_preorder(oid)
    assert (await client.post(f"/api/v1/preorders/{p.id}/notify")).status_code == 200
    async with get_sessionmaker()() as db:
        row = await db.get(Preorder, p.id)
        assert row is not None
        row.due_at = datetime.now(UTC) - timedelta(minutes=1)
        await db.commit()
        assert await expire(db) == 1
    assert (await the_preorder(oid)).status == "wallet"
    assert store.calls[-1][0] == "wallet"

    oid2 = await preorder(client, store, ids, "9004")
    res = await post_webhook(
        client, store, "preorders", {"order_id": "9004", "item_id": "21", "action": "gift_card"}
    )
    assert res["status"] == "gift_card"
    assert (await the_preorder(oid2)).status == "gift_card"
    # Staff actions refuse a pre-order that is already settled.
    r = await client.post(f"/api/v1/preorders/{(await the_preorder(oid2)).id}/wallet")
    assert r.status_code == 409

    oid3 = await preorder(client, store, ids, "9005")
    r = await client.post(f"/api/v1/preorders/{(await the_preorder(oid3)).id}/gift-card")
    assert r.status_code == 200 and r.json()["gift_code"] == "NPQR"
    listed = (await client.get("/api/v1/preorders?status=gift_card")).json()
    assert {x["order_number"] for x in listed} == {"9004", "9005"}
    async with get_sessionmaker()() as db:
        assert (await db.get(Order, oid3)) is not None


def test_preorder_price_is_the_last_store_price_only_when_out_of_stock() -> None:
    vp = VariantPrice(
        selling_price=None, available=False, last_price=Decimal("24.99"), last_sale_price=Decimal("12.49")
    )
    assert preorder_price(vp, True) == "24.99" and preorder_sale_price(vp, True) == "12.49"
    vp.last_price = Decimal("12.49")
    assert preorder_price(vp, True) == "12.49"
    assert preorder_price(vp, False) is None
    vp.available, vp.selling_price = True, Decimal("12.49")
    assert preorder_price(vp, True) is None
    assert preorder_price(VariantPrice(selling_price=None, available=False, last_price=None), True) is None


async def test_turning_preorder_off_resends_the_products_options_to_the_store(
    client: AsyncClient,
    make_user: MakeUser,
    kinguin: OrderingKinguin,  # noqa: F811
    store: PreorderStore,
) -> None:
    await make_user()
    await login(client)
    ids = await setup(client, store)
    async with get_sessionmaker()() as db:
        from app.db.models import Storefront

        sf = (await db.execute(select(Storefront))).scalars().first()
        assert sf is not None
        db.add(
            VariantPrice(
                variant_id=ids["Steam"],
                storefront_id=sf.id,
                currency="EUR",
                available=False,
                last_price=Decimal("12.49"),
                pushed_at=datetime.now(UTC),
            )
        )
        await db.commit()
    r = await client.patch(f"/api/v1/catalogue/products/{ids['product']}", json={"preorder_enabled": False})
    assert r.status_code == 200, r.text
    assert r.json()["preorder_enabled"] is False
    async with get_sessionmaker()() as db:
        vp = (
            await db.execute(select(VariantPrice).where(VariantPrice.variant_id == ids["Steam"]))
        ).scalar_one()
        assert vp.pushed_at is None
