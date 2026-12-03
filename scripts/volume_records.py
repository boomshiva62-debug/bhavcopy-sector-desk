from __future__ import annotations
import pandas as pd


def build_volume_records(daily: pd.DataFrame) -> dict:
    """Find latest-session volume records using only available NSE Bhavcopy history.

    HVE: all available history; HVY: rolling 365 calendar days;
    HVQ/LVQ: current calendar quarter. Latest session is included in each window.
    """
    if daily.empty:
        return {"as_of": None, "lookbacks": {}, "lists": {"hve": [], "hvy": [], "hvq": [], "lvq": []}}

    x = daily.copy()
    x["date"] = pd.to_datetime(x["date"], errors="coerce")
    x["volume"] = pd.to_numeric(x["volume"], errors="coerce")
    x["symbol"] = x["symbol"].astype(str).str.upper().str.strip()
    x = x.dropna(subset=["date", "volume"])
    if "series" in x.columns:
        x = x[x["series"].astype(str).str.upper().isin(["EQ", "BE", "BZ"])]
    x = x[x["volume"] > 0].sort_values(["symbol", "date"])
    if x.empty:
        return {"as_of": None, "lookbacks": {}, "lists": {"hve": [], "hvy": [], "hvq": [], "lvq": []}}

    as_of = x["date"].max()
    latest = x[x["date"].eq(as_of)].copy()
    rolling_start = as_of - pd.Timedelta(days=364)
    quarter_start = pd.Timestamp(as_of.year, ((as_of.month - 1) // 3) * 3 + 1, 1)
    rolling = x[x["date"].ge(rolling_start)]
    quarter = x[x["date"].ge(quarter_start)]

    def aggregate(frame: pd.DataFrame) -> pd.DataFrame:
        return frame.groupby("symbol").agg(
            reference_volume=("volume", "max"),
            min_volume=("volume", "min"),
            sessions=("volume", "size")
        )

    all_stats = aggregate(x)
    year_stats = aggregate(rolling)
    quarter_stats = aggregate(quarter)
    company_col = "COMPANY" if "COMPANY" in latest.columns else None
    sector_col = "SECTOR" if "SECTOR" in latest.columns else None
    industry_col = "INDUSTRY" if "INDUSTRY" in latest.columns else None

    def make_rows(stats: pd.DataFrame, mode: str) -> list[dict]:
        joined = latest.set_index("symbol").join(stats, how="inner", rsuffix="_period")
        rows = []
        for symbol, r in joined.iterrows():
            volume = float(r["volume"])
            ref = float(r["reference_volume"] if mode != "lvq" else r["min_volume"])
            if volume != ref:
                continue
            row = {
                "symbol": symbol,
                "company": str(r.get(company_col) or symbol) if company_col else symbol,
                "sector": str(r.get(sector_col) or "Unclassified") if sector_col else "Unclassified",
                "industry": str(r.get(industry_col) or "Unclassified") if industry_col else "Unclassified",
                "date": r["date"].strftime("%Y-%m-%d"),
                "volume": int(volume),
                "record_volume": int(ref),
                "sessions_in_window": int(r["sessions"])
            }
            for col, key in (("close", "close"), ("traded_value", "traded_value"), ("delivery_pct", "delivery_pct")):
                value = r.get(col)
                row[key] = round(float(value), 2) if pd.notna(value) else None
            rows.append(row)
        rows.sort(key=lambda z: (z["volume"], z["symbol"]), reverse=(mode != "lvq"))
        return rows

    return {
        "as_of": as_of.strftime("%Y-%m-%d"),
        "lookbacks": {
            "hve": "All available history in the NSE Bhavcopy dataset",
            "hvy": f"Rolling 365 calendar days from {rolling_start.strftime('%Y-%m-%d')} through {as_of.strftime('%Y-%m-%d')}",
            "hvq": f"Current calendar quarter from {quarter_start.strftime('%Y-%m-%d')} through {as_of.strftime('%Y-%m-%d')}",
            "lvq": f"Current calendar quarter from {quarter_start.strftime('%Y-%m-%d')} through {as_of.strftime('%Y-%m-%d')}"
        },
        "lists": {
            "hve": make_rows(all_stats, "high"),
            "hvy": make_rows(year_stats, "high"),
            "hvq": make_rows(quarter_stats, "high"),
            "lvq": make_rows(quarter_stats, "lvq")
        }
    }
