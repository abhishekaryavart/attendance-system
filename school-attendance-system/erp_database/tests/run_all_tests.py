"""Master Step 2D ERP Database Validation Runner.

Creates an isolated scratch database (erp_test_*), runs all validation suites,
prints a sanitized summary + JSON report, and always drops only the scratch database.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from db_helpers import (  # noqa: E402
    build_db_url,
    create_scratch_database,
    drop_scratch_database,
    is_online_tunnel_url,
    load_test_database_url,
    make_scratch_db_name,
    rehydrate_online_scratch_db,
    resolve_scratch_target,
    verify_local_postgres,
)
from test_01_lifecycle import run_lifecycle_tests  # noqa: E402
from test_02_id_counters import run_id_counter_tests  # noqa: E402
from test_03_isolation import run_isolation_tests  # noqa: E402
from test_04_financial import run_financial_tests  # noqa: E402
from test_05_module_control import run_module_control_tests  # noqa: E402
from test_06_migration_012 import run_migration_012_tests  # noqa: E402
from test_07_migration_013 import run_migration_013_tests  # noqa: E402
from test_08_migration_014 import run_migration_014_tests  # noqa: E402
from test_09_migration_015 import run_migration_015_tests  # noqa: E402
from test_10_migration_016 import run_migration_016_tests  # noqa: E402
from test_11_migration_017 import run_migration_017_tests  # noqa: E402
from test_12_migration_018 import run_migration_018_tests  # noqa: E402
from test_13_migration_019 import run_migration_019_tests  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ERP Database Validation Runner")
    parser.add_argument(
        "--batch",
        choices=("all", "core", "mig1", "mig2"),
        default="all",
        help="Optional suite batch for bounded-latency SSH tunnel runs.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=TESTS_DIR / "last_validation_results.json",
        help="Output JSON report path.",
    )
    args = parser.parse_args(argv)

    base_url, url_source = load_test_database_url()
    pg_info = verify_local_postgres(base_url)

    scratch_db, scratch_url = resolve_scratch_target(base_url)
    create_scratch_database(base_url, scratch_db)

    all_results: list[dict] = []
    telemetry: dict = {
        "batch": args.batch,
        "url_source": url_source,
        "postgres": pg_info,
        "scratch_db": scratch_db,
        "dropped_cleanly": False,
    }

    try:
        online_mode = is_online_tunnel_url(base_url)
        if args.batch in ("all", "core"):
            print("[DB_RUNNER] Running lifecycle...", flush=True)
            r1, t1 = run_lifecycle_tests(scratch_url)
            all_results.extend(r1)
            telemetry["lifecycle"] = t1

            if any(x["status"] == "FAIL" for x in r1):
                raise RuntimeError("Lifecycle suite failed; aborting dependent suites.")

            print("[DB_RUNNER] Running id_counters...", flush=True)
            r2, t2 = run_id_counter_tests(scratch_url)
            all_results.extend(r2)
            telemetry["id_counters"] = t2

            print("[DB_RUNNER] Running isolation...", flush=True)
            r3, t3 = run_isolation_tests(scratch_url)
            all_results.extend(r3)
            telemetry["isolation"] = t3

            print("[DB_RUNNER] Running financial...", flush=True)
            r4, t4 = run_financial_tests(scratch_url)
            all_results.extend(r4)
            telemetry["financial"] = t4

            print("[DB_RUNNER] Running module_control...", flush=True)
            r5, t5 = run_module_control_tests(scratch_url)
            all_results.extend(r5)
            telemetry["module_control"] = t5
        else:
            print("[DB_RUNNER] Initializing fresh 001-019 + seed schema for migration batch...", flush=True)
            rehydrate_online_scratch_db(scratch_url)

        migration_map = {
            "mig1": (
                ("migration_012", run_migration_012_tests),
                ("migration_013", run_migration_013_tests),
                ("migration_014", run_migration_014_tests),
                ("migration_015", run_migration_015_tests),
            ),
            "mig2": (
                ("migration_016", run_migration_016_tests),
                ("migration_017", run_migration_017_tests),
                ("migration_018", run_migration_018_tests),
                ("migration_019", run_migration_019_tests),
            ),
            "all": (
                ("migration_012", run_migration_012_tests),
                ("migration_013", run_migration_013_tests),
                ("migration_014", run_migration_014_tests),
                ("migration_015", run_migration_015_tests),
                ("migration_016", run_migration_016_tests),
                ("migration_017", run_migration_017_tests),
                ("migration_018", run_migration_018_tests),
                ("migration_019", run_migration_019_tests),
            ),
        }
        migration_suites = migration_map.get(args.batch, ())
        for idx, (key_name, suite_fn) in enumerate(migration_suites):
            print(f"[DB_RUNNER] Running {key_name}...", flush=True)
            r_mig, t_mig = suite_fn(base_url, scratch_url)
            all_results.extend(r_mig)
            telemetry[key_name] = t_mig
            if online_mode and idx < len(migration_suites) - 1:
                print(f"[DB_RUNNER] Rehydrating scratch DB after {key_name}...", flush=True)
                rehydrate_online_scratch_db(scratch_url)
    finally:
        telemetry["dropped_cleanly"] = drop_scratch_database(base_url, scratch_db)

    counts = {
        "PASS": sum(1 for r in all_results if r["status"] == "PASS"),
        "FAIL": sum(1 for r in all_results if r["status"] == "FAIL"),
        "SKIPPED": sum(1 for r in all_results if r["status"] == "SKIPPED"),
        "PENDING": sum(1 for r in all_results if r["status"] == "PENDING"),
    }

    output = {
        "counts": counts,
        "telemetry": telemetry,
        "results": all_results,
    }
    out_file = args.out
    out_file.write_text(json.dumps(output, indent=2), encoding="utf-8")

    print(f"SCRATCH_DB={scratch_db} DROPPED={telemetry['dropped_cleanly']}")
    print(f"COUNTS={counts}")
    for r in all_results:
        if r["status"] != "PASS":
            print(f"[{r['status']}] {r['suite']}::{r['test']} -> {r['detail']}")

    return 1 if counts["FAIL"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())

