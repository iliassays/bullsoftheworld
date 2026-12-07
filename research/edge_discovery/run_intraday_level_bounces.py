"""Run the read-only US intraday level event study against canonical Postgres bars."""

from __future__ import annotations

import argparse
import asyncio
import csv
import datetime as dt
import gzip
import hashlib
import json
import math
import os
import statistics
from collections import defaultdict
from dataclasses import fields
from pathlib import Path

import asyncpg

from research.edge_discovery.intraday_level_bounces import (
    IntradayResearchBar,
    LevelEvent,
    LevelStudySpec,
    benjamini_hochberg,
    one_sided_binomial_p_value,
    scan_level_events,
    wilson_interval,
)


def _median(values: list[float | None]) -> float | None:
    available = [value for value in values if value is not None and math.isfinite(value)]
    return statistics.median(available) if available else None


def _summary(events: list[LevelEvent], key: tuple[str, str, str, str]) -> dict[str, object]:
    code, level_name, side, split = key
    wins = sum(event.outcome == "win" for event in events)
    losses = sum(event.outcome in {"loss", "ambiguous_loss"} for event in events)
    ambiguous = sum(event.outcome == "ambiguous_loss" for event in events)
    timeouts = sum(event.outcome == "timeout" for event in events)
    resolved = wins + losses
    lower, upper = wilson_interval(wins, resolved)
    return {
        "code": code,
        "level_name": level_name,
        "side": side,
        "split": split,
        "events": len(events),
        "wins": wins,
        "misses": losses,
        "ambiguous_losses": ambiguous,
        "timeouts": timeouts,
        "resolved": resolved,
        "win_rate_resolved": wins / resolved if resolved else None,
        "target_rate_all": wins / len(events) if events else None,
        "win_rate_ci_low": lower if resolved else None,
        "win_rate_ci_high": upper if resolved else None,
        "one_sided_p": one_sided_binomial_p_value(wins, resolved),
        "median_mfe_30m": _median([event.mfe_30m for event in events]),
        "median_mae_30m": _median([event.mae_30m for event in events]),
        "median_close_return_30m": _median(
            [event.close_return_30m for event in events]
        ),
        "median_mfe_60m": _median([event.mfe_60m for event in events]),
        "median_mae_60m": _median([event.mae_60m for event in events]),
        "median_close_return_60m": _median(
            [event.close_return_60m for event in events]
        ),
        "median_touch_volume_ratio": _median(
            [event.touch_volume_ratio for event in events]
        ),
        "median_reaction_volume_ratio": _median(
            [event.reaction_volume_ratio for event in events]
        ),
    }


def _summaries(events: list[LevelEvent]) -> list[dict[str, object]]:
    groups: dict[tuple[str, str, str, str], list[LevelEvent]] = defaultdict(list)
    for event in events:
        groups[(event.code, event.level_name, event.side, event.split)].append(event)
        groups[(event.code, "ALL", event.side, event.split)].append(event)
        groups[("ALL", event.level_name, event.side, event.split)].append(event)
    return [_summary(group, key) for key, group in sorted(groups.items())]


def _volume_summaries(events: list[LevelEvent]) -> list[dict[str, object]]:
    groups: dict[tuple[str, str, str, str, str], list[LevelEvent]] = defaultdict(list)
    for event in events:
        if event.volume_bucket == "unavailable":
            continue
        groups[
            (event.code, event.level_name, event.side, event.volume_bucket, event.split)
        ].append(event)
        groups[
            ("ALL", event.level_name, event.side, event.volume_bucket, event.split)
        ].append(event)
    rows = []
    for (code, level, side, volume_bucket, split), group in sorted(groups.items()):
        row = _summary(group, (code, level, side, split))
        row["volume_bucket"] = volume_bucket
        rows.append(row)
    return rows


def _candidate_rows(summaries: list[dict[str, object]]) -> list[dict[str, object]]:
    per_key: dict[tuple[str, str, str], dict[str, dict[str, object]]] = defaultdict(dict)
    for row in summaries:
        if row["code"] != "ALL" and row["level_name"] != "ALL":
            per_key[(str(row["code"]), str(row["level_name"]), str(row["side"]))][
                str(row["split"])
            ] = row
    candidates: list[dict[str, object]] = []
    p_values: list[float] = []
    for (code, level, side), splits in sorted(per_key.items()):
        discovery = splits.get("discovery")
        holdout = splits.get("holdout")
        if discovery is None or holdout is None:
            continue
        eligible = int(discovery["resolved"]) >= 25 and int(holdout["resolved"]) >= 12
        row = {
            "code": code,
            "level_name": level,
            "side": side,
            "discovery_resolved": discovery["resolved"],
            "discovery_win_rate": discovery["win_rate_resolved"],
            "discovery_median_return_30m": discovery["median_close_return_30m"],
            "holdout_resolved": holdout["resolved"],
            "holdout_win_rate": holdout["win_rate_resolved"],
            "holdout_ci_low": holdout["win_rate_ci_low"],
            "holdout_median_return_30m": holdout["median_close_return_30m"],
            "holdout_median_mfe_30m": holdout["median_mfe_30m"],
            "holdout_median_touch_volume_ratio": holdout["median_touch_volume_ratio"],
            "holdout_p": holdout["one_sided_p"],
            "sample_eligible": eligible,
        }
        candidates.append(row)
        p_values.append(float(holdout["one_sided_p"]) if eligible else 1.0)
    adjusted = benjamini_hochberg(p_values)
    for row, q_value in zip(candidates, adjusted, strict=True):
        row["holdout_fdr_q"] = q_value
        row["research_lead"] = bool(
            row["sample_eligible"]
            and float(row["discovery_win_rate"]) > 0.50
            and float(row["holdout_win_rate"]) > 0.50
            and float(row["holdout_median_return_30m"]) > 0
            and q_value <= 0.10
        )
    return sorted(
        candidates,
        key=lambda row: (
            not bool(row["research_lead"]),
            float(row["holdout_fdr_q"]),
            -float(row["holdout_win_rate"] or 0.0),
        ),
    )


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        path.write_text("")
        return
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _write_events(path: Path, events: list[LevelEvent]) -> None:
    names = [field.name for field in fields(LevelEvent)]
    with gzip.open(path, "wt", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=names)
        writer.writeheader()
        for event in events:
            row = event.as_dict()
            row["session_date"] = event.session_date.isoformat()
            row["touch_at"] = event.touch_at.isoformat()
            row["entry_at"] = event.entry_at.isoformat()
            writer.writerow(row)


def _write_outputs(
    output_dir: Path,
    events: list[LevelEvent],
    summaries: list[dict[str, object]],
    volume_summaries: list[dict[str, object]],
    candidates: list[dict[str, object]],
    manifest: dict[str, object],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_events(output_dir / "events.csv.gz", events)
    _write_csv(output_dir / "summary.csv", summaries)
    _write_csv(output_dir / "volume_summary.csv", volume_summaries)
    _write_csv(output_dir / "holdout_candidates.csv", candidates)
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


async def _codes(connection: asyncpg.Connection) -> list[str]:
    return list(
        await connection.fetchval(
            """
            SELECT array_agg(code ORDER BY code)
            FROM (
                SELECT DISTINCT code
                FROM intraday_bars
                WHERE market = 'US' AND interval_minutes = 5
            ) codes
            """
        )
        or []
    )


async def _split_date(connection: asyncpg.Connection, fraction: float) -> dt.date:
    dates = list(
        await connection.fetchval(
            """
            SELECT array_agg(session_date ORDER BY session_date)
            FROM (
                SELECT DISTINCT session_date
                FROM intraday_bars
                WHERE market = 'US' AND interval_minutes = 5
            ) sessions
            """
        )
        or []
    )
    if len(dates) < 2:
        raise RuntimeError("at least two canonical sessions are required")
    return dates[min(len(dates) - 1, max(1, int(len(dates) * fraction)))]


async def _bars(connection: asyncpg.Connection, code: str) -> list[IntradayResearchBar]:
    records = await connection.fetch(
        """
        SELECT interval_start, session_date, open, high, low, close, volume
        FROM intraday_bars
        WHERE market = 'US' AND code = $1 AND interval_minutes = 5
          AND (interval_start AT TIME ZONE 'America/New_York')::time >= TIME '09:30'
          AND (interval_start AT TIME ZONE 'America/New_York')::time < TIME '16:00'
        ORDER BY interval_start
        """,
        code,
    )
    return [IntradayResearchBar(**dict(record)) for record in records]


async def run(database_url: str, output_dir: Path) -> dict[str, object]:
    spec = LevelStudySpec()
    connection = await asyncpg.connect(database_url, statement_cache_size=0)
    try:
        codes = await _codes(connection)
        split_date = await _split_date(connection, spec.discovery_fraction)
        events: list[LevelEvent] = []
        coverage: dict[str, int] = {}
        for code in codes:
            bars = await _bars(connection, code)
            coverage[code] = len(bars)
            events.extend(scan_level_events(code, bars, split_date=split_date, spec=spec))
        cutoff = await connection.fetchval(
            """
            SELECT max(session_date) FROM intraday_bars
            WHERE market = 'US' AND interval_minutes = 5
            """
        )
    finally:
        await connection.close()

    summaries = _summaries(events)
    volume_summaries = _volume_summaries(events)
    candidates = _candidate_rows(summaries)
    spec_payload = json.dumps(spec.as_dict(), sort_keys=True, separators=(",", ":"))
    manifest = {
        "study": "us_intraday_level_bounces_v1",
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "data_cutoff": cutoff.isoformat(),
        "split_date": split_date.isoformat(),
        "symbol_count": len(codes),
        "symbols": codes,
        "bar_count": sum(coverage.values()),
        "event_count": len(events),
        "research_lead_count": sum(bool(row["research_lead"]) for row in candidates),
        "spec_sha256": hashlib.sha256(spec_payload.encode()).hexdigest(),
        "spec": spec.as_dict(),
        "limitations": [
            "current liquid universe; survivorship and selection bias remain",
            "one year of RTH data does not span a full market cycle",
            "event study only; no spread, slippage, fees, capacity, or option execution",
            "same-bar target and stop is conservatively recorded as a loss",
        ],
    }
    await asyncio.to_thread(
        _write_outputs,
        output_dir,
        events,
        summaries,
        volume_summaries,
        candidates,
        manifest,
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    database_url = os.environ.get("LEVEL_STUDY_DATABASE_URL")
    if not database_url:
        raise SystemExit("LEVEL_STUDY_DATABASE_URL is required")
    manifest = asyncio.run(run(database_url, args.output_dir))
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
