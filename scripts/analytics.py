from __future__ import annotations
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MAP_FILE = ROOT / "data/sector_map.csv"

def enrich(history: pd.DataFrame) -> pd.DataFrame:
    if history.empty:
        return history
    df = history.copy()
    df["date"] = pd.to_datetime(df["date"])
    for c in ["open","high","low","close","volume","delivery_qty","delivery_pct","traded_value"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.sort_values(["symbol","date"])
    g = df.groupby("symbol", group_keys=False)
    df["ret_1d"] = g["close"].pct_change() * 100
    df["ret_5d"] = g["close"].pct_change(5) * 100
    df["ret_20d"] = g["close"].pct_change(20) * 100
    df["ret_60d"] = g["close"].pct_change(60) * 100
    df["rs_rating"] = (df.groupby("date")["ret_60d"].rank(pct=True) * 98 + 1).round().clip(1, 99)
    df["sma20"] = g["close"].transform(lambda s: s.rolling(20, min_periods=20).mean())
    df["sma50"] = g["close"].transform(lambda s: s.rolling(50, min_periods=50).mean())
    df["sma200"] = g["close"].transform(lambda s: s.rolling(200, min_periods=150).mean())
    df["avg_vol20"] = g["volume"].transform(lambda s: s.rolling(20, min_periods=10).mean())
    df["rel_volume"] = df["volume"] / df["avg_vol20"].replace(0, np.nan)
    prev_close = g["close"].shift(1)
    true_range = pd.concat([
        (df["high"] - df["low"]).abs(),
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs()
    ], axis=1).max(axis=1)
    df["atr_pct20"] = (true_range.groupby(df["symbol"]).transform(lambda s: s.rolling(20, min_periods=15).mean()) / df["close"] * 100)
    daily_range_pct = ((df["high"] - df["low"]).abs() / df["close"] * 100)
    range5 = daily_range_pct.groupby(df["symbol"]).transform(lambda s: s.rolling(5, min_periods=4).mean())
    range20 = daily_range_pct.groupby(df["symbol"]).transform(lambda s: s.rolling(20, min_periods=15).mean())
    df["contraction_ratio"] = range5 / range20.replace(0, np.nan)
    df["high_252"] = g["high"].transform(lambda s: s.rolling(252, min_periods=20).max())
    df["low_252"] = g["low"].transform(lambda s: s.rolling(252, min_periods=20).min())
    df["prior_high20"] = g["high"].transform(lambda s: s.shift(1).rolling(20, min_periods=20).max())
    # Keep unavailable moving averages missing, not falsely classified as below trend.
    df["above_sma20"] = (df["close"] > df["sma20"]).where(df["sma20"].notna())
    df["above_sma50"] = (df["close"] > df["sma50"]).where(df["sma50"].notna())
    df["above_sma200"] = (df["close"] > df["sma200"]).where(df["sma200"].notna())
    df["near_52w_high_pct"] = (df["close"] / df["high_252"] - 1) * 100
    df["breakout_signal"] = (df["close"] > df["prior_high20"]) & df["above_sma50"] & (df["rel_volume"] >= 1.5)
    if MAP_FILE.exists():
        mapping = pd.read_csv(MAP_FILE)
        mapping["SYMBOL"] = mapping["SYMBOL"].astype(str).str.upper().str.strip()
        df = df.merge(mapping, left_on="symbol", right_on="SYMBOL", how="left")
        df["SECTOR"] = df["SECTOR"].fillna("Unclassified")
        df["INDUSTRY"] = df["INDUSTRY"].fillna("Unclassified")
    else:
        df["SECTOR"] = "Unclassified"
        df["INDUSTRY"] = "Unclassified"
    return df

def latest_snapshot(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty: return df
    latest = df["date"].max()
    return df[df["date"].eq(latest)].copy()

def sector_table(snapshot: pd.DataFrame) -> pd.DataFrame:
    x = snapshot[snapshot["SECTOR"].ne("Unclassified")].copy()
    if x.empty: return pd.DataFrame()
    result = x.groupby("SECTOR").agg(
        stocks=("symbol","nunique"),
        avg_1d=("ret_1d","mean"),
        avg_5d=("ret_5d","mean"),
        avg_20d=("ret_20d","mean"),
        above_20dma=("above_sma20","mean"),
        above_50dma=("above_sma50","mean"),
        advancing=("ret_1d", lambda s: (s > 0).mean()),
    ).reset_index()
    result["strength_score"] = (
        result["avg_1d"].fillna(0)*0.15 +
        result["avg_5d"].fillna(0)*0.30 +
        result["avg_20d"].fillna(0)*0.55 +
        result["above_50dma"].fillna(0)*5
    )
    result["above_20dma"] *= 100
    result["above_50dma"] *= 100
    result["advancing"] *= 100
    return result.sort_values("strength_score", ascending=False)

def make_backtest(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    x = df.sort_values(["symbol","date"]).copy()
    # Entry is next session open, returns measured at close after N sessions.
    g = x.groupby("symbol", group_keys=False)
    x["entry_open"] = g["open"].shift(-1)
    for n in (5,10,20):
        x[f"exit_close_{n}"] = g["close"].shift(-n)
        x[f"return_{n}d_pct"] = (x[f"exit_close_{n}"] / x["entry_open"] - 1) * 100
    trades = x[x["breakout_signal"]].copy()
    if trades.empty:
        return trades, {"signals":0,"win_rate_5d":None,"avg_return_5d":None,"avg_return_10d":None,"avg_return_20d":None}
    valid = trades.dropna(subset=["return_5d_pct"])
    stats = {
        "signals": int(len(trades)),
        "completed_5d": int(valid.shape[0]),
        "win_rate_5d": round(float((valid["return_5d_pct"] > 0).mean()*100),2) if len(valid) else None,
        "avg_return_5d": round(float(valid["return_5d_pct"].mean()),2) if len(valid) else None,
        "avg_return_10d": round(float(trades["return_10d_pct"].mean()),2) if trades["return_10d_pct"].notna().any() else None,
        "avg_return_20d": round(float(trades["return_20d_pct"].mean()),2) if trades["return_20d_pct"].notna().any() else None,
        "method": "20-session closing-high breakout + close above SMA50 + relative volume >= 1.5; next-session open entry; close exit after N sessions; no costs/slippage"
    }
    return trades, stats
