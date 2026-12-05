"""Process one AI job: gather facts, prompt OpenAI, check the answer, save a new content version.

Original supplier data is only read. Generated text goes into product_content as a new version with status
"pending_review", so it always passes through the approval queue.
"""

import json
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.ai import content as content_mod
from app.ai import listings as listing_mod
from app.ai import settings as ai_settings
from app.ai.openai_client import (
    AiAuthError,
    AiCooldown,
    AiError,
    AiQuotaError,
    AiRequestError,
    OpenAIClient,
)
from app.automation.service import get_settings as automation_settings
from app.automation.service import should_auto_approve
from app.catalogue.repositories import ContentRepository
from app.catalogue.services import CatalogueService
from app.core.config import get_settings
from app.core.logging import log
from app.db.models import AiJob, IntegrationCredential, Product, ProductCategory

SLOTS_KEY = "omgos:ai:slots"
# The answer carries the store page sections as well as the copy: room for all of it.
MIN_OUTPUT_TOKENS = 3500
SLOT_TTL = 600  # a crashed worker's slot frees itself after 10 minutes
# Tests point the client at an httpx.MockTransport; production leaves this None.
transport_override: httpx.AsyncBaseTransport | None = None


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class AiOutcome:
    state: str  # done | retry_later | waiting | paused | stopped | failed
    delay: float = 0.0


class AiRunner:
    def __init__(self, engine: AsyncEngine, redis_url: str | None = None) -> None:
        self.sm = async_sessionmaker(engine, expire_on_commit=False)
        self.redis_url = redis_url or get_settings().redis_url

    async def _take_slot(self, redis: Redis, job_id: str, limit: int) -> bool:
        t = time.time()
        await redis.zremrangebyscore(SLOTS_KEY, 0, t - SLOT_TTL)
        await redis.zadd(SLOTS_KEY, {job_id: t})
        rank = await redis.zrank(SLOTS_KEY, job_id)
        if rank is not None and rank < max(1, limit):
            return True
        await redis.zrem(SLOTS_KEY, job_id)
        return False

    async def run(self, job_id: uuid.UUID, force: bool = False) -> AiOutcome:
        redis = Redis.from_url(self.redis_url, decode_responses=True)
        try:
            async with self.sm() as db:
                job = await db.get(AiJob, job_id)
                if job is None or job.status not in ("queued", "running"):
                    return AiOutcome("stopped")
                if (
                    job.status == "running"
                    and job.started_at
                    and now() - job.started_at < timedelta(minutes=15)
                ):
                    return AiOutcome("stopped")  # another worker is writing it right now
                settings = await ai_settings.get_settings(db)
                if settings["paused"] and not force:
                    job.status = "paused"
                    await db.commit()
                    return AiOutcome("paused")
                if ai_settings.cooldown_left(settings) > 0 and not force:
                    # The provider's quota is used up: the job stays queued; the AI watchdog resumes it.
                    return AiOutcome("waiting")
                if not await self._take_slot(redis, str(job_id), int(settings["concurrency"])):
                    return AiOutcome("retry_later", delay=15)
                try:
                    return await self._process(db, job, settings)
                finally:
                    await redis.zrem(SLOTS_KEY, str(job_id))
        finally:
            await redis.aclose()

    async def _process(self, db: AsyncSession, job: AiJob, settings: dict) -> AiOutcome:  # type: ignore[type-arg]
        job.status = "running"
        job.attempts += 1
        job.started_at = now()  # this attempt: "another worker is writing it" is judged from it
        job.error_message = None  # an old note (quota wait, restart) no longer applies once it runs
        await db.commit()

        product = await db.get(Product, job.product_id) if job.product_id else None
        if product is None or product.product_status in ("merged", "archived"):
            return await self._complete(db, job, "skipped_no_data", "Product is missing, merged or archived")

        spec = None
        if job.listing is not None:
            spec = next(
                (s for s in await listing_mod.listing_specs(db, product) if s[0] == job.listing), None
            )
            if spec is None:
                return await self._complete(db, job, "skipped_no_data", "This listing no longer exists")
        facts, description, _ = await content_mod.gather(db, product, only=spec[3] if spec else None)
        if spec:
            facts["listing_title"] = spec[2]
        if not facts["supplier_titles"]:
            return await self._complete(db, job, "skipped_no_data", "No supplier data to write from")
        digest = content_mod.source_hash(facts, description)
        prompt = await ai_settings.active_prompt(db)
        # The field prompts (AI Studio > Prompts) are part of the version: editing one regenerates on the
        # next run.
        prompt_version = f"content-v{prompt.version}-f{ai_settings.field_prompts_digest(settings)}-p2"
        locale = str(settings.get("locale") or "en")
        current = None if spec else await ContentRepository(db).current(product.id, locale)
        if (
            job.task == "content"
            and current is not None
            and current.source_hash == digest
            and current.prompt_version == prompt_version
            and current.content_status != "rejected"
        ):
            return await self._complete(
                db, job, "skipped_unchanged", "Supplier facts unchanged since last generation"
            )

        key = await ai_settings.api_key(db)
        categories = await content_mod.category_names(db)
        values = await prompt_values(db, product, settings, facts, description)
        system, user, schema = ai_settings.build_messages(prompt, values, settings)
        if spec:
            user += listing_mod.instructions(spec[2], spec[1])
        model = str(settings["model"])
        temperature = float(settings["temperature"]) if settings.get("send_temperature", True) else None

        try:
            client = OpenAIClient(
                key or "",
                base_url=ai_settings.base_url_of(settings),
                label=ai_settings.provider_label(settings),
                json_mode=str(settings.get("json_mode") or "auto"),
                transport=transport_override,
                # A gateway in front of free models can hang until its proxy gives up (~100 s): fail fast.
                timeout=110.0 if ai_settings.provider_of(settings) == "omniroute" else 120.0,
                max_attempts=2 if ai_settings.provider_of(settings) == "omniroute" else 4,
            )
        except AiAuthError as exc:
            return await self._fail(db, job, str(exc))
        try:
            try:
                result = await client.structured(
                    model=model,
                    system=system,
                    user=user,
                    schema_name="omggamer_product_content",
                    schema=schema,
                    max_output_tokens=max(int(settings["max_output_tokens"]), MIN_OUTPUT_TOKENS),
                    temperature=temperature,
                )
            except AiRequestError as exc:
                if temperature is not None and "temperature" in str(exc).lower():
                    result = await client.structured(
                        model=model,
                        system=system,
                        user=user,
                        schema_name="omggamer_product_content",
                        schema=schema,
                        max_output_tokens=max(int(settings["max_output_tokens"]), MIN_OUTPUT_TOKENS),
                        temperature=None,
                    )
                else:
                    raise
        except AiCooldown as exc:
            return await self._cooldown(db, job, exc)
        except (AiAuthError, AiQuotaError) as exc:
            await self._mark_credential(db, str(exc))
            return await self._fail(db, job, str(exc))
        except AiRequestError as exc:
            return await self._fail(db, job, str(exc))
        except AiError as exc:
            if exc.temporary and ai_settings.provider_of(settings) == "omniroute":
                # Free models that stop answering (quota spent, every fallback busy) would block each job for
                # minutes: wait 10 minutes for the whole queue instead.
                return await self._cooldown(db, job, AiCooldown(f"OmniRoute did not answer: {exc}", 600))
            return await self._retry(db, job, settings, str(exc))
        finally:
            await client.aclose()

        job.model = result.model
        job.prompt_version = prompt_version
        job.token_usage = {"input": result.input_tokens, "output": result.output_tokens}
        job.estimated_cost = ai_settings.cost_for(settings, model, result.input_tokens, result.output_tokens)
        try:
            clean, flags = content_mod.check(result.data, facts, description, categories)
        except ValueError as exc:
            return await self._retry(db, job, settings, str(exc))

        missing = clean.pop("missing_information")
        flags_all = flags + [f"missing: {m}" for m in missing]
        if spec:
            auto = should_auto_approve(await automation_settings(db), product.product_type, flags_all)
            await listing_mod.replace(
                db,
                product.id,
                locale,
                spec[0],
                {
                    "title": spec[2],
                    "short_description": clean["short_description"],
                    "long_description": clean["long_description"],
                    "meta_title": clean["meta_title"],
                    "meta_description": clean["meta_description"],
                    "focus_keyword": clean["focus_keyword"] or None,
                    "sections": clean["sections"],
                    "tags": clean["tags"],
                    "image_alt_text": clean["image_alt_text"],
                    "review_flags": flags_all,
                    "content_status": "approved" if auto else "pending_review",
                    "model": result.model,
                    "prompt_version": prompt_version,
                    "source_hash": digest,
                    "generated_at": now(),
                    "ai_job_id": job.id,
                },
            )
            return await self._complete(db, job, "flagged" if flags_all else "generated", None)
        version = await ContentRepository(db).add_version(
            product.id,
            locale,
            {
                "origin": "ai",
                "title": clean["title"],
                "short_description": clean["short_description"],
                "long_description": clean["long_description"],
                "meta_title": clean["meta_title"],
                "meta_description": clean["meta_description"],
                "focus_keyword": clean["focus_keyword"] or None,
                "sections": clean["sections"],
                "tags": clean["tags"],
                "image_alt_text": clean["image_alt_text"],
                "suggested_category": clean["suggested_category"],
                "structured_info": content_mod.structured_info(facts),
                "review_flags": flags_all,
                "content_status": "pending_review",
                "model": result.model,
                "prompt_version": prompt_version,
                "generated_at": now(),
                "source_hash": digest,
                "ai_job_id": job.id,
            },
        )
        auto = should_auto_approve(await automation_settings(db), product.product_type, flags_all)
        if auto:
            # Automation rule: clean AI content (no review flags) is approved; publishing stays manual.
            version.content_status = "approved"
            if product.product_status in ("draft", "review"):
                product.product_status = "approved"
        elif product.product_status == "draft":
            product.product_status = "review"
        if clean["suggested_category"]:
            # Recorded as an AI suggestion (source "ai"); manual categories are never replaced.
            cid = await db.scalar(
                select(ProductCategory.id).where(ProductCategory.name == clean["suggested_category"])
            )
            if cid:
                await CatalogueService(db).categories.add_mappings(product.id, [cid], "ai", Decimal("0.6"))
        return await self._complete(db, job, "flagged" if flags else "generated", None)

    async def _complete(self, db: AsyncSession, job: AiJob, outcome: str, note: str | None) -> AiOutcome:
        job.status = "completed"
        job.outcome = outcome
        job.completed_at = now()
        job.error_message = note
        await db.commit()
        log.info("ai_job_completed", job_id=str(job.id), outcome=outcome)
        return AiOutcome("done")

    async def _fail(self, db: AsyncSession, job: AiJob, message: str) -> AiOutcome:
        await db.rollback()
        await db.refresh(job)
        job.status = "failed"
        job.completed_at = now()
        job.error_message = message[:4000]
        await db.commit()
        log.warning("ai_job_failed", job_id=str(job.id), error=message)
        return AiOutcome("failed")

    async def _retry(self, db: AsyncSession, job: AiJob, settings: dict, message: str) -> AiOutcome:  # type: ignore[type-arg]
        if job.attempts >= int(settings["max_retries"]):
            return await self._fail(db, job, f"Gave up after {job.attempts} attempts: {message}")
        await db.rollback()
        await db.refresh(job)
        job.status = "queued"
        job.error_message = message[:4000]
        await db.commit()
        return AiOutcome("retry_later", delay=float(min(600, 30 * 2 ** (job.attempts - 1))))

    async def _cooldown(self, db: AsyncSession, job: AiJob, exc: AiCooldown) -> AiOutcome:
        """Pause the whole queue until the provider's quota resets; this job goes back in line unchanged."""
        await db.rollback()
        await db.refresh(job)
        until = now().timestamp() + exc.seconds
        await ai_settings.save_settings(
            db,
            {
                "cooldown_until": datetime.fromtimestamp(until, UTC).isoformat(),
                "cooldown_reason": str(exc)[:300],
            },
        )
        job.status = "queued"
        job.attempts = max(0, job.attempts - 1)
        job.error_message = f"Waiting for the AI provider's quota to reset: {exc}"[:4000]
        await db.commit()
        log.warning("ai_provider_cooldown", seconds=exc.seconds, error=str(exc))
        return AiOutcome("waiting")

    async def _mark_credential(self, db: AsyncSession, message: str) -> None:
        await db.rollback()
        row = await db.get(IntegrationCredential, await ai_settings.active_provider(db))
        if row is not None:
            row.status = "failed"
            row.last_error = message[:2000]
            row.last_checked_at = now()
            await db.commit()


def error_text(exc: BaseException) -> str:
    return "".join(traceback.format_exception_only(exc)).strip()


async def prompt_values(
    db: Any, product: Any, settings: dict[str, Any], facts: dict[str, Any], description: str
) -> dict[str, Any]:
    """Placeholder values of the prompt template for one product (also used by the prompt preview)."""
    categories = await content_mod.category_names(db)
    return {
        "facts": json.dumps(facts, ensure_ascii=False, indent=1, default=str),
        "categories": "\n".join(f"- {c}" for c in categories) or "(no categories defined; return null)",
        "description": description or "(none)",
        "language": settings["language"],
        "brand_voice": settings["brand_voice"],
        "seo_requirements": settings["seo_requirements"],
        "product_name": product.canonical_title,
        "field_instructions": ai_settings.field_instructions(settings),
    }
