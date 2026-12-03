from datetime import date
from io import BytesIO
import time
import zipfile

import pandas as pd
import requests

BASE = "https://nsearchives.nseindia.com"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept": "*/*",
    "Referer": "https://www.nseindia.com/",
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


def _get(url):
    for attempt in range(2):
        try:
            print(f"Downloading: {url}", flush=True)

            response = SESSION.get(
                url,
                timeout=(8, 15)
            )

            print(
                f"HTTP status: {response.status_code}",
                flush=True
            )

            response.raise_for_status()

            if not response.content:
                raise ValueError("Empty response")

            return response.content

        except Exception as exc:
            print(
                f"Attempt {attempt + 1} failed: {exc}",
                flush=True
            )

            if attempt == 0:
                time.sleep(2)

    raise RuntimeError(f"Download failed: {url}")


def download_udiff(day: date):
    filename = (
        f"BhavCopy_NSE_CM_0_0_0_"
        f"{day:%Y%m%d}_F_0000.csv.zip"
    )

    url = f"{BASE}/content/cm/{filename}"

    content = _get(url)

    with zipfile.ZipFile(BytesIO(content)) as archive:
        csv_files = [
            name for name in archive.namelist()
            if name.lower().endswith(".csv")
        ]

        if not csv_files:
            raise ValueError("CSV not found in ZIP")

        with archive.open(csv_files[0]) as file:
            return pd.read_csv(file, low_memory=False)


def download_full(day: date):
    filename = f"sec_bhavdata_full_{day:%d%m%Y}.csv"

    url = f"{BASE}/products/content/{filename}"

    content = _get(url)

    return pd.read_csv(BytesIO(content), low_memory=False)


def _col(df, *names):
    lookup = {
        str(c).strip().upper(): c
        for c in df.columns
    }

    for name in names:
        if name.upper() in lookup:
            return lookup[name.upper()]

    return None


def normalize(day, udiff, full):

    sym = _col(udiff, "TckrSymb", "SYMBOL")
    series = _col(udiff, "SctySrs", "SERIES")
    op = _col(udiff, "OpnPric", "OPEN")
    hi = _col(udiff, "HghPric", "HIGH")
    lo = _col(udiff, "LwPric", "LOW")
    cl = _col(udiff, "ClsPric", "CLOSE")
    vol = _col(
        udiff,
        "TtlTradgVol",
        "TOTTRDQTY"
    )
    isin = _col(udiff, "ISIN")

    required = [sym, op, hi, lo, cl, vol]

    if any(c is None for c in required):
        raise ValueError(
            f"Unexpected NSE UDiFF columns: {list(udiff.columns)}"
        )

    out = pd.DataFrame({
        "date": day.isoformat(),
        "symbol": udiff[sym].astype(str).str.strip().str.upper(),
        "series": (
            udiff[series].astype(str).str.strip().str.upper()
            if series else "EQ"
        ),
        "open": pd.to_numeric(udiff[op], errors="coerce"),
        "high": pd.to_numeric(udiff[hi], errors="coerce"),
        "low": pd.to_numeric(udiff[lo], errors="coerce"),
        "close": pd.to_numeric(udiff[cl], errors="coerce"),
        "volume": pd.to_numeric(udiff[vol], errors="coerce"),
        "isin": udiff[isin].astype(str) if isin else "",
        "delivery_qty": pd.NA,
        "delivery_pct": pd.NA,
        "traded_value": pd.NA,
    })

    out = out[out["series"].eq("EQ")].copy()

    if full is not None:
        f = full.copy()
        f.columns = [str(c).strip().upper() for c in f.columns]

        fsym = _col(f, "SYMBOL")
        fseries = _col(f, "SERIES")
        fdel = _col(f, "DELIV_QTY", "DELIVERABLEQTY")
        fpct = _col(f, "DELIV_PER", "DELIVERABLEPERCENT")
        fvalue = _col(f, "TURNOVER_LACS", "TOTTRDVAL")

        if fsym:
            f["__SYMBOL"] = (
                f[fsym].astype(str).str.strip().str.upper()
            )

            if fseries:
                f = f[
                    f[fseries].astype(str).str.strip().str.upper().eq("EQ")
                ]

            f = f.drop_duplicates("__SYMBOL").set_index("__SYMBOL")

            if fdel:
                out["delivery_qty"] = out["symbol"].map(
                    pd.to_numeric(f[fdel], errors="coerce")
                )

            if fpct:
                out["delivery_pct"] = out["symbol"].map(
                    pd.to_numeric(f[fpct], errors="coerce")
                )

            if fvalue:
                out["traded_value"] = out["symbol"].map(
                    pd.to_numeric(f[fvalue], errors="coerce")
                )

    return (
        out.dropna(subset=["close"])
        .drop_duplicates(["date", "symbol"])
    )
