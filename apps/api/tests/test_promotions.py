"""Promotions: the cart's daily deal (manual and automatic) and product-page bundles."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.models import (
    Bundle,
    Deal,
    Product,
    ProductVariant,
    StorefrontProductMapping,
    VariantPrice,
)
from app.db.session import get_sessionmaker
from app.promotions import service as svc
from tests.conftest import MakeUser, login
from tests.test_orders import (  # noqa: F401  (fixtures)
    KeyStore,
    OrderingKinguin,
    kinguin,
    no_celery,
    setup,
    signed,
)


class PromoStore(KeyStore):
    def __init__(self) -> None:
        super().__init__()
        self.promotions: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/promotions"):
            self.promotions.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})
        return super().handler(request)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> PromoStore:
    from app.publishing import connector

    s = PromoStore()
    monkeypatch.setattr(connector, "transport_override", httpx.MockTransport(s.handler))

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(connector, "_sleep", no_sleep)
    return s


async def on_store(ids: dict[str, uuid.UUID]) -> uuid.UUID:
    """Both Hades options on the store: Steam 20.00 (floor 12.00), Switch 30.00 (floor 18.00)."""
    async with get_sessionmaker()() as db:
        sf = await svc.storefront(db)
        assert sf is not None
        db.add(
            StorefrontProductMapping(
                storefront_id=sf.id,
                product_id=ids["product"],
                external_product_id="501",
                sync_status="synced",
                variant_map={str(ids["Steam"]): 5011, str(ids["Switch"]): 5012},
            )
        )
        for key, price, floor, cost in (
            ("Steam", "20.00", "12.00", "10.00"),
            ("Switch", "30.00", "18.00", "15.00"),
        ):
            db.add(
                VariantPrice(
                    variant_id=ids[key],
                    storefront_id=sf.id,
                    currency="EUR",
                    available=True,
                    selling_price=Decimal(price),
                    floor_price=Decimal(floor),
                    cost=Decimal(cost),
                    fx_rate=Decimal("1"),
                    last_price=Decimal(price),
                )
            )
        await db.commit()
        return sf.id


async def test_deals_respect_the_floor_and_the_store_gets_them(
    client: AsyncClient,
    make_user: MakeUser,
    kinguin: OrderingKinguin,  # noqa: F811
    store: PromoStore,
) -> None:
    await make_user()
    await login(client)
    ids = await setup(client, store)
    await on_store(ids)
    opts = (await client.get("/api/v1/promotions/options?q=hades")).json()
    steam = next(o for o in opts if o["variant_id"] == str(ids["Steam"]))
    # 60% off 20.00 is 8.00, under the 12.00 floor: the deepest deal is 12.99 (x.99 at or above the floor).
    assert steam["suggested_deal_price"] == "12.99" and steam["floor"] == "12.00"

    r = await client.post(
        "/api/v1/promotions/deals", json={"variant_id": str(ids["Steam"]), "deal_price": "11.00"}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "below_floor"
    r = await client.post(
        "/api/v1/promotions/deals", json={"variant_id": str(ids["Steam"]), "deal_price": "21.00"}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_discount"
    r = await client.post(
        "/api/v1/promotions/deals",
        json={"variant_id": str(ids["Steam"]), "deal_price": "14.99", "hours": 12, "quantity": 5},
    )
    assert r.status_code == 200, r.text
    deal = r.json()
    assert deal["status"] == "live" and deal["left"] == 5 and deal["profit"] == "4.99"
    sent = store.promotions[-1]["deals"][0]
    assert sent["wc_id"] == "5011" and sent["price"] == "14.99" and sent["quantity"] == 5

    # A sale through the store counts against the deal's quantity.
    body, headers = signed(
        store,
        {
            "order_id": "9300",
            "number": "9300",
            "status": "processing",
            "currency": "EUR",
            "total": "14.99",
            "items": [
                {
                    "item_id": "41",
                    "name": "Hades Steam",
                    "variant_id": str(ids["Steam"]),
                    "product_external_id": str(ids["product"]),
                    "quantity": 2,
                    "line_total": "29.98",
                    "deal_id": deal["id"],
                }
            ],
        },
    )
    jar = dict(client.cookies)
    client.cookies.clear()
    r = await client.post(
        "/api/v1/webhooks/storefronts/omggamer-staging/orders", content=body, headers=headers
    )
    client.cookies.update(jar)
    assert r.status_code == 200, r.text
    live = (await client.get("/api/v1/promotions/deals")).json()["live"][0]
    assert live["sold"] == 2 and live["left"] == 3

    # Ended deals leave the store; with automatic deals on, OS picks the next one (not the same option).
    async with get_sessionmaker()() as db:
        d = await db.get(Deal, uuid.UUID(deal["id"]))
        assert d is not None
        d.ends_at = svc.now() - timedelta(minutes=1)
        await db.commit()
        stats = await svc.tick(db)
    assert stats["ended"] == 1 and stats["picked"] == 1
    live = (await client.get("/api/v1/promotions/deals")).json()["live"]
    assert len(live) == 1 and live[0]["source"] == "auto" and live[0]["variant_id"] == str(ids["Switch"])
    assert Decimal(live[0]["deal_price"]) >= Decimal("18.00")


async def test_bundles_are_checked_and_suggested(
    client: AsyncClient,
    make_user: MakeUser,
    kinguin: OrderingKinguin,  # noqa: F811
    store: PromoStore,
) -> None:
    await make_user()
    await login(client)
    ids = await setup(client, store)
    await on_store(ids)
    both = [str(ids["Steam"]), str(ids["Switch"])]
    # 50.00 together, floors 30.00: at most 40% off.
    check = (
        await client.post("/api/v1/promotions/bundles/check", json={"variant_ids": both, "discount_pct": 50})
    ).json()
    assert not check["ok"] and check["max_discount"] == "40.00"
    r = await client.post(
        "/api/v1/promotions/bundles", json={"name": "Hades both", "variant_ids": both, "discount_pct": 50}
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/v1/promotions/bundles",
        json={
            "name": "Hades both",
            "variant_ids": both,
            "discount_pct": 20,
            "partial_pct": 10,
            "categories": [{"slug": "game-keys", "name": "Game Keys"}],
        },
    )
    assert r.status_code == 200, r.text
    sent = store.promotions[-1]["bundles"][0]
    assert sent["categories"] == [{"slug": "game-keys", "name": "Game Keys"}]
    assert isinstance((await client.get("/api/v1/promotions/categories")).json(), list)
    assert sent["discount_pct"] == "20.00" and [i["wc_id"] for i in sent["items"]] == ["5011", "5012"]
    listed = (await client.get("/api/v1/promotions/bundles")).json()
    assert listed[0]["check"]["price"] == "40.00" and listed[0]["check"]["profit"] == "15.00"

    # A DLC whose title starts with the game's title is suggested with it.
    async with get_sessionmaker()() as db:
        sf = await svc.storefront(db)
        assert sf is not None
        dlc = Product(
            product_type="dlc",
            canonical_title="Hades Soundtrack",
            slug="hades-ost",
            match_key="hades soundtrack",
        )
        db.add(dlc)
        await db.flush()
        v = ProductVariant(product_id=dlc.id, sku="HADES-OST", platform="Steam", variant_key="hades-ost")
        db.add(v)
        await db.flush()
        db.add(
            StorefrontProductMapping(
                storefront_id=sf.id, product_id=dlc.id, sync_status="synced", variant_map={str(v.id): 6001}
            )
        )
        db.add(
            VariantPrice(
                variant_id=v.id,
                storefront_id=sf.id,
                currency="EUR",
                available=True,
                selling_price=Decimal("5.00"),
                floor_price=Decimal("3.00"),
            )
        )
        await db.commit()
        assert (await db.execute(select(Bundle))).scalars().first() is not None
    ideas = (await client.get("/api/v1/promotions/bundles/suggestions")).json()
    assert any(i["why"] == "Game and its DLC" and str(v.id) in i["variant_ids"] for i in ideas)
