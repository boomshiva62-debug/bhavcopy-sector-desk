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
USER_SOURCE = ROOT / "data/backtest_classification_source.csv"
CAP_BUCKETS = ROOT / "data/marketcap_buckets.csv"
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

    # User-provided dated source: use the latest dated row per symbol.
    # Keep source sector labels verbatim; do not claim official NSE industry levels.
    user_lookup = {}
    if USER_SOURCE.exists():
        user = pd.read_csv(USER_SOURCE, dtype=str).fillna("")
        required_user = {"Date", "Symbol", "Marketcapname", "Sector"}
        if not required_user.issubset(set(user.columns)):
            raise RuntimeError(f"User classification CSV must contain {sorted(required_user)}")
        user["Symbol"] = user["Symbol"].astype(str).str.strip().str.upper()
        user["Sector"] = user["Sector"].astype(str).str.strip()
        user["_date"] = pd.to_datetime(user["Date"], format="%d-%m-%Y", errors="coerce")
        if user["_date"].isna().any():
            raise RuntimeError("User classification CSV has invalid dates; expected DD-MM-YYYY")
        user = user[user["Symbol"].ne("") & user["Sector"].ne("")].sort_values("_date")
        latest_user = user.drop_duplicates("Symbol", keep="last")
        user_lookup = latest_user.set_index("Symbol").to_dict("index")
        latest_user[["Symbol", "Date", "Marketcapname", "Sector"]].rename(columns={"Symbol":"SYMBOL", "Date":"AS_OF", "Marketcapname":"MARKET_CAP_BUCKET", "Sector":"SOURCE_SECTOR"}).to_csv(CAP_BUCKETS, index=False)
        print(f"Loaded user source: {len(user):,} dated rows; {len(latest_user):,} latest symbols")
    else:
        print(f"User source not present; expected {USER_SOURCE.relative_to(ROOT)}")

    USER_MACRO = {
        "Aerospace & Defence":"Industrials", "Auto":"Consumer Discretionary", "Bank":"Financial Services",
        "Building Materials":"Commodities", "Castings, Forgings & Fasteners":"Industrials", "Chemicals":"Commodities",
        "Co-Working":"Services", "Consumer Discretionary":"Consumer Discretionary", "Energy":"Energy",
        "FMCG":"Fast Moving Consumer Goods", "Financials":"Financial Services", "Healthcare":"Healthcare",
        "I.T":"Information Technology", "Industrials":"Industrials", "Media":"Consumer Discretionary",
        "Metals & Mining":"Commodities", "Miscellaneous":"Diversified", "Plastic products":"Commodities",
        "Power & Utilities":"Utilities", "Readymade Garments/Apparels":"Consumer Discretionary",
        "Realty":"Consumer Discretionary", "Services":"Services", "Telecom":"Telecommunication",
        "Telecom-Service":"Telecommunication", "Textiles":"Consumer Discretionary", "Transportation":"Services"
    }

    blank = mapping["SECTOR"].str.strip().eq("")
    rows = []
    missing_source = []
    today = date.today().isoformat()
    for idx in mapping.index[blank]:
        symbol = mapping.at[idx, "SYMBOL"]
        user_row = user_lookup.get(symbol)
        if user_row and str(user_row.get("Sector", "")).strip():
            source_sector = str(user_row["Sector"]).strip()
            macro = USER_MACRO.get(source_sector, "Diversified")
            mapping.at[idx, "MACRO_SECTOR"] = macro
            mapping.at[idx, "SECTOR"] = source_sector
            mapping.at[idx, "INDUSTRY"] = ""
            mapping.at[idx, "BASIC_INDUSTRY"] = ""
            mapping.at[idx, "CLASSIFICATION_SOURCE"] = "User-provided dated backtest database; latest row per symbol"
            mapping.at[idx, "VERIFICATION_STATUS"] = "USER_SOURCE_SECTOR_LABEL"
            mapping.at[idx, "LAST_VERIFIED"] = str(user_row.get("Date", today))
            rows.append({"SYMBOL":symbol, "COMPANY":mapping.at[idx, "COMPANY"], "MACRO_SECTOR":macro, "SECTOR":source_sector, "INDUSTRY":"", "BASIC_INDUSTRY":"", "SOURCE":"User-provided dated backtest database", "MATCH_METHOD":"Exact NSE ticker", "STATUS":"USER_SOURCE_SECTOR_LABEL", "LAST_VERIFIED":str(user_row.get("Date", today))})
            continue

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

    # Keep uncovered names explicitly unresolved; never invent a Diversified label.
    # This lets the EOD pipeline continue while the audit exposes remaining gaps.
    unresolved_rows = []
    for symbol in missing_source:
        unresolved_rows.append({
            "SYMBOL": symbol,
            "COMPANY": mapping.loc[mapping["SYMBOL"].eq(symbol), "COMPANY"].iloc[0]
                if mapping["SYMBOL"].eq(symbol).any() else "",
            "MACRO_SECTOR": "",
            "SECTOR": "",
            "INDUSTRY": "",
            "BASIC_INDUSTRY": "",
            "SOURCE": "No supported match in available classification sources",
            "MATCH_METHOD": "unmatched",
            "STATUS": "UNCLASSIFIED_REQUIRES_REVIEW",
            "LAST_VERIFIED": "",
        })
    if missing_source:
        print(f"Unclassified symbols retained for review: {len(missing_source):,}", file=sys.stderr)
        print(", ".join(missing_source[:250]), file=sys.stderr)

    fallback = pd.DataFrame(rows + unresolved_rows, columns=[
        "SYMBOL","COMPANY","MACRO_SECTOR","SECTOR","INDUSTRY","BASIC_INDUSTRY",
        "SOURCE","MATCH_METHOD","STATUS","LAST_VERIFIED"
    ])
    fallback.to_csv(AUDIT, index=False)
    mapping.to_csv(MAP, index=False)

    expected = set(universe["SYMBOL"].dropna().astype(str).str.strip().str.upper()) - {""}
    actual = mapping.set_index("SYMBOL")["SECTOR"].to_dict()
    unresolved = sorted(s for s in expected if not str(actual.get(s, "")).strip())
    classified = len(expected) - len(unresolved)
    print(f"Broad-sector coverage: {classified:,}/{len(expected):,} NSE EQ symbols")
    print(f"Unclassified NSE EQ symbols: {len(unresolved):,} (listed in {AUDIT.name})")
    print(f"Official/index-source rows retained: {(mapping['VERIFICATION_STATUS'].str.startswith('NSE_')).sum():,}")
    print(f"Fallback audit rows: {len(fallback):,}; unresolved rows are not assigned a guessed sector.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
