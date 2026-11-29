"""Pre-orders keep the last regular and sale price separately (the store applies its own rules to them)

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("variant_prices", sa.Column("last_sale_price", sa.Numeric(12, 2), nullable=True))
    # 0019 stored the sale price (when there was one) as last_price. Rebuild the pair from what the store
    # last showed (pushed values) or the current prices, and send out-of-stock options again.
    op.execute(
        """
        UPDATE variant_prices SET
            last_price = COALESCE(selling_price, pushed_price, last_price),
            last_sale_price = CASE WHEN selling_price IS NOT NULL THEN sale_price ELSE pushed_sale_price END
        """
    )
    op.execute(
        "UPDATE variant_prices SET pushed_at = NULL WHERE available = false AND last_price IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("variant_prices", "last_sale_price")
