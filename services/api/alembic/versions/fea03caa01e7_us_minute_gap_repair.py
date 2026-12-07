"""Persist missing US one-minute candles for targeted repair.

Revision ID: fea03caa01e7
Revises: e2a4c6e8f0b3
"""

import sqlalchemy as sa
from alembic import op

revision = "fea03caa01e7"
down_revision = "e2a4c6e8f0b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "us_minute_gaps",
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("interval_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("empty_results", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_result", sa.Text()),
        sa.PrimaryKeyConstraint("session_date", "code", "interval_start"),
    )
    op.create_index(
        "ix_us_minute_gaps_due",
        "us_minute_gaps",
        ["next_attempt_at"],
        postgresql_where=sa.text("next_attempt_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("us_minute_gaps")
