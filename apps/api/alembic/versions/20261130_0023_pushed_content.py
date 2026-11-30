"""Which content version each store listing last received

A live product only takes new content when OS has a newer approved version than the one it last sent. Existing
listings are marked as holding their current approved content, so nothing on the store is replaced by this
migration.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "storefront_product_mappings",
        sa.Column("pushed_content_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.execute(
        """
        UPDATE storefront_product_mappings m
        SET pushed_content_id = (
            SELECT c.id FROM product_content c
            WHERE c.product_id = m.product_id AND c.is_current AND c.content_status = 'approved'
            ORDER BY c.updated_at DESC
            LIMIT 1
        )
        """
    )


def downgrade() -> None:
    op.drop_column("storefront_product_mappings", "pushed_content_id")
