"""Named benchmark diagnostics and sensitivity, without further rule selection."""

import argparse
import json
from pathlib import Path

import numpy as np

from research.edge_discovery.intraday_level_bounces import benjamini_hochberg
from research.edge_discovery.tsla_data import build
from research.edge_discovery.tsla_deep_study import collect, save, signals, statistics

BENCHMARKS = (
    "prior_extreme_bounce|long|base|2R_60m",
    "rsi_cooldown_continuation|long|base|2R_60m",
    "rsi_cooldown_continuation|short|base|2R_60m",
    "ema9_pullback|short|daily_aligned|2R_60m",
    "prior_close_reclaim|short|morning|2R_60m",
    "opening_burst_vwap_failure|short|base|2R_60m",
)


def run(root):
    data, audit = build(root / "source")
    t = data["TSLA"]
    spec = json.loads((root / "specification.json").read_text())
    groups = collect(t, signals(data), spec)
    result = []
    exports = {}
    for key in BENCHMARKS:
        events = groups[key]
        row = {
            "rule": key,
            "role": "descriptive benchmark; not admitted by original selection gate",
        }
        for split in ("discovery", "validation", "test"):
            chosen = [e for e in events if e["split"] == split]
            row[split] = statistics(chosen, bootstrap=True)
            row[split]["cost_sensitivity"] = {
                str(bps): float(np.mean([e["gross_pct"] - bps / 100 for e in chosen]))
                if chosen
                else None
                for bps in (0, 2, 5, 10, 20)
            }
        result.append(row)
        exports[key] = events
    for split in ("discovery", "validation", "test"):
        for row, q in zip(result, benjamini_hochberg([r[split]["p"] for r in result]), strict=True):
            row[split]["q_6_benchmarks_bh"] = q
    save(root / "named_benchmarks.json", result)
    save(root / "named_benchmark_events.json", exports)
    quality = {
        "date_ranges": {},
        "sessions": len(t["sessions"]),
        "complete_sessions": sum(
            day not in audit["TSLA"]["incomplete_or_bad_sessions"] for day in t["sessions"]
        ),
        "valid_current_and_prior_sessions": sum(
            all(t["f"]["valid"][ids]) for ids in t["sessions"].values()
        ),
    }
    for split in ("discovery", "validation", "test", "case_study"):
        days = [d for d, s in spec["date_splits"].items() if s == split]
        quality["date_ranges"][split] = [min(days), max(days), len(days)]
    yesterday = t["sessions"]["2026-10-09"]
    previous = t["sessions"]["2026-10-08"]
    quality["prior_rth"] = {
        k: float(v)
        for k, v in {
            "pdh": max(t["f"]["h"][previous]),
            "pdl": min(t["f"]["l"][previous]),
            "pdc": t["f"]["c"][previous[-1]],
        }.items()
    }
    opening = yesterday[:3]
    quality["oct09_opening"] = {
        "open": float(t["f"]["o"][opening[0]]),
        "orh": float(max(t["f"]["h"][opening])),
        "orl": float(min(t["f"]["l"][opening])),
        "volume": int(sum(t["f"]["v"][opening])),
        "rvol_mean": float(np.mean(t["f"]["rvol"][opening])),
    }
    save(root / "study_summary.json", quality)
    print(json.dumps(quality, indent=2))
    for row in result:
        print(
            row["rule"],
            [
                (s, row[s]["n"], row[s].get("mean_net_pct"), row[s]["cost_sensitivity"])
                for s in ("discovery", "validation", "test")
            ],
        )
    print("Oct9 selected examples:")
    cases = json.loads((root / "oct09_candidates.json").read_text())
    for e in cases:
        if e["family"] in (
            "opening_burst_continuation",
            "opening_burst_vwap_failure",
            "rsi_cooldown_continuation",
            "ema9_pullback",
        ):
            print(
                e["family"],
                e["direction"],
                e["signal_known_at"],
                e["entry"],
                e["stop"],
                e["exit"],
                e["outcome"],
                e["net_pct"],
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    run(p.parse_args().root)
