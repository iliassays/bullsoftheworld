"""Causal event study for intraday retests of common RTH reference levels.

This module describes what happened after an observable level retest. It is not a strategy:
the reference entry is the next completed bar's open, costs are not modelled, and no result is
eligible for promotion without independent forward evidence.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class LevelStudySpec:
    atr_lookback_bars: int = 20
    volume_lookback_sessions: int = 20
    minimum_volume_history: int = 10
    zone_minimum_bps: float = 5.0
    zone_atr_fraction: float = 0.15
    target_atr_fraction: float = 0.50
    stop_atr_fraction: float = 0.50
    decision_horizon_bars: int = 6
    excursion_horizons: tuple[int, ...] = (6, 12)
    maximum_absolute_gap: float = 0.20
    discovery_fraction: float = 0.70

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class IntradayResearchBar:
    interval_start: dt.datetime
    session_date: dt.date
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class LevelEvent:
    code: str
    session_date: dt.date
    split: str
    level_name: str
    level_value: float
    side: str
    touch_at: dt.datetime
    entry_at: dt.datetime
    entry_price: float
    atr: float
    zone_half_width: float
    gap_return: float
    touch_volume_ratio: float | None
    reaction_volume_ratio: float | None
    volume_bucket: str
    outcome: str
    bars_to_outcome: int | None
    mfe_30m: float | None
    mae_30m: float | None
    close_return_30m: float | None
    mfe_60m: float | None
    mae_60m: float | None
    close_return_60m: float | None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _ordered_bars(bars: Iterable[IntradayResearchBar]) -> list[IntradayResearchBar]:
    rows = sorted(bars, key=lambda bar: bar.interval_start)
    if len({bar.interval_start for bar in rows}) != len(rows):
        raise ValueError("level research requires unique interval timestamps")
    for bar in rows:
        values = (bar.open, bar.high, bar.low, bar.close)
        if (
            bar.interval_start.tzinfo is None
            or min(values) <= 0
            or bar.volume < 0
            or not all(math.isfinite(value) for value in values)
            or bar.high < max(bar.open, bar.close)
            or bar.low > min(bar.open, bar.close)
        ):
            raise ValueError("level research bars require valid timezone-aware OHLCV")
    return rows


def chronological_split_date(
    bars: Iterable[IntradayResearchBar], fraction: float = 0.70
) -> dt.date:
    sessions = sorted({bar.session_date for bar in bars})
    if len(sessions) < 2 or not 0 < fraction < 1:
        raise ValueError("chronological split requires at least two sessions and 0 < fraction < 1")
    return sessions[min(len(sessions) - 1, max(1, int(len(sessions) * fraction)))]


def _causal_atr(rows: list[IntradayResearchBar], lookback: int) -> list[float | None]:
    values: deque[float] = deque(maxlen=lookback)
    result: list[float | None] = []
    previous_close: float | None = None
    for bar in rows:
        result.append(statistics.fmean(values) if len(values) == lookback else None)
        true_range = bar.high - bar.low
        if previous_close is not None:
            true_range = max(
                true_range,
                abs(bar.high - previous_close),
                abs(bar.low - previous_close),
            )
        values.append(true_range)
        previous_close = bar.close
    return result


def _slot_key(bar: IntradayResearchBar) -> tuple[int, int]:
    local = bar.interval_start.astimezone(ET)
    return local.hour, local.minute


def _causal_volume_ratios(
    sessions: list[list[IntradayResearchBar]], spec: LevelStudySpec
) -> dict[dt.datetime, float | None]:
    history: dict[tuple[int, int], deque[int]] = defaultdict(
        lambda: deque(maxlen=spec.volume_lookback_sessions)
    )
    ratios: dict[dt.datetime, float | None] = {}
    for session in sessions:
        for bar in session:
            sample = history[_slot_key(bar)]
            baseline = (
                statistics.median(sample)
                if len(sample) >= spec.minimum_volume_history
                else None
            )
            ratios[bar.interval_start] = (
                bar.volume / baseline if baseline is not None and baseline > 0 else None
            )
        for bar in session:
            history[_slot_key(bar)].append(bar.volume)
    return ratios


def _volume_bucket(ratio: float | None) -> str:
    if ratio is None:
        return "unavailable"
    if ratio < 0.8:
        return "low"
    if ratio <= 1.2:
        return "normal"
    return "high"


def _directional_return(start: float, end: float, side: str) -> float:
    raw = end / start - 1.0
    return raw if side == "support" else -raw


def _excursion(
    future: list[IntradayResearchBar], entry: float, side: str
) -> tuple[float, float, float]:
    if side == "support":
        mfe = max(bar.high for bar in future) / entry - 1.0
        mae = min(bar.low for bar in future) / entry - 1.0
    else:
        mfe = 1.0 - min(bar.low for bar in future) / entry
        mae = 1.0 - max(bar.high for bar in future) / entry
    return mfe, mae, _directional_return(entry, future[-1].close, side)


def _outcome(
    future: list[IntradayResearchBar],
    entry: float,
    atr: float,
    side: str,
    spec: LevelStudySpec,
) -> tuple[str, int | None]:
    target_distance = atr * spec.target_atr_fraction
    stop_distance = atr * spec.stop_atr_fraction
    target = entry + target_distance if side == "support" else entry - target_distance
    stop = entry - stop_distance if side == "support" else entry + stop_distance
    for offset, bar in enumerate(future[: spec.decision_horizon_bars], start=1):
        target_hit = bar.high >= target if side == "support" else bar.low <= target
        stop_hit = bar.low <= stop if side == "support" else bar.high >= stop
        if target_hit and stop_hit:
            return "ambiguous_loss", offset
        if stop_hit:
            return "loss", offset
        if target_hit:
            return "win", offset
    return "timeout", None


def _levels(
    previous: list[IntradayResearchBar], current: list[IntradayResearchBar]
) -> dict[str, tuple[float, int]]:
    result = {
        "PDH": (max(bar.high for bar in previous), 0),
        "PDL": (min(bar.low for bar in previous), 0),
        "PDC": (previous[-1].close, 0),
    }
    first_three = current[:3]
    expected_slots = {(9, 30), (9, 35), (9, 40)}
    if len(first_three) == 3 and {_slot_key(bar) for bar in first_three} == expected_slots:
        result["OR15H"] = (max(bar.high for bar in first_three), 3)
        result["OR15L"] = (min(bar.low for bar in first_three), 3)
    return result


def _first_touch(
    session: list[IntradayResearchBar],
    *,
    level: float,
    zone: float,
    start: int,
) -> tuple[int, str] | None:
    lower = level - zone
    upper = level + zone
    for index in range(start, len(session)):
        previous = session[index - 1].close if index > 0 else session[index].open
        bar = session[index]
        intersects = bar.low <= upper and bar.high >= lower
        if not intersects:
            continue
        if previous > upper:
            return index, "support"
        if previous < lower:
            return index, "resistance"
    return None


def scan_level_events(
    code: str,
    bars: Iterable[IntradayResearchBar],
    *,
    split_date: dt.date,
    spec: LevelStudySpec | None = None,
) -> list[LevelEvent]:
    """Return first causal retest events for each level and session."""
    config = spec or LevelStudySpec()
    rows = _ordered_bars(bars)
    atr_by_time = dict(
        zip(
            (bar.interval_start for bar in rows),
            _causal_atr(rows, config.atr_lookback_bars),
            strict=True,
        )
    )
    grouped: dict[dt.date, list[IntradayResearchBar]] = defaultdict(list)
    for bar in rows:
        grouped[bar.session_date].append(bar)
    sessions = [sorted(grouped[date], key=lambda bar: bar.interval_start) for date in sorted(grouped)]
    volume_ratios = _causal_volume_ratios(sessions, config)
    events: list[LevelEvent] = []
    maximum_horizon = max(config.excursion_horizons)

    for session_index in range(1, len(sessions)):
        previous = sessions[session_index - 1]
        current = sessions[session_index]
        gap_return = current[0].open / previous[-1].close - 1.0
        if abs(gap_return) > config.maximum_absolute_gap:
            continue
        for level_name, (level, start) in _levels(previous, current).items():
            anchor_index = min(start, len(current) - 1)
            atr = atr_by_time[current[anchor_index].interval_start]
            if atr is None or atr <= 0:
                continue
            zone = max(level * config.zone_minimum_bps / 10_000, atr * config.zone_atr_fraction)
            touch = _first_touch(current, level=level, zone=zone, start=start)
            if touch is None:
                continue
            touch_index, side = touch
            entry_index = touch_index + 1
            if entry_index >= len(current):
                continue
            available = current[entry_index : entry_index + maximum_horizon]
            if len(available) < config.decision_horizon_bars:
                continue
            entry = current[entry_index]
            outcome, bars_to_outcome = _outcome(available, entry.open, atr, side, config)
            metrics: dict[int, tuple[float | None, float | None, float | None]] = {}
            for horizon in config.excursion_horizons:
                sample = available[:horizon]
                metrics[horizon] = (
                    _excursion(sample, entry.open, side)
                    if len(sample) == horizon
                    else (None, None, None)
                )
            reaction_ratios = [
                volume_ratios[bar.interval_start]
                for bar in available[:2]
                if volume_ratios[bar.interval_start] is not None
            ]
            touch_ratio = volume_ratios[current[touch_index].interval_start]
            mfe_30, mae_30, close_30 = metrics[6]
            mfe_60, mae_60, close_60 = metrics[12]
            events.append(
                LevelEvent(
                    code=code,
                    session_date=current[0].session_date,
                    split="discovery" if current[0].session_date < split_date else "holdout",
                    level_name=level_name,
                    level_value=level,
                    side=side,
                    touch_at=current[touch_index].interval_start,
                    entry_at=entry.interval_start,
                    entry_price=entry.open,
                    atr=atr,
                    zone_half_width=zone,
                    gap_return=gap_return,
                    touch_volume_ratio=touch_ratio,
                    reaction_volume_ratio=(
                        statistics.fmean(reaction_ratios) if reaction_ratios else None
                    ),
                    volume_bucket=_volume_bucket(touch_ratio),
                    outcome=outcome,
                    bars_to_outcome=bars_to_outcome,
                    mfe_30m=mfe_30,
                    mae_30m=mae_30,
                    close_return_30m=close_30,
                    mfe_60m=mfe_60,
                    mae_60m=mae_60,
                    close_return_60m=close_60,
                )
            )
    return events


def wilson_interval(wins: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if total <= 0:
        return math.nan, math.nan
    probability = wins / total
    denominator = 1 + z * z / total
    centre = (probability + z * z / (2 * total)) / denominator
    margin = (
        z
        * math.sqrt(probability * (1 - probability) / total + z * z / (4 * total * total))
        / denominator
    )
    return centre - margin, centre + margin


def one_sided_binomial_p_value(wins: int, total: int, null: float = 0.5) -> float:
    if total <= 0:
        return 1.0
    if total > 500:
        z_score = (wins - total * null) / math.sqrt(total * null * (1 - null))
        return 0.5 * math.erfc(z_score / math.sqrt(2))
    return min(
        1.0,
        sum(
            math.comb(total, successes)
            * null**successes
            * (1 - null) ** (total - successes)
            for successes in range(wins, total + 1)
        ),
    )


def benjamini_hochberg(p_values: list[float]) -> list[float]:
    if not p_values:
        return []
    order = sorted(range(len(p_values)), key=p_values.__getitem__)
    adjusted = [1.0] * len(p_values)
    running = 1.0
    count = len(p_values)
    for rank_index in range(count - 1, -1, -1):
        original_index = order[rank_index]
        rank = rank_index + 1
        running = min(running, p_values[original_index] * count / rank)
        adjusted[original_index] = running
    return adjusted
