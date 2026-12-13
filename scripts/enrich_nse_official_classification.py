#!/usr/bin/env python3
"""Enrich NSE EQ rows with the four classification fields returned by NSE quote data.

Only exact fields returned by NSE are written. Existing third-party/user labels are
preserved in the audit file and replaced only when NSE returns a non-empty value.
If NSE blocks the public endpoint, the script records that fact and exits cleanly;
it never manufactures missing levels.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "data/sector_map.csv"
AUDIT = ROOT / "data/nse_company_classification_audit.csv"
CACHE = ROOT / "data/nse_company_classification_cache.json"
BASE = "https://www.nseindia.com"
FIELDS = ("MACRO_SECTOR", "SECTOR", "INDUSTRY", "BASIC_INDUSTRY")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.nseindia.com/get-quotes/equity?symbol=RELIANCE",
    "X-Requested-With": "XMLHttpRequest",
}

def clean(value):
    if value is None:
        return ""
    value = str(value).strip()
    return "" if value.lower() in {"", "none", "null", "nan", "-"} else value

def extract(payload):
    # NSE quote payloads have used both industryInfo object and secInfo fields.
    info = payload.get("industryInfo") or {}
    sec = payload.get("secInfo") or {}
    if not isinstance(info, dict):
        info = {}
    return {
        "MACRO_SECTOR": clean(info.get("macro") or sec.get("macro")),
        "SECTOR": clean(info.get("sector") or sec.get("sector")),
        "INDUSTRY": clean(info.get("industry") or sec.get("industryInfo")),
        "BASIC_INDUSTRY": clean(info.get("basicIndustry") or sec.get("basicIndustry")),
    }

def main():
    if not MAP.exists():
        raise SystemExit(f"Missing {MAP}")
    df = pd.read_csv(MAP, dtype=str).fillna("")
    for col in ["SYMBOL", "CLASSIFICATION_SOURCE", "VERIFICATION_STATUS", "LAST_VERIFIED", *FIELDS]:
        if col not in df:
            df[col] = ""
    cache = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:
            cache = {}
    session = requests.Session()
    session.headers.update(HEADERS)
    try:
        warm = session.get(BASE + "/get-quotes/equity?symbol=RELIANCE", timeout=(10, 25))
        warm.raise_for_status()
    except Exception as exc:
        print(f"NSE session warm-up unavailable: {exc}")
    targets = []
    for i, row in df.iterrows():
        symbol = clean(row["SYMBOL"]).upper()
        if symbol and not all(clean(row[f]) for f in FIELDS) and symbol not in cache:
            targets.append((i, symbol))
    print(f"Official NSE classification lookups required: {len(targets):,}", flush=True)
    fetched = 0
    blocked = False
    for n, (i, symbol) in enumerate(targets, 1):
        try:
            response = session.get(BASE + "/api/quote-equity", params={"symbol": symbol}, timeout=(10, 25))
            if response.status_code in (403, 429):
                print(f"NSE rate/access response {response.status_code} at {symbol}; stopping safely.", flush=True)
                blocked = True
                break
            response.raise_for_status()
            payload = response.json()
            values = extract(payload)
            if not any(values.values()):
                # A quote can exist without an industry classification; cache the empty response
                # for this run only, not permanently.
                continue
            cache[symbol] = {"values": values, "retrieved_at": datetime.now(timezone.utc).isoformat()}
            fetched += 1
        except (requests.RequestException, ValueError) as exc:
            print(f"Lookup failed for {symbol}: {exc}", flush=True)
        if n % 25 == 0:
            print(f"Processed {n:,}/{len(targets):,}; NSE classifications found: {fetched:,}", flush=True)
        time.sleep(0.35)
    audit = []
    for i, row in df.iterrows():
        symbol = clean(row["SYMBOL"]).upper()
        entry = cache.get(symbol, {})
        values = entry.get("values", {}) if isinstance(entry, dict) else {}
        changed = []
        previous = {}
        for field in FIELDS:
            official = clean(values.get(field))
            if official:
                current = clean(df.at[i, field])
                if current != official:
                    previous[field] = current
                    df.at[i, field] = official
                    changed.append(field)
        if changed:
            df.at[i, "CLASSIFICATION_SOURCE"] = "NSE India quote-equity industryInfo/secInfo (official NSE response)"
            df.at[i, "VERIFICATION_STATUS"] = "NSE_OFFICIAL_QUOTE_CLASSIFICATION"
            df.at[i, "LAST_VERIFIED"] = date.today().isoformat()
            audit.append({
                "SYMBOL": symbol,
                "FIELDS_UPDATED": ";".join(changed),
                "PREVIOUS_VALUES_JSON": json.dumps(previous, ensure_ascii=False, sort_keys=True),
                "NSE_VALUES_JSON": json.dumps({f: clean(values.get(f)) for f in FIELDS}, ensure_ascii=False, sort_keys=True),
                "RETRIEVED_AT": entry.get("retrieved_at", ""),
            })
    df.to_csv(MAP, index=False)
    pd.DataFrame(audit, columns=["SYMBOL","FIELDS_UPDATED","PREVIOUS_VALUES_JSON","NSE_VALUES_JSON","RETRIEVED_AT"]).to_csv(AUDIT, index=False)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    coverage = {f: int(df[f].map(clean).ne("").sum()) for f in FIELDS}
    print(f"NSE official rows updated this run: {len(audit):,}; cached official symbols: {len(cache):,}")
    print("Hierarchy coverage: " + ", ".join(f"{k}={v:,}/{len(df):,}" for k,v in coverage.items()))
    if blocked:
        print("NSE access limited this run. Partial results retained; remaining blanks are not guessed.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
