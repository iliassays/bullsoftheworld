"""Persist observed US option contracts and daily snapshots.

Revision ID: b7d9e2a4f6c8
Revises: a6c8e0f2b4d6
Create Date: 2026-09-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7d9e2a4f6c8"
down_revision = "a6c8e0f2b4d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "us_option_contracts",
        sa.Column("conid", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("underlying_code", sa.String(length=16), nullable=False),
        sa.Column("contract_symbol", sa.String(length=64), nullable=False),
        sa.Column("expiration", sa.Date(), nullable=False),
        sa.Column("strike", sa.Float(), nullable=False),
        sa.Column("option_type", sa.String(length=4), nullable=False),
        sa.Column("multiplier", sa.Integer(), server_default="100", nullable=False),
        sa.Column("currency", sa.String(length=8), server_default="USD", nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=True),
        sa.Column("source", sa.String(length=32), server_default="ibkr", nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.CheckConstraint(
            "option_type IN ('call', 'put')", name="ck_us_option_contracts_option_type"
        ),
        sa.CheckConstraint("strike > 0", name="ck_us_option_contracts_strike"),
        sa.CheckConstraint("multiplier > 0", name="ck_us_option_contracts_multiplier"),
        sa.PrimaryKeyConstraint("conid"),
        sa.UniqueConstraint("contract_symbol"),
    )
    op.create_index(
        "ix_us_option_contracts_underlying_code", "us_option_contracts", ["underlying_code"]
    )
    op.create_index(
        "ix_us_option_contracts_underlying_expiry",
        "us_option_contracts",
        ["underlying_code", "expiration"],
    )
    op.create_table(
        "us_option_daily_snapshots",
        sa.Column("conid", sa.BigInteger(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("underlying_code", sa.String(length=16), nullable=False),
        sa.Column("underlying_close", sa.Float(), nullable=True),
        sa.Column("last_price", sa.Float(), nullable=True),
        sa.Column("bid", sa.Float(), nullable=True),
        sa.Column("ask", sa.Float(), nullable=True),
        sa.Column("volume", sa.BigInteger(), nullable=True),
        sa.Column("open_interest", sa.BigInteger(), nullable=True),
        sa.Column("implied_volatility", sa.Float(), nullable=True),
        sa.Column("delta", sa.Float(), nullable=True),
        sa.Column("gamma", sa.Float(), nullable=True),
        sa.Column("theta", sa.Float(), nullable=True),
        sa.Column("vega", sa.Float(), nullable=True),
        sa.Column("availability", sa.String(length=16), server_default="unknown", nullable=False),
        sa.Column("source", sa.String(length=32), server_default="ibkr", nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "trade_date <= captured_at::date", name="ck_us_option_daily_snapshot_dates"
        ),
        sa.CheckConstraint(
            "volume IS NULL OR volume >= 0", name="ck_us_option_daily_snapshot_volume"
        ),
        sa.CheckConstraint(
            "open_interest IS NULL OR open_interest >= 0",
            name="ck_us_option_daily_snapshot_open_interest",
        ),
        sa.PrimaryKeyConstraint("conid", "trade_date"),
    )
    op.create_index(
        "ix_us_option_daily_snapshots_underlying_date",
        "us_option_daily_snapshots",
        ["underlying_code", "trade_date"],
    )
    op.create_index(
        "ix_us_option_daily_snapshots_trade_date",
        "us_option_daily_snapshots",
        ["trade_date"],
    )


def downgrade() -> None:
    op.drop_table("us_option_daily_snapshots")
    op.drop_table("us_option_contracts")
