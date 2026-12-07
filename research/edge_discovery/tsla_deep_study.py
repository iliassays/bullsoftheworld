"""Bounded TSLA-only rule search with chronological selection and a locked later test.

Research artifacts only. All fills follow a completed signal bar. No live signals or orders.
"""

import argparse
import datetime as dt
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.stats import t as student_t

from research.edge_discovery.intraday_level_bounces import benjamini_hochberg
from research.edge_discovery.tsla_data import build

FAMILIES = (
    "opening_burst_continuation",
    "opening_burst_vwap_failure",
    "opening_burst_midpoint_failure",
    "or15_breakout",
    "or15_break_retest",
    "or15_failed_breakout",
    "prior_extreme_bounce",
    "prior_extreme_breakout",
    "prior_close_reclaim",
    "vwap_reclaim",
    "vwap_trend_pullback",
    "ema9_pullback",
    "ema21_pullback",
    "rsi_extreme_reversal",
    "rsi_cooldown_continuation",
    "impulse_pullback",
    "volume_climax_reversal",
    "vwap_extension_reversal",
    "compression_breakout",
)
FILTERS = ("base", "morning", "volume", "daily_aligned", "qqq_aligned")
EXITS = ("2R_60m", "timed_30m")
BASE_COST = 0.10  # percentage points, round trip; sensitivity assumption, not measured quotes
STRESS_COST = 0.20


def clean(value):
    if isinstance(value, np.ndarray):
        return [clean(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [clean(v) for v in value]
    return value


def save(path, value):
    Path(path).write_text(json.dumps(clean(value), indent=2, allow_nan=False))


def specification(data):
    days = list(data["TSLA"]["sessions"])
    n = len(days)
    # The motivating October 9 session is a case study, never a validation event.
    split = {
        day: (
            "discovery"
            if i < int(n * 0.6)
            else "validation"
            if i < int(n * 0.8)
            else "case_study"
            if day == "2026-10-09"
            else "test"
        )
        for i, day in enumerate(days)
    }
    return {
        "version": "tsla_deep_v1",
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
        "families": FAMILIES,
        "filters": FILTERS,
        "exits": EXITS,
        "directions": ["long", "short"],
        "registered_intraday_variants": len(FAMILIES) * len(FILTERS) * len(EXITS) * 2,
        "date_splits": split,
        "costs_roundtrip_bps": [10, 20],
        "execution": "next 5m bar open; structural stop plus .1 previous ATR; stop first if both barriers in same bar; adverse gap at open; no overnight; no overlap within a rule",
        "selection": "discovery >=25 trades on >=18 days, positive mean after 20bps; validation >=10 trades on >=8 days, positive mean after 20bps; choose at most one variant per family/direction and up to 8 pairs ranked by worst discovery/validation stressed mean times sqrt(smaller count capped at 40)",
        "validation": "daily-clustered uncertainty and BH correction across all 380 discovery and validation tests; final test results only after shortlist locked; test small sample or corrected p>=.05 cannot claim validated edge",
        "caveats": [
            "reconstructed historical bars (backfilled October 10); not as-known live replay",
            "later chronological data was partially inspected in earlier research; it is not a pristine never-used holdout",
            "no measured spread or options fill history; underlying returns only",
            "VWAP uses HLC3 weighted by bar volume because trade-weighted bar VWAP is absent",
            "prior levels use prior completed RTH intraday aggregates; daily indicators use preceding daily rows",
        ],
    }


def signals(data):
    t = data["TSLA"]
    f = t["f"]
    rows = t["rows"]
    q = data["QQQ"]
    q_by_time = {r["interval_start"]: i for i, r in enumerate(q["rows"])}
    output = []
    for day, ids in t["sessions"].items():
        if not all(f["valid"][ids]):
            continue
        for position in range(2, len(ids) - 1):
            i = ids[position]
            prev = i - 1
            atr = f["atr"][prev]
            if not np.isfinite(atr) or atr <= 0 or not np.isfinite(f["rvol"][i]):
                continue
            for direction, s in (("long", 1), ("short", -1)):
                c = s * f["c"]
                o = s * f["o"]
                h = f["h"] if s == 1 else -f["l"]
                lows = f["l"] if s == 1 else -f["h"]
                vwap = s * f["vwap"]
                e9 = s * f["ema9"]
                e21 = s * f["ema21"]
                rsi = f["rsi"] if s == 1 else 100 - f["rsi"]
                or_high = f["orh"][i] if s == 1 else -f["orl"][i]
                or_low = f["orl"][i] if s == 1 else -f["orh"][i]
                support = f["pdl"][i] if s == 1 else -f["pdh"][i]
                resistance = f["pdh"][i] if s == 1 else -f["pdl"][i]
                conditions = {}
                default_stop = min(lows[max(ids[0], i - 2) : i + 1]) - 0.1 * atr
                confirm = c[i] > h[prev] and c[i] > o[i]
                # Opening candle comparisons only become available at 09:45.
                opening_move = (f["c"][ids[2]] / f["o"][ids[0]] - 1) * 100
                opening_rvol = float(np.mean(f["rvol"][ids[:3]]))
                if position == 2 and s * opening_move >= 0.5 and opening_rvol >= 1.5:
                    conditions["opening_burst_continuation"] = min(lows[ids[:3]]) - 0.1 * atr
                if 3 <= position <= 24 and -s * opening_move >= 0.5 and opening_rvol >= 1.5:
                    if c[prev] <= vwap[prev] and c[i] > vwap[i] and c[i] > h[prev]:
                        conditions["opening_burst_vwap_failure"] = default_stop
                    midpoint = (or_high + or_low) / 2
                    if c[prev] <= midpoint < c[i] and c[i] > h[prev]:
                        conditions["opening_burst_midpoint_failure"] = default_stop
                if 3 <= position <= 24 and c[prev] <= or_high < c[i] and f["rvol"][i] >= 1.2:
                    conditions["or15_breakout"] = min(lows[i - 1 : i + 1]) - 0.1 * atr
                if position >= 5 and position <= 42:
                    if (
                        max(c[max(ids[0] + 3, i - 6) : i]) > or_high + 0.2 * atr
                        and c[prev] > or_high
                        and lows[i] <= or_high + 0.15 * atr
                        and c[i] > or_high
                        and confirm
                    ):
                        conditions["or15_break_retest"] = min(lows[i - 1 : i + 1]) - 0.1 * atr
                    if (
                        min(lows[max(ids[0] + 3, i - 6) : i]) < or_low - 0.2 * atr
                        and c[prev] <= or_low < c[i]
                        and f["rvol"][i] >= 1.2
                    ):
                        conditions["or15_failed_breakout"] = default_stop
                if (
                    c[prev] >= support
                    and lows[i] <= support + 0.15 * atr
                    and c[i] > support
                    and c[i] > o[i]
                ):
                    conditions["prior_extreme_bounce"] = lows[i] - 0.1 * atr
                if c[prev] <= resistance < c[i] and f["rvol"][i] >= 1.2:
                    conditions["prior_extreme_breakout"] = default_stop
                pdc = s * f["pdc"][i]
                if c[prev] <= pdc < c[i] and confirm:
                    conditions["prior_close_reclaim"] = default_stop
                if position >= 6:
                    if c[prev] <= vwap[prev] and c[i] > vwap[i] and confirm:
                        conditions["vwap_reclaim"] = default_stop
                    if (
                        all(c[i - 5 : i - 1] > vwap[i - 5 : i - 1])
                        and lows[i] <= vwap[i] + 0.15 * atr
                        and c[i] > vwap[i]
                        and confirm
                        and e9[i] > e21[i]
                    ):
                        conditions["vwap_trend_pullback"] = default_stop
                    for length, e in ((9, e9), (21, e21)):
                        if (
                            e9[i] > e21[i]
                            and c[i] > vwap[i]
                            and lows[prev] <= e[prev] + 0.15 * atr
                            and c[prev] >= e21[prev] - 0.3 * atr
                            and confirm
                        ):
                            conditions[f"ema{length}_pullback"] = default_stop
                    if rsi[prev] < 30 <= rsi[i] and confirm:
                        conditions["rsi_extreme_reversal"] = default_stop
                    if (
                        max(rsi[max(ids[0], i - 12) : prev]) >= 65
                        and 40 <= rsi[prev] <= 60
                        and rsi[i] > rsi[prev]
                        and confirm
                    ):
                        conditions["rsi_cooldown_continuation"] = default_stop
                    extension = vwap[prev] - c[prev]
                    if extension >= 1.5 * atr and confirm:
                        conditions["vwap_extension_reversal"] = default_stop
                    span = h[prev] - lows[prev]
                    if (
                        f["rvol"][prev] >= 2
                        and span >= 1.8 * atr
                        and (c[prev] - lows[prev]) / span >= 0.6
                        and vwap[prev] - lows[prev] >= atr
                        and confirm
                    ):
                        conditions["volume_climax_reversal"] = default_stop
                    compressed_high = max(h[i - 6 : i])
                    compressed_low = min(lows[i - 6 : i])
                    if (
                        compressed_high - compressed_low <= 2 * atr
                        and c[i] > compressed_high
                        and f["rvol"][i] >= 1.5
                    ):
                        conditions["compression_breakout"] = compressed_low - 0.1 * atr
                # Freeze an impulse before the pullback and retain all subsequent extrema.
                if position >= 9 and confirm:
                    for end in range(i - 2, max(ids[0] + 5, i - 9) - 1, -1):
                        start = end - 5
                        base_atr = f["atr"][start - 1]
                        move = c[end] - o[start]
                        high = max(h[start : end + 1])
                        low = min(lows[start : end + 1])
                        span = high - low
                        pb_low = min(lows[end + 1 : i + 1])
                        pb_high = max(h[end + 1 : i + 1])
                        depth = (high - pb_low) / span if span > 0 else -1
                        if (
                            move / abs(o[start]) * 100 >= 0.6
                            and move >= 1.8 * base_atr
                            and np.mean(f["rvol"][start : end + 1]) >= 1.2
                            and 0.25 <= depth <= 0.65
                            and pb_low > low
                            and pb_high <= high + 0.1 * atr
                            and np.mean(f["v"][end + 1 : i]) < np.mean(f["v"][start : end + 1])
                        ):
                            conditions["impulse_pullback"] = pb_low - 0.1 * atr
                            break
                qi = q_by_time.get(rows[i]["interval_start"])
                qqq_aligned = (
                    qi is not None
                    and q["f"]["valid"][qi]
                    and s * (q["f"]["c"][qi] - q["f"]["vwap"][qi]) > 0
                    and s * (q["f"]["ema9"][qi] - q["f"]["ema21"][qi]) > 0
                )
                filters = ["base"]
                if position < 30:
                    filters.append("morning")
                if f["rvol"][i] >= 1.5:
                    filters.append("volume")
                if f["daily_trend"][i] == (1 if s == 1 else 0):
                    filters.append("daily_aligned")
                if qqq_aligned:
                    filters.append("qqq_aligned")
                for family, stop in conditions.items():
                    output.append(
                        {
                            "family": family,
                            "direction": direction,
                            "sign": s,
                            "signal_index": i,
                            "session": day,
                            "stop": s * stop,
                            "filters": filters,
                            "rsi": f["rsi"][i],
                            "rvol": f["rvol"][i],
                            "vwap": f["vwap"][i],
                            "slot": position,
                        }
                    )
    return output


def execute(t, signal, exit_key, delay=0):
    f = t["f"]
    i = signal["signal_index"] + 1 + delay
    s = signal["sign"]
    if i >= len(t["rows"]) or t["rows"][i]["session_date"] != signal["session"]:
        return None
    entry = f["o"][i]
    stop = signal["stop"]
    risk = s * (entry - stop)
    if not 0.0015 <= risk / entry <= 0.018:
        return None
    horizon = 12 if exit_key in ("2R_60m", "timed_60m") else 6
    end = i + horizon - 1
    if end >= len(t["rows"]) or t["rows"][end]["session_date"] != signal["session"]:
        return None
    target = entry + s * 2 * risk if exit_key == "2R_60m" else None
    result = "time"
    price = f["c"][end]
    exit_i = end
    ambiguous = False
    for j in range(i, end + 1):
        # Gap through stop: cannot assume a fill at the old stop price.
        if s * (f["o"][j] - stop) <= 0:
            price = f["o"][j]
            result = "stop_gap"
            exit_i = j
            break
        stop_hit = f["l"][j] <= stop if s == 1 else f["h"][j] >= stop
        target_hit = target is not None and (f["h"][j] >= target if s == 1 else f["l"][j] <= target)
        if stop_hit:
            price = stop
            result = "stop"
            exit_i = j
            ambiguous = bool(target_hit)
            break
        if target_hit:
            price = target
            result = "target"
            exit_i = j
            break
    gross = s * (price - entry) / entry * 100
    max_fav = (
        (max(f["h"][i : end + 1]) - entry) / entry * 100
        if s == 1
        else (entry - min(f["l"][i : end + 1])) / entry * 100
    )
    max_adv = (
        (min(f["l"][i : end + 1]) - entry) / entry * 100
        if s == 1
        else (entry - max(f["h"][i : end + 1])) / entry * 100
    )
    return dict(
        signal,
        entry_index=i,
        exit_index=exit_i,
        entry_at=t["rows"][i]["interval_start"],
        signal_known_at=(
            t["rows"][signal["signal_index"]]["local"] + dt.timedelta(minutes=5)
        ).isoformat(),
        exit_at=t["rows"][exit_i]["interval_start"],
        entry=entry,
        exit=price,
        risk=risk,
        target=target,
        outcome=result,
        ambiguous=ambiguous,
        gross_pct=gross,
        net_pct=gross - BASE_COST,
        stress_net_pct=gross - STRESS_COST,
        net_r=(gross - BASE_COST) / (risk / entry * 100),
        mfe_60_or_30m_pct=max_fav,
        mae_60_or_30m_pct=max_adv,
    )


def collect(t, signals_, spec):
    groups = defaultdict(list)
    for signal in signals_:
        for exit_key in EXITS:
            trade = execute(t, signal, exit_key)
            if trade is None:
                continue
            for filter_ in signal["filters"]:
                key = "|".join((signal["family"], signal["direction"], filter_, exit_key))
                groups[key].append(dict(trade, split=spec["date_splits"][signal["session"]]))
    # Registry includes zero-event and rejected variants.
    result = {}
    for family in FAMILIES:
        for direction in ("long", "short"):
            for filt in FILTERS:
                for ex in EXITS:
                    key = "|".join((family, direction, filt, ex))
                    retained = []
                    next_free = -1
                    for trade in sorted(groups[key], key=lambda e: e["entry_index"]):
                        if trade["signal_index"] >= next_free:
                            retained.append(trade)
                            next_free = trade["exit_index"] + 1
                    result[key] = retained
    return result


def statistics(trades, bootstrap=False):
    n = len(trades)
    if not n:
        return {"n": 0, "days": 0, "mean_net_pct": None, "mean_stress_pct": None, "p": 1.0}
    net = np.array([e["net_pct"] for e in trades])
    stress = np.array([e["stress_net_pct"] for e in trades])
    groups = defaultdict(list)
    for e in trades:
        groups[e["session"]].append(e["net_pct"])
    # Cluster-robust uncertainty for the event-weighted mean; cluster by trading session.
    sums = np.array([sum(v) for v in groups.values()])
    counts = np.array([len(v) for v in groups.values()])
    g = len(groups)
    residual = sums - counts * net.mean()
    se = np.sqrt(g / (g - 1) * sum(residual**2)) / n if g > 1 else float("inf")
    p = float(student_t.sf(net.mean() / se, g - 1)) if g > 1 and se > 0 else 1.0
    ci = (
        (
            net.mean() - student_t.ppf(0.975, g - 1) * se,
            net.mean() + student_t.ppf(0.975, g - 1) * se,
        )
        if g > 1
        else (None, None)
    )
    if bootstrap and g > 1:
        rng = np.random.default_rng(1072026)
        samples = rng.integers(0, g, (5000, g))
        means = sums[samples].sum(axis=1) / counts[samples].sum(axis=1)
        ci = tuple(np.quantile(means, [0.025, 0.975]))
    ordered = sorted(net)
    no_top = ordered[:-3] if n > 3 else []
    equity = np.r_[0.0, np.cumsum(net)]
    return {
        "n": n,
        "days": g,
        "mean_net_pct": float(net.mean()),
        "median_net_pct": float(np.median(net)),
        "mean_stress_pct": float(stress.mean()),
        "positive_fraction": float(np.mean(net > 0)),
        "profit_factor": float(net[net > 0].sum() / -net[net < 0].sum())
        if (net < 0).any()
        else None,
        "ci95_pct": ci,
        "p": p,
        "median_mfe_pct": float(np.median([e["mfe_60_or_30m_pct"] for e in trades])),
        "median_mae_pct": float(np.median([e["mae_60_or_30m_pct"] for e in trades])),
        "worst_trade_pct": float(net.min()),
        "mean_excluding_best3_pct": float(np.mean(no_top)) if no_top else None,
        "ambiguous": sum(e["ambiguous"] for e in trades),
        "sum_equal_notional_pct": float(net.sum()),
        "max_cumulative_drawdown_pct": float(min(equity - np.maximum.accumulate(equity))),
    }


def discover(root):
    data, audit = build(root / "source")
    spec = specification(data)
    spec_path = root / "specification.json"
    if spec_path.exists():
        spec = json.loads(spec_path.read_text())
    else:
        save(spec_path, spec)
    signals_ = signals(data)
    groups = collect(data["TSLA"], signals_, spec)
    save(root / "audit.json", audit)
    records = []
    for key, trades in groups.items():
        row = {"rule": key}
        for split in ("discovery", "validation"):
            row[split] = statistics([e for e in trades if e["split"] == split])
        records.append(row)
    for split in ("discovery", "validation"):
        q = benjamini_hochberg([r[split]["p"] for r in records])
        for row, value in zip(records, q, strict=True):
            row[split]["q_bh"] = value
    eligible = []
    for row in records:
        d, v = row["discovery"], row["validation"]
        if (
            d["n"] >= 25
            and d["days"] >= 18
            and v["n"] >= 10
            and v["days"] >= 8
            and d["mean_stress_pct"] > 0
            and v["mean_stress_pct"] > 0
        ):
            score = min(d["mean_stress_pct"], v["mean_stress_pct"]) * np.sqrt(
                min(d["n"], v["n"], 40)
            )
            eligible.append((score, row))
    eligible.sort(key=lambda pair: pair[0], reverse=True)
    selected = []
    pairs = set()
    for score, row in eligible:
        pair = "|".join(row["rule"].split("|")[:2])
        if pair in pairs:
            continue
        pairs.add(pair)
        selected.append(
            {
                "rule": row["rule"],
                "score": score,
                "discovery": row["discovery"],
                "validation": row["validation"],
            }
        )
        if len(selected) >= 8:
            break
    lock = {
        "locked_at": dt.datetime.now(dt.UTC).isoformat(),
        "spec_sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
        "total_variants": len(records),
        "selected": selected,
        "prior_test_exposure": spec["caveats"][1],
    }
    lock_path = root / "selection_lock.json"
    if lock_path.exists():
        raise RuntimeError("Selection already locked; no overwrite")
    save(root / "discovery_validation.json", records)
    save(lock_path, lock)
    print("Registered", len(records), "variants; selected", len(selected))
    for row in selected:
        print(
            row["rule"],
            "discovery",
            row["discovery"]["n"],
            round(row["discovery"]["mean_net_pct"], 3),
            "validation",
            row["validation"]["n"],
            round(row["validation"]["mean_net_pct"], 3),
            "val q",
            round(row["validation"]["q_bh"], 3),
        )
    for family in FAMILIES:
        base = [
            r
            for r in records
            if r["rule"].startswith(family + "|")
            and "|base|" in r["rule"]
            and "2R_60m" in r["rule"]
        ]
        print(
            "BASE",
            family,
            [
                (
                    r["rule"].split("|")[1],
                    r["discovery"]["n"],
                    r["discovery"]["mean_net_pct"],
                    r["validation"]["n"],
                    r["validation"]["mean_net_pct"],
                )
                for r in base
            ],
        )


def same_clock_control(t, events, spec, exit_key, split):
    """Unconditional next-open same-time TSLA paths, matching each event's risk percentage."""
    all_controls = []
    differences = []
    for event in events:
        controls = []
        for day, ids in t["sessions"].items():
            if (
                spec["date_splits"][day] != split
                or day == event["session"]
                or not all(t["f"]["valid"][ids])
            ):
                continue
            pos = event["slot"]
            if pos + 1 >= len(ids):
                continue
            entry = t["f"]["o"][ids[pos + 1]]
            mock = dict(
                event,
                session=day,
                signal_index=ids[pos],
                stop=entry - event["sign"] * entry * event["risk"] / event["entry"],
            )
            result = execute(t, mock, exit_key)
            if result:
                controls.append(result["net_pct"])
        if controls:
            baseline = float(np.mean(controls))
            all_controls.append(baseline)
            differences.append(
                dict(
                    event,
                    net_pct=event["net_pct"] - baseline,
                    stress_net_pct=event["stress_net_pct"] - baseline,
                )
            )
    return {
        "mean_control_pct": float(np.mean(all_controls)) if all_controls else None,
        "excess": statistics(differences, bootstrap=True),
    }


def evaluate(root):
    spec = json.loads((root / "specification.json").read_text())
    lock = json.loads((root / "selection_lock.json").read_text())
    assert (
        hashlib.sha256((root / "specification.json").read_bytes()).hexdigest()
        == lock["spec_sha256"]
    )
    data, _ = build(root / "source")
    t = data["TSLA"]
    raw_signals = signals(data)
    groups = collect(t, raw_signals, spec)
    results = []
    exports = {}
    for selected in lock["selected"]:
        key = selected["rule"]
        events = groups[key]
        ex = key.split("|")[-1]
        row = {
            "rule": key,
            "discovery": selected["discovery"],
            "validation": selected["validation"],
        }
        test = [e for e in events if e["split"] == "test"]
        row["test"] = statistics(test, bootstrap=True)
        row["same_clock_control"] = same_clock_control(t, test, spec, ex, "test")
        delayed = []
        free = -1
        for e in events:
            if e["split"] != "test" or e["signal_index"] < free:
                continue
            d = execute(t, e, ex, delay=1)
            if d:
                delayed.append(d)
                free = d["exit_index"] + 1
        row["test_one_bar_delayed"] = statistics(delayed, bootstrap=True)
        row["monthly"] = {
            month: statistics([e for e in events if e["session"].startswith(month)])
            for month in sorted(set(e["session"][:7] for e in events))
        }
        row["case_study"] = [e for e in events if e["split"] == "case_study"]
        results.append(row)
        exports[key] = events
    q = benjamini_hochberg([r["test"]["p"] for r in results])
    for row, value in zip(results, q, strict=True):
        row["test"]["q_selected_bh"] = value
    save(root / "test_results.json", results)
    save(root / "selected_events.json", exports)
    # Explicitly descriptive case reconstruction: does not select rules.
    yesterday = []
    for e in raw_signals:
        if e["session"] == "2026-10-09":
            r = execute(t, e, "2R_60m")
            if r:
                yesterday.append(r)
    save(root / "oct09_candidates.json", yesterday)
    for row in results:
        print(
            row["rule"],
            json.dumps(clean(row["test"])),
            "control",
            json.dumps(clean(row["same_clock_control"])),
        )
    print("Oct9 raw examples", len(yesterday))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["discover", "test"])
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    (discover if args.mode == "discover" else evaluate)(args.root)
