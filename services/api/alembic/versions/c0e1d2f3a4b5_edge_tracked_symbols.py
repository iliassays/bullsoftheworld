"""Persist Edge's requested US symbols in Bulls' ingestion universe.

Revision ID: c0e1d2f3a4b5
Revises: b7d9f1a3c5e8
"""

import sqlalchemy as sa
from alembic import op

revision = "c0e1d2f3a4b5"
down_revision = "b7d9f1a3c5e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("symbols", sa.Column("edge_tracked_at", sa.DateTime(timezone=True)))
    op.create_index("ix_symbols_edge_tracked_at", "symbols", ["edge_tracked_at"])


def downgrade() -> None:
    op.drop_index("ix_symbols_edge_tracked_at", table_name="symbols")
    op.drop_column("symbols", "edge_tracked_at")
