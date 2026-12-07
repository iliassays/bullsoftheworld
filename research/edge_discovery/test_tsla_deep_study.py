import datetime as dt

import numpy as np

from research.edge_discovery.tsla_data import indicators
from research.edge_discovery.tsla_deep_study import execute, statistics


def fixture():
    start = dt.datetime(2026, 10, 9, 14, tzinfo=dt.UTC)
    rows = [
        {
            "session_date": "2026-10-09",
            "interval_start": (start + dt.timedelta(minutes=5 * i)).isoformat(),
        }
        for i in range(14)
    ]
    rows[0]["local"] = start
    f = {k: np.ones(14) * v for k, v in {"o": 100.0, "h": 100.4, "l": 99.7, "c": 100.2}.items()}
    return {"rows": rows, "f": f}, dict(signal_index=0, sign=1, session="2026-10-09", stop=99.0)


def test_signal_close_not_entry_and_gap_through_stop():
    t, s = fixture()
    t["f"]["c"][0] = 105
    t["f"]["o"][3] = 98
    e = execute(t, s, "2R_60m")
    assert e["entry"] == 100 and e["outcome"] == "stop_gap" and e["exit"] == 98
    assert e["net_pct"] == -2.1


def test_same_bar_double_touch_uses_stop_first():
    t, s = fixture()
    t["f"]["h"][2] = 103
    t["f"]["l"][2] = 98
    e = execute(t, s, "2R_60m")
    assert e["ambiguous"] and e["exit"] == 99 and e["outcome"] == "stop"


def test_short_pnl_uses_entry_denominator():
    t, s = fixture()
    s.update(sign=-1, stop=101)
    t["f"]["l"][2] = 97
    e = execute(t, s, "2R_60m")
    assert e["exit"] == 98 and e["gross_pct"] == 2


def test_future_beyond_horizon_cannot_change_outcome():
    t, s = fixture()
    before = execute(t, s, "timed_30m")
    t["f"]["l"][7:] = 10
    after = execute(t, s, "timed_30m")
    assert before == after


def test_clustered_summary_counts_days_separately():
    events = [
        dict(
            session=str(i // 3),
            net_pct=0.3,
            stress_net_pct=0.2,
            mfe_60_or_30m_pct=0.8,
            mae_60_or_30m_pct=-0.2,
            ambiguous=False,
        )
        for i in range(9)
    ]
    result = statistics(events)
    assert result["n"] == 9 and result["days"] == 3


def test_indicator_history_is_unchanged_by_future_bars():
    rows = [
        dict(open=100 + i % 7, high=102 + i % 7, low=98 + i % 7, close=101 + i % 7, volume=1000)
        for i in range(60)
    ]
    prefix = indicators(rows[:40])
    full = indicators(rows)
    for key in prefix:
        np.testing.assert_allclose(prefix[key], full[key][:40], equal_nan=True)
