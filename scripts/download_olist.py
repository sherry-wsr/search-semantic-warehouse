"""Download the real Olist Brazilian E-Commerce dataset (9 CSV files).

Uses kagglehub (public dataset download) and copies the 9 CSVs into data/raw/olist/.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import kagglehub

DATASET_SLUG = "olistbr/brazilian-ecommerce"

EXPECTED_FILES = [
    "olist_customers_dataset.csv",
    "olist_orders_dataset.csv",
    "olist_order_items_dataset.csv",
    "olist_order_payments_dataset.csv",
    "olist_order_reviews_dataset.csv",
    "olist_products_dataset.csv",
    "olist_sellers_dataset.csv",
    "olist_geolocation_dataset.csv",
    "product_category_name_translation.csv",
]


def download_olist(target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)

    existing = [f for f in EXPECTED_FILES if (target_dir / f).exists()]
    if len(existing) == len(EXPECTED_FILES):
        print(f"All {len(EXPECTED_FILES)} Olist CSV files already exist in {target_dir}.")
        return

    print(f"Downloading '{DATASET_SLUG}' via kagglehub...")
    cache_path = Path(kagglehub.dataset_download(DATASET_SLUG))
    print(f"Downloaded to cache: {cache_path}")

    missing = []
    for filename in EXPECTED_FILES:
        src = cache_path / filename
        dst = target_dir / filename
        if not src.exists():
            missing.append(filename)
            continue
        shutil.copy2(src, dst)
        size_mb = dst.stat().st_size / (1024 * 1024)
        print(f"  Copied {filename} ({size_mb:.2f} MB)")

    if missing:
        raise FileNotFoundError(f"Missing expected Olist files after download: {missing}")

    print(f"Successfully prepared all {len(EXPECTED_FILES)} CSV files in {target_dir}.")


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parents[1]
    download_olist(project_root / "data" / "raw" / "olist")
