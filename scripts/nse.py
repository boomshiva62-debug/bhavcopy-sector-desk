from __future__ import annotations
from datetime import date
from io import BytesIO
from pathlib import Path
import time, zipfile
import pandas as pd
import requests

BASE = "https://nsearchives.nseindia.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BhavcopySectorDesk/1.0; +https://github.com/)",
    "Accept": "text/csv,application/zip,*/*",
    "Referer": "https://www.nseindia.com/all-reports",
}

def _get(url: str, timeout: int = 30) -> bytes:
    last = None
    for attempt in range(4):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200 and r.content:
                return r.content
            last = RuntimeError(f"HTTP {r.status_code}: {url}")
        except requests.RequestException as exc:
            last = exc
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Download failed: {url}; {last}")

def download_udiff(day: date) -> pd.DataFrame:
    name = f"BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
    content = _get(f"{BASE}/content/cm/{name}")
    with zipfile.ZipFile(BytesIO(content)) as zf:
        csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csvs:
            raise ValueError(f"No CSV inside {name}")
        with zf.open(csvs[0]) as f:
            return pd.read_csv(f, low_memory=False)

def download_full(day: date) -> pd.DataFrame:
    name = f"sec_bhavdata_full_{day:%d%m%Y}.csv"
    content = _get(f"{BASE}/products/content/{name}")
    return pd.read_csv(BytesIO(content), low_memory=False)

def _col(df: pd.DataFrame, *names: str):
    lookup = {str(c).strip().upper(): c for c in df.columns}
    for n in names:
        if n.upper() in lookup:
            return lookup[n.upper()]
    return None

def normalize(day: date, udiff: pd.DataFrame, full: pd.DataFrame | None) -> pd.DataFrame:
    # UDiFF column names are normalized defensively because NSE may extend the schema.
    sym = _col(udiff, "TckrSymb", "SYMBOL", "TckrSymb ")
    series = _col(udiff, "SctySrs", "SERIES")
    op = _col(udiff, "OpnPric", "OPEN")
    hi = _col(udiff, "HghPric", "HIGH")
    lo = _col(udiff, "LwPric", "LOW")
    cl = _col(udiff, "ClsPric", "CLOSE")
    vol = _col(udiff, "TtlTradgVol", "TOTTRDQTY", "TOTALTRADEDQUANTITY")
    isin = _col(udiff, "ISIN")
    missing = [label for label, col in [("symbol",sym),("open",op),("high",hi),("low",lo),("close",cl),("volume",vol)] if col is None]
    if missing:
        raise ValueError(f"UDiFF schema missing {missing}; columns={list(udiff.columns)}")
    out = pd.DataFrame({
        "date": day.isoformat(),
        "symbol": udiff[sym].astype(str).str.strip().str.upper(),
        "series": udiff[series].astype(str).str.strip().str.upper() if series else "EQ",
        "open": pd.to_numeric(udiff[op], errors="coerce"),
        "high": pd.to_numeric(udiff[hi], errors="coerce"),
        "low": pd.to_numeric(udiff[lo], errors="coerce"),
        "close": pd.to_numeric(udiff[cl], errors="coerce"),
        "volume": pd.to_numeric(udiff[vol], errors="coerce"),
        "isin": udiff[isin].astype(str).str.strip() if isin else "",
        "delivery_qty": pd.NA,
        "delivery_pct": pd.NA,
        "traded_value": pd.NA,
    })
    # Cash equity universe only. Keep EQ series by default; excludes ETFs / debt / SME series.
    out = out[out["series"].eq("EQ")].copy()

    if full is not None:
        f = full.copy()
        f.columns = [str(c).strip().upper() for c in f.columns]
        fsym = _col(f, "SYMBOL")
        fseries = _col(f, "SERIES")
        fdel = _col(f, "DELIV_QTY", "DELIVERABLEQTY", "DELIVQTY")
        fpct = _col(f, "DELIV_PER", "DELIVERABLEPERCENT", "DELIVPER")
        fvalue = _col(f, "TURNOVER_LACS", "TOTTRDVAL", "TOTALTRADEDVALUE")
        if fsym:
            f["__SYMBOL"] = f[fsym].astype(str).str.strip().str.upper()
            if fseries:
                f = f[f[fseries].astype(str).str.strip().str.upper().eq("EQ")]
            f = f.drop_duplicates("__SYMBOL", keep="last").set_index("__SYMBOL")
            out = out.join(pd.to_numeric(f[fdel], errors="coerce").rename("delivery_qty"), on="symbol") if fdel else out
            if fpct:
                out["delivery_pct"] = out["symbol"].map(pd.to_numeric(f[fpct], errors="coerce"))
            if fvalue:
                out["traded_value"] = out["symbol"].map(pd.to_numeric(f[fvalue], errors="coerce"))
    out = out.dropna(subset=["close"]).drop_duplicates(["date","symbol"])
    return out
