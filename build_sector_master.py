#!/usr/bin/env python3
"""
Build a complete NSE main-board EQ symbol master and merge sector mappings.

Source of eligible symbols:
https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv

Important:
- The NSE security list identifies the tradable universe, not each company's
  sector classification.
- Existing sector classifications are preserved.
- New symbols are added as UNCLASSIFIED until independently verified.
- Do not infer sectors from ticker names.
"""
from __future__ import annotations

import argparse
from datetime import date
from io import BytesIO
from pathlib import Path
import sys

import pandas as pd
import requests

NSE_EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Accept": "text/csv,application/csv,*/*",
    "Referer": "https://www.nseindia.com/",
}
COLUMNS = [
    "SYMBOL", "COMPANY", "MACRO_SECTOR", "SECTOR", "INDUSTRY",
    "BASIC_INDUSTRY", "CLASSIFICATION_SOURCE",
    "VERIFICATION_STATUS", "LAST_VERIFIED",
]

def norm_columns(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).strip().upper().replace("\\ufeff", "") for c in df.columns]
    return df

def fetch_universe() -> pd.DataFrame:
    session = requests.Session()
    session.headers.update(HEADERS)
    response = session.get(NSE_EQUITY_URL, timeout=(15, 45))
    response.raise_for_status()
    raw = pd.read_csv(BytesIO(response.content), dtype=str)
    raw = norm_columns(raw)

    symbol_col = next((c for c in raw.columns if c in {"SYMBOL", "TCKRSYMB"}), None)
    series_col = next((c for c in raw.columns if c in {"SERIES", "SCTYSRS"}), None)
    company_col = next((c for c in raw.columns if c in {
        "NAME OF COMPANY", "COMPANY NAME", "NAME", "ISSUER NAME"
    }), None)

    if not symbol_col or not series_col:
        raise RuntimeError(
            "NSE equity CSV schema changed. Columns received: "
            + ", ".join(raw.columns)
        )

    raw[symbol_col] = raw[symbol_col].astype(str).str.strip().str.upper()
    raw[series_col] = raw[series_col].astype(str).str.strip().str.upper()
    eq = raw.loc[raw[series_col].eq("EQ")].copy()

    result = pd.DataFrame({
        "SYMBOL": eq[symbol_col],
        "COMPANY": eq[company_col].astype(str).str.strip() if company_col else "",
    })
    result = result[result["SYMBOL"].ne("")].drop_duplicates("SYMBOL")
    return result.sort_values("SYMBOL").reset_index(drop=True)

def load_existing(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = norm_columns(pd.read_csv(path, dtype=str).fillna(""))
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    return df[COLUMNS].drop_duplicates("SYMBOL", keep="last")

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--universe", default="data/nse_eq_universe.csv")
    parser.add_argument("--mapping", default="data/sector_map.csv")
    args = parser.parse_args()

    universe_path = Path(args.universe)
    mapping_path = Path(args.mapping)
    universe_path.parent.mkdir(parents=True, exist_ok=True)
    mapping_path.parent.mkdir(parents=True, exist_ok=True)

    print("Fetching NSE main-board EQ securities...", flush=True)
    universe = fetch_universe()
    universe["SERIES"] = "EQ"
    universe["EXCHANGE"] = "NSE"
    universe["UNIVERSE_AS_OF"] = date.today().isoformat()
    universe.to_csv(universe_path, index=False)

    old = load_existing(mapping_path)
    merged = universe.merge(old, on="SYMBOL", how="left", suffixes=("", "_OLD"))

    # Prefer current company name from the exchange master; preserve old mapping fields.
    for col in COLUMNS:
        if col == "SYMBOL":
            continue
        old_col = f"{col}_OLD"
        if old_col in merged.columns:
            if col == "COMPANY":
                merged[col] = merged[col].replace("", pd.NA).fillna(merged[old_col])
            else:
                merged[col] = merged[old_col].fillna("")
            merged.drop(columns=[old_col], inplace=True)
        elif col not in merged.columns:
            merged[col] = ""

    # Any new symbol without a sector is deliberately left unclassified.
    no_sector = merged["SECTOR"].fillna("").str.strip().eq("")
    merged.loc[no_sector, "VERIFICATION_STATUS"] = "UNCLASSIFIED"
    merged.loc[no_sector, "CLASSIFICATION_SOURCE"] = ""
    merged["LAST_VERIFIED"] = merged["LAST_VERIFIED"].fillna("")
    merged = merged[COLUMNS].sort_values("SYMBOL")
    merged.to_csv(mapping_path, index=False)

    classified = int(merged["SECTOR"].fillna("").str.strip().ne("").sum())
    total = len(merged)
    print(f"NSE EQ universe: {total:,} symbols", flush=True)
    print(f"Mapped symbols: {classified:,}", flush=True)
    print(f"Unclassified symbols: {total-classified:,}", flush=True)
    print(f"Updated {universe_path} and {mapping_path}", flush=True)
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
