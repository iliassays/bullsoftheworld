import datetime as dt

import pytest

from research.edge_discovery.intraday_level_bounces import (
    IntradayResearchBar,
    LevelStudySpec,
    benjamini_hochberg,
    chronological_split_date,
    scan_level_events,
)
from research.edge_discovery.run_intraday_level_bounces import _candidate_rows

UTC = dt.UTC


def _bar(day: dt.date, minute: int, open_: float, high: float, low: float, close: float, volume: int):
    return IntradayResearchBar(
        interval_start=dt.datetime.combine(day, dt.time(13, 30), UTC)
        + dt.timedelta(minutes=minute),
        session_date=day,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )


def _session(day: dt.date, base: float, *, touch_support: bool = False):
    rows = []
    for index in range(15):
        price = base + index * 0.05
        rows.append(_bar(day, index * 5, price, price + 0.10, price - 0.10, price + 0.03, 1000))
    if touch_support:
        rows[3] = _bar(day, 15, base + 0.50, base + 0.60, base + 0.45, base + 0.55, 1500)
        rows[4] = _bar(day, 20, base + 0.55, base + 0.60, base - 0.05, base + 0.20, 1800)
        rows[5] = _bar(day, 25, base + 0.22, base + 0.80, base + 0.18, base + 0.70, 1700)
    return rows


def test_support_retest_uses_next_bar_and_can_win():
    days = [dt.date(2026, 1, 2) + dt.timedelta(days=index) for index in range(4)]
    bars = _session(days[0], 99.0) + _session(days[1], 99.5)
    bars += _session(days[2], 100.0) + _session(days[3], 100.5, touch_support=True)
    spec = LevelStudySpec(
        atr_lookback_bars=5,
        minimum_volume_history=1,
        volume_lookback_sessions=3,
        target_atr_fraction=0.25,
        stop_atr_fraction=0.25,
    )
    events = scan_level_events("TEST", bars, split_date=days[3], spec=spec)
    support = [event for event in events if event.side == "support" and event.outcome == "win"]
    assert support
    assert support[0].entry_at > support[0].touch_at


def test_split_date_is_chronological():
    days = [dt.date(2026, 1, 1) + dt.timedelta(days=index) for index in range(10)]
    bars = [_bar(day, 0, 10, 11, 9, 10, 100) for day in days]
    assert chronological_split_date(bars, 0.7) == days[7]


def test_invalid_bar_is_rejected():
    day = dt.date(2026, 1, 2)
    bad = [_bar(day, 0, 10, 9, 8, 10, 100), _bar(day + dt.timedelta(days=1), 0, 10, 11, 9, 10, 100)]
    with pytest.raises(ValueError, match="valid timezone-aware OHLCV"):
        scan_level_events("BAD", bad, split_date=day + dt.timedelta(days=1))


def test_benjamini_hochberg_is_monotone_in_rank():
    adjusted = benjamini_hochberg([0.01, 0.04, 0.03])
    assert adjusted == pytest.approx([0.03, 0.04, 0.04])


def test_candidate_report_accepts_unresolved_holdout_group():
    common = {
        "code": "TEST",
        "level_name": "PDH",
        "side": "support",
        "median_close_return_30m": None,
        "median_mfe_30m": None,
        "median_touch_volume_ratio": None,
        "one_sided_p": 1.0,
        "win_rate_ci_low": None,
    }
    summaries = [
        {**common, "split": "discovery", "resolved": 0, "win_rate_resolved": None},
        {**common, "split": "holdout", "resolved": 0, "win_rate_resolved": None},
    ]
    rows = _candidate_rows(summaries)
    assert len(rows) == 1
    assert rows[0]["research_lead"] is False
