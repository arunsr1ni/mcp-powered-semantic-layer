#!/usr/bin/env python3
"""
Download Olist Brazilian E-Commerce dataset CSVs into data/olist/.

Tries three methods in order:
  1. kagglehub  (simplest — pip install kagglehub, no config needed)
  2. kaggle API (requires ~/.kaggle/kaggle.json)
  3. Manual     (prints instructions)

Usage:
    python scripts/download_olist.py
"""

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "olist"

EXPECTED_FILES = [
    "olist_orders_dataset.csv",
    "olist_order_items_dataset.csv",
    "olist_order_payments_dataset.csv",
    "olist_order_reviews_dataset.csv",
    "olist_products_dataset.csv",
    "olist_sellers_dataset.csv",
    "olist_customers_dataset.csv",
    "olist_geolocation_dataset.csv",
    "product_category_name_translation.csv",
]


def pip_install(pkg: str):
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", pkg, "-q"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def try_kagglehub() -> bool:
    """Method 1: kagglehub — simplest, no auth config required."""
    try:
        import kagglehub
    except ImportError:
        print("  Installing kagglehub...")
        pip_install("kagglehub")
        import kagglehub

    print("  Downloading via kagglehub...")
    try:
        download_path = Path(kagglehub.dataset_download("olistbr/brazilian-ecommerce"))
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        for csv in download_path.glob("*.csv"):
            shutil.copy2(csv, DATA_DIR / csv.name)
        print(f"  ✅ Copied CSVs to {DATA_DIR}")
        return True
    except Exception as e:
        print(f"  ❌ kagglehub failed: {e}")
        return False


def try_kaggle_api() -> bool:
    """Method 2: kaggle CLI — requires ~/.kaggle/kaggle.json."""
    kaggle_json = Path.home() / ".kaggle" / "kaggle.json"
    if not kaggle_json.exists():
        print("  ⚠️  No ~/.kaggle/kaggle.json found, skipping kaggle API")
        return False

    try:
        import kaggle
    except ImportError:
        print("  Installing kaggle...")
        pip_install("kaggle")
        import kaggle

    print("  Downloading via kaggle API...")
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        from kaggle.api.kaggle_api_extended import KaggleApi
        api = KaggleApi()
        api.authenticate()
        api.dataset_download_files("olistbr/brazilian-ecommerce", path=str(DATA_DIR), unzip=True)
        # Clean up zip
        for z in DATA_DIR.glob("*.zip"):
            z.unlink()
        print(f"  ✅ Downloaded and extracted to {DATA_DIR}")
        return True
    except Exception as e:
        print(f"  ❌ kaggle API failed: {e}")
        return False


def show_manual_instructions():
    """Method 3: manual fallback."""
    print()
    print("  Manual download:")
    print(f"  1. https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce")
    print(f"  2. Click 'Download' → extract ZIP into {DATA_DIR}")
    print(f"  3. Run: python scripts/download_olist.py --verify")


def verify() -> bool:
    """Check expected files exist and aren't empty."""
    if not DATA_DIR.exists():
        print(f"  ❌ {DATA_DIR} does not exist")
        return False

    ok, missing = [], []
    for f in EXPECTED_FILES:
        path = DATA_DIR / f
        if path.exists() and path.stat().st_size > 0:
            ok.append(f)
        else:
            missing.append(f)

    for f in ok:
        size = (DATA_DIR / f).stat().st_size
        mb = f"({size / 1024 / 1024:.1f} MB)" if size > 1024 * 1024 else f"({size / 1024:.0f} KB)"
        print(f"      ✅ {f}  {mb}")

    if missing:
        print(f"\n  ❌ Missing {len(missing)} files:")
        for f in missing:
            print(f"      {f}")

    return len(missing) == 0


def main():
    print("\n" + "=" * 60)
    print("  Olist Dataset Downloader")
    print("=" * 60 + "\n")

    # Quick check: already downloaded?
    if verify():
        print(f"\n  ✅ All {len(EXPECTED_FILES)} files present. Dataset ready!\n")
        return

    print(f"\n  Downloading to: {DATA_DIR}\n")

    if try_kagglehub() or try_kaggle_api():
        print("\n  Verifying download...")
        if verify():
            print(f"\n  🎉 All {len(EXPECTED_FILES)} files ready!")
            print(f"  Next: make pipeline\n")
            return

    show_manual_instructions()


if __name__ == "__main__":
    main()
