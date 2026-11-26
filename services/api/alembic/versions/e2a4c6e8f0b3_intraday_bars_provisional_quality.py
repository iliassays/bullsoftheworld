"""Allow data_quality = 'provisional' for real-time streamed candles that history later confirms.

Revision ID: e2a4c6e8f0b3
Revises: d1f3a5c7e9b2
"""

from alembic import op

revision = "e2a4c6e8f0b3"
down_revision = "d1f3a5c7e9b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_intraday_bars_quality", "intraday_bars", type_="check")
    op.create_check_constraint(
        "ck_intraday_bars_quality",
        "intraday_bars",
        "data_quality IN ('baseline', 'complete_delta', 'missing_turnover', "
        "'counter_regression', 'provider_native', 'provisional')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM intraday_bars WHERE data_quality = 'provisional'")
    op.drop_constraint("ck_intraday_bars_quality", "intraday_bars", type_="check")
    op.create_check_constraint(
        "ck_intraday_bars_quality",
        "intraday_bars",
        "data_quality IN ('baseline', 'complete_delta', 'missing_turnover', "
        "'counter_regression', 'provider_native')",
    )
