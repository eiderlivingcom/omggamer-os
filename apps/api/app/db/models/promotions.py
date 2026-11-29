"""Store promotions run from OMGGamer OS: the cart's daily deal and product-page bundles.

Prices are in the storefront's base currency (what OMGGamer OS sends the store); the store converts them for
each shopper's market. Nothing here ever sells below an option's floor price (supplier cost + minimum profit).
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk

DEAL_STATUSES = ("scheduled", "live", "ended", "cancelled")
BUNDLE_STATUSES = ("draft", "active", "paused")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


class Deal(UUIDPk, Timestamps, Base):
    """One product at a deal price for a set time and (optionally) a set quantity, shown in the cart."""

    __tablename__ = "deals"
    __table_args__ = (
        CheckConstraint(_in("status", DEAL_STATUSES), name="status_valid"),
        CheckConstraint("source IN ('auto', 'manual')", name="source_valid"),
    )
    storefront_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("storefronts.id", ondelete="CASCADE"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False
    )
    variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    deal_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    compare_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # what it sold for before
    floor_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # supplier cost when created, store currency
    quantity: Mapped[int | None] = mapped_column(Integer)  # None = no limit
    sold: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="scheduled", index=True)
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="manual")
    show_counts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class Bundle(UUIDPk, Timestamps, Base):
    """2-4 store options sold together for a discount, offered on each item's product page."""

    __tablename__ = "bundles"
    __table_args__ = (
        CheckConstraint(_in("status", BUNDLE_STATUSES), name="status_valid"),
        CheckConstraint("source IN ('manual', 'suggested')", name="source_valid"),
    )
    storefront_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("storefronts.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    # [{"variant_id": "...", "product_id": "..."}], in display order
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)  # all items chosen
    partial_pct: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0")
    )  # 2+ chosen
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", index=True)
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="manual")
    sold: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Store categories whose product pages also show this bundle: [{"slug": "game-keys", "name": "Game Keys"}]
    categories: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
