"""Synthetic Search Funnel Log Generator (Deterministic, Seed=42).

IMPORTANT DISCLOSURE:
  All search logs produced by this script are **SYNTHETIC DATA** generated solely for
  offline data warehouse modeling & cross-domain attribution demonstration.
  Only generic e-commerce search concepts (session -> query -> impression -> click) are used.

Key Architectural Links to Real Olist Data:
  1. Every `customer_id` references a real Olist `ods_olist_customers.customer_id`.
  2. Every `product_id` references a real Olist `dim_products.product_id`.
  3. Every converting search & click timestamp is strictly generated BEFORE the buyer's
     real `order_purchase_ts` (within a 24-hour attribution window: search_ts < click_ts < order_purchase_ts),
     enabling shared conformed dimensions (`dim_date`, `dim_customers`, `dim_products`) and
     product-level last-click attribution against `dwd_order_items`.
  4. Injects 3 realistic search business signals for downstream DWS/ADS analysis:
     - Position bias (Rank 1 CTR >> Rank 2..8 CTR)
     - Long-tail / typo zero-result queries (~4-6% overall, higher in thin-inventory tech categories)
     - Category demand-vs-supply gap (high search interest vs sparse Olist SKU inventory in tech categories)
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

# Categories where synthetic search demand intentionally outpaces Olist's thin merchant SKU supply
SUPPLY_CONSTRAINED_CATEGORIES: dict[str, tuple[float, float]] = {
    # category_name_en: (browse_demand_multiplier, zero_result_rate)
    "pc_gamer": (18.0, 0.24),
    "tablets_printing_image": (9.0, 0.20),
    "computers": (6.5, 0.17),
    "electronics": (2.8, 0.11),
    "consoles_games": (3.2, 0.13),
    "telephony": (2.2, 0.09),
    "audio": (4.0, 0.14),
    "air_conditioning": (3.0, 0.12),
    "musical_instruments": (2.0, 0.09),
    "computers_accessories": (1.6, 0.06),
}

# Higher search-intent categories vs impulse/recommendation categories (for order search penetration)
HIGH_INTENT_SEARCH_CATEGORIES = {
    "computers_accessories",
    "electronics",
    "telephony",
    "watches_gifts",
    "auto",
    "consoles_games",
    "computers",
    "pc_gamer",
    "audio",
    "small_appliances",
    "musical_instruments",
    "air_conditioning",
    "tablets_printing_image",
}

IMPULSE_BROWSE_CATEGORIES = {
    "cool_stuff",
    "furniture_decor",
    "bed_bath_table",
    "fashion_bags_accessories",
    "baby",
    "toys",
    "perfumery",
}

QUERY_MODIFIERS = [
    "",
    "best ",
    "cheap ",
    "original ",
    "kit ",
    "promo ",
    "premium ",
    "new ",
]

ZERO_RESULT_SUFFIXES = [
    " pro max 2020",
    " limited edition x",
    " ultra bundle xyz",
    " wireless gen9",
    " importado rar",
]

DEVICES = np.array(["mobile_app", "mobile_web", "desktop"])
DEVICE_PROBS = np.array([0.54, 0.24, 0.22])

# Position decay weights for choosing clicked rank (Rank 1 heavily favored)
RANK_CLICK_WEIGHTS = np.array([0.42, 0.22, 0.14, 0.09, 0.06, 0.04, 0.02, 0.01])


def _format_query(rng: np.random.Generator, category_en: str, is_zero_result: bool) -> str:
    base = category_en.replace("_", " ")
    prefix = QUERY_MODIFIERS[int(rng.integers(0, len(QUERY_MODIFIERS)))]
    if is_zero_result:
        suffix = ZERO_RESULT_SUFFIXES[int(rng.integers(0, len(ZERO_RESULT_SUFFIXES)))]
        return f"{prefix}{base}{suffix}".strip()
    return f"{prefix}{base}".strip()


def generate_synthetic_search(
    db_path: Path,
    out_dir: Path,
    seed: int = 42,
    browse_sessions_target: int = 220_000,
) -> dict[str, int]:
    """Generate deterministic synthetic search logs referencing real Olist entities."""
    t0 = time.perf_counter()
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        # 1. Load real valid order items (deduped to 1 row per (order_id, product_id) for search attribution)
        order_items_df = con.execute(
            """
            SELECT
                i.order_id,
                i.customer_id,
                i.customer_unique_id,
                i.product_id,
                p.category_name_en,
                CAST(EPOCH(i.order_purchase_ts) AS BIGINT) AS order_epoch_s
            FROM dwd.dwd_order_items i
            INNER JOIN dim.dim_products p ON i.product_id = p.product_id
            WHERE i.order_status NOT IN ('canceled', 'unavailable')
            QUALIFY ROW_NUMBER() OVER (PARTITION BY i.order_id, i.product_id ORDER BY i.order_item_id) = 1
            ORDER BY i.order_purchase_ts, i.order_id, i.product_id
            """
        ).fetchdf()

        # 2. Load real product catalog grouped by English category (excluding 'unknown' for browse sampling)
        products_df = con.execute(
            """
            SELECT product_id, category_name_en
            FROM dim.dim_products
            ORDER BY category_name_en, product_id
            """
        ).fetchdf()

        # 3. Load real customer_id pool + daily traffic profile from real Olist orders
        customers_df = con.execute(
            """
            SELECT c.customer_id, CAST(EPOCH(o.order_purchase_ts) AS BIGINT) AS ref_epoch_s
            FROM stg.stg_olist__customers c
            INNER JOIN stg.stg_olist__orders o ON c.customer_id = o.customer_id
            ORDER BY o.order_purchase_ts, c.customer_id
            """
        ).fetchdf()

        # 4. Category sales share (excluding 'unknown') as baseline for browse demand weights
        cat_sales_df = con.execute(
            """
            SELECT category_name_en, valid_order_count
            FROM ads.ads_category_topn
            WHERE category_name_en != 'unknown' AND valid_order_count > 0
            ORDER BY category_name_en
            """
        ).fetchdf()
    finally:
        con.close()

    # Build fast category -> np.array(product_id) lookup
    cat_to_products: dict[str, np.ndarray] = {}
    for cat, grp in products_df.groupby("category_name_en", sort=False):
        cat_to_products[str(cat)] = grp["product_id"].to_numpy(dtype=object)
    all_products = products_df["product_id"].to_numpy(dtype=object)

    # Accumulators (Python lists of scalars/arrays converted to PyArrow at the end)
    req_search_id: list[str] = []
    req_session_id: list[str] = []
    req_customer_id: list[str] = []
    req_search_epoch: list[int] = []
    req_query_text: list[str] = []
    req_query_cat: list[str] = []
    req_result_cnt: list[int] = []
    req_device: list[str] = []

    imp_search_id: list[str] = []
    imp_product_id: list[str] = []
    imp_rank: list[int] = []

    clk_id: list[str] = []
    clk_search_id: list[str] = []
    clk_product_id: list[str] = []
    clk_rank: list[int] = []
    clk_epoch: list[int] = []

    search_seq = 0
    session_seq = 0
    click_seq = 0

    def sample_distractors(cat: str, exclude_pid: str | None, k: int) -> list[str]:
        pool = cat_to_products.get(cat, all_products)
        if len(pool) <= 1 and exclude_pid is not None:
            pool = all_products
        chosen: list[str] = []
        attempts = 0
        # Fast rejection sampling (k <= 8, pool typically >> 8)
        while len(chosen) < k and attempts < k * 6:
            attempts += 1
            cand = str(pool[int(rng.integers(0, len(pool)))])
            if cand != exclude_pid and cand not in chosen:
                chosen.append(cand)
        if len(chosen) < k:
            # Top up from global catalog if niche category has < k SKUs (e.g. pc_gamer has 3 SKUs)
            while len(chosen) < k:
                cand = str(all_products[int(rng.integers(0, len(all_products)))])
                if cand != exclude_pid and cand not in chosen:
                    chosen.append(cand)
        return chosen

    # =========================================================================
    # COHORT 1: Search-Driven Purchase Sessions (linked to real Olist orders)
    # =========================================================================
    n_oi = len(order_items_df)
    oi_order_ids = order_items_df["order_id"].to_numpy()
    oi_cust_ids = order_items_df["customer_id"].to_numpy()
    oi_prod_ids = order_items_df["product_id"].to_numpy()
    oi_cats = order_items_df["category_name_en"].to_numpy()
    oi_epochs = order_items_df["order_epoch_s"].to_numpy()

    # Decide per order whether the purchase came through search (~56% overall, varies by category)
    order_first_cat: dict[str, str] = {}
    for oid, cat in zip(oi_order_ids, oi_cats):
        if oid not in order_first_cat:
            order_first_cat[oid] = str(cat)

    order_is_search: dict[str, bool] = {}
    order_session_map: dict[str, tuple[str, str]] = {}
    for oid, cat in order_first_cat.items():
        if cat in HIGH_INTENT_SEARCH_CATEGORIES:
            p_search = 0.66
        elif cat in IMPULSE_BROWSE_CATEGORIES:
            p_search = 0.47
        else:
            p_search = 0.56
        if rng.random() < p_search:
            order_is_search[oid] = True
            session_seq += 1
            dev = str(rng.choice(DEVICES, p=DEVICE_PROBS))
            order_session_map[oid] = (f"syn_sess_{session_seq:07d}", dev)
        else:
            order_is_search[oid] = False

    # Pre-generate vectorized random draws for Cohort 1
    c1_lead_mins = rng.integers(5, 18 * 60, size=n_oi)  # 5m..18h strictly before purchase
    c1_click_delays = rng.integers(6, 95, size=n_oi)  # 6s..95s after search
    c1_imp_counts = rng.integers(5, 9, size=n_oi)  # 5..8 impressions per search
    c1_has_reformulation = rng.random(size=n_oi) < 0.24
    c1_extra_click = rng.random(size=n_oi) < 0.22

    # Ensure search_ts >= 2016-09-01 00:00:00 UTC (inside dim_date)
    min_allowed_epoch = 1472688000

    for idx in range(n_oi):
        oid = oi_order_ids[idx]
        if not order_is_search[oid]:
            continue

        cid = str(oi_cust_ids[idx])
        pid = str(oi_prod_ids[idx])
        cat = str(oi_cats[idx])
        ord_epoch = int(oi_epochs[idx])
        sess_id, dev = order_session_map[oid]

        # Converting search timestamp strictly before order_purchase_ts (within 24h window)
        lead_s = int(c1_lead_mins[idx]) * 60
        clk_delay_s = int(c1_click_delays[idx])
        # Guarantee search_ts < click_ts < order_purchase_ts
        search_ep = max(min_allowed_epoch, ord_epoch - lead_s)
        click_ep = min(ord_epoch - 5, search_ep + clk_delay_s)
        if click_ep <= search_ep:
            search_ep = max(min_allowed_epoch, click_ep - 10)

        # Optional pre-conversion reformulation query (zero-result or no-click)
        if c1_has_reformulation[idx]:
            search_seq += 1
            ref_sid = f"syn_srch_{search_seq:08d}"
            ref_ep = max(min_allowed_epoch, search_ep - int(rng.integers(120, 1200)))
            is_zr = rng.random() < 0.28
            ref_k = 0 if is_zr else int(rng.integers(4, 7))
            cat_sku_cnt = len(cat_to_products.get(cat, all_products))
            ref_res_cnt = 0 if is_zr else max(ref_k, min(cat_sku_cnt, int(rng.integers(ref_k, ref_k + 40))))

            req_search_id.append(ref_sid)
            req_session_id.append(sess_id)
            req_customer_id.append(cid)
            req_search_epoch.append(ref_ep)
            req_query_text.append(_format_query(rng, cat, is_zr))
            req_query_cat.append(cat)
            req_result_cnt.append(ref_res_cnt)
            req_device.append(dev)

            if ref_k > 0:
                ref_pids = sample_distractors(cat, pid, ref_k)
                for r_pos, r_pid in enumerate(ref_pids, start=1):
                    imp_search_id.append(ref_sid)
                    imp_product_id.append(r_pid)
                    imp_rank.append(r_pos)

        # Main converting search request
        search_seq += 1
        sid = f"syn_srch_{search_seq:08d}"
        k_imp = int(c1_imp_counts[idx])
        # Pick purchased product's rank with realistic top-rank concentration
        w = RANK_CLICK_WEIGHTS[:k_imp]
        w = w / w.sum()
        target_rank = int(rng.choice(np.arange(1, k_imp + 1), p=w))

        distractors = sample_distractors(cat, pid, k_imp - 1)
        shown_pids = distractors[: target_rank - 1] + [pid] + distractors[target_rank - 1 :]

        cat_sku_cnt = len(cat_to_products.get(cat, all_products))
        res_cnt = max(k_imp, min(cat_sku_cnt, int(rng.integers(k_imp, k_imp + 80))))

        req_search_id.append(sid)
        req_session_id.append(sess_id)
        req_customer_id.append(cid)
        req_search_epoch.append(search_ep)
        req_query_text.append(_format_query(rng, cat, False))
        req_query_cat.append(cat)
        req_result_cnt.append(res_cnt)
        req_device.append(dev)

        for r_pos, s_pid in enumerate(shown_pids, start=1):
            imp_search_id.append(sid)
            imp_product_id.append(s_pid)
            imp_rank.append(r_pos)

        # Converting click on the purchased product_id
        click_seq += 1
        clk_id.append(f"syn_clk_{click_seq:08d}")
        clk_search_id.append(sid)
        clk_product_id.append(pid)
        clk_rank.append(target_rank)
        clk_epoch.append(click_ep)

        # Optional comparison click on another shown product in the same search
        if c1_extra_click[idx] and k_imp >= 2:
            other_ranks = [r for r in range(1, k_imp + 1) if r != target_rank]
            other_rank = int(other_ranks[int(rng.integers(0, len(other_ranks)))])
            other_pid = shown_pids[other_rank - 1]
            other_clk_ep = min(ord_epoch - 3, search_ep + int(rng.integers(3, 80)))
            if other_clk_ep <= search_ep:
                other_clk_ep = search_ep + 2
            click_seq += 1
            clk_id.append(f"syn_clk_{click_seq:08d}")
            clk_search_id.append(sid)
            clk_product_id.append(other_pid)
            clk_rank.append(other_rank)
            clk_epoch.append(other_clk_ep)

    # =========================================================================
    # COHORT 2: Browse-Only / Exploratory Search Sessions (no direct purchase)
    # =========================================================================
    # Build category demand weights incorporating supply-constrained multipliers
    cat_names = cat_sales_df["category_name_en"].to_numpy(dtype=object)
    base_weights = cat_sales_df["valid_order_count"].to_numpy(dtype=float)
    adj_weights = np.array(
        [
            w * SUPPLY_CONSTRAINED_CATEGORIES.get(str(c), (1.0, 0.04))[0]
            for c, w in zip(cat_names, base_weights)
        ],
        dtype=float,
    )
    adj_probs = adj_weights / adj_weights.sum()

    cust_pool_ids = customers_df["customer_id"].to_numpy(dtype=object)
    cust_pool_epochs = customers_df["ref_epoch_s"].to_numpy(dtype=np.int64)
    n_cust_pool = len(cust_pool_ids)

    # Vectorized draws for browse-only sessions (1..2 queries per session)
    sess_cust_idx = rng.integers(0, n_cust_pool, size=browse_sessions_target)
    sess_time_jitter = rng.integers(-14 * 86400, 14 * 86400, size=browse_sessions_target)
    sess_devs = rng.choice(DEVICES, size=browse_sessions_target, p=DEVICE_PROBS)
    sess_q_counts = rng.choice([1, 2], size=browse_sessions_target, p=[0.74, 0.26])
    max_olist_epoch = int(cust_pool_epochs.max())

    total_browse_queries = int(sess_q_counts.sum())
    b_cats = rng.choice(cat_names, size=total_browse_queries, p=adj_probs)
    b_u_zr = rng.random(size=total_browse_queries)
    b_u_click = rng.random(size=total_browse_queries)
    b_imp_k = rng.integers(4, 9, size=total_browse_queries)
    b_u_second_clk = rng.random(size=total_browse_queries) < 0.16

    q_ptr = 0
    for s_i in range(browse_sessions_target):
        session_seq += 1
        sess_id = f"syn_sess_{session_seq:07d}"
        c_idx = int(sess_cust_idx[s_i])
        cid = str(cust_pool_ids[c_idx])
        base_ep = int(cust_pool_epochs[c_idx]) + int(sess_time_jitter[s_i])
        base_ep = max(min_allowed_epoch, min(max_olist_epoch - 600, base_ep))
        dev = str(sess_devs[s_i])
        n_q = int(sess_q_counts[s_i])

        for q_j in range(n_q):
            cat = str(b_cats[q_ptr])
            u_zr = float(b_u_zr[q_ptr])
            u_clk = float(b_u_click[q_ptr])
            k_imp = int(b_imp_k[q_ptr])
            do_second_clk = bool(b_u_second_clk[q_ptr])
            q_ptr += 1

            search_seq += 1
            sid = f"syn_srch_{search_seq:08d}"
            search_ep = min(max_olist_epoch - 120, base_ep + q_j * int(rng.integers(45, 420)))

            # Zero-result probability elevated for supply-constrained categories
            zr_prob = SUPPLY_CONSTRAINED_CATEGORIES.get(cat, (1.0, 0.038))[1]
            is_zr = u_zr < zr_prob

            cat_sku_cnt = len(cat_to_products.get(cat, all_products))
            if is_zr:
                res_cnt = 0
            else:
                # Thin-inventory categories cannot show more same-category results than exist
                k_imp = min(k_imp, max(2, cat_sku_cnt))
                res_cnt = max(k_imp, min(cat_sku_cnt, int(rng.integers(k_imp, k_imp + 60))))

            req_search_id.append(sid)
            req_session_id.append(sess_id)
            req_customer_id.append(cid)
            req_search_epoch.append(search_ep)
            req_query_text.append(_format_query(rng, cat, is_zr))
            req_query_cat.append(cat)
            req_result_cnt.append(res_cnt)
            req_device.append(dev)

            if is_zr:
                continue

            shown_pids = sample_distractors(cat, None, k_imp)
            for r_pos, s_pid in enumerate(shown_pids, start=1):
                imp_search_id.append(sid)
                imp_product_id.append(s_pid)
                imp_rank.append(r_pos)

            # Browse click probability: slightly lower in supply-constrained categories (poorer relevance)
            click_prob = 0.44 if cat in SUPPLY_CONSTRAINED_CATEGORIES else 0.56
            if u_clk < click_prob:
                w = RANK_CLICK_WEIGHTS[:k_imp]
                w = w / w.sum()
                r1 = int(rng.choice(np.arange(1, k_imp + 1), p=w))
                click_seq += 1
                clk_id.append(f"syn_clk_{click_seq:08d}")
                clk_search_id.append(sid)
                clk_product_id.append(shown_pids[r1 - 1])
                clk_rank.append(r1)
                clk_epoch.append(search_ep + int(rng.integers(5, 110)))

                if do_second_clk and k_imp >= 2:
                    r2_candidates = [r for r in range(1, k_imp + 1) if r != r1]
                    r2 = int(r2_candidates[int(rng.integers(0, len(r2_candidates)))])
                    click_seq += 1
                    clk_id.append(f"syn_clk_{click_seq:08d}")
                    clk_search_id.append(sid)
                    clk_product_id.append(shown_pids[r2 - 1])
                    clk_rank.append(r2)
                    clk_epoch.append(search_ep + int(rng.integers(12, 160)))

    # =========================================================================
    # Write 3 raw Parquet files (ISO timestamps formatted cleanly via DuckDB)
    # =========================================================================
    req_tbl = pa.table(
        {
            "search_id": pa.array(req_search_id, type=pa.string()),
            "session_id": pa.array(req_session_id, type=pa.string()),
            "customer_id": pa.array(req_customer_id, type=pa.string()),
            "search_epoch_s": pa.array(req_search_epoch, type=pa.int64()),
            "query_text": pa.array(req_query_text, type=pa.string()),
            "query_category_en": pa.array(req_query_cat, type=pa.string()),
            "result_count": pa.array(req_result_cnt, type=pa.int32()),
            "device_type": pa.array(req_device, type=pa.string()),
        }
    )
    imp_tbl = pa.table(
        {
            "search_id": pa.array(imp_search_id, type=pa.string()),
            "product_id": pa.array(imp_product_id, type=pa.string()),
            "rank_position": pa.array(imp_rank, type=pa.int16()),
        }
    )
    clk_tbl = pa.table(
        {
            "click_id": pa.array(clk_id, type=pa.string()),
            "search_id": pa.array(clk_search_id, type=pa.string()),
            "product_id": pa.array(clk_product_id, type=pa.string()),
            "rank_position": pa.array(clk_rank, type=pa.int16()),
            "click_epoch_s": pa.array(clk_epoch, type=pa.int64()),
        }
    )

    pq.write_table(req_tbl, out_dir / "syn_search_requests.parquet", compression="zstd")
    pq.write_table(imp_tbl, out_dir / "syn_search_impressions.parquet", compression="zstd")
    pq.write_table(clk_tbl, out_dir / "syn_search_clicks.parquet", compression="zstd")

    elapsed = time.perf_counter() - t0
    counts = {
        "syn_search_requests": len(req_search_id),
        "syn_search_impressions": len(imp_search_id),
        "syn_search_clicks": len(clk_id),
    }
    print(
        f"Generated synthetic search logs (seed={seed}) in {elapsed:.2f}s -> "
        f"requests={counts['syn_search_requests']:,d}, "
        f"impressions={counts['syn_search_impressions']:,d}, "
        f"clicks={counts['syn_search_clicks']:,d}"
    )
    return counts


def main() -> None:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Generate deterministic synthetic search funnel logs.")
    parser.add_argument("--db-path", type=Path, default=project_root / "data" / "warehouse.duckdb")
    parser.add_argument("--out-dir", type=Path, default=project_root / "data" / "raw" / "synthetic_search")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--browse-sessions", type=int, default=220_000)
    args = parser.parse_args()
    generate_synthetic_search(
        db_path=args.db_path,
        out_dir=args.out_dir,
        seed=args.seed,
        browse_sessions_target=args.browse_sessions,
    )


if __name__ == "__main__":
    main()
