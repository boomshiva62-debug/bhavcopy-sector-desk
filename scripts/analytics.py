from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MAP_FILE = ROOT / "data/sector_map.csv"

# Canonical aliases apply only to radar aggregation; raw labels remain auditable.
RADAR_SECTOR_ALIASES = {
    "I.T": "Information Technology",
    "Auto": "Automobile and Auto Components",
    "FMCG": "Fast Moving Consumer Goods",
    "Financials": "Financial Services",
    "Telecom": "Telecommunication",
    "Telecom-Service": "Telecommunication",
    "Metals, Mining & Minerals": "Metals & Mining",
}

def radar_sector(series: pd.Series) -> pd.Series:
    return series.fillna("Unclassified").astype(str).str.strip().replace(RADAR_SECTOR_ALIASES)


def _round(value, digits: int = 2):
    """Round finite numeric values for JSON output; preserve missing values as null."""
    number = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    return round(float(number), digits) if pd.notna(number) and np.isfinite(number) else None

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
    # Accumulation/distribution proxy: 20-session Chaikin Money Flow (CMF).
    daily_range = (df["high"] - df["low"]).replace(0, np.nan)
    money_flow_multiplier = ((df["close"] - df["low"]) - (df["high"] - df["close"])) / daily_range
    df["money_flow_volume"] = money_flow_multiplier.fillna(0) * df["volume"]
    mfv20 = df.groupby("symbol")["money_flow_volume"].transform(lambda s: s.rolling(20, min_periods=15).sum())
    vol20 = g["volume"].transform(lambda s: s.rolling(20, min_periods=15).sum())
    df["cmf20"] = mfv20 / vol20.replace(0, np.nan)
    # A thrust day is a positive session with at least 1.5x normal volume.
    df["thrust_day"] = ((df["ret_1d"] > 0) & (df["rel_volume"] >= 1.5)).astype(float)
    df["thrust_days_5"] = df.groupby("symbol")["thrust_day"].transform(lambda s: s.rolling(5, min_periods=3).sum())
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
    x["SECTOR"] = radar_sector(x["SECTOR"])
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


# Cross-sector thematic baskets are explicit, editable proxies. They are not
# official NSE classifications; membership is inherited from the reviewed sector map.
THEME_SYMBOL_MAP = {
    # Defence & aerospace exposure basket. This is a thematic overlay, not a
    # replacement for each issuer's primary NSE revenue-based classification.
    "Defence & Aerospace": [
        "HAL",
        "BEL",
        "BDL",
        "MAZDOCK",
        "COCHINSHIP",
        "GRSE",
        "MIDHANI",
        "BEML",
        "PARAS",
        "ZENTEC",
        "MTARTECH",
        "ASTRAMICRO",
        "DATAPATTNS",
        "DCXINDIA",
        "IDEAFORGE",
        "UNIMECH",
        "SOLARINDS",
        "BHARATFORG",
        "LT",
        "M&M",
        "AVANTEL",
        "AXISCADES",
        "DYNAMATECH",
        "TITAGARH",
    ],
}

THEME_SECTOR_MAP = {
    "Power & Grid Capex": ["Power", "Utilities", "Capital Goods", "Construction", "Construction Materials"],
    "Financials & Credit": ["Financial Services"],
    "Consumer Demand": ["Fast Moving Consumer Goods", "Consumer Staples", "Consumer Discretionary", "Consumer Durables", "Consumer Services"],
    "Digital & Connectivity": ["Information Technology", "Telecommunication", "Media, Entertainment & Publication"],
    "Healthcare": ["Healthcare"],
    "Manufacturing & Industrials": ["Industrials", "Automobile and Auto Components", "Chemicals", "Metals & Mining"],
    "Energy & Resources": ["Energy", "Oil, Gas & Consumable Fuels", "Materials", "Forest Materials"],
    "Real Assets": ["Realty", "Construction", "Construction Materials"]
}

def _radar_group(frame: pd.DataFrame, name: str, kind: str) -> dict | None:
    x = frame.copy()
    if x.empty:
        return None
    x = x[x["ret_1d"].notna() | x["ret_5d"].notna() | x["ret_20d"].notna()]
    if len(x) < 3:
        return None
    def mean(col):
        s = pd.to_numeric(x[col], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        return float(s.clip(-30, 30).mean()) if len(s) else None
    def breadth(col):
        s = x[col].dropna()
        return float(s.mean() * 100) if len(s) else None
    above20, above50 = breadth("above_sma20"), breadth("above_sma50")
    advancing = breadth("ret_1d") if False else (float((x["ret_1d"].dropna() > 0).mean() * 100) if x["ret_1d"].notna().any() else None)
    avg5, avg20, avg60 = mean("ret_5d"), mean("ret_20d"), mean("ret_60d")
    # Convert returns into bounded momentum components; breadth is the anchor.
    def momentum(v, scale):
        return float(np.clip(50 + (v or 0) / scale * 50, 0, 100)) if v is not None else 50.0
    rv = pd.to_numeric(x["rel_volume"], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    relvol = float(rv.clip(0, 3).mean()) if len(rv) else None
    components = [
        (momentum(avg20, 12), .28), (momentum(avg5, 7), .12),
        (momentum(avg60, 25), .10), (above50 if above50 is not None else 50, .20),
        (above20 if above20 is not None else 50, .10),
        (advancing if advancing is not None else 50, .12),
        (min(100, relvol / 1.5 * 100) if relvol is not None else 50, .08)
    ]
    score = round(sum(v*w for v,w in components), 1)
    return {
        "name": name, "kind": kind, "stocks": int(x["symbol"].nunique()),
        "avg_1d": round(mean("ret_1d"), 2) if mean("ret_1d") is not None else None,
        "avg_5d": round(avg5, 2) if avg5 is not None else None,
        "avg_20d": round(avg20, 2) if avg20 is not None else None,
        "avg_60d": round(avg60, 2) if avg60 is not None else None,
        "above_20dma": round(above20, 1) if above20 is not None else None,
        "above_50dma": round(above50, 1) if above50 is not None else None,
        "advancing": round(advancing, 1) if advancing is not None else None,
        "rel_volume": round(relvol, 2) if relvol is not None else None,
        "score": score
    }

def build_radar_payload(enriched: pd.DataFrame, snapshot: pd.DataFrame, history_days: int = 90) -> dict:
    """Build sector, sector-basket theme, stock radars and 90-session rank history."""
    if snapshot.empty:
        return {"sectors": [], "themes": [], "stocks": [], "history": [], "method": "Insufficient data"}
    classified = snapshot[snapshot["SECTOR"].notna() & snapshot["SECTOR"].ne("Unclassified")].copy()
    classified["RADAR_SECTOR"] = radar_sector(classified["SECTOR"])
    sector_rows = []
    for name, group in classified.groupby("RADAR_SECTOR"):
        row = _radar_group(group, name, "sector")
        if row: sector_rows.append(row)
    sector_rows.sort(key=lambda r: r["score"], reverse=True)
    for i, row in enumerate(sector_rows, 1): row["rank"] = i

    theme_rows = []
    for theme, members in THEME_SECTOR_MAP.items():
        group = classified[classified["RADAR_SECTOR"].isin([RADAR_SECTOR_ALIASES.get(v, v) for v in members])]
        row = _radar_group(group, theme, "theme")
        if row:
            row["member_sectors"] = members
            theme_rows.append(row)
    for theme, symbols in THEME_SYMBOL_MAP.items():
        group = snapshot[snapshot["symbol"].astype(str).str.upper().isin(symbols)].copy()
        row = _radar_group(group, theme, "theme")
        if row:
            row["member_symbols"] = symbols
            row["membership_note"] = "Curated thematic exposure; not an official primary-sector reclassification"
            theme_rows.append(row)
    theme_rows.sort(key=lambda r: r["score"], reverse=True)
    for i, row in enumerate(theme_rows, 1): row["rank"] = i

    # Stock radar is liquidity-gated and combines relative strength, momentum,
    # trend participation, volume confirmation and proximity to the 52-week high.
    stocks = []
    for _, r in snapshot.iterrows():
        sector = str(r.get("SECTOR") or "Unclassified")
        price, traded, rs = (pd.to_numeric(pd.Series([r.get(k)]), errors="coerce").iloc[0] for k in ("close", "traded_value", "rs_rating"))
        # Bhavcopy traded_value is expressed in ₹ lakh; ₹1 crore = 100 lakh.
        if pd.isna(price) or price <= 0 or pd.isna(traded) or traded < 100 or pd.isna(rs): continue
        def val(key, default=0.0):
            value = pd.to_numeric(pd.Series([r.get(key)]), errors="coerce").iloc[0]
            return float(value) if pd.notna(value) and np.isfinite(value) else default
        ret20, ret60 = val("ret_20d"), val("ret_60d")
        rv, near = val("rel_volume"), val("near_52w_high_pct", -100.0)
        above50 = pd.notna(r.get("above_sma50")) and bool(r.get("above_sma50"))
        above20 = pd.notna(r.get("above_sma20")) and bool(r.get("above_sma20"))
        score = (
            float(np.clip((float(rs)-1)/98*100,0,100))*.25
            + float(np.clip(50+ret20/20*50,0,100))*.20
            + float(np.clip(50+ret60/35*50,0,100))*.15
            + (100 if above50 else 0)*.15
            + (100 if above20 else 0)*.10
            + float(np.clip(rv/1.5*100,0,100))*.10
            + float(np.clip(100+near*3,0,100))*.05
        )
        stocks.append({
            "symbol": str(r["symbol"]), "company": str(r.get("COMPANY") or r["symbol"]),
            "sector": sector, "industry": str(r.get("INDUSTRY") or "Unclassified"),
            "close": round(float(price),2), "score": round(score,1),
            "ret_1d": _round(r.get("ret_1d")), "ret_5d": _round(r.get("ret_5d")),
            "ret_20d": _round(ret20), "ret_60d": _round(ret60),
            "rs_rating": _round(rs), "rel_volume": _round(rv),
            "delivery_pct": _round(r.get("delivery_pct")),
            "above_sma20": above20 if pd.notna(r.get("above_sma20")) else None,
            "above_sma50": above50 if pd.notna(r.get("above_sma50")) else None,
            "near_52w_high_pct": _round(near), "breakout": bool(r.get("breakout_signal"))
        })
    stocks.sort(key=lambda r: (r["score"], r["rs_rating"] or 0), reverse=True)
    for i, row in enumerate(stocks, 1): row["rank"] = i

    hist = enriched.copy()
    hist["date"] = pd.to_datetime(hist["date"])
    dates = sorted(hist["date"].dropna().unique())[-history_days:]
    history = []
    for day in dates:
        frame = hist[hist["date"].eq(day)]
        c = frame[frame["SECTOR"].notna() & frame["SECTOR"].ne("Unclassified")].copy()
        c["RADAR_SECTOR"] = radar_sector(c["SECTOR"])
        sr = []
        for name, group in c.groupby("RADAR_SECTOR"):
            row = _radar_group(group, name, "sector")
            if row: sr.append(row)
        sr.sort(key=lambda r:r["score"], reverse=True)
        tr = []
        for theme, members in THEME_SECTOR_MAP.items():
            group = c[c["RADAR_SECTOR"].isin([RADAR_SECTOR_ALIASES.get(v, v) for v in members])]
            row = _radar_group(group, theme, "theme")
            if row: tr.append(row)
        for theme, symbols in THEME_SYMBOL_MAP.items():
            group = frame[frame["symbol"].astype(str).str.upper().isin(symbols)].copy()
            row = _radar_group(group, theme, "theme")
            if row: tr.append(row)
        tr.sort(key=lambda r:r["score"], reverse=True)
        history.append({
            "date": pd.Timestamp(day).strftime("%Y-%m-%d"),
            "sectors": [{"name":r["name"],"rank":i+1,"score":r["score"]} for i,r in enumerate(sr)],
            "themes": [{"name":r["name"],"rank":i+1,"score":r["score"]} for i,r in enumerate(tr)]
        })
    return {
        "as_of": str(pd.Timestamp(snapshot["date"].iloc[0]).date()),
        "sectors": sector_rows, "themes": theme_rows, "stocks": stocks[:100],
        "stock_candidates": len(stocks),
        "history": history,
        "classification": {
            "universe": int(snapshot["symbol"].nunique()),
            "classified": int(classified["symbol"].nunique()),
            "unclassified": int(snapshot["symbol"].nunique()-classified["symbol"].nunique()),
            "coverage_pct": round(classified["symbol"].nunique()/max(1,snapshot["symbol"].nunique())*100,1)
        },
        "method": "Sector scores combine 5/20/60-session momentum, 20/50-DMA breadth, advance participation and relative volume. Themes are overlapping, explicitly defined baskets of mapped sectors. Stock scores combine 60-session relative strength, 20/60-session momentum, trend, relative volume and 52-week proximity. Liquidity gate: ₹1 crore traded value (100 lakh; Bhavcopy traded_value is in ₹ lakh)."
    }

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


def build_setup_radar(history: pd.DataFrame, snapshot: pd.DataFrame, min_adr_pct: float = 3.0) -> dict:
    """Rank liquid NSE EQ trend, tight-base, breakout and dry-pullback setups."""
    if history.empty or snapshot.empty:
        return {"as_of": None, "criteria": {"min_adr_pct": min_adr_pct}, "counts": {}, "stocks": []}
    x = history.copy()
    x["date"] = pd.to_datetime(x["date"], errors="coerce")
    for col in ["open", "high", "low", "close", "volume", "traded_value"]:
        x[col] = pd.to_numeric(x[col], errors="coerce")
    x = x.dropna(subset=["date", "symbol", "high", "low", "close", "volume"])
    x = x.sort_values(["symbol", "date"])
    g = x.groupby("symbol", group_keys=False)
    close = g["close"]
    x["ema10"] = close.transform(lambda s: s.ewm(span=10, adjust=False, min_periods=10).mean())
    x["ema20"] = close.transform(lambda s: s.ewm(span=20, adjust=False, min_periods=20).mean())
    x["ema50"] = close.transform(lambda s: s.ewm(span=50, adjust=False, min_periods=50).mean())
    x["ema50_20d_ago"] = g["ema50"].shift(20)
    x["adr_pct20"] = (((x["high"] - x["low"]) / x["close"].replace(0, np.nan) * 100)
                       .groupby(x["symbol"]).transform(lambda s: s.rolling(20, min_periods=15).mean()))
    x["avg_vol20"] = g["volume"].transform(lambda s: s.rolling(20, min_periods=15).mean())
    x["avg_vol5"] = g["volume"].transform(lambda s: s.rolling(5, min_periods=4).mean())
    x["pullback_vol_ratio"] = x["avg_vol5"] / x["avg_vol20"].replace(0, np.nan)
    x["base_high10"] = g["high"].transform(lambda s: s.shift(1).rolling(10, min_periods=8).max())
    x["base_low10"] = g["low"].transform(lambda s: s.shift(1).rolling(10, min_periods=8).min())
    x["base_width_pct"] = (x["base_high10"] / x["base_low10"] - 1) * 100
    x["prior_high20"] = g["high"].transform(lambda s: s.shift(1).rolling(20, min_periods=20).max())
    x["range_pct"] = (x["high"] - x["low"]) / x["close"].replace(0, np.nan) * 100
    x["range5"] = x.groupby("symbol")["range_pct"].transform(lambda s: s.rolling(5, min_periods=4).mean())
    x["range20"] = x.groupby("symbol")["range_pct"].transform(lambda s: s.rolling(20, min_periods=15).mean())
    x["range_contraction"] = x["range5"] / x["range20"].replace(0, np.nan)
    x["ret20"] = g["close"].pct_change(20) * 100
    x["ret60"] = g["close"].pct_change(60) * 100
    x["rs_rating"] = (x.groupby("date")["ret60"].rank(pct=True) * 98 + 1).round().clip(1, 99)
    x["ema_stack"] = (x["close"] > x["ema10"]) & (x["ema10"] > x["ema20"]) & (x["ema20"] > x["ema50"])
    x["linear_trend"] = x["ema_stack"] & (x["ema50"] > x["ema50_20d_ago"]) & (x["ret60"] > 0)
    x["breakout"] = (x["close"] > x["prior_high20"]) & (x["volume"] >= 1.5 * x["avg_vol20"])
    x["tight_base"] = (x["base_width_pct"] <= 8.0) & (x["range_contraction"] <= 0.80)
    x["dry_pullback"] = (x["pullback_vol_ratio"] <= 0.80) & (x["close"] >= x["ema20"] * 0.97) & (x["close"] <= x["ema10"] * 1.03)
    x["adr_ok"] = x["adr_pct20"] >= float(min_adr_pct)
    # Use the latest common market date; ranking is relative across the full NSE EQ snapshot.
    latest_date = x["date"].max()
    latest = x[x["date"].eq(latest_date)].copy()
    # Retain only symbols in the latest NSE EQ universe.
    if "series" in snapshot.columns:
        allowed = set(snapshot.loc[snapshot["series"].astype(str).str.upper().eq("EQ"), "symbol"].astype(str))
        latest = latest[latest["symbol"].astype(str).isin(allowed)]
    # Score component signals on a 0-100 scale; RS and ADR are percentile ranks.
    latest["adr_score"] = latest["adr_pct20"].rank(pct=True) * 100
    latest["tightness_score"] = (100 - latest["base_width_pct"].clip(0, 20) * 5).clip(0, 100)
    latest["volume_score"] = (latest["avg_vol20"] / latest["avg_vol20"].quantile(0.95) * 100).clip(0, 100)
    latest["setup_score"] = (
        latest["rs_rating"].fillna(0) * 0.25 +
        latest["adr_score"].fillna(0) * 0.10 +
        latest["tightness_score"].fillna(0) * 0.15 +
        latest["linear_trend"].astype(float) * 20 +
        latest["breakout"].astype(float) * 15 +
        latest["dry_pullback"].astype(float) * 15
    ).clip(0, 100).round(1)
    latest["setup_type"] = np.select(
        [latest["breakout"], latest["dry_pullback"] & latest["tight_base"], latest["tight_base"] & latest["linear_trend"]],
        ["Breakout", "Dry-volume pullback", "Tight-base near setup"],
        default="Trend watch"
    )
    # Strict eligibility: minimum ADR, RS >= 80 and all three EMAs stacked.
    eligible = latest[
        latest["adr_ok"] & (latest["rs_rating"] >= 80) & latest["ema_stack"] &
        (latest["ema50"] > latest["ema50_20d_ago"]) &
        (latest["close"] > latest["ema50"]) &
        (latest["breakout"] | latest["dry_pullback"] | latest["tight_base"])
    ].copy()
    eligible = eligible.sort_values(["setup_score", "rs_rating", "adr_pct20"], ascending=False)
    cols = ["symbol", "close", "ret20", "ret60", "rs_rating", "adr_pct20",
            "ema10", "ema20", "ema50", "avg_vol20", "pullback_vol_ratio",
            "base_width_pct", "range_contraction", "breakout", "dry_pullback",
            "tight_base", "linear_trend", "setup_type", "setup_score"]
    eligible = eligible.replace({np.nan: None})
    stocks = json.loads(eligible[cols].to_json(orient="records"))
    counts = {
        "nse_eq_snapshot": int(len(latest)),
        "strict_candidates": int(len(stocks)),
        "breakouts": int(eligible["breakout"].sum()),
        "dry_volume_pullbacks": int(eligible["dry_pullback"].sum()),
        "tight_bases": int(eligible["tight_base"].sum()),
    }
    return {
        "as_of": latest_date.strftime("%Y-%m-%d"),
        "criteria": {
            "universe": "All NSE EQ stocks",
            "minimum_adr_pct": float(min_adr_pct),
            "minimum_rs_rating": 80,
            "ema_condition": "Close > EMA10 > EMA20 > EMA50; EMA50 rising versus 20 sessions ago",
            "breakout_volume": "At least 1.5x 20-session average volume through prior 20-session high",
            "dry_pullback_volume": "5-session average volume <= 0.8x 20-session average",
            "tight_base": "Prior 10-session high-low width <= 8%; 5-session range <= 0.8x 20-session range",
        },
        "counts": counts,
        "stocks": stocks,
    }


def build_industry_leadership(enriched: pd.DataFrame, snapshot: pd.DataFrame, comparison_sessions: int = 21) -> dict:
    """
    Market Intelligence industry leadership model (0-100).
    P: % with positive 5-session return and above SMA20.
    H: % within 10% of the rolling 252-session high.
    T: % with at least two positive 1.5x-relative-volume sessions in the last 5.
    M: % with positive 20-session Chaikin Money Flow (accumulation/distribution proxy).
    Composite = 30% P + 20% H + 25% T + 25% M.
    """
    if enriched.empty or snapshot.empty or "INDUSTRY" not in snapshot:
        return {"as_of": None, "method": "Insufficient classified EOD history.", "industries": [], "counts": {}}

    x = enriched.copy()
    x["date"] = pd.to_datetime(x["date"], errors="coerce")
    x["INDUSTRY"] = x["INDUSTRY"].fillna("Unclassified").astype(str).str.strip()
    x = x[x["INDUSTRY"].ne("") & x["INDUSTRY"].ne("Unclassified")].copy()
    if x.empty:
        return {"as_of": None, "method": "No industry-classified constituents are available.", "industries": [], "counts": {}}

    # Use only the most recent 22 observed sessions for current-vs-21-session comparison.
    sessions = sorted(x["date"].dropna().unique())[-(comparison_sessions + 1):]
    x = x[x["date"].isin(sessions)].copy()
    x["p_signal"] = ((x["ret_5d"] > 0) & x["above_sma20"].fillna(False)).where(x["ret_5d"].notna() & x["above_sma20"].notna())
    x["h_signal"] = (x["near_52w_high_pct"] >= -10.0).where(x["near_52w_high_pct"].notna())
    x["t_signal"] = (x["thrust_days_5"] >= 2).where(x["thrust_days_5"].notna())
    x["m_signal"] = (x["cmf20"] > 0).where(x["cmf20"].notna())

    metrics = []
    for (day, industry), group in x.groupby(["date", "INDUSTRY"], sort=True):
        row = {"date": day, "industry": industry, "stocks": int(group["symbol"].nunique())}
        for key in ("p", "h", "t", "m"):
            values = group[key + "_signal"].dropna()
            row[key.upper()] = float(values.mean() * 100) if len(values) else None
            row[key.lower() + "_eligible"] = int(len(values))
        available = [(row[k], w) for k, w in (("P", .30), ("H", .20), ("T", .25), ("M", .25)) if row[k] is not None]
        weight = sum(w for _, w in available)
        row["score"] = sum(v * w for v, w in available) / weight if weight else None
        metrics.append(row)

    history = pd.DataFrame(metrics)
    if history.empty:
        return {"as_of": None, "method": "Industry metrics are not yet available.", "industries": [], "counts": {}}
    latest_day = history["date"].max()
    latest_metrics = history[history["date"].eq(latest_day)].copy()
    baseline_day = sessions[-(comparison_sessions + 1)] if len(sessions) > comparison_sessions else None
    baseline = history[history["date"].eq(baseline_day)].set_index("industry") if baseline_day is not None else pd.DataFrame()

    # Stock-level leaders use the existing relative-strength and trend fields plus
    # proximity, volume confirmation and positive CMF; this is a ranking aid, not a trade signal.
    stock_frame = snapshot.copy()
    stock_frame["INDUSTRY"] = stock_frame["INDUSTRY"].fillna("Unclassified").astype(str).str.strip()
    stock_frame = stock_frame[stock_frame["INDUSTRY"].ne("") & stock_frame["INDUSTRY"].ne("Unclassified")].copy()
    for col in ("rs_rating", "ret_20d", "near_52w_high_pct", "rel_volume", "cmf20", "close"):
        if col not in stock_frame:
            stock_frame[col] = np.nan
        stock_frame[col] = pd.to_numeric(stock_frame[col], errors="coerce")
    rs = ((stock_frame["rs_rating"] - 1) / 98 * 100).clip(0, 100)
    momentum = (50 + stock_frame["ret_20d"] / 20 * 50).clip(0, 100)
    proximity = (100 + stock_frame["near_52w_high_pct"] * 10).clip(0, 100)
    trend = stock_frame["above_sma50"].fillna(False).astype(float) * 100
    volume = (stock_frame["rel_volume"] / 3 * 100).clip(0, 100)
    flow = pd.Series(np.where(stock_frame["cmf20"].notna(), (stock_frame["cmf20"] > 0).astype(float) * 100, 50), index=stock_frame.index)
    stock_frame["leadership_score"] = (
        rs.fillna(50) * .30 + momentum.fillna(50) * .20 +
        proximity.fillna(50) * .15 + trend * .15 +
        volume.fillna(50) * .10 + flow.fillna(50) * .10
    ).round(1)

    industries = []
    for _, row in latest_metrics.iterrows():
        name = row["industry"]
        old = baseline.loc[name] if not baseline.empty and name in baseline.index else None
        score_change = float(row["score"] - old["score"]) if old is not None and pd.notna(old["score"]) and pd.notna(row["score"]) else None
        p_change = float(row["P"] - old["P"]) if old is not None and pd.notna(old["P"]) and pd.notna(row["P"]) else None
        score = float(row["score"]) if pd.notna(row["score"]) else None
        p = float(row["P"]) if pd.notna(row["P"]) else None
        h = float(row["H"]) if pd.notna(row["H"]) else None
        t = float(row["T"]) if pd.notna(row["T"]) else None
        m = float(row["M"]) if pd.notna(row["M"]) else None
        if score is None:
            status = "Insufficient Data"
        elif score >= 75 and p is not None and p >= 60 and (score_change is None or score_change > -5):
            status = "Leader"
        elif score >= 60 and ((score_change is not None and score_change >= 3) or (p_change is not None and p_change >= 5)):
            status = "Emerging"
        elif (score_change is not None and score_change <= -7) or (p_change is not None and p_change <= -10):
            status = "Fading"
        elif score >= 45:
            status = "Neutral"
        else:
            status = "Lagging"

        members = stock_frame[stock_frame["INDUSTRY"].eq(name)].sort_values(
            ["leadership_score", "rs_rating"], ascending=False
        ).head(5)
        leaders = []
        for _, stock in members.iterrows():
            leaders.append({
                "symbol": str(stock.get("symbol", "")),
                "company": str(stock.get("COMPANY", "")),
                "score": float(stock["leadership_score"]) if pd.notna(stock["leadership_score"]) else None,
                "close": float(stock["close"]) if pd.notna(stock["close"]) else None,
                "rs_rating": float(stock["rs_rating"]) if pd.notna(stock["rs_rating"]) else None,
                "ret_20d": float(stock["ret_20d"]) if pd.notna(stock["ret_20d"]) else None,
            })
        source_counts = stock_frame[stock_frame["INDUSTRY"].eq(name)].get("CLASSIFICATION_SOURCE", pd.Series(dtype=str)).fillna("MISSING").replace("", "MISSING").value_counts().to_dict()
        eligible_counts = {k.upper(): int(row.get(k + "_eligible", 0)) for k in ("p", "h", "t", "m")}
        sample_quality = "Very small sample" if int(row["stocks"]) < 3 else "Limited sample" if int(row["stocks"]) < 10 else "Broader sample"
        industries.append({
            "industry": name, "status": status, "score": round(score, 1) if score is not None else None,
            "sample_quality": sample_quality, "eligible_counts": eligible_counts,
            "classification_sources": {str(k): int(v) for k, v in source_counts.items()},
            "P": round(p, 1) if p is not None else None,
            "H": round(h, 1) if h is not None else None,
            "T": round(t, 1) if t is not None else None,
            "M": round(m, 1) if m is not None else None,
            "stocks": int(row["stocks"]), "score_change_21d": round(score_change, 1) if score_change is not None else None,
            "participation_change_21d": round(p_change, 1) if p_change is not None else None,
            "participation_trend": "rising" if p_change is not None and p_change > 0 else "falling" if p_change is not None and p_change < 0 else "steady",
            "leaders": leaders,
        })
    order = {"Leader": 0, "Emerging": 1, "Fading": 2, "Neutral": 3, "Lagging": 4, "Insufficient Data": 5}
    industries.sort(key=lambda r: (order.get(r["status"], 9), -(r["score"] or 0), r["industry"]))
    counts = {label: sum(r["status"] == label for r in industries) for label in order}
    return {
        "as_of": pd.Timestamp(latest_day).strftime("%Y-%m-%d"),
        "comparison_sessions": int(comparison_sessions),
        "industry_count": len(industries),
        "counts": counts,
        "industries": industries,
        "classification_note": "The board groups available INDUSTRY labels across NSE partial index labels, third-party broad categories and dated user-source labels. These are not all official NSE Indices industry classifications. Check classification_sources and sample_quality for each row.",
        "method": "P=30% positive 5-session return and above SMA20; H=20% within 10% of rolling 252-session high; T=25% at least two positive sessions with relative volume >=1.5 in the last five sessions; M=25% positive 20-session Chaikin Money Flow. Composite weights: P 30%, H 20%, T 25%, M 25%.",
        "classification_rules": {
            "Leader": "Score >=75, P >=60, and 21-session score change > -5 (or comparison unavailable).",
            "Emerging": "Score >=60 and 21-session score change >=3 or P improvement >=5 points.",
            "Fading": "21-session score deterioration <=-7 or P deterioration <=-10 points.",
            "Neutral": "Score >=45 and not otherwise classified.",
            "Lagging": "Score <45.",
        },
        "limitations": [
            "Money flow is a price-volume accumulation/distribution proxy (CMF), not verified institutional or investor cash flow.",
            "H uses the rolling 252-session high; incomplete history can make the available high shorter than one full trading year.",
            "Industries with fewer than three mapped constituents may be less statistically stable; constituent mapping quality limits coverage.",
            "Scores describe historical EOD participation and are not investment recommendations."
        ]
    }
