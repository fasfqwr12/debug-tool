from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ballistics_regression import METRIC_KEYS, export_legacy_logs, run_regression  # noqa: E402


def main() -> int:
    matrix = "coverage"
    if len(sys.argv) > 1 and sys.argv[1] in {"quick", "coverage"}:
        matrix = sys.argv[1]
    run = run_regression(matrix=matrix, use_cache=True, refresh_cache=False, write_run=True, export_logs=True)
    rows = run["rows"]
    for row in rows:
        if row.get("status") != "ok":
            print(
                f"{row['name']}: {row['status']} "
                f"range={row['range_m']}m angle={row['angle_deg']} err={row['error']}"
            )
            continue
        print(
            f"{row['name']}: "
            f"vel {row['local_final_velocity_ms']:.1f}/{row['ref_final_velocity_ms']:.1f} "
            f"({row['delta_final_velocity_ms_pct']:+.1f}%), "
            f"elev {row['local_elevation_mil']:.2f}/{row['ref_elevation_mil']:.2f} "
            f"({row['delta_elevation_mil']:+.2f} mil), "
            f"wind {row['local_windage_mil']:.2f}/{row['ref_windage_mil']:.2f}"
        )
    logs = run.get("legacy_logs") or export_legacy_logs(rows)
    print(f"\nCSV: {logs['csv']}")
    print(f"JSON: {logs['json']}")
    print(f"RUN: {run.get('run_path')}")
    print("SUMMARY:")
    print(json.dumps(run["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
