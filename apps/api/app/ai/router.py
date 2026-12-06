"""AI Studio API: settings, OpenAI key, prompt versions, generation control, job log and costs."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, func, insert, literal, select, update

from app.ai import listings as listing_mod
from app.ai import queue as ai_queue
from app.ai import settings as ai_settings
from app.ai.edit import ContentEditIn, ListingEditIn, apply_text, merged_sections
from app.ai.openai_client import AiError, OpenAIClient
from app.core.deps import DB, CurrentUser, require
from app.core.errors import AppError
from app.db.models import (
    AiJob,
    AiPrompt,
    ListingContent,
    Product,
    ProductContent,
    StorefrontProductMapping,
    SyncLog,
    User,
)
from app.db.models.jobs import ACTIVE_JOB_STATUSES
from app.modules.audit.service import record

router = APIRouter(prefix="/ai", tags=["ai"])


def _now() -> datetime:
    return datetime.now(UTC)


class AiSettingsIn(BaseModel):
    provider: Literal["openai", "omniroute", "gemini"] | None = None
    base_url: str | None = Field(default=None, max_length=300, pattern=r"^(https://\S+)?$")
    json_mode: Literal["auto", "schema", "json_object"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=80)
    temperature: float | None = Field(default=None, ge=0, le=2)
    send_temperature: bool | None = None
    max_output_tokens: int | None = Field(default=None, ge=200, le=16000)
    batch_size: int | None = Field(default=None, ge=1, le=5000)
    concurrency: int | None = Field(default=None, ge=1, le=20)
    max_retries: int | None = Field(default=None, ge=1, le=10)
    language: str | None = Field(default=None, min_length=2, max_length=40)
    locale: str | None = Field(default=None, min_length=2, max_length=10)
    brand_voice: str | None = Field(default=None, max_length=2000)
    seo_requirements: str | None = Field(default=None, max_length=2000)
    pricing: dict[str, dict[str, float]] | None = None


class KeyIn(BaseModel):
    api_key: str = Field(min_length=20, max_length=500)
    provider: Literal["openai", "omniroute", "gemini"] | None = None


class CredentialOut(BaseModel):
    provider: str
    label: str
    configured: bool
    status: str
    last_checked_at: datetime | None
    last_error: str | None


class PromptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    version: int
    system_prompt: str
    user_template: str
    is_active: bool
    notes: str | None
    created_at: datetime


class PromptIn(BaseModel):
    system_prompt: str = Field(min_length=50, max_length=50000)
    user_template: str = Field(min_length=20, max_length=50000)
    notes: str | None = Field(default=None, max_length=500)


class GenerateIn(BaseModel):
    scope: Literal["eligible", "selected"] = "eligible"
    product_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)
    limit: int | None = Field(default=None, ge=1, le=5000)
    regenerate: bool = False


class GenerateOut(BaseModel):
    queued: int
    skipped: int


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    product_id: uuid.UUID | None
    product_title: str | None = None
    task: str
    status: str
    outcome: str | None
    attempts: int
    model: str | None
    prompt_version: str | None
    token_usage: dict[str, Any]
    estimated_cost: Decimal
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class Overview(BaseModel):
    paused: bool
    key: CredentialOut
    settings: dict[str, Any]
    prompt_version: int
    jobs: dict[str, int]
    eligible_products: int
    awaiting_review: int


class CostRow(BaseModel):
    model: str | None
    jobs: int
    products: int
    input_tokens: int
    output_tokens: int
    cost: Decimal


class Costs(BaseModel):
    days: int
    rows: list[CostRow]
    total_cost: Decimal
    products: int
    cost_per_product: Decimal
    failed_requests: int


def _eligible() -> Select[tuple[uuid.UUID]]:
    """Products with no current AI content, not archived/merged and without an active AI job."""
    has_content = (
        select(ProductContent.id)
        .where(ProductContent.product_id == Product.id, ProductContent.is_current.is_(True))
        .exists()
    )
    active_job = (
        select(AiJob.id).where(AiJob.product_id == Product.id, AiJob.status.in_(ACTIVE_JOB_STATUSES)).exists()
    )
    return select(Product.id).where(
        Product.product_status.notin_(("archived", "merged")), ~has_content, ~active_job
    )


async def _credential_out(db: DB, provider: str | None = None) -> CredentialOut:
    provider = provider or await ai_settings.active_provider(db)
    row = await ai_settings.credential(db, provider)
    return CredentialOut(
        provider=provider,
        label=ai_settings.PROVIDERS[provider]["label"],
        configured=bool(row and row.credentials_enc),
        status=row.status if row else "not_configured",
        last_checked_at=row.last_checked_at if row else None,
        last_error=row.last_error if row else None,
    )


@router.get("/overview", response_model=Overview)
async def overview(db: DB, _: User = require("catalogue:read")) -> Overview:
    s = await ai_settings.get_settings(db)
    prompt = await ai_settings.active_prompt(db)
    await db.commit()
    counts = dict(
        (await db.execute(select(AiJob.status, func.count()).group_by(AiJob.status))).tuples().all()
    )
    eligible = int(await db.scalar(select(func.count()).select_from(_eligible().subquery())) or 0)
    awaiting = int(
        await db.scalar(
            select(func.count())
            .select_from(ProductContent)
            .where(ProductContent.is_current.is_(True), ProductContent.content_status == "pending_review")
        )
        or 0
    )
    public = {k: v for k, v in s.items() if k != "paused"}
    return Overview(
        paused=bool(s["paused"]),
        key=await _credential_out(db),
        settings=public,
        prompt_version=prompt.version,
        jobs={k: int(v) for k, v in counts.items()},
        eligible_products=eligible,
        awaiting_review=awaiting,
    )


@router.put("/settings", response_model=dict[str, Any])
async def put_settings(
    body: AiSettingsIn, request: Request, db: DB, actor: User = require("ai:manage")
) -> dict:  # type: ignore[type-arg]
    changes = body.model_dump(exclude_none=True)
    before = await ai_settings.get_settings(db)
    if "provider" in changes and changes["provider"] != ai_settings.provider_of(before):
        # Switching provider: use its standard address and default model unless they were given too.
        changes.setdefault("model", ai_settings.PROVIDERS[changes["provider"]]["model"])
        changes.setdefault("base_url", "")
        # A quota wait belongs to the old provider: the new one starts right away.
        changes.update(cooldown_until=None, cooldown_reason=None)
    s = await ai_settings.save_settings(db, changes, actor.id)
    await record(db, "ai.settings", actor=actor, summary="Changed AI settings", data=changes, request=request)
    await db.commit()
    if "cooldown_until" in changes and not s.get("paused"):
        await _restart_queue(db)
    return {k: v for k, v in s.items() if k != "paused"}


async def _restart_queue(db: DB) -> int:
    """Send every queued job back to the workers (after a provider switch or resume)."""
    await db.execute(
        update(AiJob)
        .where(AiJob.status == "queued", AiJob.error_message.like("Waiting for the AI provider%"))
        .values(error_message=None)
    )
    queued = list((await db.execute(select(AiJob.id).where(AiJob.status == "queued"))).scalars())
    await db.commit()
    ai_queue.enqueue(queued)
    return len(queued)


Provider = Literal["openai", "omniroute", "gemini"]


@router.get("/credentials", response_model=CredentialOut)
async def get_credentials(
    db: DB, provider: Provider | None = None, _: User = require("ai:manage")
) -> CredentialOut:
    return await _credential_out(db, provider)


@router.put("/credentials", response_model=CredentialOut)
async def put_credentials(
    body: KeyIn, request: Request, db: DB, actor: User = require("credentials:manage")
) -> CredentialOut:
    active = await ai_settings.active_provider(db)
    provider = body.provider or active
    await ai_settings.set_api_key(db, body.api_key, provider)
    if provider != active and not await ai_settings.api_key(db, active):
        # The provider in use has no key: start using the one that was just added.
        switch: dict[str, object] = {
            "provider": provider,
            "model": ai_settings.PROVIDERS[provider]["model"],
            "base_url": "",
            "cooldown_until": None,
            "cooldown_reason": None,
        }
        if provider == "gemini":  # Gemini's thinking counts toward the output limit
            current = await ai_settings.get_settings(db)
            switch["max_output_tokens"] = max(int(current.get("max_output_tokens") or 0), 8000)
        await ai_settings.save_settings(db, switch, actor.id)
    label = ai_settings.PROVIDERS[provider]["label"]
    await record(
        db,
        "credentials.updated",
        actor=actor,
        entity_type="integration",
        entity_id=provider,
        summary=f"Replaced the {label} API key",
        request=request,
    )
    await db.commit()
    return await _credential_out(db, provider)


@router.get("/models", response_model=dict[str, Any])
async def list_models(
    db: DB, provider: Provider | None = None, _: User = require("ai:manage")
) -> dict[str, Any]:
    """The text models the stored key for this provider can use, for the model picker in AI Studio."""
    from app.ai import runner

    s = await ai_settings.get_settings(db)
    name: str = provider or ai_settings.provider_of(s)
    label = ai_settings.PROVIDERS[name]["label"]
    key = await ai_settings.api_key(db, name)
    if not key:
        return {"provider": name, "models": [], "message": f"Add the {label} API key to see its models."}
    base = (
        ai_settings.base_url_of(s)
        if name == ai_settings.provider_of(s)
        else ai_settings.PROVIDERS[name]["base_url"]
    )
    try:
        client = OpenAIClient(
            key, base_url=base, label=label, transport=runner.transport_override, max_attempts=2
        )
        try:
            models = await client.list_models()
        finally:
            await client.aclose()
    except AiError as exc:
        return {"provider": name, "models": [], "message": str(exc)}
    return {
        "provider": name,
        "models": models,
        "recommended": ai_settings.PROVIDERS[name]["model"],
        "message": None,
    }


@router.post("/credentials/test", response_model=dict[str, Any])
async def test_credentials(
    db: DB, provider: Provider | None = None, _: User = require("ai:manage")
) -> dict[str, Any]:
    from app.ai import runner

    s = await ai_settings.get_settings(db)
    provider = provider or ai_settings.provider_of(s)
    label = ai_settings.PROVIDERS[provider]["label"]
    key = await ai_settings.api_key(db, provider)
    row = await ai_settings.credential(db, provider)
    if not key or row is None:
        raise AppError(409, "not_configured", f"No {label} API key is stored.")
    base = (
        ai_settings.base_url_of(s)
        if provider == ai_settings.provider_of(s)
        else ai_settings.PROVIDERS[provider]["base_url"]
    )
    ok, message = False, ""
    try:
        client = OpenAIClient(
            key, base_url=base, label=label, transport=runner.transport_override, max_attempts=2
        )
        try:
            n = await client.check()
        finally:
            await client.aclose()
        ok, message = True, f"Connected to {label} ({n} models available)."
    except AiError as exc:
        message = str(exc)
    row.status = "connected" if ok else "failed"
    row.last_checked_at = _now()
    row.last_error = None if ok else message[:2000]
    await db.commit()
    return {"ok": ok, "message": message}


@router.get("/prompts", response_model=list[PromptOut])
async def prompts(db: DB, _: User = require("ai:manage")) -> list[AiPrompt]:
    await ai_settings.active_prompt(db)
    await db.commit()
    q = select(AiPrompt).where(AiPrompt.name == "content").order_by(AiPrompt.version.desc()).limit(50)
    return list((await db.execute(q)).scalars())


@router.post("/prompts", response_model=PromptOut, status_code=201)
async def new_prompt(
    body: PromptIn, request: Request, db: DB, actor: User = require("ai:manage")
) -> AiPrompt:
    row = await ai_settings.new_prompt_version(
        db, body.system_prompt, body.user_template, body.notes, actor.id
    )
    await record(db, "ai.prompt", actor=actor, summary=f"Saved prompt version {row.version}", request=request)
    await db.commit()
    return row


class FieldPromptOut(BaseModel):
    key: str
    label: str
    where: str
    prompt: str
    default: str
    customised: bool


FIELD_PROMPT_MAX = 50000


class FieldPromptsIn(BaseModel):
    # key -> prompt; an empty prompt goes back to the default.
    prompts: dict[str, str] = Field(default_factory=dict)


@router.get("/field-prompts", response_model=list[FieldPromptOut])
async def field_prompts(db: DB, _: User = require("ai:manage")) -> list[FieldPromptOut]:
    s = await ai_settings.get_settings(db)
    saved = s.get("field_prompts") or {}
    current = ai_settings.field_prompts(s)
    return [
        FieldPromptOut(
            key=f["key"],
            label=f["label"],
            where=f["where"],
            prompt=current[f["key"]],
            default=f["default"],
            customised=bool(str(saved.get(f["key"]) or "").strip()),
        )
        for f in ai_settings.FIELD_PROMPTS
    ]


@router.put("/field-prompts", response_model=list[FieldPromptOut])
async def put_field_prompts(
    body: FieldPromptsIn, request: Request, db: DB, actor: User = require("ai:manage")
) -> list[FieldPromptOut]:
    unknown = set(body.prompts) - set(ai_settings.FIELD_KEYS)
    if unknown:
        raise AppError(422, "unknown_field", f"Unknown fields: {', '.join(sorted(unknown))}")
    defaults = {f["key"]: f["default"] for f in ai_settings.FIELD_PROMPTS}
    saved: dict[str, str] = {}
    too_long = sorted(k for k, t in body.prompts.items() if len((t or "").strip()) > FIELD_PROMPT_MAX)
    if too_long:
        raise AppError(
            422,
            "prompt_too_long",
            f"Field prompts can be up to {FIELD_PROMPT_MAX:,} characters. Too long: {', '.join(too_long)}",
        )
    for key, text in body.prompts.items():
        text = (text or "").strip()
        if text and text != defaults[key]:
            saved[key] = text
    await ai_settings.save_settings(db, {"field_prompts": saved}, actor.id)
    await record(
        db,
        "ai.field_prompts",
        actor=actor,
        summary=f"Saved field prompts ({len(saved)} customised)",
        data={"customised": sorted(saved)},
        request=request,
    )
    await db.commit()
    return await field_prompts(db, actor)


@router.post("/generate", response_model=GenerateOut)
async def generate(
    body: GenerateIn, request: Request, db: DB, actor: CurrentUser, _: User = require("content:write")
) -> GenerateOut:
    s = await ai_settings.get_settings(db)
    if not await ai_settings.api_key(db):
        raise AppError(
            409, "not_configured", "Add the AI provider's API key under Settings → API credentials first."
        )
    limit = body.limit or int(s["batch_size"])
    if body.scope == "eligible":
        ids_q = _eligible().order_by(Product.updated_at.desc()).limit(limit)
    else:
        if not body.product_ids:
            raise AppError(422, "validation_error", "Select at least one product.")
        active_job = (
            select(AiJob.id)
            .where(AiJob.product_id == Product.id, AiJob.status.in_(ACTIVE_JOB_STATUSES))
            .exists()
        )
        ids_q = select(Product.id).where(
            Product.id.in_(body.product_ids),
            Product.product_status.notin_(("archived", "merged")),
            ~active_job,
        )
        if not body.regenerate:
            has_content = (
                select(ProductContent.id)
                .where(
                    ProductContent.product_id == Product.id,
                    ProductContent.is_current.is_(True),
                    ProductContent.content_status.in_(("draft", "pending_review", "approved")),
                )
                .exists()
            )
            ids_q = ids_q.where(~has_content)
    task = "regenerate" if body.regenerate else "content"
    res = await db.execute(
        insert(AiJob)
        .from_select(
            ["product_id", "task", "status", "created_by"],
            select(ids_q.subquery().c.id, literal(task), literal("queued"), literal(actor.id)),
        )
        .returning(AiJob.id)
    )
    job_ids = list(res.scalars())
    requested = len(body.product_ids) if body.scope == "selected" else len(job_ids)
    await record(
        db,
        "ai.generate",
        actor=actor,
        summary=f"Queued AI generation for {len(job_ids)} products",
        data={"scope": body.scope, "regenerate": body.regenerate},
        request=request,
    )
    await db.commit()
    ai_queue.enqueue(job_ids)
    return GenerateOut(queued=len(job_ids), skipped=max(0, requested - len(job_ids)))


@router.post("/pause", response_model=dict[str, Any])
async def pause(request: Request, db: DB, actor: User = require("content:write")) -> dict[str, Any]:
    await ai_settings.save_settings(db, {"paused": True}, actor.id)
    await record(db, "ai.paused", actor=actor, summary="Paused AI generation", request=request)
    await db.commit()
    return {"paused": True}


@router.post("/resume", response_model=dict[str, Any])
async def resume(request: Request, db: DB, actor: User = require("content:write")) -> dict[str, Any]:
    # Resume is also "try now": it clears a provider quota wait (the runner sets it again if still limited).
    await ai_settings.save_settings(
        db, {"paused": False, "cooldown_until": None, "cooldown_reason": None}, actor.id
    )
    await db.execute(
        update(AiJob)
        .where(AiJob.status == "paused", AiJob.error_message.is_distinct_from(HELD))  # held games stay held
        .values(status="queued")
    )
    await record(db, "ai.resumed", actor=actor, summary="Resumed AI generation", request=request)
    await db.commit()
    return {"paused": False, "requeued": await _restart_queue(db)}


@router.post("/jobs/retry-failed", response_model=GenerateOut)
async def retry_failed(request: Request, db: DB, actor: User = require("content:write")) -> GenerateOut:
    res = await db.execute(
        update(AiJob)
        .where(AiJob.status == "failed")
        .values(status="queued", error_message=None, attempts=0, completed_at=None)
        .returning(AiJob.id)
    )
    ids = list(res.scalars())
    await record(
        db, "ai.retry_failed", actor=actor, summary=f"Retried {len(ids)} failed AI jobs", request=request
    )
    await db.commit()
    ai_queue.enqueue(ids)
    return GenerateOut(queued=len(ids), skipped=0)


@router.get("/jobs", response_model=list[JobOut])
async def jobs(
    db: DB,
    status: str | None = Query(default=None, max_length=20),
    product_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _: User = require("catalogue:read"),
) -> list[JobOut]:
    q = select(AiJob, Product.canonical_title).outerjoin(Product, Product.id == AiJob.product_id)
    if status:
        q = q.where(AiJob.status == status)
    if product_id:
        q = q.where(AiJob.product_id == product_id)
    rows = await db.execute(q.order_by(AiJob.created_at.desc()).limit(limit))
    out = []
    for job, title in rows.tuples().all():
        j = JobOut.model_validate(job)
        j.product_title = title
        out.append(j)
    return out


HELD = "Paused for this game"


async def _job_out(db: DB, job: AiJob) -> JobOut:
    out = JobOut.model_validate(job)
    out.product_title = await db.scalar(select(Product.canonical_title).where(Product.id == job.product_id))
    return out


@router.post("/jobs/{job_id}/pause", response_model=JobOut)
async def pause_job(
    job_id: uuid.UUID, request: Request, db: DB, actor: User = require("content:write")
) -> JobOut:
    """Hold one game's AI writing. The rest of the queue keeps going; Resume puts it back."""
    job = await db.get(AiJob, job_id)
    if job is None:
        raise AppError(404, "not_found", "That AI job does not exist.")
    if job.status != "queued":
        raise AppError(409, "not_pausable", f"A {job.status} job cannot be paused.")
    job.status = "paused"
    job.error_message = HELD
    out = await _job_out(db, job)
    await record(
        db,
        "ai.job_paused",
        actor=actor,
        summary=f"Paused AI writing for {out.product_title or 'a product'}",
        data={"job_id": str(job.id)},
        request=request,
    )
    await db.commit()
    return out


@router.post("/jobs/{job_id}/resume", response_model=JobOut)
async def resume_job(
    job_id: uuid.UUID, request: Request, db: DB, actor: User = require("content:write")
) -> JobOut:
    job = await db.get(AiJob, job_id)
    if job is None:
        raise AppError(404, "not_found", "That AI job does not exist.")
    if job.status != "paused":
        raise AppError(409, "not_paused", "Only a paused job can be resumed.")
    job.status = "queued"
    job.error_message = None
    out = await _job_out(db, job)
    await record(
        db,
        "ai.job_resumed",
        actor=actor,
        summary=f"Resumed AI writing for {out.product_title or 'a product'}",
        data={"job_id": str(job.id)},
        request=request,
    )
    await db.commit()
    ai_queue.enqueue([job.id])
    return out


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
async def cancel_job(
    job_id: uuid.UUID, request: Request, db: DB, actor: User = require("content:write")
) -> JobOut:
    """Take one product out of the AI queue. A job that is being written right now cannot be removed."""
    job = await db.get(AiJob, job_id)
    if job is None:
        raise AppError(404, "not_found", "That AI job does not exist.")
    if job.status not in ("queued", "paused", "failed"):
        raise AppError(409, "not_cancellable", f"A {job.status} job cannot be removed from the queue.")
    job.status = "cancelled"
    job.completed_at = _now()
    job.error_message = "Removed from the queue"
    title = await db.scalar(select(Product.canonical_title).where(Product.id == job.product_id))
    await record(
        db,
        "ai.job_cancelled",
        actor=actor,
        summary=f"Removed {title or 'a product'} from the AI queue",
        data={"job_id": str(job.id)},
        request=request,
    )
    await db.commit()
    out = JobOut.model_validate(job)
    out.product_title = title
    return out


@router.get("/prompt-preview", response_model=dict[str, Any])
async def prompt_preview(product_id: uuid.UUID, db: DB, _: User = require("ai:manage")) -> dict[str, Any]:
    """Exactly what the AI receives for this product: system message, user message and answer schema."""
    from app.ai import content as content_mod
    from app.ai.runner import prompt_values

    product = await db.get(Product, product_id)
    if product is None:
        raise AppError(404, "not_found", "Product not found.")
    settings = await ai_settings.get_settings(db)
    facts, description, _images = await content_mod.gather(db, product)
    prompt = await ai_settings.active_prompt(db)
    values = await prompt_values(db, product, settings, facts, description)
    system, user, schema = ai_settings.build_messages(prompt, values, settings)
    return {
        "product": product.canonical_title,
        "prompt_version": prompt.version,
        "system": system,
        "user": user,
        "field_descriptions": {
            k: (
                v.get("description")
                or (v.get("items", {}).get("properties", {}).get("alt", {}).get("description"))
            )
            for k, v in schema["properties"].items()
        },
    }


class BulkJobsIn(BaseModel):
    job_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["remove", "run", "queue"]


@router.post("/jobs/bulk", response_model=dict[str, Any])
async def bulk_jobs(
    body: BulkJobsIn, request: Request, db: DB, actor: User = require("content:write")
) -> dict[str, Any]:
    """Several jobs at once: remove them from the queue, run them now, or queue their products again."""
    jobs = list((await db.execute(select(AiJob).where(AiJob.id.in_(body.job_ids)))).scalars())
    done: list[uuid.UUID] = []
    skipped = 0
    if body.action == "remove":
        for j in jobs:
            if j.status in ("queued", "paused", "failed"):
                j.status, j.completed_at, j.error_message = "cancelled", _now(), "Removed from the queue"
                done.append(j.id)
            else:
                skipped += 1
    elif body.action == "run":
        for j in jobs:
            if j.status in ("queued", "paused"):
                j.status = "queued"
                done.append(j.id)
            else:
                skipped += 1
    else:  # queue again: a new job for each product that has no job waiting or running
        products = {j.product_id for j in jobs if j.product_id and j.status not in ACTIVE_JOB_STATUSES}
        busy = (
            set(
                (
                    await db.execute(
                        select(AiJob.product_id).where(
                            AiJob.product_id.in_(products), AiJob.status.in_(ACTIVE_JOB_STATUSES)
                        )
                    )
                ).scalars()
            )
            if products
            else set()
        )
        for pid in products - busy:
            job = AiJob(product_id=pid, task="regenerate", status="queued", created_by=actor.id)
            db.add(job)
            await db.flush()
            done.append(job.id)
        skipped = len(jobs) - len(done)
    await record(
        db,
        f"ai.jobs_{body.action}",
        actor=actor,
        summary=f"{body.action.capitalize()}: {len(done)} AI jobs",
        data={"count": len(done)},
        request=request,
    )
    await db.commit()
    if body.action == "run" and done:
        # Picked by hand: run now even while the queue is paused or waiting for the provider's quota.
        ai_queue.enqueue(done, force=True)
    elif body.action == "queue" and done:
        ai_queue.enqueue(done)
    return {"ok": True, "done": len(done), "skipped": skipped}


@router.get("/costs", response_model=Costs)
async def costs(
    db: DB, days: int = Query(default=30, ge=1, le=365), _: User = require("catalogue:read")
) -> Costs:
    since = _now() - timedelta(days=days)
    inp = func.coalesce(AiJob.token_usage["input"].as_integer(), 0)
    out = func.coalesce(AiJob.token_usage["output"].as_integer(), 0)
    rows = await db.execute(
        select(
            AiJob.model,
            func.count(),
            func.count(func.distinct(AiJob.product_id)),
            func.sum(inp),
            func.sum(out),
            func.sum(AiJob.estimated_cost),
        )
        .where(AiJob.created_at >= since, AiJob.model.is_not(None))
        .group_by(AiJob.model)
    )
    data = [
        CostRow(
            model=m,
            jobs=int(n),
            products=int(p),
            input_tokens=int(i or 0),
            output_tokens=int(o or 0),
            cost=Decimal(c or 0),
        )
        for m, n, p, i, o, c in rows.tuples().all()
    ]
    products = int(
        await db.scalar(
            select(func.count(func.distinct(AiJob.product_id))).where(
                AiJob.created_at >= since, AiJob.model.is_not(None)
            )
        )
        or 0
    )
    failed = int(
        await db.scalar(
            select(func.count()).select_from(AiJob).where(AiJob.created_at >= since, AiJob.status == "failed")
        )
        or 0
    )
    total = sum((r.cost for r in data), Decimal("0"))
    return Costs(
        days=days,
        rows=data,
        total_cost=total,
        products=products,
        cost_per_product=(total / products).quantize(Decimal("0.000001")) if products else Decimal("0"),
        failed_requests=failed,
    )


# ------------------------------------------------------------------ content per store listing


class ListingOut(BaseModel):
    listing: str
    title: str
    label: str
    variants: int
    job_status: str | None = None
    job_error: str | None = None
    # The listing's page on the store, once it has been published there; live = the page is public right now.
    url: str | None = None
    live: bool = False
    content: dict[str, Any] | None = None


class ListingsIn(BaseModel):
    # Listing keys ("" is the main listing); empty list or omitted: every listing.
    listings: list[str] | None = Field(default=None, max_length=500)
    # Only listings that have no content yet.
    missing_only: bool = False


async def _product(db: DB, product_id: uuid.UUID) -> Product:
    product = await db.get(Product, product_id)
    if product is None:
        raise AppError(404, "not_found", "Product not found")
    return product


@router.get("/products/{product_id}/listings", response_model=list[ListingOut])
async def product_listings(product_id: uuid.UUID, db: DB, _: CurrentUser) -> list[ListingOut]:
    product = await _product(db, product_id)
    locale = str((await ai_settings.get_settings(db)).get("locale") or "en")
    contents = {
        c.listing: c
        for c in (
            await db.execute(
                select(ListingContent).where(
                    ListingContent.product_id == product.id, ListingContent.locale == locale
                )
            )
        ).scalars()
    }
    jobs: dict[str, AiJob] = {}
    for j in (
        await db.execute(
            select(AiJob)
            .where(AiJob.product_id == product.id, AiJob.listing.is_not(None))
            .order_by(AiJob.created_at)
        )
    ).scalars():
        jobs[str(j.listing)] = j
    mapped = {
        m.listing: m
        for m in (
            await db.execute(
                select(StorefrontProductMapping).where(StorefrontProductMapping.product_id == product.id)
            )
        ).scalars()
    }
    # The store's address of each listing is in the answer to its latest successful publish.
    links: dict[str, tuple[str, str | None]] = {}
    for log in (
        await db.execute(
            select(SyncLog)
            .where(
                SyncLog.product_id == product.id,
                SyncLog.status == "success",
                SyncLog.operation.in_(("create", "update")),
            )
            .order_by(SyncLog.created_at.desc())
            .limit(300)
        )
    ).scalars():
        r = log.response or {}
        key = "" if r.get("listing") in (None, "main") else str(r["listing"])
        if r.get("permalink") and key not in links:
            links[key] = (str(r["permalink"]), r.get("status"))
    out = []
    for key, group, title, ids in await listing_mod.listing_specs(db, product):
        c = contents.get(key)
        job = jobs.get(key)
        m = mapped.get(key)
        url, wp_status = links.get(key, (None, None))
        live = bool(m and m.sync_status == "synced" and url and wp_status in (None, "publish"))
        out.append(
            ListingOut(
                listing=key,
                title=title,
                label=str(group),
                variants=len(ids),
                job_status=job.status if job else None,
                job_error=job.error_message if job and job.status in ("failed", "queued", "paused") else None,
                url=url if m else None,
                live=live,
                content=None
                if c is None
                else {
                    "title": c.title,
                    "short_description": c.short_description,
                    "long_description": c.long_description,
                    "meta_title": c.meta_title,
                    "meta_description": c.meta_description,
                    "focus_keyword": c.focus_keyword,
                    "sections": c.sections,
                    "tags": c.tags,
                    "image_alt_text": c.image_alt_text,
                    "review_flags": c.review_flags,
                    "content_status": c.content_status,
                    "model": c.model,
                    "generated_at": c.generated_at.isoformat() if c.generated_at else None,
                },
            )
        )
    return out


@router.post("/products/{product_id}/listings/generate", response_model=dict[str, Any])
async def generate_listings(
    product_id: uuid.UUID, body: ListingsIn, request: Request, db: DB, actor: User = require("content:write")
) -> dict[str, Any]:
    product = await _product(db, product_id)
    if not await ai_settings.api_key(db):
        raise AppError(409, "not_configured", "No AI API key is stored (Settings > API credentials).")
    locale = str((await ai_settings.get_settings(db)).get("locale") or "en")
    specs = await listing_mod.listing_specs(db, product)
    wanted = set(body.listings) if body.listings else None
    have = {
        c
        for c in (
            await db.execute(
                select(ListingContent.listing).where(
                    ListingContent.product_id == product.id, ListingContent.locale == locale
                )
            )
        ).scalars()
    }
    busy = {
        str(x)
        for x in (
            await db.execute(
                select(AiJob.listing).where(
                    AiJob.product_id == product.id,
                    AiJob.listing.is_not(None),
                    AiJob.status.in_(ACTIVE_JOB_STATUSES),
                )
            )
        ).scalars()
    }
    jobs = []
    for key, _group, _title, _ids in specs:
        if (wanted is not None and key not in wanted) or key in busy or (body.missing_only and key in have):
            continue
        job = AiJob(
            product_id=product.id, task="regenerate", listing=key, status="queued", created_by=actor.id
        )
        db.add(job)
        jobs.append(job)
    await db.flush()
    ids = [j.id for j in jobs]
    await record(
        db,
        "ai.listings",
        actor=actor,
        entity_type="product",
        entity_id=str(product.id),
        summary=f"Queued AI content for {len(ids)} listings",
        request=request,
    )
    await db.commit()
    ai_queue.enqueue(ids)
    return {"queued": len(ids), "listings": len(specs)}


@router.post("/products/{product_id}/listings/approve", response_model=dict[str, Any])
async def approve_listings(
    product_id: uuid.UUID,
    body: ListingsIn,
    request: Request,
    db: DB,
    actor: User = require("publishing:approve"),
) -> dict[str, Any]:
    product = await _product(db, product_id)
    stmt = update(ListingContent).where(
        ListingContent.product_id == product.id, ListingContent.content_status != "approved"
    )
    if body.listings:
        stmt = stmt.where(ListingContent.listing.in_(body.listings))
    res = await db.execute(stmt.values(content_status="approved").returning(ListingContent.id))
    n = len(list(res.scalars()))
    await record(
        db,
        "ai.listings_approved",
        actor=actor,
        entity_type="product",
        entity_id=str(product.id),
        summary=f"Approved AI content of {n} listings",
        request=request,
    )
    await db.commit()
    return {"approved": n}


# ------------------------------------------------------------------ editing AI content by hand


def _status_for(actor: User) -> str:
    """Edited text goes live with the next publish if the editor may approve it, else it awaits review."""
    from app.core.rbac import permissions_for

    return "approved" if "publishing:approve" in permissions_for(actor.role.key) else "pending_review"


@router.put("/products/{product_id}/content", response_model=dict[str, Any])
async def edit_product_content(
    product_id: uuid.UUID,
    body: ContentEditIn,
    request: Request,
    db: DB,
    actor: User = require("content:write"),
) -> dict[str, Any]:
    """Save a hand-edited version of the product-wide text. Publishing sends it to the store."""
    product = await _product(db, product_id)
    locale = str((await ai_settings.get_settings(db)).get("locale") or "en")
    cur = (
        await db.execute(
            select(ProductContent).where(
                ProductContent.product_id == product.id,
                ProductContent.locale == locale,
                ProductContent.is_current.is_(True),
            )
        )
    ).scalar_one_or_none()
    if cur is None:
        raise AppError(404, "no_content", "There is no AI text to edit yet. Generate it first.")
    status = _status_for(actor)
    new = ProductContent(
        product_id=product.id,
        locale=locale,
        version=cur.version + 1,
        is_current=True,
        origin="manual",
        title=cur.title,
        short_description=cur.short_description,
        long_description=cur.long_description,
        meta_title=cur.meta_title,
        meta_description=cur.meta_description,
        image_alt_text=cur.image_alt_text,
        tags=cur.tags,
        content_status=status,
        model=None,
        prompt_version=None,
        generated_at=_now(),
        created_by=actor.id,
        suggested_category=cur.suggested_category,
        structured_info=cur.structured_info,
        review_flags=[],
        source_hash=cur.source_hash,
        focus_keyword=cur.focus_keyword,
        sections=merged_sections(cur.sections, body.sections),
    )
    warnings = apply_text(new, body)
    cur.is_current = False
    await db.flush()  # the old version stops being current before the new one is inserted
    db.add(new)
    await record(
        db,
        "ai.content_edited",
        actor=actor,
        entity_type="product",
        entity_id=str(product.id),
        summary=f"Edited the product text of {product.canonical_title} (version {new.version})",
        request=request,
    )
    await db.commit()
    return {"version": new.version, "status": status, "warnings": warnings, "id": str(new.id)}


@router.put("/products/{product_id}/listings/content", response_model=dict[str, Any])
async def edit_listing_content(
    product_id: uuid.UUID,
    body: ListingEditIn,
    request: Request,
    db: DB,
    actor: User = require("content:write"),
) -> dict[str, Any]:
    """Save hand-edited text of one store listing. The listing takes it again on its next publish."""
    product = await _product(db, product_id)
    row = (
        await db.execute(
            select(ListingContent).where(
                ListingContent.product_id == product.id, ListingContent.listing == body.listing
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(404, "no_content", "This listing has no text to edit yet. Write it first.")
    status = _status_for(actor)
    edit = body.model_copy(update={"title": None})  # a listing's title follows the title formula
    warnings = apply_text(row, edit)
    row.sections = merged_sections(row.sections, body.sections)
    row.content_status = status
    row.review_flags = []
    # The store's copy of this listing's text is out of date: the next publish replaces it.
    await db.execute(
        update(StorefrontProductMapping)
        .where(
            StorefrontProductMapping.product_id == product.id,
            StorefrontProductMapping.listing == body.listing,
        )
        .values(pushed_content_id=None)
    )
    await record(
        db,
        "ai.listing_edited",
        actor=actor,
        entity_type="product",
        entity_id=str(product.id),
        summary=f"Edited the text of listing {body.listing or 'main'} of {product.canonical_title}",
        request=request,
    )
    await db.commit()
    return {"status": status, "warnings": warnings}
