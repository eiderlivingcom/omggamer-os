"""Findings of the 24x7 store audit: one row per listing and check while the problem exists."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPk


class StoreAuditFinding(UUIDPk, Base):
    __tablename__ = "store_audit_findings"
    __table_args__ = (
        # A listing has at most one unresolved finding per check; a resolved one can come back as a new row.
        Index(
            "uq_store_audit_open",
            "storefront_id",
            "external_id",
            "check_key",
            unique=True,
            postgresql_where=text("status <> 'resolved'"),
        ),
        Index("ix_store_audit_findings_status", "status"),
    )
    storefront_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("storefronts.id", ondelete="CASCADE"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(String(80), nullable=False)  # WooCommerce product ID
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    url: Mapped[str | None] = mapped_column(String(500))
    check_key: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False, default="warn")  # bad | warn
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="open")  # open|dismissed|resolved
    first_seen: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
