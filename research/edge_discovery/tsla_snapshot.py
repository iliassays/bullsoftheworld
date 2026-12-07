"""Read-only canonical data snapshot for the TSLA event study; no provider requests."""

import argparse
import hashlib
import json
import shlex
import subprocess
from datetime import UTC, datetime
from pathlib import Path


def snapshot(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    queries = {
        "intraday": """SELECT code, interval_start, session_date, interval_minutes,
            open, high, low, close, COALESCE(volume_delta, volume) AS volume,
            interval_vwap, source, data_quality, time_quality, known_at
            FROM intraday_bars WHERE market='US' AND code IN ('TSLA','QQQ','SPY')
            AND interval_minutes=5 AND session_date BETWEEN '2025-10-01' AND '2026-10-09'
            ORDER BY code, interval_start""",
        "daily": """SELECT code, date, open, high, low, close, volume, adjusted_close
            FROM daily_bars WHERE market='US' AND code IN ('TSLA','QQQ','SPY')
            AND date BETWEEN '2025-06-01' AND '2026-10-09' ORDER BY code, date""",
    }
    manifest = {
        "captured_at": datetime.now(UTC).isoformat(),
        "source": "Bulls Postgres",
        "files": {},
    }
    for name, sql in queries.items():
        remote = "docker exec infra-postgres-1 psql -X -v ON_ERROR_STOP=1 -U bulls -d bulls -Atc "
        remote += shlex.quote(f"SELECT row_to_json(q) FROM ({sql}) q")
        output = subprocess.run(
            ["ssh", "bullstreetai", remote], check=True, capture_output=True
        ).stdout
        parsed = [json.loads(line) for line in output.splitlines()]
        path = destination / f"{name}.jsonl"
        path.write_bytes(output)
        manifest["files"][name] = {
            "sha256": hashlib.sha256(output).hexdigest(),
            "rows": len(parsed),
            "sql": sql,
        }
        print(name, len(parsed), manifest["files"][name]["sha256"])
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    snapshot(parser.parse_args().destination)
