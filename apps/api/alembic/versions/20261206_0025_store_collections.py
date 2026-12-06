"""Root categories for game currency, gift cards and software

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (name, slug): the same slugs as the store collections /collections/{slug}/
COLLECTIONS = [("Game Currency", "game-currency"), ("Gift Cards", "gift-cards"), ("Software", "software")]


def upgrade() -> None:
    conn = op.get_bind()
    for name, slug in COLLECTIONS:
        exists = conn.execute(
            sa.text("SELECT 1 FROM product_categories WHERE slug = :s"), {"s": slug}
        ).first()
        if exists:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO product_categories (id, name, slug, parent_id, position, created_at, updated_at) "
                "VALUES (gen_random_uuid(), :n, :s, NULL, 0, now(), now())"
            ),
            {"n": name, "s": slug},
        )


def downgrade() -> None:
    conn = op.get_bind()
    for _, slug in COLLECTIONS:
        conn.execute(
            sa.text(
                "DELETE FROM product_categories WHERE slug = :s AND NOT EXISTS "
                "(SELECT 1 FROM product_category_mappings m JOIN product_categories c ON c.id = m.category_id WHERE c.slug = :s)"
            ),
            {"s": slug},
        )
