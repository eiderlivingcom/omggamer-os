"""Store health (the 24x7 listing audit) and search keywords."""

import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.audit import service as svc
from app.audit.rules import evaluate, settings_from
from app.db.models import Notification, StoreAuditFinding
from app.db.session import get_sessionmaker
from app.publishing import connector
from tests.conftest import MakeUser, login
from tests.test_publishing import FakeStore, connect

GOOD: dict[str, Any] = {
    "id": 11,
    "title": "Hades (PC)",
    "url": "https://store.test/products/hades/",
    "type": "game",
    "physical": False,
    "has_image": True,
    "gallery": 3,
    "price": 12.5,
    "description_len": 600,
    "categories": ["game-keys"],
    "publishers": 1,
    "developers": 1,
    "languages": 3,
    "genres": 2,
    "platforms": 1,
    "regions": 1,
    "seo_title": True,
    "seo_description": True,
}


class OpsStore(FakeStore):
    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, Any]] = []
        self.searches: list[dict[str, Any]] = [
            {"term": "hades", "hits": 5, "results": 3, "first_seen": "2026-12-01", "last_seen": "2026-12-05"}
        ]
        self.deleted: list[dict[str, Any]] = []
        self.merchant: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/omg/v1/ops" not in path:
            return super().handler(request)
        ts, sig = request.headers.get("X-OMG-Timestamp", ""), request.headers.get("X-OMG-Signature", "")
        want = hmac.new(self.secret.encode(), f"{ts}.".encode() + request.content, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, want):
            return httpx.Response(403, json={"message": "bad signature"})
        if path.endswith("/ops/audit"):
            after = int(request.url.params.get("after", "0"))
            rows = [i for i in self.items if i["id"] > after]
            return httpx.Response(200, json={"items": rows, "next": 0, "total": len(self.items)})
        if path.endswith("/ops/merchant"):
            if request.method == "GET":
                return httpx.Response(200, json={"id": 1, "merchant": {"title": "T"}})
            self.merchant.append(json.loads(request.content))
            return httpx.Response(200, json={"updated": 1, "missing": []})
        if path.endswith("/ops/searches"):
            return httpx.Response(
                200, json={"total": len(self.searches), "all": len(self.searches), "items": self.searches}
            )
        if path.endswith("/ops/searches/delete"):
            self.deleted.append(json.loads(request.content))
            return httpx.Response(200, json={"deleted": 1})
        return httpx.Response(404, json={"code": "rest_no_route"})


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> OpsStore:
    s = OpsStore()
    monkeypatch.setattr(connector, "transport_override", httpx.MockTransport(s.handler))

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(connector, "_sleep", no_sleep)
    return s


def test_rules() -> None:
    cfg = settings_from(None)
    assert evaluate(GOOD, cfg) == []
    bad = {**GOOD, "publishers": 0, "languages": 0, "has_image": False, "gallery": 0, "description_len": 20}
    got = {i.check: i.detail for i in evaluate(bad, cfg)}
    assert set(got) == {"specs", "no_image", "no_gallery", "thin_description"}
    assert got["specs"] == "Missing in the Specifications block: Publisher, Languages"
    # Hardware has no publisher, and a store without an attribute (-1) is not blamed for it.
    assert evaluate({**GOOD, "type": "hardware", "physical": True, "publishers": 0}, cfg) == []
    assert evaluate({**GOOD, "genres": -1}, cfg) == []
    # A rule switched off is not checked.
    off = settings_from({"enabled": {"specs": False}})
    assert "specs" not in {i.check for i in evaluate(bad, off)}


async def test_audit_finds_notifies_once_and_resolves(
    client: AsyncClient, make_user: MakeUser, store: OpsStore
) -> None:
    await make_user()
    await login(client)
    await connect(client, store)
    store.items = [GOOD, {**GOOD, "id": 12, "title": "Hollow Knight", "publishers": 0}]

    r = await client.post("/api/v1/store-audit/run")
    assert r.status_code == 200 and r.json()["new"] == 1, r.text
    again = await client.post("/api/v1/store-audit/run")
    assert again.json()["new"] == 0  # the same problem is not announced twice

    data = (await client.get("/api/v1/store-audit")).json()
    assert data["total"] == 1 and data["items"][0]["check"] == "specs" and data["by_check"] == {"specs": 1}
    async with get_sessionmaker()() as db:
        notes = (
            (await db.execute(select(Notification).where(Notification.kind == "store-audit"))).scalars().all()
        )
        assert len(notes) == 1 and "Hollow Knight" in notes[0].title and notes[0].tone == "bad"

    # Dismissed problems stay quiet; fixing the listing resolves them.
    fid = data["items"][0]["id"]
    assert (await client.patch(f"/api/v1/store-audit/{fid}", json={"status": "dismissed"})).status_code == 200
    assert (await client.get("/api/v1/store-audit")).json()["total"] == 0
    store.items[1]["publishers"] = 1
    await client.post("/api/v1/store-audit/run")
    async with get_sessionmaker()() as db:
        row = (await db.execute(select(StoreAuditFinding))).scalar_one()
        assert row.status == "resolved"


async def test_missing_on_store_is_reported(
    client: AsyncClient, make_user: MakeUser, store: OpsStore
) -> None:
    from app.db.models import Product, StorefrontProductMapping

    await make_user()
    await login(client)
    await connect(client, store)
    store.items = [GOOD]
    async with get_sessionmaker()() as db:
        sf = await svc.active_storefront(db)
        assert sf is not None
        p = Product(canonical_title="Ghost", slug="ghost", sku="GH-1", product_type="game", match_key="ghost")
        db.add(p)
        await db.flush()
        db.add(
            StorefrontProductMapping(
                storefront_id=sf.id, product_id=p.id, external_product_id="999", sync_status="synced"
            )
        )
        await db.commit()
    assert (await client.post("/api/v1/store-audit/run")).json()["cycle_done"] is True
    items = (await client.get("/api/v1/store-audit?check=missing_on_store")).json()["items"]
    assert [i["external_id"] for i in items] == ["999"]


async def test_search_keywords_list_and_delete(
    client: AsyncClient, make_user: MakeUser, store: OpsStore
) -> None:
    await make_user()
    await login(client)
    await connect(client, store)
    got = (await client.get("/api/v1/store/searches")).json()
    assert got["items"][0]["term"] == "hades" and got["total"] == 1
    r = await client.post("/api/v1/store/searches/delete", json={"items": [{"term": "hades", "hits": 5}]})
    assert r.status_code == 200
    assert store.deleted == [{"items": [{"term": "hades", "hits": 5}]}]
    assert (await client.post("/api/v1/store/searches/delete", json={})).status_code == 422
    assert svc.SETTINGS_KEY == "store_audit"


async def test_merchant_data_is_sent_to_the_store(
    client: AsyncClient, make_user: MakeUser, store: OpsStore
) -> None:
    from app.db.models import ListingContent, Product, StorefrontProductMapping

    await make_user()
    await login(client)
    await connect(client, store)
    async with get_sessionmaker()() as db:
        sf = await svc.active_storefront(db)
        assert sf is not None
        p = Product(canonical_title="Hades", slug="hades", sku="HA-1", product_type="game", match_key="hades")
        db.add(p)
        await db.flush()
        db.add(
            StorefrontProductMapping(
                storefront_id=sf.id, product_id=p.id, external_product_id="77", sync_status="synced"
            )
        )
        db.add(
            ListingContent(
                product_id=p.id, locale="en", listing="", title="Hades (PC)", short_description="A roguelike."
            )
        )
        await db.commit()
        pid = p.id
    got = (await client.get(f"/api/v1/merchant/{pid}")).json()
    assert got["merchant"] == {"title": "T"}
    assert got["draft"]["description"].startswith("Hades (PC). A roguelike. Delivered digitally")
    r = await client.put(
        f"/api/v1/merchant/{pid}",
        json={"title": "Hades PC Steam key", "description": "Plain text.", "exclude": True},
    )
    assert r.status_code == 200, r.text
    sent = store.merchant[-1]["items"][0]
    assert sent["external_id"] == "77" and sent["merchant"]["title"] == "Hades PC Steam key"
    assert sent["merchant"]["exclude"] == "1"
    other = await client.put(f"/api/v1/merchant/{pid}", json={"listing": "no-such"})
    assert other.status_code == 409
