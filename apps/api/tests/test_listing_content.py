"""Each store listing gets its own AI content, FAQ and SEO, written about that listing only."""

import uuid

from httpx import AsyncClient

from tests.conftest import MakeUser, login
from tests.test_ai_engine import GOOD, KEY, FakeOpenAI, fake, queued, run  # noqa: F401  (fixtures)
from tests.test_publishing import FakeStore, connect, publisher, seed, store  # noqa: F401


async def test_each_listing_gets_and_publishes_its_own_content(
    client: AsyncClient,
    make_user: MakeUser,
    store: FakeStore,  # noqa: F811
    fake: FakeOpenAI,  # noqa: F811
    queued: list[uuid.UUID],  # noqa: F811
    monkeypatch,
) -> None:
    from app.publishing import queue as publish_queue

    published: list[uuid.UUID] = []
    monkeypatch.setattr(publish_queue, "enqueue", lambda ids, countdown=0: published.extend(ids))
    await make_user()
    await login(client)
    pid = await seed()
    await client.put("/api/v1/ai/credentials", json={"api_key": KEY})
    await connect(client, store)
    await client.put(f"/api/v1/publishing/products/{pid}/split", json={"enabled": True})

    listings = (await client.get(f"/api/v1/ai/products/{pid}/listings")).json()
    assert len(listings) == 2 and all(x["content"] is None for x in listings)
    assert all(x["url"] is None and x["live"] is False for x in listings)  # nothing published yet
    assert {x["title"] for x in listings} == {
        "Hades (Global) (PC) - Steam - Digital Key",
        "Hades (Global) (Nintendo Switch) - Nintendo eShop - Digital Key",
    }
    fake.answers = [
        {
            **GOOD,
            "long_description": f"## About\n\nText for listing {i}.",
            "faq": [{"question": f"Q{i}?", "answer": "A."}],
        }
        for i in (1, 2)
    ]
    r = (await client.post(f"/api/v1/ai/products/{pid}/listings/generate", json={})).json()
    assert r == {"queued": 2, "listings": 2}
    for jid in list(queued):
        assert (await run().run(jid)).state == "done"
    assert "Write for this single store listing only" in fake.requests[-1]["messages"][1]["content"]
    listings = (await client.get(f"/api/v1/ai/products/{pid}/listings")).json()
    texts = {x["content"]["long_description"] for x in listings}
    assert len(texts) == 2 and all(x["content"]["title"] == x["title"] for x in listings)
    await client.post(f"/api/v1/ai/products/{pid}/listings/approve", json={})

    published.clear()
    await client.post(
        "/api/v1/catalogue/products/bulk", json={"action": "publish", "product_ids": [str(pid)]}
    )
    assert (await publisher().run(published[0])).state == "done"
    bodies = [b["body"] for b in store.products.values()]
    assert len({b["description"] for b in bodies}) == 2
    assert len({b["content_meta"]["omg_faq"] for b in bodies}) == 2
    # Each listing now shows its own live address on the store.
    live = (await client.get(f"/api/v1/ai/products/{pid}/listings")).json()
    assert all(x["live"] for x in live)
    assert len({x["url"] for x in live}) == 2 and all(
        x["url"].startswith("https://store.test/products/") for x in live
    )
