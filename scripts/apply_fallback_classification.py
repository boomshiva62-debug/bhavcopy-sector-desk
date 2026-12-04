#!/usr/bin/env python3
"""Apply a transparent broad-sector fallback for NSE EQ names missing NSE index labels.

Primary source: NSE Indices constituent Industry labels already captured by
build_sector_master.py. Fallback source: CC0 India Stock Symbols and Metadata
(Hugging Face dataset kjhq/India-Stock-Symbols-and-Metadata, india.csv).

The fallback source uses broad business-class buckets, NOT the official NSE
four-level taxonomy. We therefore preserve the source class as INDUSTRY,
leave BASIC_INDUSTRY blank, and flag every such row for review. This guarantees
a usable broad sector for covered NSE symbols without falsely claiming an
official NSE basic-industry classification.
"""
from __future__ import annotations
from datetime import date
from io import StringIO
from pathlib import Path
import sys
import re
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "data/sector_map.csv"
UNIVERSE = ROOT / "data/nse_eq_universe.csv"
AUDIT = ROOT / "data/sector_classification_fallback.csv"
URL = "https://huggingface.co/datasets/kjhq/India-Stock-Symbols-and-Metadata/resolve/main/india.csv"
HEADERS = {"User-Agent": "Mozilla/5.0 SectorDesk classification refresh"}

# Third-party source classes -> dashboard macro/sector buckets.
# The source class itself is retained as INDUSTRY so the mapping is auditable.
CROSSWALK = {
    "Finance": ("Financial Services", "Financial Services"),
    "Process industries": ("Industrials", "Manufacturing & Process Industries"),
    "Technology services": ("Information Technology", "Information Technology"),
    "Producer manufacturing": ("Industrials", "Capital Goods & Manufacturing"),
    "Industrial services": ("Industrials", "Industrial Services & Infrastructure"),
    "Consumer durables": ("Consumer Discretionary", "Consumer Durables"),
    "Distribution services": ("Consumer Discretionary", "Consumer Services & Distribution"),
    "Commercial services": ("Services", "Commercial Services"),
    "Health technology": ("Healthcare", "Healthcare"),
    "Health services": ("Healthcare", "Healthcare"),
    "Energy minerals": ("Energy", "Energy"),
    "Transportation": ("Services", "Transportation & Logistics"),
    "Consumer non-durables": ("Fast Moving Consumer Goods", "Fast Moving Consumer Goods"),
    "Non-energy minerals": ("Commodities", "Metals, Mining & Minerals"),
    "Electronic technology": ("Industrials", "Electronics & Electricals"),
    "Retail trade": ("Consumer Discretionary", "Retail"),
    "Utilities": ("Utilities", "Power & Utilities"),
    "Consumer services": ("Consumer Discretionary", "Consumer Services"),
    "Miscellaneous": ("Diversified", "Diversified"),
}

def main() -> int:
    mapping = pd.read_csv(MAP, dtype=str).fillna("")
    universe = pd.read_csv(UNIVERSE, dtype=str).fillna("")
    for frame in (mapping, universe):
        frame["SYMBOL"] = frame["SYMBOL"].astype(str).str.strip().str.upper()
    response = requests.get(URL, headers=HEADERS, timeout=(15, 60))
    response.raise_for_status()
    ref = pd.read_csv(StringIO(response.content.decode("utf-8-sig")), dtype=str).fillna("")
    required = {"ticker", "market", "sector"}
    if not required.issubset({c.lower() for c in ref.columns}):
        raise RuntimeError(f"Fallback reference schema changed: {list(ref.columns)}")
    ref.columns = [c.lower().strip() for c in ref.columns]
    ref["ticker"] = ref["ticker"].str.strip().str.upper()
    ref["market"] = ref["market"].str.strip().str.upper()
    ref["sector"] = ref["sector"].str.strip()
    ref["name"] = ref["name"].str.strip()
    nse_ref = ref[ref["market"].eq("NSE")].drop_duplicates("ticker", keep="last")
    ticker_lookup = nse_ref.set_index("ticker")["sector"].to_dict()

    def name_key(value: str) -> str:
        value = str(value or "").lower().replace("&", " and ")
        value = value.replace("limited", " ").replace("ltd", " ")
        value = value.replace("company", " ").replace(" co ", " ")
        return re.sub(r"[^a-z0-9]", "", value)

    ref["name_key"] = ref["name"].map(name_key)
    name_lookup = {}
    for key, group in ref[ref["name_key"].ne("")].groupby("name_key"):
        labels = sorted(set(group["sector"].dropna().astype(str)) - {""})
        if len(labels) == 1:
            name_lookup[key] = labels[0]

    blank = mapping["SECTOR"].str.strip().eq("")
    rows = []
    missing_source = []
    today = date.today().isoformat()
    for idx in mapping.index[blank]:
        symbol = mapping.at[idx, "SYMBOL"]
        source_class = ticker_lookup.get(symbol, "")
        match_method = "NSE ticker match"
        if not source_class:
            source_class = name_lookup.get(name_key(mapping.at[idx, "COMPANY"]), "")
            match_method = "company-name match across NSE/BSE reference"
        if source_class not in CROSSWALK:
            missing_source.append(symbol)
            continue
        macro, sector = CROSSWALK[source_class]
        mapping.at[idx, "MACRO_SECTOR"] = macro
        mapping.at[idx, "SECTOR"] = sector
        existing_industry = str(mapping.at[idx, "INDUSTRY"] or "").strip()
        if not existing_industry:
            mapping.at[idx, "INDUSTRY"] = source_class
        mapping.at[idx, "BASIC_INDUSTRY"] = ""
        mapping.at[idx, "CLASSIFICATION_SOURCE"] = (
            ("NSE constituent industry label retained; " if existing_industry else "")
            + "broad sector crosswalk from CC0 Hugging Face "
            "kjhq/India-Stock-Symbols-and-Metadata (not official NSE four-level taxonomy)"
        )
        mapping.at[idx, "VERIFICATION_STATUS"] = (
            "NSE_INDUSTRY_PLUS_THIRD_PARTY_SECTOR_REVIEW"
            if existing_industry else "THIRD_PARTY_COARSE_REVIEW"
        )
        mapping.at[idx, "LAST_VERIFIED"] = today
        rows.append({
            "SYMBOL": symbol,
            "COMPANY": mapping.at[idx, "COMPANY"],
            "MACRO_SECTOR": macro,
            "SECTOR": sector,
            "INDUSTRY": mapping.at[idx, "INDUSTRY"],
            "BASIC_INDUSTRY": "",
            "SOURCE": "Hugging Face CC0: kjhq/India-Stock-Symbols-and-Metadata",
            "MATCH_METHOD": match_method,
            "STATUS": "THIRD_PARTY_COARSE_REVIEW",
            "LAST_VERIFIED": today,
        })

    # A symbol absent from the fallback is not silently dumped into Diversified.
    # Fail the workflow so the remaining names can be researched and mapped.
    if missing_source:
        print(f"Fallback reference does not cover {len(missing_source)} NSE symbols:", file=sys.stderr)
        print(", ".join(missing_source[:250]), file=sys.stderr)
        raise RuntimeError("Classification incomplete: add reviewed mappings for missing symbols.")

    fallback = pd.DataFrame(rows, columns=[
        "SYMBOL","COMPANY","MACRO_SECTOR","SECTOR","INDUSTRY","BASIC_INDUSTRY",
        "SOURCE","MATCH_METHOD","STATUS","LAST_VERIFIED"
    ])
    fallback.to_csv(AUDIT, index=False)
    mapping.to_csv(MAP, index=False)

    # Hard invariant: every active EQ security has a broad sector assignment.
    expected = set(universe["SYMBOL"].dropna().astype(str).str.strip().str.upper()) - {""}
    actual = mapping.set_index("SYMBOL")["SECTOR"].to_dict()
    unresolved = sorted(s for s in expected if not str(actual.get(s, "")).strip())
    if unresolved:
        raise RuntimeError(f"{len(unresolved)} universe symbols still lack a sector: {', '.join(unresolved[:100])}")
    print(f"Sector coverage: {len(expected):,}/{len(expected):,} NSE EQ symbols")
    print(f"Official/index-source rows retained: {(mapping['VERIFICATION_STATUS'].str.startswith('NSE_')).sum():,}")
    print(f"Broad fallback rows: {len(fallback):,} (review flagged)")
    print("No NSE EQ symbol left without a broad sector.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
