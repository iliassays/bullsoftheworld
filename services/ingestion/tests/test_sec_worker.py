from __future__ import annotations

import datetime as dt

from ingestion.sec_worker import THIRTEEN_F_MAX_AGE, _sec_13f_recovery_due


def test_sec_13f_recovery_runs_only_for_missing_or_stale_state() -> None:
    now = dt.datetime(2026, 9, 23, tzinfo=dt.UTC)

    assert _sec_13f_recovery_due(None, now)
    assert _sec_13f_recovery_due(now - THIRTEEN_F_MAX_AGE, now) is False
    assert _sec_13f_recovery_due(now - THIRTEEN_F_MAX_AGE - dt.timedelta(seconds=1), now)
