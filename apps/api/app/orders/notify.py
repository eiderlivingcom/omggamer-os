"""Staff notification centre: one helper that records an event once (see app.orders.preorders for the API)."""

import hashlib
import uuid
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Notification


async def notify(
    db: AsyncSession,
    kind: str,
    title: str,
    body: str = "",
    *,
    link: str | None = None,
    tone: str = "info",
    ref: str | None = None,
) -> None:
    """Add a staff notification. With `ref`, the same event is only ever recorded once. Not committed."""
    stmt = pg_insert(Notification).values(
        id=uuid.uuid4(), kind=kind, title=title[:200], body=body[:2000], link=link, tone=tone, ref=ref
    )
    if ref:
        stmt = stmt.on_conflict_do_nothing(index_elements=["ref"])
    await db.execute(stmt)


def ref_of(*parts: Any) -> str:
    raw = ":".join(str(p) for p in parts)
    return (
        raw
        if len(raw) <= 160
        else raw[:120] + hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:20]
    )
