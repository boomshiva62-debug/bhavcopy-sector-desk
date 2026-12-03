from __future__ import annotations
import numpy as np
import pandas as pd


def _clip_score(value):
    if value is None or not np.isfinite(value):
        return 0.0
    return float(np.clip(value, 0, 10))


def build_rankings(daily: pd.DataFrame, weekly: pd.DataFrame, limit: int = 10) -> list[dict]:
    """Transparent 9-factor EOD score. Each factor is 0-10; total is 0-90."""
    if daily.empty:
        return []
    x = daily.sort_values(["symbol", "date"]).copy()
    latest_date = x["date"].max()
    x = x[x["date"].eq(latest_date)].copy()
    x = x[x["series"].astype(str).str.upper().isin(["EQ", "BE", "BZ"])] if "series" in x else x
    if x.empty:
        return []
    # Weekly structure is built from completed W-FRI candles only.
    w = weekly.copy()
    if not w.empty:
        w["date"] = pd.to_datetime(w["date"])
        # Use completed Friday candles only. A Mon-Thu EOD run must not
        # treat its still-forming weekly candle as a confirmed Dow signal.
        latest_day = pd.Timestamp(latest_date)
        last_completed_friday = latest_day - pd.Timedelta(days=(latest_day.weekday() - 4) % 7)
        if latest_day.weekday() < 4:
            last_completed_friday -= pd.Timedelta(days=7)
        w = w[w["date"] <= last_completed_friday]
        w = w.sort_values(["symbol", "date"])
    rows = []
    for _, r in x.iterrows():
        symbol = str(r.get("symbol", ""))
        price = _num(r.get("close"))
        s20, s50, s200 = (_num(r.get(k)) for k in ("sma20", "sma50", "sma200"))
        ret5, ret20, ret60 = (_num(r.get(k)) for k in ("ret_5d", "ret_20d", "ret_60d"))
        rs = _num(r.get("rs_rating"))
        rv = _num(r.get("rel_volume"))
        delivery = _num(r.get("delivery_pct"))
        op, hi, lo = (_num(r.get(k)) for k in ("open", "high", "low"))
        atr20 = _num(r.get("atr_pct20"))
        contraction = _num(r.get("contraction_ratio"))
        dist20 = ((price / s20) - 1) * 100 if price and s20 else None
        dist50 = ((price / s50) - 1) * 100 if price and s50 else None
        dist200 = ((price / s200) - 1) * 100 if price and s200 else None

        # 1. Stage analysis (trend template inspired, not a discretionary label).
        stage = 0
        if all(v is not None for v in (price, s50, s200)):
            stage += 3 if price > s50 > s200 else (1.5 if price > s50 else 0)
            if ret60 is not None and ret60 > 0: stage += 2
            if s20 is not None and price > s20: stage += 2
            if dist200 is not None and -5 <= dist200 <= 35: stage += 2
            if ret20 is not None and ret20 > 0: stage += 1
        stage = _clip_score(stage)

        # 2. Dow Theory on weekly chart: higher highs and higher lows, plus trend.
        dow = 0
        wr = w[w["symbol"].astype(str).eq(symbol)].tail(12) if not w.empty else pd.DataFrame()
        if len(wr) >= 8:
            wh = pd.to_numeric(wr["high"], errors="coerce")
            wl = pd.to_numeric(wr["low"], errors="coerce")
            wc = pd.to_numeric(wr["close"], errors="coerce")
            hh = wh.tail(4).max() > wh.iloc[-8:-4].max()
            hl = wl.tail(4).min() > wl.iloc[-8:-4].min()
            sma10 = wc.tail(10).mean() if len(wc) >= 10 else np.nan
            dow = (4 if hh else 0) + (4 if hl else 0) + (2 if pd.notna(sma10) and wc.iloc[-1] > sma10 else 0)
        dow = _clip_score(dow)

        # 3. Timeframe alignment: daily short/medium/long trend + weekly trend.
        align = 0
        if price is not None and s20 is not None and price > s20: align += 2.5
        if price is not None and s50 is not None and price > s50: align += 2.5
        if price is not None and s200 is not None and price > s200: align += 2.5
        if len(wr) >= 10:
            wc = pd.to_numeric(wr["close"], errors="coerce")
            if wc.iloc[-1] > wc.tail(10).mean(): align += 2.5
        align = _clip_score(align)

        # 4. Momentum: positive 5/20/60-session returns, with acceleration.
        momentum = 0
        for v, weight in ((ret5, 2), (ret20, 4), (ret60, 4)):
            if v is not None:
                momentum += weight * (1 if v > 0 else 0.35 if v > -2 else 0)
        if ret5 is not None and ret20 is not None and ret5 > ret20 / 4: momentum = min(10, momentum + 1)
        momentum = _clip_score(momentum)

        # 5. Outperformance: cross-sectional 60-session relative-strength percentile.
        outperformance = _clip_score((rs - 1) / 98 * 10 if rs is not None else None)

        # 6. Institutional candle: high participation/delivery and strong close in range.
        institutional = 0
        if all(v is not None for v in (op, hi, lo, price)) and hi > lo:
            close_location = (price - lo) / (hi - lo)
            bullish = price > op
            institutional += 4 if bullish else 0
            institutional += 3 * close_location
            institutional += 2 if rv is not None and rv >= 1.5 else 1 if rv is not None and rv >= 1.1 else 0
            institutional += 1 if delivery is not None and delivery >= 50 else 0
        institutional = _clip_score(institutional)

        # 7. Price contraction: narrower recent ranges vs prior month; lower ATR%.
        contraction_score = 0
        if contraction is not None:
            contraction_score += 7 if contraction <= 0.75 else 5 if contraction <= 0.9 else 2 if contraction <= 1 else 0
        if atr20 is not None:
            contraction_score += 3 if atr20 <= 2.5 else 2 if atr20 <= 4 else 1 if atr20 <= 6 else 0
        contraction_score = _clip_score(contraction_score)

        # 8. Short-term extension: reward constructive proximity to 20DMA, penalise chasing.
        short_ext = 0
        if dist20 is not None:
            short_ext = 10 if 0 <= dist20 <= 3 else 8 if -2 <= dist20 < 0 else 7 if 3 < dist20 <= 6 else 4 if 6 < dist20 <= 10 else 1 if dist20 > 10 else 3 if dist20 >= -5 else 0
        short_ext = _clip_score(short_ext)

        # 9. Long-term extension: reward price above 50/200DMA without excessive stretch.
        long_ext = 0
        if dist50 is not None and dist200 is not None:
            long_ext = (5 if 0 <= dist50 <= 12 else 3 if -3 <= dist50 < 0 else 1 if dist50 > 12 else 0)
            long_ext += (5 if 0 <= dist200 <= 30 else 3 if -5 <= dist200 < 0 else 1 if dist200 > 30 else 0)
        long_ext = _clip_score(long_ext)

        factors = {
            "stage_analysis": round(stage, 1), "dow_theory_weekly": round(dow, 1),
            "timeframe_alignment": round(align, 1), "momentum": round(momentum, 1),
            "outperformance": round(outperformance, 1), "institutional_candle": round(institutional, 1),
            "price_contraction": round(contraction_score, 1), "short_term_extension": round(short_ext, 1),
            "long_term_extension": round(long_ext, 1)
        }
        total = round(sum(factors.values()), 1)
        # Eligibility gates avoid ranking illiquid/poorly formed names as leaders.
        traded_value = _num(r.get("traded_value"))
        if price is None or price <= 0 or traded_value is None or traded_value < 10_000_000:
            continue
        if rs is None:
            continue
        reasons = []
        if stage >= 7: reasons.append("Stage 2 trend structure")
        if dow >= 7: reasons.append("Weekly higher-high / higher-low structure")
        if align >= 7.5: reasons.append("Daily and weekly trend alignment")
        if momentum >= 7: reasons.append("Positive multi-period momentum")
        if outperformance >= 8: reasons.append("Top-decile relative strength")
        if institutional >= 7: reasons.append("High-participation bullish candle")
        if contraction_score >= 7: reasons.append("Volatility contraction")
        if short_ext >= 7: reasons.append("Not excessively extended from 20DMA")
        if long_ext >= 7: reasons.append("Constructive long-term extension")
        rows.append({
            "symbol": symbol, "company": str(r.get("COMPANY") or symbol),
            "sector": str(r.get("SECTOR") or "Unclassified"),
            "industry": str(r.get("INDUSTRY") or "Unclassified"),
            "close": round(price, 2), "change_1d_pct": _round(r.get("ret_1d")),
            "ret_5d": _round(ret5), "ret_20d": _round(ret20), "ret_60d": _round(ret60),
            "rs_rating": round(rs, 1), "rel_volume": _round(rv),
            "delivery_pct": _round(delivery), "dist_20dma_pct": _round(dist20),
            "dist_50dma_pct": _round(dist50), "dist_200dma_pct": _round(dist200),
            "score": total, "max_score": 90, "factors": factors, "reasons": reasons
        })
    rows.sort(key=lambda z: (z["score"], z["rs_rating"], z["ret_20d"] or -999), reverse=True)
    for i, row in enumerate(rows[:limit], 1):
        row["rank"] = i
    return rows[:limit]


def _num(value):
    try:
        n = float(value)
        return n if np.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _round(value):
    n = _num(value)
    return round(n, 2) if n is not None else None
