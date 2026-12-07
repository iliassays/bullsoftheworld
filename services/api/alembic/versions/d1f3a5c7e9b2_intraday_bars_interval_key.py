"""Put interval_minutes in the intraday_bars key so 1-minute and 5-minute candles coexist.

Also adds the 2027 partition (only 2026 + default existed).

Revision ID: d1f3a5c7e9b2
Revises: c0e1d2f3a4b5
"""

from alembic import op

revision = "d1f3a5c7e9b2"
down_revision = "c0e1d2f3a4b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE intraday_bars DROP CONSTRAINT pk_intraday_bars")
    op.execute(
        "ALTER TABLE intraday_bars ADD CONSTRAINT pk_intraday_bars "
        "PRIMARY KEY (market, code, session_date, interval_minutes, interval_start)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS intraday_bars_2027 PARTITION OF intraday_bars "
        "FOR VALUES FROM ('2027-01-01') TO ('2028-01-01')"
    )


def downgrade() -> None:
    # The narrower key cannot hold two intervals at the same start; drop 1-minute rows first.
    op.execute("DELETE FROM intraday_bars WHERE interval_minutes = 1")
    op.execute("ALTER TABLE intraday_bars DROP CONSTRAINT pk_intraday_bars")
    op.execute(
        "ALTER TABLE intraday_bars ADD CONSTRAINT pk_intraday_bars "
        "PRIMARY KEY (market, code, session_date, interval_start)"
    )
