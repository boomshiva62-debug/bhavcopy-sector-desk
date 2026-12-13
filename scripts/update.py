from __future__ import annotations
import argparse, json, os
from datetime import date, timedelta
from pathlib import Path
import pandas as pd
from pipeline import update_days, calendar_days, load_history
from analytics import enrich, latest_snapshot, sector_table, make_backtest, build_radar_payload, build_setup_radar, build_industry_leadership
from ranking import build_rankings
from volume_records import build_volume_records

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
    stock_cols = ["date","symbol","series","COMPANY","MACRO_SECTOR","SECTOR","INDUSTRY","BASIC_INDUSTRY","CLASSIFICATION_SOURCE","VERIFICATION_STATUS","LAST_VERIFIED","close","open","high","low","volume","delivery_qty","delivery_pct","ret_1d","ret_5d","ret_20d","ret_60d","rs_rating","traded_value","sma20","sma50","sma200","rel_volume","above_sma20","above_sma50","above_sma200","near_52w_high_pct","breakout_signal"]
    stock = snap.copy()
    stock = stock.replace({float("nan"):None})
    (OUT/"stocks.json").write_text(json.dumps(records(stock,stock_cols), allow_nan=False))
    (OUT/"sectors.json").write_text(json.dumps(records(sectors), allow_nan=False))
    radar = build_radar_payload(enriched, snap, history_days=90)
    (OUT/"radar.json").write_text(json.dumps(radar, allow_nan=False))
    # Publish the all-NSE EMA/ADR/RS/tight-base shortlist for the static dashboard.
    setup_radar = build_setup_radar(enriched, snap, min_adr_pct=3.0)
    (OUT/"setup_radar.json").write_text(json.dumps(setup_radar, allow_nan=False))
    industry_leadership = build_industry_leadership(enriched, snap, comparison_sessions=21)
    (OUT/"industry_leadership.json").write_text(json.dumps(industry_leadership, allow_nan=False))

    # Daily market breadth history. High/low counts use today's intraday high/low
    # against the previous completed 20/120/252-session ranges.
    market = enriched.copy()
    market["date"] = pd.to_datetime(market["date"])
    market = market.sort_values(["symbol", "date"])
    grouped = market.groupby("symbol", group_keys=False)
    for window, label in ((20, "1m"), (120, "6m"), (252, "52w")):
        prior_high = grouped["high"].transform(lambda x: x.shift(1).rolling(window, min_periods=window).max())
        prior_low = grouped["low"].transform(lambda x: x.shift(1).rolling(window, min_periods=window).min())
        market[f"new_high_{label}"] = (market["high"] >= prior_high).where(prior_high.notna())
        market[f"new_low_{label}"] = (market["low"] <= prior_low).where(prior_low.notna())

    history_rows = []
    for day, frame in market.groupby("date", sort=True):
        movers = frame["ret_1d"].dropna()
        p50 = frame["above_sma50"].dropna()
        above = round(float(p50.mean() * 100), 1) if len(p50) else None
        adv = int((movers > 0).sum())
        dec = int((movers < 0).sum())
        eligible_1m = frame["new_high_1m"].notna() & frame["new_low_1m"].notna()
        eligible_6m = frame["new_high_6m"].notna() & frame["new_low_6m"].notna()
        eligible_52w = frame["new_high_52w"].notna() & frame["new_low_52w"].notna()
        high_low_counts = {}
        for label, eligible in (("1m", eligible_1m), ("6m", eligible_6m), ("52w", eligible_52w)):
            subset = frame.loc[eligible]
            high_low_counts[label] = {
                "eligible": int(len(subset)),
                "highs": int(subset[f"new_high_{label}"].sum()) if len(subset) else None,
                "lows": int(subset[f"new_low_{label}"].sum()) if len(subset) else None,
            }
        net_1m = (high_low_counts["1m"]["highs"] - high_low_counts["1m"]["lows"]) if high_low_counts["1m"]["eligible"] else None
        adv_pct = round(float(adv / (adv + dec) * 100), 1) if adv + dec else None
        # If the available history has not yet produced enough 50-DMA values,
        # use advance/decline participation for a provisional market read.
        score = above if above is not None else adv_pct
        if score is None:
            read = "Building"
        elif score >= 65 and (above is None or adv > dec):
            read = "Strength"
        elif score >= 55:
            read = "Healthy"
        elif score >= 45:
            read = "Mixed"
        elif score >= 35:
            read = "Soft"
        else:
            read = "Weak"
        history_rows.append({
            "date": day.strftime("%Y-%m-%d"),
            "symbols": int(frame["symbol"].nunique()),
            "advances": adv,
            "declines": dec,
            "unchanged": int(len(movers) - adv - dec),
            "above_50dma_pct": above,
            "advance_pct": adv_pct,
            "read_basis": "50DMA breadth" if above is not None else "advance/decline breadth",
            "above_50dma_count": int(p50.sum()) if len(p50) else 0,
            "above_50dma_eligible": int(len(p50)),
            "new_high_1m": high_low_counts["1m"]["highs"],
            "new_low_1m": high_low_counts["1m"]["lows"],
            "eligible_1m": high_low_counts["1m"]["eligible"],
            "new_high_6m": high_low_counts["6m"]["highs"],
            "new_low_6m": high_low_counts["6m"]["lows"],
            "eligible_6m": high_low_counts["6m"]["eligible"],
            "new_high_52w": high_low_counts["52w"]["highs"],
            "new_low_52w": high_low_counts["52w"]["lows"],
            "eligible_52w": high_low_counts["52w"]["eligible"],
            "read": read,
            "avg_return_1d": round(float(movers.mean()), 3) if len(movers) else None
        })
    (OUT/"history.json").write_text(json.dumps(history_rows, allow_nan=False))

    # Market-cap segment dashboard: membership is sourced from NSE index constituents.
    # Turnover-share changes are presented as trading-activity proxies, not net fund flows.
    membership_path = ROOT / "data/index_memberships.csv"
    flow_rows = []
    if membership_path.exists():
        memberships = pd.read_csv(membership_path, dtype=str).drop_duplicates(["SYMBOL", "SEGMENT"])
        members = memberships.merge(enriched, left_on="SYMBOL", right_on="symbol", how="inner")
        if not members.empty:
            dates_sorted = sorted(members["date"].dropna().unique())
            latest_days = dates_sorted[-20:]
            all_daily = enriched.groupby("date")["traded_value"].sum(min_count=1)
            for segment in ["Large cap", "Mid cap", "Small cap", "Micro cap"]:
                cohort = members[members["SEGMENT"].eq(segment)].copy()
                snap_cohort = cohort[cohort["date"].eq(dates_sorted[-1])] if dates_sorted else cohort.iloc[0:0]
                def avg_col(frame, col):
                    values = pd.to_numeric(frame[col], errors="coerce").dropna()
                    return round(float(values.mean()), 2) if len(values) else None
                def turnover_share(days):
                    part = cohort[cohort["date"].isin(days)].groupby("date")["traded_value"].sum(min_count=1)
                    totals = all_daily.reindex(days)
                    shares = (part / totals.replace(0, float("nan")) * 100).dropna()
                    return round(float(shares.mean()), 2) if len(shares) else None
                last5 = latest_days[-5:]
                prev5 = latest_days[-10:-5]
                last20 = latest_days[-20:]
                current_share = turnover_share(last5)
                previous_share = turnover_share(prev5)
                flow_rows.append({
                    "segment": segment,
                    "index_proxy": {"Large cap":"Nifty 100","Mid cap":"Nifty Midcap 150","Small cap":"Nifty Smallcap 250","Micro cap":"Nifty Microcap 250"}[segment],
                    "stocks": int(snap_cohort["symbol"].nunique()),
                    "avg_1d": avg_col(snap_cohort, "ret_1d"),
                    "avg_5d": avg_col(snap_cohort, "ret_5d"),
                    "avg_20d": avg_col(snap_cohort, "ret_20d"),
                    "above_20dma_pct": avg_col(snap_cohort, "above_sma20") * 100 if avg_col(snap_cohort, "above_sma20") is not None else None,
                    "turnover_share_5d_pct": current_share,
                    "turnover_share_20d_pct": turnover_share(last20),
                    "turnover_share_change_pp": round(current_share - previous_share, 2) if current_share is not None and previous_share is not None else None,
                    "flow_proxy_label": "Change in traded-value share"
                })
    (OUT/"flow.json").write_text(json.dumps(flow_rows, allow_nan=False))
    trades_out = trades.sort_values("date",ascending=False).head(300).copy()
    (OUT/"backtest.json").write_text(json.dumps({"stats":stats,"trades":records(trades_out,["date","symbol","SECTOR","close","entry_open","rel_volume","return_5d_pct","return_10d_pct","return_20d_pct"])}, allow_nan=False))

    # Weekly setup scan: weekly close above the prior 10-week high,
    # above the 10-week average, with volume above its 10-week average.
    weekly_source = enriched.copy()
    weekly_source["date"] = pd.to_datetime(weekly_source["date"])
    weekly_source = weekly_source.sort_values(["symbol", "date"])
    weekly = weekly_source.groupby(["symbol", pd.Grouper(key="date", freq="W-FRI")]).agg(
        week_date=("date", "max"),
        close=("close", "last"),
        high=("high", "max"),
        low=("low", "min"),
        volume=("volume", "sum"),
        SECTOR=("SECTOR", "last"),
        COMPANY=("COMPANY", "last"),
        near_52w_high_pct=("near_52w_high_pct", "last")
    ).reset_index()
    weekly = weekly.sort_values(["symbol", "date"])
    wg = weekly.groupby("symbol", group_keys=False)
    weekly["prior_high_10w"] = wg["high"].transform(lambda x: x.shift(1).rolling(10, min_periods=10).max())
    weekly["sma_10w"] = wg["close"].transform(lambda x: x.rolling(10, min_periods=10).mean())
    weekly["avg_volume_10w"] = wg["volume"].transform(lambda x: x.shift(1).rolling(10, min_periods=8).mean())
    weekly["ret_1w"] = wg["close"].pct_change() * 100
    weekly["ret_4w"] = wg["close"].pct_change(4) * 100
    weekly["rel_volume_10w"] = weekly["volume"] / weekly["avg_volume_10w"].replace(0, pd.NA)
    weekly["weekly_signal"] = (
        (weekly["close"] > weekly["prior_high_10w"])
        & (weekly["close"] > weekly["sma_10w"])
        & (weekly["rel_volume_10w"] >= 1.2)
    )
    latest_week = weekly["date"].max()
    weekly_signals = weekly[weekly["date"].eq(latest_week) & weekly["weekly_signal"].fillna(False)].copy()
    weekly_signals = weekly_signals.sort_values(["SECTOR", "ret_4w"], ascending=[True, False])
    latest_rs = snap.set_index("symbol")["rs_rating"] if "rs_rating" in snap.columns else pd.Series(dtype=float)
    weekly_signals["rs_rating"] = weekly_signals["symbol"].map(latest_rs)
    weekly_cols = ["symbol", "COMPANY", "SECTOR", "week_date", "close", "ret_1w", "ret_4w", "rs_rating", "rel_volume_10w", "near_52w_high_pct"]
    (OUT/"weekly.json").write_text(json.dumps(records(weekly_signals, weekly_cols), allow_nan=False))

    # One EOD shortlist ranked on nine technical factors (0-10 each).
    top10 = build_rankings(enriched, weekly, limit=10)
    (OUT/"volume_records.json").write_text(json.dumps(build_volume_records(enriched), allow_nan=False))
    (OUT/"top10.json").write_text(json.dumps({
        "as_of": str(snap["date"].iloc[0]) if not snap.empty else None,
        "method": "Nine-factor EOD model; each factor scored 0-10; total 0-90",
        "universe": "NSE cash EQ/BE/BZ with at least Rs 1 crore traded value and available 60-session relative strength",
        "stocks": top10
    }, allow_nan=False))
    dates = sorted(enriched["date"].unique())
    sector_map = pd.read_csv(ROOT/"data/sector_map.csv", dtype=str).fillna("")
    sector_map["SECTOR"] = sector_map["SECTOR"].astype(str).str.strip()
    sector_map["INDUSTRY"] = sector_map["INDUSTRY"].astype(str).str.strip()
    sector_map["VERIFICATION_STATUS"] = sector_map["VERIFICATION_STATUS"].astype(str).str.strip()
    classified_symbols = int(snap["SECTOR"].fillna("").astype(str).str.strip().ne("").sum() - snap["SECTOR"].fillna("").astype(str).str.strip().eq("Unclassified").sum()) if "SECTOR" in snap else 0
    industry_symbols = int(snap["INDUSTRY"].fillna("").astype(str).str.strip().ne("").sum() - snap["INDUSTRY"].fillna("").astype(str).str.strip().eq("Unclassified").sum()) if "INDUSTRY" in snap else 0
    total_symbols = int(snap["symbol"].nunique()) if not snap.empty else 0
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
        "sector_classified_latest": classified_symbols,
        "industry_classified_latest": industry_symbols,
        "classification_status_counts": {str(k): int(v) for k, v in snap["VERIFICATION_STATUS"].fillna("MISSING").replace("", "MISSING").value_counts().items()} if "VERIFICATION_STATUS" in snap else {},
        "classification_source_counts": {str(k): int(v) for k, v in snap["CLASSIFICATION_SOURCE"].fillna("MISSING").replace("", "MISSING").value_counts().items()} if "CLASSIFICATION_SOURCE" in snap else {},
        "industry_unlabelled_symbols": max(0, total_symbols-industry_symbols),
        "data_quality": {
            "latest_symbols": total_symbols,
            "field_coverage": {col: {"available": int(snap[col].notna().sum()), "missing": int(snap[col].isna().sum()), "coverage_pct": round(float(snap[col].notna().mean()*100), 2) if len(snap) else 0} for col in ["close", "volume", "delivery_qty", "delivery_pct", "ret_1d", "ret_5d", "ret_20d", "ret_60d", "rs_rating", "sma20", "sma50", "sma200"] if col in snap},
            "above_sma20_eligible": int(snap["above_sma20"].notna().sum()) if "above_sma20" in snap else 0,
            "above_sma50_eligible": int(snap["above_sma50"].notna().sum()) if "above_sma50" in snap else 0,
            "above_sma200_eligible": int(snap["above_sma200"].notna().sum()) if "above_sma200" in snap else 0,
            "history_sessions": int(enriched["date"].nunique()),
            "history_rows": int(len(enriched)),
        },
        "history_start": dates[0] if dates else None,
        "history_end": dates[-1] if dates else None,
        "rows_added": int(rows),
        "download_errors": errors[:20],
        "last_updated_utc": pd.Timestamp.utcnow().isoformat()
    }, indent=2))
    print(f"Update complete. Added {rows} rows; errors={len(errors)}; as_of={dates[-1] if dates else 'n/a'}")

if __name__ == "__main__":
    main()
