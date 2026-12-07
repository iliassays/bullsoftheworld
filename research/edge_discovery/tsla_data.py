"""Canonical snapshot audit and causal features, separate from research outcomes."""

import datetime as dt
import json
from collections import Counter, defaultdict, deque
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from bulls.market_data.calendar import is_trading_day, market_close_on

ET = ZoneInfo("America/New_York")


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines()]


def wilder(values, period):
    output = np.full(len(values), np.nan)
    if len(values) < period:
        return output
    output[period - 1] = np.mean(values[:period])
    for i in range(period, len(values)):
        output[i] = (output[i - 1] * (period - 1) + values[i]) / period
    return output


def ema(values, period):
    output = np.empty(len(values))
    output[0] = values[0]
    for i in range(1, len(values)):
        output[i] = output[i - 1] + 2 / (period + 1) * (values[i] - output[i - 1])
    return output


def indicators(rows):
    o, h, lows, c, v = [
        np.array([r[k] for r in rows], dtype=float)
        for k in ("open", "high", "low", "close", "volume")
    ]
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - lows, np.maximum(abs(h - pc), abs(lows - pc)))
    diff = np.diff(c)
    gains, losses = wilder(np.maximum(diff, 0), 14), wilder(np.maximum(-diff, 0), 14)
    ratio = np.divide(
        gains, gains + losses, out=np.full(len(gains), 0.5), where=(gains + losses) > 0
    )
    rsi = np.r_[np.nan, 100 * ratio]
    rsi[:14] = np.nan
    return dict(
        o=o,
        h=h,
        l=lows,
        c=c,
        v=v,
        atr=wilder(tr, 14),
        rsi=rsi,
        ema9=ema(c, 9),
        ema21=ema(c, 21),
        ema50=ema(c, 50),
    )


def build(source):
    raw = read_rows(Path(source) / "intraday.jsonl")
    daily = read_rows(Path(source) / "daily.jsonl")
    grouped = defaultdict(list)
    for row in raw:
        row["local"] = dt.datetime.fromisoformat(row["interval_start"]).astimezone(ET)
        grouped[row["code"]].append(row)
    data, audit = {}, {}
    for code, rows in grouped.items():
        rows.sort(key=lambda r: r["interval_start"])
        sessions = defaultdict(list)
        for i, r in enumerate(rows):
            sessions[r["session_date"]].append(i)
        n = len(rows)
        f = indicators(rows)
        for key in (
            "slot",
            "session_open",
            "vwap",
            "rvol",
            "pdh",
            "pdl",
            "pdc",
            "orh",
            "orl",
            "gap",
            "daily_rsi",
            "daily_trend",
            "daily_atr",
        ):
            f[key] = np.full(n, np.nan)
        f["valid"] = np.ones(n, dtype=bool)
        slot_hist = defaultdict(lambda: deque(maxlen=20))
        daily_rows = [r for r in daily if r["code"] == code]
        daily_f = indicators(daily_rows)
        daily_ema20 = ema(daily_f["c"], 20)
        daily_by_date = {r["date"]: (j, r) for j, r in enumerate(daily_rows)}
        bad_days = {}
        prior = None
        comparisons = []
        for day, ids in sessions.items():
            date = dt.date.fromisoformat(day)
            close = market_close_on(date, "US")
            expected = int((close.hour * 60 + close.minute - 570) / 5)
            slots = [
                int((rows[i]["local"].hour * 60 + rows[i]["local"].minute - 570) / 5) for i in ids
            ]
            valid = slots == list(range(expected)) and is_trading_day(date, market="US")
            issues = []
            if not valid:
                issues.append(f"expected {expected} consecutive RTH bars, got {len(ids)}")
            if any(
                not (
                    r["low"]
                    <= min(r["open"], r["close"])
                    <= max(r["open"], r["close"])
                    <= r["high"]
                )
                or r["volume"] <= 0
                for r in (rows[i] for i in ids)
            ):
                valid = False
                issues.append("invalid OHLC or nonpositive volume")
            if issues:
                bad_days[day] = issues
            pv = 0.0
            cumvol = 0.0
            if prior:
                pid = sessions[prior]
                prior_values = (max(f["h"][pid]), min(f["l"][pid]), f["c"][pid[-1]])
                daily_prior = daily_by_date.get(prior)
            else:
                prior_values = None
                daily_prior = None
            for slot, i in zip(slots, ids, strict=True):
                f["valid"][i] = valid and (prior is not None and prior not in bad_days)
                f["slot"][i] = slot
                f["session_open"][i] = f["o"][ids[0]]
                native = rows[i].get("interval_vwap")
                typical = (
                    native
                    if native is not None and f["l"][i] <= native <= f["h"][i]
                    else (f["h"][i] + f["l"][i] + f["c"][i]) / 3
                )
                pv += typical * f["v"][i]
                cumvol += f["v"][i]
                f["vwap"][i] = pv / cumvol
                hist = slot_hist[slot]
                if len(hist) >= 10:
                    f["rvol"][i] = f["v"][i] / np.median(hist)
                if prior_values:
                    f["pdh"][i], f["pdl"][i], f["pdc"][i] = prior_values
                    f["gap"][i] = (f["session_open"][i] / prior_values[2] - 1) * 100
                if slot >= 2:
                    f["orh"][i] = max(f["h"][ids[:3]])
                    f["orl"][i] = min(f["l"][ids[:3]])
                if daily_prior:
                    dj, dr = daily_prior
                    f["daily_rsi"][i] = daily_f["rsi"][dj]
                    f["daily_trend"][i] = float(dr["close"] > daily_ema20[dj])
                    f["daily_atr"][i] = daily_f["atr"][dj]
            if valid:
                for slot, i in zip(slots, ids, strict=True):
                    slot_hist[slot].append(f["v"][i])
            if day in daily_by_date:
                _, dr = daily_by_date[day]
                comparisons.append(
                    {
                        "date": day,
                        "intraday_close": float(f["c"][ids[-1]]),
                        "daily_close": dr["close"],
                        "close_diff_pct": float((f["c"][ids[-1]] / dr["close"] - 1) * 100),
                        "high_diff_pct": float((max(f["h"][ids]) / dr["high"] - 1) * 100),
                        "low_diff_pct": float((min(f["l"][ids]) / dr["low"] - 1) * 100),
                        "volume_ratio": float(sum(f["v"][ids]) / dr["volume"])
                        if dr["volume"]
                        else None,
                    }
                )
            prior = day
        data[code] = {"rows": rows, "f": f, "sessions": dict(sessions), "daily": daily_rows}
        audit[code] = {
            "rows": n,
            "sessions": len(sessions),
            "start": min(sessions),
            "end": max(sessions),
            "incomplete_or_bad_sessions": bad_days,
            "source_counts": dict(Counter(r["source"] for r in rows)),
            "quality_counts": dict(Counter(r["data_quality"] for r in rows)),
            "daily_comparison": comparisons,
            "max_abs_close_discrepancy_pct": max(abs(x["close_diff_pct"]) for x in comparisons),
            "median_abs_close_discrepancy_pct": float(
                np.median([abs(x["close_diff_pct"]) for x in comparisons])
            ),
            "bar_vwap_available": sum(r.get("interval_vwap") is not None for r in rows),
            "known_at_first": min(r["known_at"] for r in rows),
            "known_at_last": max(r["known_at"] for r in rows),
        }
    return data, audit


if __name__ == "__main__":
    import sys

    d, a = build(sys.argv[1])
    Path(sys.argv[1]).parent.joinpath("audit.json").write_text(json.dumps(a, indent=2))
    for code, x in a.items():
        print(code, json.dumps({k: v for k, v in x.items() if k != "daily_comparison"}))
    t = d["TSLA"]
    for i in t["sessions"]["2026-10-09"]:
        print(
            t["rows"][i]["local"].strftime("%H:%M"),
            " ".join(
                f"{k}={t['f'][k][i]:.2f}" for k in ("o", "h", "l", "c", "v", "rvol", "rsi", "vwap")
            ),
        )
