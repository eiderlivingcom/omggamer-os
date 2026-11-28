"""Pre-orders (10% deposit for out-of-stock products), staff notification centre, last store price

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = (
    "received",
    "processing",
    "awaiting_keys",
    "fulfilled",
    "partially_fulfilled",
    "needs_attention",
    "cancelled",
    "refunded",
)
PRE = ("waiting", "stock_available", "notified", "balance_paid", "wallet", "gift_card", "closed")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_orders_status_valid"), "orders", type_="check")
    op.create_check_constraint(op.f("ck_orders_status_valid"), "orders", _in("status", (*OLD, "preorder")))

    op.add_column(
        "products",
        sa.Column("preorder_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column("variant_prices", sa.Column("last_price", sa.Numeric(12, 2), nullable=True))
    # Seed the last store price: what is shown now, else what was last pushed, else the price history.
    op.execute(
        """
        UPDATE variant_prices vp SET last_price = COALESCE(
            vp.sale_price, vp.selling_price, vp.pushed_sale_price, vp.pushed_price,
            (SELECT h.new_price FROM price_history h
              WHERE h.variant_id = vp.variant_id AND h.storefront_id = vp.storefront_id AND h.new_price IS NOT NULL
              ORDER BY h.created_at DESC LIMIT 1)
        )
        """
    )
    # Out-of-stock options are sent to the store again so they become pre-orders (connector 1.10+).
    op.execute(
        "UPDATE variant_prices SET pushed_at = NULL WHERE available = false AND last_price IS NOT NULL"
    )

    op.create_table(
        "preorders",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "order_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "order_item_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("order_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "variant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("product_variants.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="SET NULL")
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="waiting"),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("full_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("deposit", sa.Numeric(12, 2), nullable=False),
        sa.Column(
            "balance_order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("orders.id", ondelete="SET NULL")
        ),
        sa.Column("balance_external_id", sa.String(80)),
        sa.Column("pay_url", sa.String(600)),
        sa.Column("gift_code", sa.String(40)),
        sa.Column("stock_seen_at", sa.DateTime(timezone=True)),
        sa.Column("notified_at", sa.DateTime(timezone=True)),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("order_id", "order_item_id", name=op.f("uq_preorders_order_id_order_item_id")),
        sa.CheckConstraint(_in("status", PRE), name=op.f("ck_preorders_status_valid")),
    )
    op.create_index(op.f("ix_preorders_status"), "preorders", ["status"])

    op.create_table(
        "notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("link", sa.String(300)),
        sa.Column("tone", sa.String(10), nullable=False, server_default="info"),
        sa.Column("ref", sa.String(160)),
        sa.Column("read_by", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("ref", name=op.f("uq_notifications_ref")),
    )
    op.create_index(op.f("ix_notifications_kind"), "notifications", ["kind"])
    op.create_index(op.f("ix_notifications_created_at"), "notifications", ["created_at"])


def downgrade() -> None:
    op.drop_table("notifications")
    op.drop_table("preorders")
    op.drop_column("variant_prices", "last_price")
    op.drop_column("products", "preorder_enabled")
    op.execute("UPDATE orders SET status = 'cancelled' WHERE status = 'preorder'")
    op.drop_constraint(op.f("ck_orders_status_valid"), "orders", type_="check")
    op.create_check_constraint(op.f("ck_orders_status_valid"), "orders", _in("status", OLD))
