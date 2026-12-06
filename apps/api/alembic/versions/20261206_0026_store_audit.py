"""Store audit findings

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "store_audit_findings",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "storefront_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("storefronts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_id", sa.String(80), nullable=False),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("url", sa.String(500)),
        sa.Column("check_key", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False, server_default="warn"),
        sa.Column("detail", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "uq_store_audit_open",
        "store_audit_findings",
        ["storefront_id", "external_id", "check_key"],
        unique=True,
        postgresql_where=sa.text("status <> 'resolved'"),
    )
    op.create_index("ix_store_audit_findings_status", "store_audit_findings", ["status"])


def downgrade() -> None:
    op.drop_table("store_audit_findings")
