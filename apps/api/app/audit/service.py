"""The store audit: reads the live listings in small batches (all day, every few minutes), checks them against
the rules, keeps the findings and tells staff about new problems once."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.rules import CHECKS, Issue, evaluate, settings_from
from app.core.logging import log
from app.db.models import AppSetting, StoreAuditFinding, Storefront, StorefrontProductMapping
from app.orders.notify import notify
from app.publishing.connector import ConnectorClient, ConnectorError

SETTINGS_KEY = "store_audit"
STATE_KEY = "store_audit_state"
NOTIFY_EACH_UP_TO = 5  # more new problems than this in one run become one summary


async def get_settings(db: AsyncSession) -> dict[str, Any]:
    row = await db.get(AppSetting, SETTINGS_KEY)
    return settings_from(row.value if row else None)


async def save_settings(db: AsyncSession, value: dict[str, Any], actor: uuid.UUID | None) -> dict[str, Any]:
    cfg = settings_from(value)
    row = await db.get(AppSetting, SETTINGS_KEY)
    if row is None:
        db.add(AppSetting(key=SETTINGS_KEY, value=cfg, updated_by=actor))
    else:
        row.value = cfg
        row.updated_by = actor
    await db.flush()
    return cfg


async def get_state(db: AsyncSession) -> dict[str, Any]:
    row = await db.get(AppSetting, STATE_KEY)
    return dict(row.value) if row and row.value else {}


async def _save_state(db: AsyncSession, state: dict[str, Any]) -> None:
    row = await db.get(AppSetting, STATE_KEY)
    if row is None:
        db.add(AppSetting(key=STATE_KEY, value=state))
    else:
        row.value = state


async def active_storefront(db: AsyncSession) -> Storefront | None:
    stmt = select(Storefront).where(Storefront.status == "active").order_by(Storefront.created_at)
    return (await db.execute(stmt)).scalars().first()


def _now() -> datetime:
    return datetime.now(UTC)


async def _apply(
    db: AsyncSession, sf: Storefront, ext: str, title: str, url: str | None, issues: list[Issue]
) -> list[StoreAuditFinding]:
    """Record one listing's problems. Returns the findings that are new (to tell staff about)."""
    rows = (
        (
            await db.execute(
                select(StoreAuditFinding).where(
                    StoreAuditFinding.storefront_id == sf.id,
                    StoreAuditFinding.external_id == ext,
                    StoreAuditFinding.status != "resolved",
                )
            )
        )
        .scalars()
        .all()
    )
    have = {r.check_key: r for r in rows}
    now = _now()
    new: list[StoreAuditFinding] = []
    present = set()
    for issue in issues:
        present.add(issue.check)
        row = have.get(issue.check)
        if row is None:
            row = StoreAuditFinding(
                storefront_id=sf.id,
                external_id=ext,
                title=title[:300],
                url=url,
                check_key=issue.check,
                severity=CHECKS[issue.check][1],
                detail=issue.detail,
                status="open",
                first_seen=now,
                last_seen=now,
            )
            db.add(row)
            new.append(row)
        else:
            row.last_seen, row.detail, row.title, row.url = now, issue.detail, title[:300], url
    for check, row in have.items():
        if check not in present:
            row.status, row.resolved_at = "resolved", now
    return new


async def _tell(db: AsyncSession, new: list[StoreAuditFinding]) -> None:
    if not new:
        return
    await db.flush()
    if len(new) <= NOTIFY_EACH_UP_TO:
        for f in new:
            await notify(
                db,
                "store-audit",
                f"{CHECKS[f.check_key][0]}: {f.title}"[:200],
                f.detail,
                link="/store-health",
                tone="bad" if f.severity == "bad" else "warn",
                ref=f"store-audit:{f.id}",
            )
        return
    bad = sum(1 for f in new if f.severity == "bad")
    await notify(
        db,
        "store-audit",
        f"{len(new)} new listing problems on the store",
        f"{bad} serious, {len(new) - bad} to check. Open Store health to see them.",
        link="/store-health",
        tone="bad" if bad else "warn",
        ref=f"store-audit-batch:{new[0].id}",
    )


async def run_batch(db: AsyncSession, *, batch: int | None = None) -> dict[str, Any]:
    """Check the next batch of live listings. Safe to call at any time; it carries on where it stopped."""
    sf = await active_storefront(db)
    if sf is None:
        return {"ok": False, "message": "No active storefront."}
    cfg = await get_settings(db)
    state = await get_state(db)
    size = max(10, min(100, int(batch or cfg["batch"])))
    try:
        client = ConnectorClient(sf, max_attempts=2, timeout=40)
    except ConnectorError as exc:
        state.update(last_run=_now().isoformat(), last_error=str(exc))
        await _save_state(db, state)
        return {"ok": False, "message": str(exc)}
    try:
        data = await client.ops("GET", "/audit", query=f"?after={int(state.get('cursor') or 0)}&limit={size}")
    except ConnectorError as exc:
        state.update(last_run=_now().isoformat(), last_error=str(exc))
        await _save_state(db, state)
        log.warning("store_audit_failed", error=str(exc))
        return {"ok": False, "message": str(exc)}
    finally:
        await client.aclose()

    seen = {str(x) for x in state.get("seen") or []}
    new: list[StoreAuditFinding] = []
    items = list(data.get("items") or [])
    for f in items:
        ext = str(f["id"])
        seen.add(ext)
        new += await _apply(db, sf, ext, str(f.get("title") or ""), f.get("url"), evaluate(f, cfg))
    nxt = int(data.get("next") or 0)
    checked = int(state.get("checked") or 0) + len(items)
    state.update(
        cursor=nxt,
        seen=sorted(seen),
        checked=checked,
        total=int(data.get("total") or 0),
        last_run=_now().isoformat(),
        last_error=None,
    )
    if nxt == 0:  # a full round is done: look for what the OS published but the store does not show
        new += await _cross_check(db, sf, seen, cfg)
        state.update(
            cursor=0,
            seen=[],
            checked=0,
            last_cycle=_now().isoformat(),
            last_cycle_total=len(seen),
        )
    await _tell(db, new)
    await _save_state(db, state)
    await db.commit()
    return {"ok": True, "checked": len(items), "new": len(new), "cycle_done": nxt == 0}


async def _cross_check(
    db: AsyncSession, sf: Storefront, seen: set[str], cfg: dict[str, Any]
) -> list[StoreAuditFinding]:
    """Listings the OS says are live but the store does not show; findings of listings that left the store."""
    if not seen:
        return []
    mapped = (
        await db.execute(
            select(StorefrontProductMapping.external_product_id, StorefrontProductMapping.listing).where(
                StorefrontProductMapping.storefront_id == sf.id,
                StorefrontProductMapping.sync_status == "synced",
                StorefrontProductMapping.external_product_id.is_not(None),
            )
        )
    ).all()
    new: list[StoreAuditFinding] = []
    gone = {str(ext) for ext, _ in mapped if str(ext) not in seen}
    if cfg["enabled"].get("missing_on_store"):
        for ext in sorted(gone):
            new += await _apply(
                db,
                sf,
                ext,
                f"Store product {ext}",
                None,
                [Issue("missing_on_store", "The OS lists it as live, but it is not published on the store.")],
            )
    # A listing that is no longer on the store (and not in the list above) has nothing left to check.
    await db.execute(
        update(StoreAuditFinding)
        .where(
            StoreAuditFinding.storefront_id == sf.id,
            StoreAuditFinding.status != "resolved",
            StoreAuditFinding.check_key != "missing_on_store",
            StoreAuditFinding.external_id.not_in(seen),
        )
        .values(status="resolved", resolved_at=_now())
    )
    # A listing that is back on the store is no longer missing.
    await db.execute(
        update(StoreAuditFinding)
        .where(
            StoreAuditFinding.storefront_id == sf.id,
            StoreAuditFinding.status != "resolved",
            StoreAuditFinding.check_key == "missing_on_store",
            StoreAuditFinding.external_id.not_in(gone or {""}),
        )
        .values(status="resolved", resolved_at=_now())
    )
    return new
