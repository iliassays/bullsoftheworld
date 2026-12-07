"""Second registered TSLA study: fixed-clock context and daily swing diagnostics.

Designed after first-stage discovery/validation failures, before later-period testing.
All variants, including zero-sample cases, are retained. No parameter fitting on test dates.
"""

import argparse
import datetime as dt
import json
from pathlib import Path

import numpy as np

from research.edge_discovery.intraday_level_bounces import benjamini_hochberg
from research.edge_discovery.tsla_data import build, ema, indicators
from research.edge_discovery.tsla_deep_study import (
    execute,
    same_clock_control,
    save,
    statistics,
)

CONTEXTS = (
    "unconditional",
    "rsi_oversold",
    "rsi_moderate",
    "rsi_overbought",
    "rsi_cooldown",
    "rsi_recovery",
    "trend_pullback",
    "trend_rsi_reset",
    "trend_reset_qqq",
    "vwap_reversal",
    "vwap_extended_fade",
    "burst_follow",
    "burst_fade",
    "opening_reversal",
    "gap_follow",
    "gap_fade",
    "daily_trend",
    "daily_countertrend",
    "prior_range_reclaim",
    "prior_extreme_reclaim",
    "qqq_aligned",
    "relative_strength",
    "relative_weakness_fade",
    "range_low_rebound",
)
WINDOWS = ("morning", "midday", "afternoon")
EXITS = ("timed_30m", "timed_60m")
DAILY_RULES = (
    "rsi_extreme_reclaim",
    "rsi_trend_reset",
    "ema9_pullback",
    "ema21_pullback",
    "strong_day_follow",
    "strong_day_fade",
    "prior_extreme_breakout",
    "prior_extreme_reclaim",
)


def context_groups(data, spec):
    t = data["TSLA"]
    f = t["f"]
    q = data["QQQ"]
    qmap = {r["interval_start"]: i for i, r in enumerate(q["rows"])}
    result = {
        "context|" + "|".join((context, direction, window, ex)): []
        for context in CONTEXTS
        for direction in ("long", "short")
        for window in WINDOWS
        for ex in EXITS
    }
    for day, ids in t["sessions"].items():
        if not all(f["valid"][ids]):
            continue
        for position in range(5, len(ids) - 6, 6):
            i = ids[position]
            a = f["atr"][i]
            if not np.isfinite(f["rvol"][i]):
                continue
            window = "morning" if position < 30 else "midday" if position < 54 else "afternoon"
            for direction, s in (("long", 1), ("short", -1)):
                rsi = f["rsi"][i] if s == 1 else 100 - f["rsi"][i]
                previous_rsi = f["rsi"][i - 3] if s == 1 else 100 - f["rsi"][i - 3]
                recent_rsi = (
                    f["rsi"][max(ids[0], i - 12) : i]
                    if s == 1
                    else 100 - f["rsi"][max(ids[0], i - 12) : i]
                )
                vwap_gap = s * (f["c"][i] - f["vwap"][i]) / a
                move = s * (f["c"][i] / f["o"][i - 5] - 1) * 100
                opening = s * (f["c"][ids[2]] / f["o"][ids[0]] - 1) * 100
                qidx = qmap.get(t["rows"][i]["interval_start"])
                qtrend = False
                relative = np.nan
                if qidx is not None and q["f"]["valid"][qidx]:
                    qtrend = s * (q["f"]["c"][qidx] - q["f"]["vwap"][qidx]) > 0
                    relative = (
                        s
                        * (
                            (f["c"][i] / f["session_open"][i] - 1)
                            - (q["f"]["c"][qidx] / q["f"]["session_open"][qidx] - 1)
                        )
                        * 100
                    )
                trend = s * (f["ema9"][i] - f["ema21"][i]) > 0 and vwap_gap > 0
                reset = max(recent_rsi) >= 65 and 40 <= rsi <= 60
                upcandle = s * (f["c"][i] - f["o"][i]) > 0
                level = f["pdl"][i] if s == 1 else f["pdh"][i]
                distance = s * (f["c"][i] - level) / a
                high = max(f["h"][ids[: position + 1]])
                low = min(f["l"][ids[: position + 1]])
                location = (
                    (f["c"][i] - low) / (high - low)
                    if s == 1
                    else (high - f["c"][i]) / (high - low)
                )
                conditions = {
                    "unconditional": True,
                    "rsi_oversold": rsi < 35,
                    "rsi_moderate": 40 <= rsi <= 60,
                    "rsi_overbought": rsi > 70,
                    "rsi_cooldown": reset,
                    "rsi_recovery": previous_rsi < 40 and rsi > previous_rsi and upcandle,
                    "trend_pullback": trend and -0.3 <= s * (f["c"][i] - f["ema9"][i]) / a <= 0.4,
                    "trend_rsi_reset": trend and reset,
                    "trend_reset_qqq": trend and reset and qtrend,
                    "vwap_reversal": vwap_gap > 0 and s * (f["c"][i - 3] - f["vwap"][i - 3]) < 0,
                    "vwap_extended_fade": vwap_gap < -2 and upcandle,
                    "burst_follow": move > 0.6 and f["rvol"][i] > 1.2,
                    "burst_fade": move < -0.6 and f["rvol"][i] > 1.2,
                    "opening_reversal": opening < -0.5 and vwap_gap > 0,
                    "gap_follow": s * f["gap"][i] > 0.5 and vwap_gap > 0,
                    "gap_fade": s * f["gap"][i] < -0.5 and vwap_gap > 0,
                    "daily_trend": f["daily_trend"][i] == (1 if s == 1 else 0),
                    "daily_countertrend": f["daily_trend"][i] == (0 if s == 1 else 1),
                    "prior_range_reclaim": 0.0 < distance < 1.0 and upcandle,
                    "prior_extreme_reclaim": distance > 0 and s * (f["c"][i - 3] - level) < 0,
                    "qqq_aligned": qtrend,
                    "relative_strength": relative > 0.4 and vwap_gap > 0,
                    "relative_weakness_fade": relative < -0.4 and upcandle,
                    "range_low_rebound": location < 0.3 and upcandle,
                }
                signal = dict(
                    signal_index=i,
                    sign=s,
                    direction=direction,
                    session=day,
                    stop=f["c"][i] - s * 1.5 * a,
                    slot=position,
                    rsi=f["rsi"][i],
                    rvol=f["rvol"][i],
                )
                for ex in EXITS:
                    event = execute(t, signal, ex)
                    if event is None:
                        continue
                    event["split"] = spec["date_splits"][day]
                    for context, ok in conditions.items():
                        if ok:
                            result["context|" + "|".join((context, direction, window, ex))].append(
                                event
                            )
    for key, events in result.items():
        retained = []
        free = -1
        for e in events:
            if e["signal_index"] >= free:
                retained.append(e)
                free = e["exit_index"] + 1
        result[key] = retained
    return result


def daily_groups(data, spec):
    rows = data["TSLA"]["daily"]
    f = indicators(rows)
    output = {
        f"daily|{rule}|{direction}|{hold}d": []
        for rule in DAILY_RULES
        for direction in ("long", "short")
        for hold in (1, 3, 5)
    }
    for direction, s in (("long", 1), ("short", -1)):
        c = s * f["c"]
        o = s * f["o"]
        h = f["h"] if s == 1 else -f["l"]
        lows = f["l"] if s == 1 else -f["h"]
        e9 = ema(c, 9)
        e21 = ema(c, 21)
        rsi = f["rsi"] if s == 1 else 100 - f["rsi"]
        for i in range(21, len(rows) - 1):
            day = rows[i]["date"]
            split = spec["date_splits"].get(day)
            if split is None:
                continue
            up = c[i] > o[i]
            confirm = c[i] > h[i - 1]
            trend = e9[i] > e21[i]
            conditions = {
                "rsi_extreme_reclaim": rsi[i - 1] < 30 <= rsi[i],
                "rsi_trend_reset": max(rsi[i - 10 : i]) >= 65
                and 40 <= rsi[i - 1] <= 60
                and rsi[i] > rsi[i - 1]
                and up,
                "ema9_pullback": trend and lows[i] <= e9[i] and c[i] > e9[i] and up,
                "ema21_pullback": trend and lows[i] <= e21[i] and c[i] > e21[i] and up,
                "strong_day_follow": s * (f["c"][i] / f["o"][i] - 1) > 0.02
                and f["v"][i] >= 1.3 * np.median(f["v"][i - 20 : i]),
                "strong_day_fade": s * (f["c"][i] / f["o"][i] - 1) < -0.02
                and f["v"][i] >= 1.3 * np.median(f["v"][i - 20 : i]),
                "prior_extreme_breakout": confirm,
                "prior_extreme_reclaim": lows[i] < lows[i - 1] and c[i] > lows[i - 1] and up,
            }
            for hold in (1, 3, 5):
                end = i + hold
                if end >= len(rows) or spec["date_splits"].get(rows[end]["date"]) != split:
                    continue
                entry = f["o"][i + 1]
                stop = entry - s * 1.5 * f["atr"][i]
                exitprice = f["c"][end]
                exit_i = end
                outcome = "time"
                for j in range(i + 1, end + 1):
                    if s * (f["o"][j] - stop) <= 0:
                        exitprice = f["o"][j]
                        exit_i = j
                        outcome = "stop_gap"
                        break
                    if f["l"][j] <= stop if s == 1 else f["h"][j] >= stop:
                        exitprice = stop
                        exit_i = j
                        outcome = "stop"
                        break
                gross = s * (exitprice - entry) / entry * 100
                mfe = (
                    (max(f["h"][i + 1 : end + 1]) - entry) / entry * 100
                    if s == 1
                    else (entry - min(f["l"][i + 1 : end + 1])) / entry * 100
                )
                mae = (
                    (min(f["l"][i + 1 : end + 1]) - entry) / entry * 100
                    if s == 1
                    else (entry - max(f["h"][i + 1 : end + 1])) / entry * 100
                )
                event = dict(
                    session=day,
                    split=split,
                    signal_index=i,
                    entry_index=i + 1,
                    exit_index=exit_i,
                    entry_at=rows[i + 1]["date"],
                    exit_at=rows[exit_i]["date"],
                    entry=entry,
                    exit=exitprice,
                    stop=stop,
                    sign=s,
                    direction=direction,
                    outcome=outcome,
                    ambiguous=False,
                    gross_pct=gross,
                    net_pct=gross - 0.1,
                    stress_net_pct=gross - 0.2,
                    mfe_60_or_30m_pct=mfe,
                    mae_60_or_30m_pct=mae,
                )
                for rule, ok in conditions.items():
                    if ok:
                        output[f"daily|{rule}|{direction}|{hold}d"].append(event)
    for key, events in output.items():
        retained = []
        free = -1
        for e in events:
            if e["signal_index"] >= free:
                retained.append(e)
                free = e["exit_index"] + 1
        output[key] = retained
    return output


def discover(root):
    data, _ = build(root / "source")
    spec = json.loads((root / "specification.json").read_text())
    register = dict(
        created_at=dt.datetime.now(dt.UTC).isoformat(),
        version="tsla_context_v1",
        contexts=CONTEXTS,
        windows=WINDOWS,
        exits=EXITS,
        daily_rules=DAILY_RULES,
        number_of_variants=len(CONTEXTS) * 3 * 2 * 2 + len(DAILY_RULES) * 2 * 3,
        rule="fixed 30-minute clock; 1.5 completed ATR stop; next open; same costs/splits as first-stage study",
        selection="intraday discovery>=30 events/18 days, validation>=12 events/8 days; daily discovery>=10 events, validation>=5; both positive after 20bps, one per context/direction and at most 6; all failures retained",
    )
    if (root / "context_selection_lock.json").exists():
        raise RuntimeError("Context selection already locked")
    save(root / "context_specification.json", register)
    groups = context_groups(data, spec) | daily_groups(data, spec)
    records = []
    for key, events in groups.items():
        row = {"rule": key}
        for split in ("discovery", "validation"):
            row[split] = statistics([e for e in events if e["split"] == split])
        records.append(row)
    for split in ("discovery", "validation"):
        for row, q in zip(
            records, benjamini_hochberg([r[split]["p"] for r in records]), strict=True
        ):
            row[split]["q_bh"] = q
    passed = []
    for row in records:
        d, v = row["discovery"], row["validation"]
        daily = row["rule"].startswith("daily|")
        if (
            d["n"] >= (10 if daily else 30)
            and v["n"] >= (5 if daily else 12)
            and (daily or (d["days"] >= 18 and v["days"] >= 8))
            and d["mean_stress_pct"] > 0
            and v["mean_stress_pct"] > 0
        ):
            passed.append(
                (
                    min(d["mean_stress_pct"], v["mean_stress_pct"])
                    * np.sqrt(min(d["n"], v["n"], 40)),
                    row,
                )
            )
    passed.sort(key=lambda pair: pair[0], reverse=True)
    selected = []
    seen = set()
    for _score, row in passed:
        pair = "|".join(row["rule"].split("|")[:3])
        if pair in seen:
            continue
        seen.add(pair)
        selected.append(row)
        if len(selected) == 6:
            break
    save(root / "context_discovery_validation.json", records)
    save(
        root / "context_selection_lock.json",
        {"locked_at": dt.datetime.now(dt.UTC).isoformat(), "selected": selected},
    )
    print("Context/daily variants", len(records), "passed", len(passed), "selected", len(selected))
    for row in selected:
        print(
            row["rule"],
            [
                (s, row[s]["n"], round(row[s]["mean_net_pct"], 3), round(row[s]["q_bh"], 3))
                for s in ("discovery", "validation")
            ],
        )
    eligible = [r for r in records if r["discovery"]["n"] >= 20 and r["validation"]["n"] >= 8]
    eligible.sort(
        key=lambda r: min(r["discovery"]["mean_net_pct"], r["validation"]["mean_net_pct"]),
        reverse=True,
    )
    print("Descriptive early-period ranking")
    for row in eligible[:12]:
        print(
            row["rule"],
            [
                (s, row[s]["n"], round(row[s]["mean_net_pct"], 3))
                for s in ("discovery", "validation")
            ],
        )


def evaluate(root):
    data, _ = build(root / "source")
    spec = json.loads((root / "specification.json").read_text())
    lock = json.loads((root / "context_selection_lock.json").read_text())
    groups = context_groups(data, spec) | daily_groups(data, spec)
    results = []
    exports = {}
    for chosen in lock["selected"]:
        key = chosen["rule"]
        events = groups[key]
        test = [e for e in events if e["split"] == "test"]
        row = dict(chosen, test=statistics(test, bootstrap=True))
        row["monthly"] = {
            month: statistics([e for e in events if e["session"].startswith(month)])
            for month in sorted(set(e["session"][:7] for e in events))
        }
        if key.startswith("context|"):
            row["same_clock_control"] = same_clock_control(
                data["TSLA"], test, spec, key.split("|")[-1], "test"
            )
        row["case_study"] = [e for e in events if e["split"] == "case_study"]
        exports[key] = events
        results.append(row)
    for row, q in zip(results, benjamini_hochberg([r["test"]["p"] for r in results]), strict=True):
        row["test"]["q_selected_bh"] = q
    save(root / "context_test_results.json", results)
    save(root / "context_selected_events.json", exports)
    for row in results:
        print(row["rule"], json.dumps(row["test"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["discover", "test"])
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    (discover if args.mode == "discover" else evaluate)(args.root)
