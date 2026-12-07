"""Opening confirmations must not inherit an unnecessary one-minute cron wait."""
import datetime as dt
from copy import deepcopy

import pytest

from ingestion.us_intraday import completed_boundary, live_poll_window
from ingestion.us_worker import WorkerSettings


@pytest.mark.parametrize('close', [dt.datetime(2026, 10, 27, 13, 35, tzinfo=dt.UTC),
                                  dt.datetime(2026, 11, 3, 14, 35, tzinfo=dt.UTC)])
def test_first_completed_bar_is_polled_after_five_seconds_in_both_dst_states(close):
    jobs = [j for j in WorkerSettings.cron_jobs if j.name == 'cron:pull_us_intraday']
    assert len(jobs) == 1
    job = deepcopy(jobs[0])
    job.calculate_next(close-dt.timedelta(seconds=1))
    assert job.next_run == close+dt.timedelta(seconds=5)
    assert live_poll_window(job.next_run) is not None
    # The next, forming five-minute candle remains unavailable.
    assert completed_boundary(job.next_run) == close
    job.calculate_next(job.next_run)
    assert job.next_run == close+dt.timedelta(minutes=5, seconds=5)
    assert job.minute == set(range(0, 60, 5))
    assert len(job.minute) == 12  # no higher polling/request frequency


def test_rth_and_close_drain_calendar_guards_stay_in_force():
    assert live_poll_window(dt.datetime(2026, 10, 27, 13, 30, 5, tzinfo=dt.UTC)) is None
    assert live_poll_window(dt.datetime(2026, 10, 27, 20, 0, 5, tzinfo=dt.UTC)) is not None
    assert live_poll_window(dt.datetime(2026, 10, 27, 20, 15, 5, tzinfo=dt.UTC)) is None
