"""Generalize intraday_bars for provider-native US candles.

Revision ID: b7d9f1a3c5e8
Revises: b7d9e2a4f6c8
"""

import sqlalchemy as sa
from alembic import op

revision = "b7d9f1a3c5e8"
down_revision = "b7d9e2a4f6c8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "intraday_bars",
        sa.Column("volume", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.execute("UPDATE intraday_bars SET volume = COALESCE(volume_delta, 0)")
    op.alter_column("intraday_bars", "cumulative_volume", nullable=True)
    op.alter_column("intraday_bars", "cumulative_trades", nullable=True)

    op.drop_constraint("ck_intraday_bars_quality", "intraday_bars", type_="check")
    op.create_check_constraint(
        "ck_intraday_bars_quality",
        "intraday_bars",
        "data_quality IN ('baseline', 'complete_delta', 'missing_turnover', "
        "'counter_regression', 'provider_native')",
    )
    op.drop_constraint("ck_intraday_bars_price_basis", "intraday_bars", type_="check")
    op.create_check_constraint(
        "ck_intraday_bars_price_basis",
        "intraday_bars",
        "price_basis IN ('last_trade', 'official_close', 'ohlc')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM intraday_bars WHERE data_quality = 'provider_native'")
    op.drop_constraint("ck_intraday_bars_price_basis", "intraday_bars", type_="check")
    op.create_check_constraint(
        "ck_intraday_bars_price_basis",
        "intraday_bars",
        "price_basis IN ('last_trade', 'official_close')",
    )
    op.drop_constraint("ck_intraday_bars_quality", "intraday_bars", type_="check")
    op.create_check_constraint(
        "ck_intraday_bars_quality",
        "intraday_bars",
        "data_quality IN ('baseline', 'complete_delta', 'missing_turnover', 'counter_regression')",
    )
    op.execute("UPDATE intraday_bars SET cumulative_volume = 0 WHERE cumulative_volume IS NULL")
    op.execute("UPDATE intraday_bars SET cumulative_trades = 0 WHERE cumulative_trades IS NULL")
    op.alter_column("intraday_bars", "cumulative_trades", nullable=False)
    op.alter_column("intraday_bars", "cumulative_volume", nullable=False)
    op.drop_column("intraday_bars", "volume")
