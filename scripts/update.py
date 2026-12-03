from __future__ import annotations
import argparse, json, os
from datetime import date, timedelta
from pathlib import Path
import pandas as pd
from pipeline import update_days, calendar_days, load_history
from analytics import enrich, latest_snapshot, sector_table, make_backtest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/dashboard"
OUT.mkdir(parents=True, exist_ok=True)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["latest","backfill"], default="latest")
    p.add_argument("--days", type=int, default=int(os.getenv("HISTORY_DAYS","420")))
    p.add_argument("--max-days", type=int, default=int(os.getenv("MAX_BACKFILL_DAYS_PER_RUN","20")))
    args = p.parse_args()
    today = date.today()
    history = load_history()
    if args.mode == "latest":
        start = today - timedelta(days=7)
        days = calendar_days(start, today)
    else:
        earliest = pd.to_datetime(history["date"]).min().date() if not history.empty else today - timedelta(days=args.days)
        target = today - timedelta(days=args.days)
        # Backfill from oldest missing region toward present; bounded per workflow run.
        start = target if history.empty else target
        days = calendar_days(start, today)
        have = set(history["date"].astype(str)) if not history.empty else set()
        days = [d for d in days if d.isoformat() not in have]
        days = days[:max(1,args.max_days)]
    rows, errors = update_days(days)
    hist = load_history()
    if hist.empty:
        raise SystemExit("No daily data available yet. Check NSE download logs and retry.")
    enriched = enrich(hist)
    enriched["date"] = pd.to_datetime(enriched["date"]).dt.strftime("%Y-%m-%d")
    snap = latest_snapshot(enriched)
    sectors = sector_table(snap)
    trades, stats = make_backtest(enriched)
    # CSV retained for audit/backtest and compact JSON for the static site.
    enriched.to_csv(ROOT/"data/processed/enriched.csv", index=False)
    def records(frame, cols=None):
        if frame.empty: return []
        y = frame if cols is None else frame[cols]
        return json.loads(y.replace({float("nan"):None}).to_json(orient="records", date_format="iso"))
    stock_cols = ["symbol","series","close","open","high","low","volume","delivery_qty","delivery_pct","ret_1d","ret_5d","ret_20d","ret_60d","sma20","sma50","sma200","rel_volume","above_sma20","above_sma50","above_sma200","near_52w_high_pct","breakout_signal","SECTOR","INDUSTRY"]
    stock = snap.copy()
    stock = stock.replace({float("nan"):None})
    (OUT/"stocks.json").write_text(json.dumps(records(stock,stock_cols), allow_nan=False))
    (OUT/"sectors.json").write_text(json.dumps(records(sectors), allow_nan=False))
    trades_out = trades.sort_values("date",ascending=False).head(300).copy()
    (OUT/"backtest.json").write_text(json.dumps({"stats":stats,"trades":records(trades_out,["date","symbol","SECTOR","close","entry_open","rel_volume","return_5d_pct","return_10d_pct","return_20d_pct"])}, allow_nan=False))
    dates = sorted(enriched["date"].unique())
    sector_map = pd.read_csv(ROOT/"data/sector_map.csv", dtype=str).fillna("")
    sector_map["SECTOR"] = sector_map["SECTOR"].astype(str).str.strip()
    sector_map["INDUSTRY"] = sector_map["INDUSTRY"].astype(str).str.strip()
    sector_map["VERIFICATION_STATUS"] = sector_map["VERIFICATION_STATUS"].astype(str).str.strip()
    classified_symbols = int(sector_map["SECTOR"].ne("").sum())
    industry_symbols = int(sector_map["INDUSTRY"].ne("").sum())
    total_symbols = int(sector_map["SYMBOL"].nunique())
    partial_symbols = int(sector_map["VERIFICATION_STATUS"].eq("NSE_INDEX_INDUSTRY_PARTIAL").sum())
    conflict_symbols = int(sector_map["VERIFICATION_STATUS"].eq("SOURCE_CONFLICT_REVIEW").sum())
    (OUT/"meta.json").write_text(json.dumps({
        "as_of": str(snap["date"].iloc[0]) if not snap.empty else None,
        "symbols": int(snap["symbol"].nunique()),
        "classified_symbols": classified_symbols,
        "unclassified_symbols": max(0, total_symbols-classified_symbols),
        "classification_coverage_pct": round(classified_symbols/total_symbols*100, 2) if total_symbols else 0,
        "industry_coverage_pct": round(industry_symbols/total_symbols*100, 2) if total_symbols else 0,
        "industry_labelled_symbols": industry_symbols,
        "partial_nse_index_symbols": partial_symbols,
        "classification_conflicts": conflict_symbols,
        "history_start": dates[0] if dates else None,
        "history_end": dates[-1] if dates else None,
        "rows_added": int(rows),
        "download_errors": errors[:20],
        "last_updated_utc": pd.Timestamp.utcnow().isoformat()
    }, indent=2))
    print(f"Update complete. Added {rows} rows; errors={len(errors)}; as_of={dates[-1] if dates else 'n/a'}")

if __name__ == "__main__":
    main()
