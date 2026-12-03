#!/usr/bin/env python3
"""
Build the NSE EQ universe and enrich it with NSE index constituent industry labels.

The NSE security master is only a tradable-universe file; it does not contain
company sector classifications. This script therefore uses the Industry field
published in NSE index constituent CSVs as a PARTIAL broad classification.
It does not pretend that this is the full four-level NSE Indices taxonomy.

Existing manual mappings are preserved. Conflicting source labels are left for
review, and symbols outside the index files remain UNCLASSIFIED.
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
INDEX_FILES = {
    "Nifty Total Market": "ind_niftytotalmarket_list.csv",
    "Nifty 500": "ind_nifty500list.csv",
    "Nifty 200": "ind_nifty200list.csv",
    "Nifty 100": "ind_nifty100list.csv",
    "Nifty 50": "ind_nifty50list.csv",
    "Nifty Next 50": "ind_niftynext50list.csv",
    "Nifty Midcap 150": "ind_niftymidcap150list.csv",
    "Nifty Smallcap 250": "ind_niftysmallcap250list.csv",
    "Nifty Microcap 250": "ind_niftymicrocap250_list.csv",
}
INDEX_BASE = "https://nsearchives.nseindia.com/content/indices/"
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

# Exact label-to-level crosswalk based on the NSE Indices Industry Classification
# Structure (July 2023). The NSE constituent-file "Industry" value is not
# consistently an Industry-level label: several values are exact Sector names.
# Only exact, reviewed label matches are promoted; no company-name inference.
NSE_SECTOR_CROSSWALK = {
    "Capital Goods": ("Industrials", "Capital Goods"),
    "Financial Services": ("Financial Services", "Financial Services"),
    "Healthcare": ("Healthcare", "Healthcare"),
    "Automobile and Auto Components": ("Consumer Discretionary", "Automobile and Auto Components"),
    "Chemicals": ("Commodities", "Chemicals"),
    "Fast Moving Consumer Goods": ("Fast Moving Consumer Goods", "Fast Moving Consumer Goods"),
    "Consumer Services": ("Consumer Discretionary", "Consumer Services"),
    "Information Technology": ("Information Technology", "Information Technology"),
    "Consumer Durables": ("Consumer Discretionary", "Consumer Durables"),
    "Metals & Mining": ("Commodities", "Metals & Mining"),
    "Construction": ("Industrials", "Construction"),
    "Realty": ("Consumer Discretionary", "Realty"),
    "Construction Materials": ("Commodities", "Construction Materials"),
    "Textiles": ("Consumer Discretionary", "Textiles"),
    "Telecommunication": ("Telecommunication", "Telecommunication"),
    "Media Entertainment & Publication": ("Consumer Discretionary", "Media, Entertainment & Publication"),
    "Forest Materials": ("Commodities", "Forest Materials"),
    "Oil Gas & Consumable Fuels": ("Energy", "Oil, Gas & Consumable Fuels"),
    "Power": ("Utilities", "Power"),
    "Utilities": ("Utilities", "Utilities"),
    "Services": ("Services", "Services"),
    "Diversified": ("Diversified", "Diversified"),
}


def norm_columns(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).strip().lstrip("\ufeff").upper() for c in df.columns]
    return df


def fetch_universe(session: requests.Session) -> pd.DataFrame:
    response = session.get(NSE_EQUITY_URL, timeout=(15, 45))
    response.raise_for_status()
    raw = norm_columns(pd.read_csv(BytesIO(response.content), dtype=str))

    symbol_col = next((c for c in raw.columns if c in {"SYMBOL", "TCKRSYMB"}), None)
    series_col = next((c for c in raw.columns if c in {"SERIES", "SCTYSRS"}), None)
    company_col = next((c for c in raw.columns if c in {
        "NAME OF COMPANY", "COMPANY NAME", "NAME", "ISSUER NAME"
    }), None)
    if not symbol_col or not series_col:
        raise RuntimeError("NSE equity CSV schema changed. Columns received: " + ", ".join(raw.columns))

    raw[symbol_col] = raw[symbol_col].astype(str).str.strip().str.upper()
    raw[series_col] = raw[series_col].astype(str).str.strip().str.upper()
    eq = raw.loc[raw[series_col].eq("EQ")].copy()
    result = pd.DataFrame({
        "SYMBOL": eq[symbol_col],
        "COMPANY": eq[company_col].astype(str).str.strip() if company_col else "",
    })
    result = result[result["SYMBOL"].ne("")].drop_duplicates("SYMBOL")
    return result.sort_values("SYMBOL").reset_index(drop=True)


def fetch_index_industries(session: requests.Session) -> pd.DataFrame:
    """Collect NSE's published Industry label from available index constituent files."""
    observations: list[dict[str, str]] = []
    for index_name, filename in INDEX_FILES.items():
        url = INDEX_BASE + filename
        try:
            response = session.get(url, timeout=(10, 25))
            if response.status_code == 404:
                print(f"Index constituent file not published: {index_name}", flush=True)
                continue
            response.raise_for_status()
            frame = norm_columns(pd.read_csv(BytesIO(response.content), dtype=str))
            symbol_col = next((c for c in frame.columns if c in {"SYMBOL", "TCKRSYMB"}), None)
            industry_col = next((c for c in frame.columns if c in {"INDUSTRY", "INDUSTRY NAME"}), None)
            series_col = next((c for c in frame.columns if c in {"SERIES", "SCTYSRS"}), None)
            if not symbol_col or not industry_col:
                print(f"Skipping {index_name}: expected Symbol and Industry columns not found", flush=True)
                continue
            if series_col:
                frame = frame[frame[series_col].astype(str).str.strip().str.upper().eq("EQ")]
            for _, row in frame.iterrows():
                symbol = str(row.get(symbol_col, "")).strip().upper()
                industry = str(row.get(industry_col, "")).strip()
                if symbol and industry and industry.lower() not in {"nan", "none"}:
                    observations.append({
                        "SYMBOL": symbol,
                        "SOURCE_INDUSTRY": industry,
                        "SOURCE_FILE": index_name,
                    })
            print(f"Loaded {index_name}: {len(frame):,} constituent rows", flush=True)
        except Exception as exc:
            print(f"Could not load {index_name}: {exc}", flush=True)

    if not observations:
        return pd.DataFrame(columns=["SYMBOL", "SOURCE_INDUSTRY", "SOURCE_FILE", "SOURCE_CONFLICT"])

    raw = pd.DataFrame(observations).drop_duplicates()
    rows = []
    for symbol, group in raw.groupby("SYMBOL"):
        labels = sorted(group["SOURCE_INDUSTRY"].unique())
        sources = sorted(group["SOURCE_FILE"].unique())
        rows.append({
            "SYMBOL": symbol,
            "SOURCE_INDUSTRY": labels[0] if len(labels) == 1 else "",
            "SOURCE_FILE": "; ".join(sources),
            "SOURCE_CONFLICT": len(labels) > 1,
        })
    return pd.DataFrame(rows)


def fetch_index_memberships(session: requests.Session) -> pd.DataFrame:
    """Return published constituents for the four market-cap cohorts used by Sector Desk."""
    cohort_files = {
        "Large cap": "ind_nifty100list.csv",
        "Mid cap": "ind_niftymidcap150list.csv",
        "Small cap": "ind_niftysmallcap250list.csv",
        "Micro cap": "ind_niftymicrocap250_list.csv",
    }
    rows: list[dict[str, str]] = []
    for cohort, filename in cohort_files.items():
        try:
            response = session.get(INDEX_BASE + filename, timeout=(10, 25))
            response.raise_for_status()
            frame = norm_columns(pd.read_csv(BytesIO(response.content), dtype=str))
            symbol_col = next((c for c in frame.columns if c in {"SYMBOL", "TCKRSYMB"}), None)
            series_col = next((c for c in frame.columns if c in {"SERIES", "SCTYSRS"}), None)
            if not symbol_col:
                print(f"Skipping {cohort}: no symbol column in {filename}", flush=True)
                continue
            if series_col:
                frame = frame[frame[series_col].astype(str).str.strip().str.upper().eq("EQ")]
            for symbol in frame[symbol_col].dropna().astype(str).str.strip().str.upper().unique():
                if symbol:
                    rows.append({"SYMBOL": symbol, "SEGMENT": cohort, "SOURCE_FILE": filename})
            print(f"Loaded {cohort} membership: {len(frame):,} rows", flush=True)
        except Exception as exc:
            print(f"Could not load {cohort} membership: {exc}", flush=True)
    return pd.DataFrame(rows, columns=["SYMBOL", "SEGMENT", "SOURCE_FILE"]).drop_duplicates()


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
    parser.add_argument("--source-output", default="data/nse_index_industry_sources.csv")
    args = parser.parse_args()

    universe_path = Path(args.universe)
    mapping_path = Path(args.mapping)
    source_path = Path(args.source_output)
    universe_path.parent.mkdir(parents=True, exist_ok=True)
    mapping_path.parent.mkdir(parents=True, exist_ok=True)

    session = requests.Session()
    session.headers.update(HEADERS)

    print("Fetching NSE main-board EQ securities...", flush=True)
    universe = fetch_universe(session)
    universe["SERIES"] = "EQ"
    universe["EXCHANGE"] = "NSE"
    universe["UNIVERSE_AS_OF"] = date.today().isoformat()
    universe.to_csv(universe_path, index=False)

    sources = fetch_index_industries(session)
    sources.to_csv(source_path, index=False)
    memberships = fetch_index_memberships(session)
    membership_path = Path("data/index_memberships.csv")
    membership_path.parent.mkdir(parents=True, exist_ok=True)
    memberships.to_csv(membership_path, index=False)

    old = load_existing(mapping_path)
    merged = universe.merge(old, on="SYMBOL", how="left", suffixes=("", "_OLD"))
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

    if not sources.empty:
        merged = merged.merge(sources, on="SYMBOL", how="left")
        today = date.today().isoformat()
        can_fill = (
            merged["SECTOR"].fillna("").str.strip().eq("")
            & (
                merged["INDUSTRY"].fillna("").str.strip().eq("")
                | merged["VERIFICATION_STATUS"].eq("NSE_INDEX_INDUSTRY_PARTIAL")
            )
        )
        has_source = merged["SOURCE_INDUSTRY"].fillna("").str.strip().ne("")
        fill = can_fill & has_source & ~merged["SOURCE_CONFLICT"].fillna(False)
        # If the published constituent label exactly matches a Sector label in
        # the NSE taxonomy, store it at Sector level (and its macro parent),
        # rather than incorrectly displaying it as an Industry.
        for source_label, (macro_sector, sector) in NSE_SECTOR_CROSSWALK.items():
            matched = fill & merged["SOURCE_INDUSTRY"].fillna("").str.strip().eq(source_label)
            merged.loc[matched, "MACRO_SECTOR"] = merged.loc[matched, "MACRO_SECTOR"].replace("", pd.NA).fillna(macro_sector)
            merged.loc[matched, "SECTOR"] = sector
            merged.loc[matched, "INDUSTRY"] = merged.loc[matched, "INDUSTRY"].replace(source_label, "")
            merged.loc[matched, "CLASSIFICATION_SOURCE"] = (
                "NSE index constituent label matched to NSE Indices Sector taxonomy: "
                + merged.loc[matched, "SOURCE_FILE"].fillna("")
            )
            merged.loc[matched, "VERIFICATION_STATUS"] = "NSE_INDEX_SECTOR_MATCH"
            merged.loc[matched, "LAST_VERIFIED"] = today

        sector_match = fill & merged["VERIFICATION_STATUS"].eq("NSE_INDEX_SECTOR_MATCH")
        industry_only = fill & ~sector_match
        merged.loc[industry_only, "INDUSTRY"] = merged.loc[industry_only, "SOURCE_INDUSTRY"]
        merged.loc[industry_only, "CLASSIFICATION_SOURCE"] = (
            "NSE index constituent Industry field (partial level only): "
            + merged.loc[industry_only, "SOURCE_FILE"].fillna("")
        )
        merged.loc[industry_only, "VERIFICATION_STATUS"] = "NSE_INDEX_INDUSTRY_PARTIAL"
        merged.loc[industry_only, "LAST_VERIFIED"] = today

        conflict = can_fill & merged["SOURCE_CONFLICT"].fillna(False)
        merged.loc[conflict, "VERIFICATION_STATUS"] = "SOURCE_CONFLICT_REVIEW"
        merged.loc[conflict, "CLASSIFICATION_SOURCE"] = (
            "Conflicting NSE index constituent Industry labels: " + merged.loc[conflict, "SOURCE_FILE"].fillna("")
        )
        merged.drop(columns=["SOURCE_INDUSTRY", "SOURCE_FILE", "SOURCE_CONFLICT"], inplace=True)

    no_classification = (
        merged["SECTOR"].fillna("").str.strip().eq("")
        & merged["INDUSTRY"].fillna("").str.strip().eq("")
    )
    still_unlabelled = no_classification & ~merged["VERIFICATION_STATUS"].eq("SOURCE_CONFLICT_REVIEW")
    merged.loc[still_unlabelled, "VERIFICATION_STATUS"] = "UNCLASSIFIED"
    merged.loc[still_unlabelled, "CLASSIFICATION_SOURCE"] = ""
    merged["LAST_VERIFIED"] = merged["LAST_VERIFIED"].fillna("")
    merged = merged[COLUMNS].sort_values("SYMBOL")
    merged.to_csv(mapping_path, index=False)

    classified = int(merged["SECTOR"].fillna("").str.strip().ne("").sum())
    industry_classified = int(merged["INDUSTRY"].fillna("").str.strip().ne("").sum())
    partial = int(merged["VERIFICATION_STATUS"].eq("NSE_INDEX_INDUSTRY_PARTIAL").sum())
    conflicts = int(merged["VERIFICATION_STATUS"].eq("SOURCE_CONFLICT_REVIEW").sum())
    total = len(merged)
    print(f"NSE EQ universe: {total:,} symbols", flush=True)
    print(f"Symbols with a sector label: {classified:,}", flush=True)
    print(f"Symbols with an industry label: {industry_classified:,}", flush=True)
    print(f"Partial NSE index-industry labels added: {partial:,}", flush=True)
    print(f"Source conflicts requiring review: {conflicts:,}", flush=True)
    print(f"Symbols without an industry label: {total-industry_classified:,}", flush=True)
    print(f"Updated {universe_path}, {mapping_path}, and {source_path}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
