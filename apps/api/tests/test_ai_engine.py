"""Phase 5: AI content pipeline with an in-process stand-in for the OpenAI Chat Completions API.

The stand-in follows the documented request/response shape (messages, response_format json_schema,
choices[0].message.content, usage.prompt_tokens/completion_tokens). Test scaffolding only.
"""

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.ai import openai_client, runner
from app.ai import queue as ai_queue
from app.ai import settings as ai_settings
from app.ai.runner import AiRunner
from app.catalogue.schemas import NormalizedOffer, NormalizedProduct
from app.catalogue.services import CatalogueService
from app.db.models import (
    AiJob,
    IntegrationCredential,
    Product,
    ProductCategory,
    ProductContent,
    Supplier,
    SupplierProduct,
)
from app.db.session import get_engine, get_sessionmaker
from tests.conftest import MakeUser, login

KEY = "sk-test-0123456789abcdefghij"

GOOD = {
    "title": "Hades PC Steam Key",
    "short_description": "Battle out of the underworld in this rogue-like dungeon crawler.",
    "long_description": "Hades is a rogue-like dungeon crawler.\n\nRedeem the key on Steam.",
    "meta_title": "Hades PC Steam Key | OMGGamer",
    "meta_description": "Buy the Hades Steam key for PC. Instant digital delivery from OMGGamer.",
    "tags": ["Action", "roguelike", "steam"],
    "suggested_category": "action",
    "image_alt_text": [{"url": "https://cdn.example/hades.jpg", "alt": "Hades cover art"}],
    "missing_information": [],
}


class FakeOpenAI:
    def __init__(self) -> None:
        self.answers: list[httpx.Response | dict[str, Any]] = []
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != f"Bearer {KEY}":
            return httpx.Response(
                401, json={"error": {"message": "Incorrect API key provided", "code": "invalid_api_key"}}
            )
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-4o-mini"}]})
        body = json.loads(request.content)
        self.requests.append(body)
        answer = self.answers.pop(0) if self.answers else GOOD
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(
            200,
            headers={"x-request-id": "req_1"},
            json={
                "model": body["model"],
                "choices": [
                    {"finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(answer)}}
                ],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            },
        )


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeOpenAI:
    f = FakeOpenAI()
    monkeypatch.setattr(runner, "transport_override", httpx.MockTransport(f.handler))

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(openai_client, "_sleep", no_sleep)
    return f


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    monkeypatch.setattr(ai_queue, "enqueue", lambda job_ids, countdown=0, force=False: ids.extend(job_ids))
    return ids


async def seed(key: str | None = KEY) -> uuid.UUID:
    async with get_sessionmaker()() as db:
        k = (await db.execute(select(Supplier).where(Supplier.code == "kinguin"))).scalar_one()
        db.add(ProductCategory(name="Action", slug="action"))
        r = await CatalogueService(db).ingest(
            k,
            NormalizedProduct(
                external_product_id="555",
                original_title="Hades PC Steam CD Key",
                original_description="<p>Defy the god of the dead and hack out of the Underworld.</p>",
                base_title="Hades",
                platform="Steam",
                region="Global",
                developer="Supergiant Games",
                genres=["Action"],
                media=[],
                offers=[
                    NormalizedOffer(external_offer_id="a", currency="EUR", price=Decimal("12.50"), quantity=5)
                ],
                raw_payload={"kinguinId": 555, "name": "Hades PC Steam CD Key", "genres": ["Action"]},
            ),
        )
        from app.db.models import ProductMedia

        db.add(
            ProductMedia(
                product_id=r.product_id, source_url="https://cdn.example/hades.jpg", media_type="cover"
            )
        )
        if key:
            await ai_settings.set_api_key(db, key)
        await db.commit()
        return r.product_id


async def job_for(product_id: uuid.UUID, task: str = "content") -> uuid.UUID:
    async with get_sessionmaker()() as db:
        j = AiJob(product_id=product_id, task=task, status="queued")
        db.add(j)
        await db.commit()
        return j.id


async def load(model: Any, ident: Any) -> Any:
    async with get_sessionmaker()() as db:
        return await db.get(model, ident)


def run() -> AiRunner:
    from app.core.config import get_settings

    return AiRunner(get_engine(), get_settings().redis_url)


async def test_generates_checked_content_without_touching_supplier_data(fake: FakeOpenAI) -> None:
    pid = await seed()
    jid = await job_for(pid)
    assert (await run().run(jid)).state == "done"
    job = await load(AiJob, jid)
    assert job.status == "completed" and job.outcome == "generated"
    assert job.prompt_version.startswith("content-v1-f")
    assert job.token_usage == {"input": 1000, "output": 500}
    assert job.estimated_cost == Decimal("0.000450")  # 1000 * 0.15/M + 500 * 0.60/M
    async with get_sessionmaker()() as db:
        c = (await db.execute(select(ProductContent))).scalar_one()
        sp = (await db.execute(select(SupplierProduct))).scalar_one()
        p = await db.get(Product, pid)
    assert c.content_status == "pending_review" and c.is_current and c.version == 1 and c.origin == "ai"
    assert c.title == "Hades PC Steam Key" and c.tags == ["action", "roguelike", "steam"]
    assert c.suggested_category == "Action" and c.review_flags == []
    assert c.image_alt_text == {"https://cdn.example/hades.jpg": "Hades cover art"}
    assert (
        c.structured_info["platforms"] == ["Steam"] and c.structured_info["developer"] == "Supergiant Games"
    )
    assert sp.original_title == "Hades PC Steam CD Key" and "Underworld" in (sp.original_description or "")
    assert p is not None and p.product_status == "review"

    req = fake.requests[0]
    assert req["response_format"]["json_schema"]["strict"] is True and req["model"] == "gpt-4o-mini"
    user = req["messages"][1]["content"]
    assert '"platforms": [\n  "Steam"\n ]' in user and "12.5" not in user  # prices are never sent
    assert "- Action" in user and "Underworld" in user


async def test_store_sections_and_focus_keyword(fake: FakeOpenAI) -> None:
    """The answer's store page sections and Rank Math focus keyword are checked and kept with the version."""
    pid = await seed()
    fake.answers.append(
        {
            **GOOD,
            "meta_description": "Buy the hades steam key for PC with instant digital delivery from OMGGamer.",
            "focus_keyword": "hades steam key",
            "edition_includes": ["Hades base game", "  "],
            "activation_steps": ["Open Steam", "<b>Activate</b> a product on Steam", "Enter the key"],
            "system_requirements": ["## Minimum", "OS: Windows 7"],  # the supplier gave none
            "region_warning": "",
            "delivery_note": "Instant, by email and dashboard",
            "product_pills": ["Steam key", "Instant delivery", "Rogue-like", "Too many"],
            "metacritic_score": "93",  # not in the supplier data
        }
    )
    jid = await job_for(pid)
    assert (await run().run(jid)).state == "done"
    async with get_sessionmaker()() as db:
        c = (await db.execute(select(ProductContent))).scalar_one()
    assert c.focus_keyword == "hades steam key"
    assert c.sections["edition_includes"] == ["Hades base game"]
    assert c.sections["activation_steps"] == ["Open Steam", "Activate a product on Steam", "Enter the key"]
    assert c.sections["system_requirements"] == [] and c.sections["metacritic_score"] == ""
    assert c.sections["product_pills"] == ["Steam key", "Instant delivery", "Rogue-like"]
    assert c.sections["delivery_note"] == "Instant, by email and dashboard"
    assert any("system requirements" in f for f in c.review_flags)
    assert any("Metacritic" in f for f in c.review_flags)
    system = fake.requests[0]["messages"][0]["content"]
    assert "Field instructions" in system and "- activation_steps:" in system
    schema = fake.requests[0]["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) >= {"focus_keyword", "activation_steps", "metacritic_score"}


async def test_field_prompts_api_and_version(
    client: AsyncClient, make_user: MakeUser, fake: FakeOpenAI
) -> None:
    await make_user("admin@omggamer.com", "super_admin")
    await login(client, "admin@omggamer.com")
    r = await client.get("/api/v1/ai/field-prompts")
    assert r.status_code == 200
    rows = {f["key"]: f for f in r.json()}
    assert "activation_steps" in rows and rows["activation_steps"]["customised"] is False
    r = await client.put(
        "/api/v1/ai/field-prompts", json={"prompts": {"activation_steps": "Exactly 3 steps."}}
    )
    assert r.status_code == 200
    rows = {f["key"]: f for f in r.json()}
    assert rows["activation_steps"]["prompt"] == "Exactly 3 steps." and rows["activation_steps"]["customised"]
    assert (await client.put("/api/v1/ai/field-prompts", json={"prompts": {"nope": "x"}})).status_code == 422
    # A long master prompt is kept whole; only past the ceiling is it refused (never silently cut).
    master = "Write the description like this. " * 300  # about 9,900 characters
    r = await client.put("/api/v1/ai/field-prompts", json={"prompts": {"long_description": master}})
    assert r.status_code == 200
    assert {f["key"]: f for f in r.json()}["long_description"]["prompt"] == master.strip()
    r = await client.put("/api/v1/ai/field-prompts", json={"prompts": {"long_description": "x" * 50001}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "prompt_too_long"
    await client.put("/api/v1/ai/field-prompts", json={"prompts": {"activation_steps": "Exactly 3 steps."}})
    pid = await seed()
    jid = await job_for(pid)
    assert (await run().run(jid)).state == "done"
    req = fake.requests[-1]
    # The field prompt closes the system message (overriding general rules) and describes the field itself.
    assert "- activation_steps: Exactly 3 steps." in req["messages"][0]["content"]
    assert req["messages"][0]["content"].index("Field instructions") > req["messages"][0]["content"].index(
        "Rules"
    )
    schema = req["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["activation_steps"]["description"] == "Exactly 3 steps."
    preview = (await client.get(f"/api/v1/ai/prompt-preview?product_id={pid}")).json()
    assert (
        "Exactly 3 steps." in preview["system"]
        and preview["field_descriptions"]["activation_steps"] == "Exactly 3 steps."
    )


async def test_invented_facts_are_flagged(fake: FakeOpenAI) -> None:
    pid = await seed()
    fake.answers = [
        {
            **GOOD,
            "long_description": "Play on Xbox and PS5. Deluxe Edition with German audio. 8 GB RAM.",
            "suggested_category": "Racing",
            "meta_title": "x" * 70,
        }
    ]
    await run().run(await job_for(pid))
    async with get_sessionmaker()() as db:
        c = (await db.execute(select(ProductContent))).scalar_one()
        job = (await db.execute(select(AiJob))).scalar_one()
    flags = " | ".join(c.review_flags)
    for expected in (
        "platform Xbox",
        "platform PlayStation",
        "'deluxe'",
        "language 'german'",
        "system requirements",
        "category 'Racing' does not exist",
        "meta title is 70",
    ):
        assert expected in flags, expected
    assert c.suggested_category is None and job.outcome == "flagged"


async def test_unchanged_facts_are_not_regenerated(fake: FakeOpenAI) -> None:
    pid = await seed()
    await run().run(await job_for(pid))
    async with get_sessionmaker()() as db:  # only the price changes
        offer = (await db.execute(select(SupplierProduct))).scalar_one()
        from app.db.models import SupplierOffer

        o = (await db.execute(select(SupplierOffer))).scalar_one()
        o.supplier_price = Decimal("8.00")
        del offer
        await db.commit()
    jid = await job_for(pid)
    await run().run(jid)
    assert (await load(AiJob, jid)).outcome == "skipped_unchanged" and len(fake.requests) == 1
    forced = await job_for(pid, "regenerate")
    await run().run(forced)
    async with get_sessionmaker()() as db:
        versions = (await db.execute(select(ProductContent).order_by(ProductContent.version))).scalars().all()
    assert [(v.version, v.is_current, v.content_status) for v in versions] == [
        (1, False, "superseded"),
        (2, True, "pending_review"),
    ]


async def test_errors_retry_fail_and_mark_the_key(fake: FakeOpenAI) -> None:
    pid = await seed()
    fake.answers = [httpx.Response(500, json={"error": {"message": "boom"}}) for _ in range(4)]
    jid = await job_for(pid)
    out = await run().run(jid)
    job = await load(AiJob, jid)
    assert (
        out.state == "retry_later"
        and out.delay == 30
        and job.status == "queued"
        and "boom" in job.error_message
    )
    fake.answers = [
        httpx.Response(
            429, json={"error": {"message": "You exceeded your quota", "code": "insufficient_quota"}}
        )
    ]
    assert (await run().run(jid)).state == "failed"
    assert "no remaining quota" in (await load(AiJob, jid)).error_message
    cred = await load(IntegrationCredential, "openai")
    assert cred.status == "failed"

    async with get_sessionmaker()() as db:
        await ai_settings.set_api_key(db, "sk-wrong-000000000000000000")
        await db.commit()
    jid2 = await job_for(pid)
    assert (await run().run(jid2)).state == "failed"
    assert "refused the API key" in (await load(AiJob, jid2)).error_message


async def test_pause_holds_jobs(fake: FakeOpenAI) -> None:
    pid = await seed()
    async with get_sessionmaker()() as db:
        await ai_settings.save_settings(db, {"paused": True})
        await db.commit()
    jid = await job_for(pid)
    assert (await run().run(jid)).state == "paused" and (await load(AiJob, jid)).status == "paused"
    assert fake.requests == []
    # "Run now" on a selected job runs it anyway, and the queue stays paused for the rest.
    async with get_sessionmaker()() as db:
        await db.execute(update(AiJob).where(AiJob.id == jid).values(status="queued"))
        await ai_settings.save_settings(db, {"cooldown_until": "2999-01-01T00:00:00+00:00"})
        await db.commit()
    assert (await run().run(jid, force=True)).state == "done" and len(fake.requests) == 1
    async with get_sessionmaker()() as db:
        assert (await ai_settings.get_settings(db))["paused"] is True


async def test_ai_studio_api(
    client: AsyncClient, make_user: MakeUser, fake: FakeOpenAI, queued: list[uuid.UUID]
) -> None:
    await make_user()
    await login(client)
    pid = await seed(key=None)
    assert (await client.post("/api/v1/ai/generate", json={})).status_code == 409  # no key yet
    r = await client.put("/api/v1/ai/credentials", json={"api_key": KEY})
    assert r.status_code == 200 and KEY not in r.text and r.json()["configured"] is True
    assert (await client.post("/api/v1/ai/credentials/test")).json()["ok"] is True

    s = (
        await client.put(
            "/api/v1/ai/settings", json={"model": "gpt-4o-mini", "batch_size": 10, "concurrency": 3}
        )
    ).json()
    assert s["batch_size"] == 10 and s["concurrency"] == 3
    ov = (await client.get("/api/v1/ai/overview")).json()
    assert ov["eligible_products"] == 1 and ov["key"]["status"] == "connected" and ov["prompt_version"] == 1

    gen = (await client.post("/api/v1/ai/generate", json={"scope": "eligible"})).json()
    assert gen["queued"] == 1 and len(queued) == 1
    assert (await client.post("/api/v1/ai/generate", json={"scope": "eligible"})).json()["queued"] == 0
    await run().run(queued[0])
    costs = (await client.get("/api/v1/ai/costs")).json()
    assert (
        costs["products"] == 1
        and costs["total_cost"] == "0.000450"
        and costs["rows"][0]["input_tokens"] == 1000
    )
    log = (await client.get("/api/v1/ai/jobs")).json()
    assert log[0]["product_title"] == "Hades" and log[0]["outcome"] == "generated"

    p2 = (
        await client.post(
            "/api/v1/ai/prompts",
            json={
                "system_prompt": "S" * 60 + " {language}",
                "user_template": "Facts: {facts} {unknown_placeholder}",
            },
        )
    ).json()
    assert p2["version"] == 2 and p2["is_active"]
    versions = (await client.get("/api/v1/ai/prompts")).json()
    assert [v["version"] for v in versions] == [2, 1] and [v["is_active"] for v in versions] == [True, False]

    regen = (
        await client.post(
            "/api/v1/ai/generate", json={"scope": "selected", "product_ids": [str(pid)], "regenerate": True}
        )
    ).json()
    assert regen["queued"] == 1
    await run().run(queued[-1])
    assert (
        "Facts: {" in fake.requests[-1]["messages"][1]["content"]
    )  # new prompt version used, unknown placeholder blank

    assert (await client.post("/api/v1/ai/pause")).json()["paused"] is True
    assert (await client.post("/api/v1/ai/resume")).json()["paused"] is False


async def test_viewer_cannot_run_ai(client: AsyncClient, make_user: MakeUser) -> None:
    await make_user("viewer@omggamer.com", role="viewer")
    await login(client, "viewer@omggamer.com")
    assert (await client.get("/api/v1/ai/overview")).status_code == 200
    assert (await client.post("/api/v1/ai/generate", json={})).status_code == 403
    assert (await client.put("/api/v1/ai/settings", json={"model": "x"})).status_code == 403
    assert (await client.put("/api/v1/ai/credentials", json={"api_key": KEY})).status_code == 403


async def test_omniroute_free_model_falls_back_to_plain_json(fake: FakeOpenAI) -> None:
    """OmniRoute: own key and address, max_tokens, and a model without JSON schema support."""
    pid = await seed(key=None)
    async with get_sessionmaker()() as db:
        await ai_settings.save_settings(db, {"provider": "omniroute", "model": "free-stack"})
        await ai_settings.set_api_key(db, KEY)  # stored for the active provider
        assert await ai_settings.api_key(db, "openai") is None
        await db.commit()
    fake.answers = [
        httpx.Response(400, json={"error": {"message": "response_format json_schema is not supported"}}),
        httpx.Response(
            200,
            json={
                "model": "gemini/gemini-3.8-flash",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "Here you go:\n```json\n" + json.dumps(GOOD) + "\n```"},
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 400},
            },
        ),
    ]
    jid = await job_for(pid)
    assert (await run().run(jid)).state == "done"
    first, second = fake.requests
    assert first["response_format"]["type"] == "json_schema" and "max_tokens" in first
    assert "max_completion_tokens" not in first
    assert second["response_format"] == {"type": "json_object"}
    assert "JSON schema" in second["messages"][0]["content"]
    job = await load(AiJob, jid)
    assert job.outcome in ("generated", "flagged") and job.model == "gemini/gemini-3.8-flash"
    assert job.estimated_cost == 0


def test_parse_json_object_tolerates_wrapping() -> None:
    assert openai_client.parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert openai_client.parse_json_object('Sure! {"a": {"b": 2}} done') == {"a": {"b": 2}}
    with pytest.raises(openai_client.AiRefusal):
        openai_client.parse_json_object("no json here")


async def test_saving_a_key_switches_from_a_provider_without_one(
    client: AsyncClient, make_user: MakeUser
) -> None:
    await make_user()
    await login(client)
    r = await client.put("/api/v1/ai/credentials", json={"api_key": KEY, "provider": "omniroute"})
    assert r.status_code == 200 and r.json()["provider"] == "omniroute"
    s = (await client.get("/api/v1/ai/overview")).json()
    assert s["settings"]["provider"] == "omniroute" and s["settings"]["model"] == "free-stack"
    assert s["key"]["configured"] is True and s["key"]["label"] == "OmniRoute"


async def test_provider_cooldown_pauses_the_queue_until_reset(fake: FakeOpenAI) -> None:
    """OmniRoute 'credentials cooling down' (429 + reset_seconds): the job waits, no attempts are used up."""
    pid = await seed(key=None)
    async with get_sessionmaker()() as db:
        await ai_settings.save_settings(db, {"provider": "omniroute", "model": "free-stack"})
        await ai_settings.set_api_key(db, KEY)
        await db.commit()
    fake.answers = [
        httpx.Response(
            429,
            json={
                "error": {
                    "message": "All credentials for model gemini-3.8-flash are cooling down",
                    "code": "model_cooldown",
                    "reset_seconds": 7200,
                }
            },
        )
    ]
    jid = await job_for(pid)
    out = await run().run(jid)
    assert out.state == "waiting"  # stays queued in the database; nothing waits in Redis
    job = await load(AiJob, jid)
    assert job.status == "queued" and job.attempts == 0 and "quota" in (job.error_message or "")
    async with get_sessionmaker()() as db:
        assert ai_settings.cooldown_left(await ai_settings.get_settings(db)) > 7000
    sent = len(fake.requests)
    again = await run().run(jid)  # still cooling down: no request is sent
    assert again.state == "waiting" and len(fake.requests) == sent


async def test_remove_a_product_from_the_queue(client: AsyncClient, make_user: MakeUser) -> None:
    await make_user()
    await login(client)
    pid = await seed()
    jid = await job_for(pid)
    r = await client.post(f"/api/v1/ai/jobs/{jid}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert (await run().run(jid)).state == "stopped"  # the worker skips it
    assert (await client.post(f"/api/v1/ai/jobs/{jid}/cancel")).status_code == 409
    assert (await client.post(f"/api/v1/ai/jobs/{uuid.uuid4()}/cancel")).status_code == 404


async def test_bulk_remove_run_and_queue_again(
    client: AsyncClient, make_user: MakeUser, fake: FakeOpenAI
) -> None:
    await make_user()
    await login(client)
    pid = await seed()
    a, b = await job_for(pid), await job_for(pid, "regenerate")
    r = await client.post("/api/v1/ai/jobs/bulk", json={"job_ids": [str(a), str(b)], "action": "remove"})
    assert r.status_code == 200 and r.json()["done"] == 2
    assert (await load(AiJob, a)).status == "cancelled"
    # Queue again: one new job for the product (not one per old job).
    r = await client.post("/api/v1/ai/jobs/bulk", json={"job_ids": [str(a), str(b)], "action": "queue"})
    assert r.json()["done"] == 1
    async with get_sessionmaker()() as db:
        queued = list((await db.execute(select(AiJob).where(AiJob.status == "queued"))).scalars())
    assert len(queued) == 1 and queued[0].task == "regenerate"
    r = await client.post("/api/v1/ai/jobs/bulk", json={"job_ids": [str(queued[0].id)], "action": "run"})
    assert r.json()["done"] == 1
    assert (
        await client.post("/api/v1/ai/jobs/bulk", json={"job_ids": [str(a)], "action": "nope"})
    ).status_code == 422


def test_gemini_provider_and_out_of_credit_error() -> None:
    """Google AI Studio is an OpenAI-compatible provider; its 402 (credits used up) is a quota error."""
    assert ai_settings.base_url_of({"provider": "gemini"}).endswith("/v1beta/openai")
    body = [
        {
            "error": {
                "code": 402,
                "message": "Your prepayment credits are depleted.",
                "status": "RESOURCE_EXHAUSTED",
            }
        }
    ]
    msg, code = openai_client._error_message(httpx.Response(402, json=body))
    assert msg == "Your prepayment credits are depleted." and code == 402

    async def go() -> None:
        client = openai_client.OpenAIClient(
            "AQ.test-key-0000000000000000",
            base_url=ai_settings.PROVIDERS["gemini"]["base_url"],
            label="Google AI Studio (Gemini)",
            transport=httpx.MockTransport(lambda req: httpx.Response(402, json=body)),
        )
        try:
            with pytest.raises(openai_client.AiQuotaError, match="no remaining quota"):
                await client._post("/chat/completions", {"model": "gemini-2.5-flash"})
        finally:
            await client.aclose()

    import asyncio

    asyncio.run(go())


def test_list_models_filters_and_sorts() -> None:
    """The model picker shows text models only, newest first, without Gemini's "models/" prefix."""
    data = {
        "object": "list",
        "data": [
            {"id": f"models/{m}"}
            for m in (
                "gemini-2.5-flash",
                "gemini-3.8-flash",
                "gemini-3.8-flash-tts",
                "gemini-3.1-pro-preview",
                "gemini-3-pro-image",
                "gemini-flash-latest",
                "text-embedding-004",
            )
        ],
    }

    async def go() -> list[str]:
        client = openai_client.OpenAIClient(
            "AQ.test-key-0000000000000000",
            base_url=ai_settings.PROVIDERS["gemini"]["base_url"],
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=data)),
        )
        try:
            return await client.list_models()
        finally:
            await client.aclose()

    import asyncio

    assert asyncio.run(go()) == [
        "gemini-3.8-flash",
        "gemini-2.5-flash",
        "gemini-3.1-pro-preview",
        "gemini-flash-latest",
    ]


async def test_resume_and_provider_switch_clear_quota_wait(
    client: AsyncClient, make_user: MakeUser, fake: FakeOpenAI, queued: list[uuid.UUID]
) -> None:
    """A quota wait from OmniRoute must not hold the queue after Resume or a switch to another provider."""
    await make_user()
    await login(client)
    pid = await seed()
    jid = await job_for(pid)
    wait = {"paused": True, "cooldown_until": "2999-01-01T00:00:00+00:00", "cooldown_reason": "OmniRoute 429"}
    async with get_sessionmaker()() as db:
        await ai_settings.save_settings(db, wait)
        await db.execute(update(AiJob).where(AiJob.id == jid).values(status="paused"))
        await db.commit()
    r = await client.post("/api/v1/ai/resume")
    assert r.status_code == 200 and r.json()["requeued"] >= 1 and jid in queued
    async with get_sessionmaker()() as db:
        s = await ai_settings.get_settings(db)
    assert ai_settings.cooldown_left(s) == 0 and (await load(AiJob, jid)).status == "queued"

    async with get_sessionmaker()() as db:
        await ai_settings.save_settings(db, {"cooldown_until": "2999-01-01T00:00:00+00:00"})
        await db.commit()
    r = await client.put("/api/v1/ai/settings", json={"provider": "gemini"})
    assert r.status_code == 200 and r.json()["model"] == "gemini-3.8-flash"
    async with get_sessionmaker()() as db:
        assert ai_settings.cooldown_left(await ai_settings.get_settings(db)) == 0


async def test_worker_start_recovers_cut_off_jobs(queued: list[uuid.UUID]) -> None:
    """Jobs left "running" by a restart (a deploy) go straight back to the queue when the worker starts."""
    from app.workers import celery_app as worker

    pid = await seed()
    jid = await job_for(pid)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(AiJob).where(AiJob.id == jid).values(status="running", started_at=datetime.now(UTC))
        )
        await db.commit()
    import asyncio

    assert await asyncio.to_thread(worker.recover_ai_jobs) == 1
    assert (await load(AiJob, jid)).status == "queued" and jid in queued
