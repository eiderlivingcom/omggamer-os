"""Promotions: the cart's daily deal and product-page bundles

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.create_table(
        "deals",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("storefront_id", UUID, sa.ForeignKey("storefronts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", UUID, sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "variant_id", UUID, sa.ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("deal_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("compare_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("floor_price", sa.Numeric(12, 2)),
        sa.Column("cost", sa.Numeric(12, 2)),
        sa.Column("quantity", sa.Integer()),
        sa.Column("sold", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="scheduled"),
        sa.Column("source", sa.String(10), nullable=False, server_default="manual"),
        sa.Column("show_counts", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        *_stamps(),
        sa.CheckConstraint(
            "status IN ('scheduled', 'live', 'ended', 'cancelled')", name=op.f("ck_deals_status_valid")
        ),
        sa.CheckConstraint("source IN ('auto', 'manual')", name=op.f("ck_deals_source_valid")),
    )
    op.create_index(op.f("ix_deals_variant_id"), "deals", ["variant_id"])
    op.create_index(op.f("ix_deals_ends_at"), "deals", ["ends_at"])
    op.create_index(op.f("ix_deals_status"), "deals", ["status"])

    op.create_table(
        "bundles",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("storefront_id", UUID, sa.ForeignKey("storefronts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("items", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("discount_pct", sa.Numeric(5, 2), nullable=False),
        sa.Column("partial_pct", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("source", sa.String(10), nullable=False, server_default="manual"),
        sa.Column("sold", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        *_stamps(),
        sa.CheckConstraint("status IN ('draft', 'active', 'paused')", name=op.f("ck_bundles_status_valid")),
        sa.CheckConstraint("source IN ('manual', 'suggested')", name=op.f("ck_bundles_source_valid")),
    )
    op.create_index(op.f("ix_bundles_status"), "bundles", ["status"])


def downgrade() -> None:
    op.drop_table("bundles")
    op.drop_table("deals")
