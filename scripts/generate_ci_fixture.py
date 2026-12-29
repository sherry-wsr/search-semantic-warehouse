"""Deterministic Schema-Faithful Mini Fixture & Full End-to-End CI Pipeline Runner.

Generates a lightweight (~2,000 orders) Olist-isomorphic CSV fixture in <2s without
external Kaggle downloads, then executes the complete 4-stage warehouse pipeline
against an isolated CI DuckDB database (`data/warehouse_ci.duckdb`):
  ODS -> Staging -> 2-Batch SCD2 Snapshot -> Synthetic Search ODS ->
  `dbt build --target ci` (all 35 models + 1 snapshot + 252 tests) -> NL2SQL smoke test.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from generate_synthetic_search import generate_synthetic_search
from ingest_ods import ingest_ods
from ingest_search_ods import ingest_search_ods

from nl2sql.engine import NL2SQLPipeline

WAREHOUSE_DIR = PROJECT_ROOT / "warehouse"

CATEGORY_PAIRS = [
    ("beleza_saude", "health_beauty"),
    ("relogios_presentes", "watches_gifts"),
    ("cama_mesa_banho", "bed_bath_table"),
    ("esporte_lazer", "sports_leisure"),
    ("informatica_acessorios", "computers_accessories"),
    ("moveis_decoracao", "furniture_decor"),
    ("utilidades_domesticas", "housewares"),
    ("telefonia", "telephony"),
    ("eletronicos", "electronics"),
    ("consoles_games", "consoles_games"),
    ("audio", "audio"),
    ("automotivo", "auto"),
    ("brinquedos", "toys"),
    ("tablets_impressao_imagem", "tablets_printing_image"),
    ("pcs", "computers"),
]

# All 5 Brazilian IBGE regions represented
STATE_ZIPS = [
    ("SP", "sao paulo", "01037", -23.55, -46.63),
    ("RJ", "rio de janeiro", "20040", -22.90, -43.17),
    ("MG", "belo horizonte", "30130", -19.92, -43.94),
    ("PR", "curitiba", "80010", -25.43, -49.27),
    ("RS", "porto alegre", "90010", -30.03, -51.23),
    ("BA", "salvador", "40020", -12.97, -38.50),
    ("PE", "recife", "50010", -8.05, -34.88),
    ("DF", "brasilia", "70040", -15.79, -47.88),
    ("AM", "manaus", "69005", -3.11, -60.02),
    ("PA", "belem", "66010", -1.45, -48.50),
]


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def generate_fixture_csvs(out_dir: Path, seed: int = 42, n_orders: int = 2000) -> None:
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. product_category_name_translation.csv
    _write_csv(
        out_dir / "product_category_name_translation.csv",
        ["product_category_name", "product_category_name_english"],
        [[pt, en] for pt, en in CATEGORY_PAIRS],
    )

    # 2. olist_geolocation_dataset.csv (includes duplicates + 2 out-of-Brazil outliers)
    geo_rows: list[list[object]] = []
    for st, city, z, lat, lng in STATE_ZIPS:
        for _ in range(15):
            geo_rows.append(
                [z, f"{lat + rng.normal(0, 0.01):.6f}", f"{lng + rng.normal(0, 0.01):.6f}", city, st]
            )
    geo_rows.append(["01037", "48.8566", "2.3522", "sao paulo", "SP"])  # outlier in Europe
    geo_rows.append(["20040", "40.7128", "-74.0060", "rio de janeiro", "RJ"])  # outlier in US
    _write_csv(
        out_dir / "olist_geolocation_dataset.csv",
        ["geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng", "geolocation_city", "geolocation_state"],
        geo_rows,
    )

    # 3. olist_sellers_dataset.csv (80 sellers)
    sellers = []
    seller_ids = []
    for i in range(80):
        sid = f"ci_seller_{i:04d}"
        seller_ids.append(sid)
        st, city, z, _, _ = STATE_ZIPS[i % len(STATE_ZIPS)]
        sellers.append([sid, z, city, st])
    _write_csv(
        out_dir / "olist_sellers_dataset.csv",
        ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
        sellers,
    )

    # 4. olist_products_dataset.csv (320 products, including 2 untranslated categories & 4 nulls)
    products = []
    product_ids = []
    pt_cats = [p[0] for p in CATEGORY_PAIRS]
    for i in range(320):
        pid = f"ci_prod_{i:05d}"
        product_ids.append(pid)
        if i < 4:
            cat = ""
        elif i == 4:
            cat = "pc_gamer"
        elif i == 5:
            cat = "portateis_cozinha_e_preparadores_de_alimentos"
        else:
            cat = pt_cats[i % len(pt_cats)]
        weight = "" if i == 0 else ("0" if i == 1 else str(int(rng.integers(150, 3000))))
        products.append([pid, cat, "40", "400", "2", weight, "25", "15", "20"])
    _write_csv(
        out_dir / "olist_products_dataset.csv",
        [
            "product_id",
            "product_category_name",
            "product_name_lenght",
            "product_description_lenght",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ],
        products,
    )

    # 5. Customers + Orders + Items + Payments + Reviews
    # Create 1,850 unique persons; first 60 repeat across 2017 -> 2018 (30 change address -> SCD2!)
    cust_rows: list[list[object]] = []
    order_rows: list[list[object]] = []
    item_rows: list[list[object]] = []
    pay_rows: list[list[object]] = []
    rev_rows: list[list[object]] = []

    base_start = datetime(2017, 1, 5, 10, 0, 0)
    statuses = ["delivered", "shipped", "canceled", "unavailable", "invoiced", "processing"]
    status_probs = [0.955, 0.015, 0.012, 0.008, 0.005, 0.005]
    pay_types = ["credit_card", "boleto", "voucher", "debit_card"]
    pay_probs = [0.74, 0.19, 0.05, 0.02]

    for i in range(n_orders):
        oid = f"ci_order_{i:06d}"
        cid = f"ci_cust_{i:06d}"

        if i < 60:
            uid = f"ci_uid_{i:06d}"
            st, city, z, _, _ = STATE_ZIPS[i % len(STATE_ZIPS)]
            ts = base_start + timedelta(days=int(rng.integers(10, 300)), hours=int(rng.integers(0, 23)))
        elif i < 120:
            # Repeat order in 2018 for first 60 persons; first 30 move to a different state/zip -> SCD2
            orig = i - 60
            uid = f"ci_uid_{orig:06d}"
            shift = 1 if orig < 30 else 0
            st, city, z, _, _ = STATE_ZIPS[(orig + shift) % len(STATE_ZIPS)]
            ts = datetime(2018, 2, 1, 10, 0, 0) + timedelta(
                days=int(rng.integers(1, 200)), hours=int(rng.integers(0, 23))
            )
        else:
            uid = f"ci_uid_{i:06d}"
            st, city, z, _, _ = STATE_ZIPS[int(rng.integers(0, len(STATE_ZIPS)))]
            ts = base_start + timedelta(days=int(rng.integers(0, 620)), hours=int(rng.integers(0, 23)))

        cust_rows.append([cid, uid, z, city, st])

        status = str(rng.choice(statuses, p=status_probs)) if i >= 120 else "delivered"
        approved_ts = ts + timedelta(hours=2)
        carrier_ts = approved_ts + timedelta(days=2)
        actual_days = int(rng.integers(4, 18))
        est_days = int(rng.integers(10, 22))
        delivered_ts = ts + timedelta(days=actual_days) if status == "delivered" else None
        est_ts = ts + timedelta(days=est_days)

        order_rows.append(
            [
                oid,
                cid,
                status,
                ts.strftime("%Y-%m-%d %H:%M:%S"),
                approved_ts.strftime("%Y-%m-%d %H:%M:%S"),
                carrier_ts.strftime("%Y-%m-%d %H:%M:%S") if status in ("delivered", "shipped") else "",
                delivered_ts.strftime("%Y-%m-%d %H:%M:%S") if delivered_ts else "",
                est_ts.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        )

        # Skip items for a handful of unavailable orders (mirrors Olist 775 itemless orders)
        if status == "unavailable" and i % 2 == 0:
            pay_rows.append([oid, "1", "boleto", "1", "99.90"])
            continue

        n_items = 1 if rng.random() < 0.88 else 2
        order_total = 0.0
        for item_seq in range(1, n_items + 1):
            pid = product_ids[int(rng.integers(0, len(product_ids)))]
            sid = seller_ids[int(rng.integers(0, len(seller_ids)))]
            price = round(float(rng.uniform(25.0, 350.0)), 2)
            freight = round(float(rng.uniform(10.0, 45.0)), 2)
            order_total += price + freight
            item_rows.append(
                [
                    oid,
                    str(item_seq),
                    pid,
                    sid,
                    (approved_ts + timedelta(days=4)).strftime("%Y-%m-%d %H:%M:%S"),
                    f"{price:.2f}",
                    f"{freight:.2f}",
                ]
            )

        # Payments (inject 2 minor >1 BRL discrepancies out of 2,000 -> 99.9% match rate >= 99% gate)
        ptype = str(rng.choice(pay_types, p=pay_probs))
        inst = int(rng.integers(1, 7)) if ptype == "credit_card" else 1
        pay_amt = order_total + (5.50 if i in (150, 350) else 0.0)
        pay_rows.append([oid, "1", ptype, str(inst), f"{pay_amt:.2f}"])

        # Reviews
        rev_score = int(rng.choice([1, 2, 3, 4, 5], p=[0.11, 0.03, 0.08, 0.20, 0.58]))
        rev_create = (delivered_ts or est_ts) + timedelta(days=1)
        rev_ans = rev_create + timedelta(hours=int(rng.integers(2, 48)))
        rev_rows.append(
            [
                f"ci_rev_{i:06d}",
                oid,
                str(rev_score),
                "ok" if rev_score >= 4 else "",
                "great product" if rev_score >= 4 else "late delivery",
                rev_create.strftime("%Y-%m-%d %H:%M:%S"),
                rev_ans.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        )

    _write_csv(
        out_dir / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        cust_rows,
    )
    _write_csv(
        out_dir / "olist_orders_dataset.csv",
        [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
        order_rows,
    )
    _write_csv(
        out_dir / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        item_rows,
    )
    _write_csv(
        out_dir / "olist_order_payments_dataset.csv",
        ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
        pay_rows,
    )
    _write_csv(
        out_dir / "olist_order_reviews_dataset.csv",
        [
            "review_id",
            "order_id",
            "review_score",
            "review_comment_title",
            "review_comment_message",
            "review_creation_date",
            "review_answer_timestamp",
        ],
        rev_rows,
    )
    print(f"Generated CI fixture ({n_orders} orders) in {out_dir}")


def _run_dbt(args: list[str], env: dict[str, str]) -> None:
    cmd = ["dbt", *args, "--target", "ci", "--profiles-dir", str(WAREHOUSE_DIR)]
    res = subprocess.run(cmd, cwd=WAREHOUSE_DIR, env=env, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"dbt command failed ({res.returncode}): {' '.join(cmd)}")


def run_ci_pipeline() -> None:
    t0 = time.perf_counter()
    fixture_olist = PROJECT_ROOT / "data" / "ci_fixture" / "olist"
    fixture_search = PROJECT_ROOT / "data" / "ci_fixture" / "synthetic_search"
    ci_db = PROJECT_ROOT / "data" / "warehouse_ci.duckdb"
    if ci_db.exists():
        ci_db.unlink()

    env = os.environ.copy()
    env["DUCKDB_PATH"] = str(ci_db.resolve())

    print("=== CI Step 1: Generate mini Olist fixture & ingest ODS ===")
    generate_fixture_csvs(fixture_olist, seed=42, n_orders=2000)
    ingest_ods(raw_dir=fixture_olist, db_path=ci_db, batch_id="ci_fixture_batch")

    print("\n=== CI Step 2: Build Olist Staging + 2-Batch SCD2 Snapshot ===")
    _run_dbt(["run", "--select", "source:olist_ods+1"], env)
    for cutoff in ("2018-01-01 00:00:00", "2019-01-01 00:00:00"):
        _run_dbt(["snapshot", "--vars", json.dumps({"snapshot_cutoff_ts": cutoff})], env)

    print("\n=== CI Step 3: Build Olist Core Marts (prerequisite for synthetic search generator) ===")
    _run_dbt(
        [
            "run",
            "--select",
            "marts.dim",
            "dwd_order_items",
            "dwd_order_payments",
            "dwd_order_reviews",
            "dws_trade_daily",
            "ads_category_topn",
        ],
        env,
    )

    print("\n=== CI Step 4: Generate & Ingest Synthetic Search Logs ===")
    generate_synthetic_search(
        db_path=ci_db, out_dir=fixture_search, seed=42, browse_sessions_target=3500
    )
    ingest_search_ods(raw_dir=fixture_search, db_path=ci_db, batch_id="ci_syn_search")

    print("\n=== CI Step 5: Full `dbt build --target ci` (35 models + 1 snapshot + 252 tests) ===")
    _run_dbt(["build", "--full-refresh"], env)

    print("\n=== CI Step 6: Verify SCD2 + Semantic Layer + Safe NL2SQL on CI DB ===")
    con = duckdb.connect(str(ci_db), read_only=True)
    scd_multi = con.execute(
        "SELECT COUNT(DISTINCT customer_unique_id) FROM dim.dim_customers WHERE version_number > 1"
    ).fetchone()[0]
    con.close()
    assert scd_multi >= 20, f"Expected >=20 SCD2 multi-version customers in CI fixture, got {scd_multi}"

    pipe = NL2SQLPipeline(db_path=ci_db)
    r_ok = pipe.ask("GMV排名前5的英文品类有哪些？")
    assert r_ok.status == "ok" and r_ok.row_count == 5, r_ok
    r_syn = pipe.ask("品类搜索需求与实际销售差距最大的前5个品类是什么？")
    assert r_syn.status == "ok" and r_syn.row_count == 5, r_syn
    r_blk = pipe.ask("DROP TABLE ads.ads_category_topn")
    assert r_blk.status == "blocked", r_blk

    print(
        f"\nCI PIPELINE PASSED in {time.perf_counter() - t0:.2f}s "
        f"(SCD2 multi-version customers={scd_multi}, all 35 models + 252 tests + NL2SQL verified)."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate CI fixture and optionally run full CI pipeline.")
    parser.add_argument("--run-pipeline", action="store_true", help="Execute full dbt build + test + NL2SQL smoke test.")
    args = parser.parse_args()
    if args.run_pipeline:
        run_ci_pipeline()
    else:
        generate_fixture_csvs(PROJECT_ROOT / "data" / "ci_fixture" / "olist")


if __name__ == "__main__":
    main()
