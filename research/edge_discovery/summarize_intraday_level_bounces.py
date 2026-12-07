"""Create concise research tables from an intraday level-bounce event ledger."""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import statistics
from collections import defaultdict
from pathlib import Path

from research.edge_discovery.intraday_level_bounces import (
    benjamini_hochberg,
    one_sided_binomial_p_value,
    wilson_interval,
)


def _float(row: dict[str, str], key: str) -> float | None:
    value = row.get(key, "")
    return float(value) if value not in {"", "None"} else None


def _median(rows: list[dict[str, str]], key: str) -> float | None:
    values = [value for row in rows if (value := _float(row, key)) is not None]
    return statistics.median(values) if values else None


def _stats(rows: list[dict[str, str]]) -> dict[str, float | int | None]:
    wins = sum(row["outcome"] == "win" for row in rows)
    clear_losses = sum(row["outcome"] == "loss" for row in rows)
    ambiguous = sum(row["outcome"] == "ambiguous_loss" for row in rows)
    misses = clear_losses + ambiguous
    resolved = wins + misses
    ordered_resolved = wins + clear_losses
    low, high = wilson_interval(wins, resolved)
    return {
        "events": len(rows),
        "wins": wins,
        "misses": misses,
        "clear_losses": clear_losses,
        "ambiguous": ambiguous,
        "ambiguous_rate": ambiguous / len(rows) if rows else None,
        "timeouts": sum(row["outcome"] == "timeout" for row in rows),
        "resolved": resolved,
        "win_rate": wins / resolved if resolved else None,
        "ordered_resolved": ordered_resolved,
        "ordered_win_rate": wins / ordered_resolved if ordered_resolved else None,
        "ci_low": low if resolved else None,
        "ci_high": high if resolved else None,
        "p": one_sided_binomial_p_value(wins, resolved),
        "median_return_30m": _median(rows, "close_return_30m"),
        "median_mfe_30m": _median(rows, "mfe_30m"),
        "median_mae_30m": _median(rows, "mae_30m"),
        "median_return_60m": _median(rows, "close_return_60m"),
        "median_touch_volume_ratio": _median(rows, "touch_volume_ratio"),
        "median_reaction_volume_ratio": _median(rows, "reaction_volume_ratio"),
    }


def _pct(value: float | int | None) -> str:
    return "—" if value is None else f"{float(value) * 100:.2f}%"


def _number(value: float | int | None) -> str:
    return "—" if value is None else f"{float(value):.2f}x"


def _read_events(path: Path) -> list[dict[str, str]]:
    with gzip.open(path, "rt", newline="") as handle:
        return list(csv.DictReader(handle))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _aggregate_patterns(events: list[dict[str, str]]) -> list[dict[str, object]]:
    groups: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for event in events:
        groups[(event["level_name"], event["side"], event["split"])].append(event)
    keys = sorted({(level, side) for level, side, _ in groups})
    rows = []
    holdout_p = []
    for level, side in keys:
        discovery = _stats(groups.get((level, side, "discovery"), []))
        holdout = _stats(groups.get((level, side, "holdout"), []))
        row = {
            "level": level,
            "side": side,
            "discovery_events": discovery["events"],
            "discovery_win_rate": discovery["win_rate"],
            "discovery_return_30m": discovery["median_return_30m"],
            "holdout_events": holdout["events"],
            "holdout_resolved": holdout["resolved"],
            "holdout_win_rate": holdout["win_rate"],
            "holdout_ci_low": holdout["ci_low"],
            "holdout_return_30m": holdout["median_return_30m"],
            "holdout_mfe_30m": holdout["median_mfe_30m"],
            "holdout_touch_volume": holdout["median_touch_volume_ratio"],
            "holdout_p": holdout["p"],
        }
        rows.append(row)
        holdout_p.append(float(holdout["p"]))
    for row, q_value in zip(rows, benjamini_hochberg(holdout_p), strict=True):
        row["holdout_fdr_q"] = q_value
    return sorted(rows, key=lambda row: float(row["holdout_fdr_q"]))


def _volume_patterns(events: list[dict[str, str]]) -> list[dict[str, object]]:
    groups: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for event in events:
        if event["split"] != "holdout" or event["volume_bucket"] == "unavailable":
            continue
        groups[(event["level_name"], event["side"], event["volume_bucket"])].append(event)
    rows = []
    for (level, side, bucket), group in groups.items():
        stats = _stats(group)
        if int(stats["resolved"]) < 100:
            continue
        rows.append(
            {
                "level": level,
                "side": side,
                "volume_bucket": bucket,
                **stats,
            }
        )
    return sorted(
        rows,
        key=lambda row: (
            str(row["level"]),
            str(row["side"]),
            {"low": 0, "normal": 1, "high": 2}[str(row["volume_bucket"])],
        ),
    )


def _ticker_scorecards(
    events: list[dict[str, str]], candidates: list[dict[str, str]]
) -> list[dict[str, object]]:
    groups: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for event in events:
        groups[(event["code"], event["split"])].append(event)
    eligible: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in candidates:
        if row["sample_eligible"] == "True":
            eligible[row["code"]].append(row)
    rows = []
    for code in sorted({event["code"] for event in events}):
        discovery = _stats(groups[(code, "discovery")])
        holdout = _stats(groups[(code, "holdout")])
        patterns = eligible.get(code, [])
        consistent = [
            row
            for row in patterns
            if float(row["discovery_win_rate"] or 0) > 0.50
            and float(row["holdout_win_rate"] or 0) > 0.50
            and float(row["holdout_median_return_30m"] or 0) > 0
        ]
        ranked = consistent or patterns
        best = max(
            ranked,
            key=lambda row: (
                float(row["holdout_win_rate"] or 0),
                int(row["holdout_resolved"] or 0),
            ),
            default=None,
        )
        rows.append(
            {
                "code": code,
                "discovery_events": discovery["events"],
                "discovery_win_rate": discovery["win_rate"],
                "discovery_ordered_win_rate": discovery["ordered_win_rate"],
                "holdout_events": holdout["events"],
                "holdout_resolved": holdout["resolved"],
                "holdout_win_rate": holdout["win_rate"],
                "holdout_ordered_win_rate": holdout["ordered_win_rate"],
                "holdout_ambiguous_rate": holdout["ambiguous_rate"],
                "holdout_median_return_30m": holdout["median_return_30m"],
                "holdout_median_mfe_30m": holdout["median_mfe_30m"],
                "best_level": best["level_name"] if best else None,
                "best_side": best["side"] if best else None,
                "best_discovery_win_rate": (
                    float(best["discovery_win_rate"]) if best else None
                ),
                "best_holdout_resolved": int(best["holdout_resolved"]) if best else None,
                "best_holdout_win_rate": float(best["holdout_win_rate"]) if best else None,
                "best_holdout_return_30m": (
                    float(best["holdout_median_return_30m"]) if best else None
                ),
                "best_fdr_q": float(best["holdout_fdr_q"]) if best else None,
                "consistent_candidate": bool(consistent),
            }
        )
    return sorted(
        rows,
        key=lambda row: (
            not bool(row["consistent_candidate"]),
            -float(row["best_holdout_win_rate"] or 0),
            -int(row["best_holdout_resolved"] or 0),
        ),
    )


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _markdown(
    manifest: dict[str, object],
    events: list[dict[str, str]],
    aggregate: list[dict[str, object]],
    volume: list[dict[str, object]],
    tickers: list[dict[str, object]],
) -> str:
    overall_discovery = _stats([row for row in events if row["split"] == "discovery"])
    overall_holdout = _stats([row for row in events if row["split"] == "holdout"])
    lines = [
        "# US intraday level-bounce event study",
        "",
        f"Data cutoff: **{manifest['data_cutoff']}** · split: **{manifest['split_date']}** · "
        f"symbols: **{manifest['symbol_count']}** · bars: **{manifest['bar_count']:,}** · "
        f"events: **{manifest['event_count']:,}**.",
        "",
        "This is a descriptive event study, not a trading strategy. Entry is the next five-minute "
        "open after an observed retest; same-bar target/stop ambiguity counts as a loss.",
        "",
        "## Whole-panel result",
        "",
        "| Window | Events | Ambiguous | Conservative win | Ordered-only win | Median 30m return | Median 30m MFE |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| Discovery | {overall_discovery['events']:,} | {overall_discovery['ambiguous']:,} "
        f"({_pct(overall_discovery['ambiguous_rate'])}) | {_pct(overall_discovery['win_rate'])} | "
        f"{_pct(overall_discovery['ordered_win_rate'])} | "
        f"{_pct(overall_discovery['median_return_30m'])} | "
        f"{_pct(overall_discovery['median_mfe_30m'])} |",
        f"| Holdout | {overall_holdout['events']:,} | {overall_holdout['ambiguous']:,} "
        f"({_pct(overall_holdout['ambiguous_rate'])}) | {_pct(overall_holdout['win_rate'])} | "
        f"{_pct(overall_holdout['ordered_win_rate'])} | "
        f"{_pct(overall_holdout['median_return_30m'])} | "
        f"{_pct(overall_holdout['median_mfe_30m'])} |",
        "",
        "## Aggregate level behavior in holdout",
        "",
        "| Level | Role | N | Win rate | 95% low | Median 30m return | Median MFE | Touch volume | FDR q |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in aggregate:
        lines.append(
            f"| {row['level']} | {row['side']} | {row['holdout_resolved']:,} | "
            f"{_pct(row['holdout_win_rate'])} | {_pct(row['holdout_ci_low'])} | "
            f"{_pct(row['holdout_return_30m'])} | {_pct(row['holdout_mfe_30m'])} | "
            f"{_number(row['holdout_touch_volume'])} | {float(row['holdout_fdr_q']):.3f} |"
        )
    lines += [
        "",
        "## Holdout volume regimes with at least 100 resolved events",
        "",
        "| Level | Role | Volume | Resolved | Win rate | Median 30m return | Median reaction volume |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for row in volume:
        lines.append(
            f"| {row['level']} | {row['side']} | {row['volume_bucket']} | "
            f"{row['resolved']:,} | {_pct(row['win_rate'])} | "
            f"{_pct(row['median_return_30m'])} | {_number(row['median_reaction_volume_ratio'])} |"
        )
    consistent = [row for row in tickers if row["consistent_candidate"]]
    lines += [
        "",
        "## Ticker-level descriptive candidates",
        "",
        f"Consistent discovery/holdout candidates before FDR: **{len(consistent)}**. "
        f"Candidates surviving 10% FDR: **{manifest['research_lead_count']}**.",
        "",
        "| Ticker | Best level | Role | Discovery win | Holdout N | Holdout win | Median 30m return | FDR q |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in consistent[:20]:
        lines.append(
            f"| {row['code']} | {row['best_level']} | {row['best_side']} | "
            f"{_pct(row['best_discovery_win_rate'])} | {row['best_holdout_resolved']} | "
            f"{_pct(row['best_holdout_win_rate'])} | {_pct(row['best_holdout_return_30m'])} | "
            f"{float(row['best_fdr_q']):.3f} |"
        )
    lines += [
        "",
        "## Interpretation boundary",
        "",
        "No ticker-level pattern passed the preregistered false-discovery gate. The tables may "
        "prioritize future research and live shadow observation, but they are not validated trade "
        "signals. The selected universe is survivorship-biased, the sample covers one year, and "
        "spread, slippage, option execution and regime breadth remain untested.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("results_dir", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.results_dir / "manifest.json").read_text())
    events = _read_events(args.results_dir / "events.csv.gz")
    candidates = _read_csv(args.results_dir / "holdout_candidates.csv")
    aggregate = _aggregate_patterns(events)
    volume = _volume_patterns(events)
    tickers = _ticker_scorecards(events, candidates)
    _write_csv(args.results_dir / "aggregate_patterns.csv", aggregate)
    _write_csv(args.results_dir / "ticker_scorecards.csv", tickers)
    (args.results_dir / "analysis.md").write_text(
        _markdown(manifest, events, aggregate, volume, tickers) + "\n"
    )


if __name__ == "__main__":
    main()
