"""Idempotency & Backfill Proof Script for Incremental DWD + DWS Models.

Proves 3 core offline data warehouse guarantees across all 6 incremental models
(`dwd_order_items`, `dwd_order_payments`, `dwd_order_reviews`,
 `dws_trade_daily`, `dws_fulfillment_daily`, `dws_review_daily`):

1. Repeat-Run Idempotency:
   Running incremental dbt twice in a row produces 0 duplicate rows and identical
   row counts & metric checksums compared to a full refresh baseline.
2. Sliced Cold-Start + Incremental Catch-up Equivalence:
   Bootstrapping history <= 2018-06-30, then incrementally catching up >= 2018-07-01
   produces bit-exact identical row counts & checksums to a single full refresh.
3. Arbitrary Date-Range Backfill Safety:
   Re-running a historical window (2018-05-01..2018-05-31) cleanly overwrites only
   target date partitions via delete+insert with 0 duplicates and identical totals.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WAREHOUSE_DIR = PROJECT_ROOT / "warehouse"
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"

INCREMENTAL_TARGETS = "marts.dwd marts.dws"


@dataclass(frozen=True)
class TableFingerprint:
    table: str
    row_count: int
    distinct_pk_count: int
    metric_checksum: str


FINGERPRINT_QUERIES: list[tuple[str, str]] = [
    (
        "dwd.dwd_order_items",
        "SELECT COUNT(*), COUNT(DISTINCT order_item_sk), CAST(SUM(gross_item_amount) AS VARCHAR) FROM dwd.dwd_order_items",
    ),
    (
        "dwd.dwd_order_payments",
        "SELECT COUNT(*), COUNT(DISTINCT order_payment_sk), CAST(SUM(payment_value) AS VARCHAR) FROM dwd.dwd_order_payments",
    ),
    (
        "dwd.dwd_order_reviews",
        "SELECT COUNT(*), COUNT(DISTINCT order_review_sk), CAST(SUM(review_score) AS VARCHAR) FROM dwd.dwd_order_reviews",
    ),
    (
        "dws.dws_trade_daily",
        "SELECT COUNT(*), COUNT(DISTINCT order_purchase_date), CAST(SUM(gmv) AS VARCHAR) FROM dws.dws_trade_daily",
    ),
    (
        "dws.dws_fulfillment_daily",
        "SELECT COUNT(*), COUNT(DISTINCT order_purchase_date), CAST(SUM(delivered_order_count) AS VARCHAR) FROM dws.dws_fulfillment_daily",
    ),
    (
        "dws.dws_review_daily",
        "SELECT COUNT(*), COUNT(DISTINCT review_creation_date), CAST(SUM(reviewed_order_count) AS VARCHAR) FROM dws.dws_review_daily",
    ),
    (
        "dwd.dwd_syn_search_requests",
        "SELECT COUNT(*), COUNT(DISTINCT search_id), CAST(SUM(attributed_gmv) AS VARCHAR) FROM dwd.dwd_syn_search_requests",
    ),
    (
        "dws.dws_syn_search_funnel_daily",
        "SELECT COUNT(*), COUNT(DISTINCT biz_date), CAST(SUM(search_attributed_gmv) AS VARCHAR) FROM dws.dws_syn_search_funnel_daily",
    ),
]


def run_dbt(args: list[str]) -> float:
    cmd = ["dbt", *args, "--profiles-dir", str(WAREHOUSE_DIR)]
    t0 = time.perf_counter()
    res = subprocess.run(cmd, cwd=WAREHOUSE_DIR, capture_output=True, text=True, check=False)
    elapsed = time.perf_counter() - t0
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr)
        raise RuntimeError(f"dbt failed ({res.returncode}): {' '.join(cmd)}")
    return elapsed


def capture_fingerprints(db_path: Path) -> dict[str, TableFingerprint]:
    con = duckdb.connect(str(db_path), read_only=True)
    result: dict[str, TableFingerprint] = {}
    try:
        for table, sql in FINGERPRINT_QUERIES:
            cnt, pk_cnt, checksum = con.execute(sql).fetchone()
            result[table] = TableFingerprint(
                table=table,
                row_count=int(cnt),
                distinct_pk_count=int(pk_cnt),
                metric_checksum=str(checksum),
            )
    finally:
        con.close()
    return result


def assert_fingerprints_equal(
    stage_label: str,
    baseline: dict[str, TableFingerprint],
    current: dict[str, TableFingerprint],
) -> None:
    mismatches = []
    for table, base_fp in baseline.items():
        cur_fp = current[table]
        if cur_fp.row_count != cur_fp.distinct_pk_count:
            mismatches.append(
                f"{table}: DUPLICATE PKs detected (rows={cur_fp.row_count}, distinct_pk={cur_fp.distinct_pk_count})"
            )
        if cur_fp != base_fp:
            mismatches.append(f"{table}: expected {base_fp}, got {cur_fp}")
    if mismatches:
        raise AssertionError(f"[{stage_label}] FAILED:\n  " + "\n  ".join(mismatches))
    print(f"  [PASS] {stage_label}: all {len(baseline)} incremental tables match baseline with 0 duplicates.")


def main() -> None:
    print("================ INCREMENTAL IDEMPOTENCY & BACKFILL PROOF ================")

    # 1. Baseline: full refresh
    t_full = run_dbt(["run", "--select", *INCREMENTAL_TARGETS.split(), "--full-refresh"])
    baseline = capture_fingerprints(DB_PATH)
    print(f"\n[Case 1] Full-Refresh Baseline ({t_full:.2f}s):")
    for fp in baseline.values():
        print(f"  {fp.table:28s} | rows={fp.row_count:>8,d} | distinct_pk={fp.distinct_pk_count:>8,d} | checksum={fp.metric_checksum}")

    # 2. Repeat incremental run twice in a row (default 3-day rolling lookback)
    t_inc1 = run_dbt(["run", "--select", *INCREMENTAL_TARGETS.split()])
    t_inc2 = run_dbt(["run", "--select", *INCREMENTAL_TARGETS.split()])
    after_repeat = capture_fingerprints(DB_PATH)
    print(f"\n[Case 2] Repeat Incremental Runs x2 ({t_inc1:.2f}s, {t_inc2:.2f}s):")
    assert_fingerprints_equal("Repeat Incremental Idempotency", baseline, after_repeat)

    # 3. Historical cold-start slice (<= 2018-06-30) + incremental catch-up (>= 2018-07-01)
    vars_part1 = json.dumps({"end_date": "2018-06-30"})
    t_slice1 = run_dbt(["run", "--select", *INCREMENTAL_TARGETS.split(), "--full-refresh", "--vars", vars_part1])
    mid_fp = capture_fingerprints(DB_PATH)
    print(f"\n[Case 3a] Historical Slice Bootstrap <= 2018-06-30 ({t_slice1:.2f}s):")
    for fp in mid_fp.values():
        print(f"  {fp.table:28s} | slice_rows={fp.row_count:>8,d} (vs full {baseline[fp.table].row_count:>8,d})")

    vars_part2 = json.dumps({"start_date": "2018-07-01"})
    t_slice2 = run_dbt(["run", "--select", *INCREMENTAL_TARGETS.split(), "--vars", vars_part2])
    after_catchup = capture_fingerprints(DB_PATH)
    print(f"[Case 3b] Incremental Catch-up >= 2018-07-01 ({t_slice2:.2f}s):")
    assert_fingerprints_equal("Sliced Bootstrap + Catch-up Equivalence", baseline, after_catchup)

    # 4. Arbitrary historical backfill window (2018-05-01..2018-05-31)
    vars_backfill = json.dumps({"start_date": "2018-05-01", "end_date": "2018-05-31"})
    t_backfill = run_dbt(["run", "--select", *INCREMENTAL_TARGETS.split(), "--vars", vars_backfill])
    after_backfill = capture_fingerprints(DB_PATH)
    print(f"\n[Case 4] Historical Window Backfill 2018-05-01..2018-05-31 ({t_backfill:.2f}s):")
    assert_fingerprints_equal("Arbitrary Date-Range Backfill", baseline, after_backfill)

    # 5. Rebuild downstream ADS so warehouse stays consistent after verification
    run_dbt(["run", "--select", "marts.ads"])
    print("\nALL 4 IDEMPOTENCY & BACKFILL CHECKS PASSED SUCCESSFULLY.")


if __name__ == "__main__":
    main()
