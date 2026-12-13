from __future__ import annotations

"""Build an auditable NIFTY 50 daily swing quant snapshot.

Price history is sourced from an official NSE Indices Historical Data CSV export.
Download NIFTY 50 daily OHLC from https://www.niftyindices.com/reports/historical-data
and save it as data/raw/nifty50_historical.csv. The public report page requires
selecting the index and date range; this script intentionally does not call
undocumented/private endpoints or bypass access controls.
Options-chain metrics remain pending until official public reports can be
parsed reliably or licensed data is connected.
No trade is emitted unless the required price models agree and risk is valid.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/dashboard/nifty_quant.json"
SYMBOL = "NIFTY 50"
INPUT = ROOT / "data/raw/nifty50_historical.csv"
SEED = 42


def clean(v):
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.isoformat()
    return v


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30, 30)))


def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1/period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(50)


def kalman_level(series):
    x = series.to_numpy(dtype=float)
    level, slope = x[0], 0.0
    p = np.eye(2) * 1.0
    q = np.diag([0.0004, 0.00002])
    h = np.array([[1.0, 0.0]])
    r = max(np.var(np.diff(x)) * 0.05, 1e-6)
    for obs in x[1:]:
        f = np.array([[1.0, 1.0], [0.0, 1.0]])
        state = f @ np.array([level, slope])
        p = f @ p @ f.T + q
        innovation = obs - (h @ state)[0]
        s = (h @ p @ h.T)[0, 0] + r
        k = (p @ h.T)[:, 0] / s
        updated = state + k * innovation
        p = (np.eye(2) - np.outer(k, h[0])) @ p
        level, slope = updated
    return float(level), float(slope)


def fit_two_state_hmm(returns, max_iter=80):
    """Small Gaussian two-state HMM; state 0 is lower-volatility."""
    x = np.asarray(returns, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 80:
        raise ValueError("At least 80 returns required for HMM")
    x = np.clip(x, np.quantile(x, .005), np.quantile(x, .995))
    means = np.array([np.quantile(x, .35), np.quantile(x, .65)])
    vars_ = np.array([max(np.var(x)*.5, 1e-6), max(np.var(x)*2, 1e-6)])
    trans = np.array([[.94, .06], [.08, .92]])
    prior = np.array([.5, .5])
    for _ in range(max_iter):
        emit = np.column_stack([
            np.exp(-.5*(x-m)**2/v) / np.sqrt(2*np.pi*v) for m, v in zip(means, vars_)
        ])
        emit = np.maximum(emit, 1e-300)
        alpha = np.zeros((len(x), 2)); scales = np.zeros(len(x))
        alpha[0] = prior * emit[0]; scales[0] = alpha[0].sum(); alpha[0] /= scales[0]
        for t in range(1, len(x)):
            alpha[t] = (alpha[t-1] @ trans) * emit[t]
            scales[t] = max(alpha[t].sum(), 1e-300); alpha[t] /= scales[t]
        beta = np.ones((len(x), 2))
        for t in range(len(x)-2, -1, -1):
            beta[t] = trans @ (emit[t+1] * beta[t+1])
            beta[t] /= max(beta[t].sum(), 1e-300)
        gamma = alpha * beta
        gamma /= gamma.sum(axis=1, keepdims=True)
        xi_sum = np.zeros((2, 2))
        for t in range(len(x)-1):
            z = trans * np.outer(alpha[t], emit[t+1]*beta[t+1])
            xi_sum += z / max(z.sum(), 1e-300)
        new_trans = xi_sum / np.maximum(xi_sum.sum(axis=1, keepdims=True), 1e-12)
        new_means = (gamma*x[:, None]).sum(axis=0) / np.maximum(gamma.sum(axis=0), 1e-12)
        new_vars = (gamma*(x[:, None]-new_means)**2).sum(axis=0) / np.maximum(gamma.sum(axis=0), 1e-12)
        order = np.argsort(new_vars)
        means, vars_, trans = new_means[order], np.maximum(new_vars[order], 1e-8), new_trans[np.ix_(order, order)]
        prior = gamma[-1][order]
    # Recompute final filtered probability for current observation.
    emit = np.column_stack([np.exp(-.5*(x-m)**2/v)/np.sqrt(2*np.pi*v) for m,v in zip(means,vars_)])
    prob = np.array([.5,.5]) * emit[0]
    prob /= prob.sum()
    for e in emit[1:]:
        prob = (prob @ trans) * e
        prob /= max(prob.sum(), 1e-300)
    return float(prob[0]), trans, means, vars_


def garch_forecast(returns, horizon=5):
    """Fit a stable GARCH(1,1) by coarse grid likelihood search."""
    x = np.asarray(returns[-500:], dtype=float) * 100
    x = x[np.isfinite(x)]
    if len(x) < 100:
        raise ValueError("At least 100 returns required for GARCH")
    best = (float("inf"), .05, .90, float(np.var(x)))
    for alpha in np.arange(.03, .201, .01):
        for beta in np.arange(.70, .951, .01):
            if alpha + beta >= .995:
                continue
            omega = max(float(np.var(x)) * (1-alpha-beta), 1e-8)
            var = float(np.var(x))
            ll = 0.0
            for obs in x:
                var = omega + alpha * (obs**2) + beta * var
                ll += np.log(max(var, 1e-10)) + obs**2/max(var, 1e-10)
            if ll < best[0]:
                best = (ll, alpha, beta, omega)
    _, alpha, beta, omega = best
    var = float(np.var(x))
    for obs in x:
        var = omega + alpha * obs**2 + beta * var
    forecast = var
    daily = []
    for _ in range(horizon):
        forecast = omega + (alpha+beta)*forecast
        daily.append(np.sqrt(max(forecast, 0))/100)
    return {"alpha": alpha, "beta": beta, "daily_vol_pct": float(np.sqrt(var)),
            "forecast_5d_vol_pct": float(np.sqrt(sum(daily))*1.0)}


def main():
    if not INPUT.exists():
        raise RuntimeError(
            "Official NSE Indices CSV is missing. Download NIFTY 50 Historical "
            "Index Data from https://www.niftyindices.com/reports/historical-data "
            "and save the CSV as data/raw/nifty50_historical.csv."
        )
    raw = pd.read_csv(INPUT)
    raw.columns = [str(c).strip().lower().replace(" ", "").replace("_", "") for c in raw.columns]
    aliases = {"date":"date", "open":"open", "high":"high", "low":"low", "close":"close"}
    raw = raw.rename(columns={c: aliases[c] for c in raw.columns if c in aliases})
    required = {"date", "open", "high", "low", "close"}
    if not required.issubset(raw.columns):
        raise RuntimeError(f"Unexpected official NSE CSV columns: {list(raw.columns)}")
    raw["date"] = pd.to_datetime(raw["date"], dayfirst=True, errors="coerce")
    raw = raw.dropna(subset=["date"]).set_index("date").sort_index()
    d = raw.dropna(subset=["open","high","low","close"]).copy()
    d.index = pd.to_datetime(d.index).tz_localize(None)
    for c in ["open","high","low","close","volume"]:
        if c in d:
            d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d.dropna(subset=["close"])
    if len(d) < 260:
        raise RuntimeError(f"Only {len(d)} daily observations; need at least 260.")
    c, h, l = d.close, d.high, d.low
    ret = c.pct_change().dropna()
    last, prev = float(c.iloc[-1]), float(c.iloc[-2])
    asof = d.index[-1].date().isoformat()
    atr = pd.concat([(h-l), (h-c.shift()).abs(), (l-c.shift()).abs()], axis=1).max(axis=1).rolling(14).mean()
    atr_last = float(atr.iloc[-1])
    sma20, sma50, sma200 = [float(c.rolling(n).mean().iloc[-1]) for n in (20,50,200)]
    ema12, ema26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    macd_signal = macd.ewm(span=9, adjust=False).mean()
    rsi14 = float(rsi(c).iloc[-1])
    klevel, kslope = kalman_level(c.tail(250))
    calm_prob, trans, hmm_means, hmm_vars = fit_two_state_hmm(ret.to_numpy())
    up = int((ret > 0).sum()); total = int(len(ret))
    # Jeffreys prior Beta(0.5, 0.5), posterior mean and approximate 90% interval.
    from statistics import NormalDist
    a, b = up + .5, total - up + .5
    bayes_mean = a/(a+b)
    bayes_sd = np.sqrt(a*b/((a+b)**2*(a+b+1)))
    bayes_ci = [max(0,bayes_mean-1.645*bayes_sd), min(1,bayes_mean+1.645*bayes_sd)]
    garch = garch_forecast(ret.to_numpy())
    # Monte Carlo: 10,000 10-session paths, bootstrap daily log returns.
    rng = np.random.default_rng(SEED)
    logret = np.log(c/c.shift()).dropna().to_numpy()
    paths = rng.choice(logret, size=(10000,10), replace=True)
    terminal = last * np.exp(paths.sum(axis=1))
    mc_up = float(np.mean(terminal > last))
    mc_q = np.quantile(terminal, [.05,.25,.5,.75,.95]).tolist()
    # Trend votes from actual price models; no synthetic votes for missing data.
    models = []
    def add(mid, name, value, signal, explanation, available=True):
        models.append({"id":mid,"name":name,"value":value,"signal":signal,
                       "status":"calculated" if available else "pending",
                       "explanation":explanation})
    slope_pct = kslope/max(klevel,1e-9)*100
    add(1,"Kalman filter",{"filtered_level":klevel,"slope_pct_per_session":slope_pct},
        "BUY" if kslope>0 and last>klevel else "SELL" if kslope<0 and last<klevel else "WAIT",
        "Local level/trend Kalman filter on the latest 250 closes.")
    add(2,"Moving averages",{"close":last,"sma20":sma20,"sma50":sma50,"sma200":sma200},
        "BUY" if last>sma20>sma50>sma200 else "SELL" if last<sma20<sma50<sma200 else "WAIT",
        "Bullish only when close > SMA20 > SMA50 > SMA200.")
    add(3,"Hidden Markov regime",{"calm_probability":calm_prob,"stress_probability":1-calm_prob,
        "transition_matrix":trans.tolist(),"state_volatility_pct":[float(np.sqrt(v)) for v in hmm_vars]},
        "BUY" if calm_prob>.7 else "WAIT",
        "Two-state Gaussian HMM fitted to daily returns; low-volatility state is labelled calm.")
    add(4,"Bayesian up-day rate",{"posterior_up_probability":bayes_mean,"credible_interval_90":bayes_ci,
        "up_sessions":up,"down_sessions":total-up},
        "BUY" if bayes_mean>.55 and bayes_ci[0]>.5 else "SELL" if bayes_mean<.45 and bayes_ci[1]<.5 else "WAIT",
        "Jeffreys Beta(0.5,0.5) posterior on historical positive-session frequency; not a price-return forecast.")
    add(5,"GARCH volatility",garch,"WAIT",
        "GARCH(1,1) variance forecast; volatility is a risk filter, not a directional signal.")
    add(6,"RSI (14)",{"rsi":rsi14},
        "BUY" if 50<rsi14<70 else "SELL" if rsi14<40 else "WAIT",
        "Daily Wilder RSI; overbought/oversold readings are not standalone entries.")
    add(7,"MACD",{"macd":float(macd.iloc[-1]),"signal":float(macd_signal.iloc[-1]),"histogram":float((macd-macd_signal).iloc[-1])},
        "BUY" if macd.iloc[-1]>macd_signal.iloc[-1] else "SELL",
        "12/26 EMA MACD compared with its 9-period signal line.")
    add(8,"VWAP deviation",None,"WAIT",
        "Pending: cash index OHLC feed does not provide reliable traded volume for a true VWAP.")
    add(9,"Options Greeks",None,"WAIT",
        "Pending: no verified current NIFTY option-chain feed for strike-level IV and Greeks.")
    add(10,"Dealer gamma",None,"WAIT",
        "Pending: dealer inventory/hedging exposure is not published as a directly observable NSE field.")
    add(11,"Put/call open interest",None,"WAIT",
        "Pending: no verified expiry-specific option-chain OI snapshot is connected.")
    add(12,"Monte Carlo",{"paths":10000,"horizon_sessions":10,"probability_terminal_above_spot":mc_up,
        "terminal_price_percentiles":{"p05":mc_q[0],"p25":mc_q[1],"p50":mc_q[2],"p75":mc_q[3],"p95":mc_q[4]}},
        "BUY" if mc_up>.58 else "SELL" if mc_up<.42 else "WAIT",
        "10-session bootstrap simulation from historical daily log returns; terminal-above-spot probability is not win probability.")
    # Mean reversion z-score versus 60-session mean.
    mean60=float(c.rolling(60).mean().iloc[-1]); std60=float(c.rolling(60).std().iloc[-1])
    z=(last-mean60)/std60 if std60 else 0
    add(13,"Mean reversion",{"mean60":mean60,"z_score_60d":z},
        "SELL" if z>1.5 else "BUY" if z< -1.5 else "WAIT",
        "60-session price z-score; extreme positive/negative deviations flag reversion risk.")
    add(14,"Kelly position sizing",None,"WAIT",
        "Pending: requires a fully specified, out-of-sample validated strategy with win/loss payoff distribution.")
    # Score only directional models; volatility/regime are context and pending data never vote.
    directional = [models[i] for i in [0,1,3,5,6,7,8,9,10,11,12]]
    votes = [m["signal"] for m in directional if m["status"]=="calculated" and m["signal"] in ("BUY","SELL")]
    buy_votes, sell_votes = votes.count("BUY"), votes.count("SELL")
    valid = len(votes)
    score = (buy_votes-sell_votes)/valid if valid else 0
    decision = "BUY" if valid>=5 and score>=.45 else "SELL" if valid>=5 and score<=-.45 else "WAIT"
    # Risk levels are ATR-based scenario references; signal must be separately confirmed.
    entry_buy = last + .15*atr_last
    stop_buy = entry_buy - 1.5*atr_last
    targets_buy = [entry_buy+1.5*atr_last, entry_buy+2.5*atr_last, entry_buy+3.5*atr_last]
    entry_sell = last - .15*atr_last
    stop_sell = entry_sell + 1.5*atr_last
    targets_sell = [entry_sell-1.5*atr_last, entry_sell-2.5*atr_last, entry_sell-3.5*atr_last]
    payload = {
        "instrument":"NIFTY 50","symbol":SYMBOL,"timeframe":"1D","style":"Swing",
        "as_of":asof,"generated_at":datetime.now(timezone.utc).isoformat(),
        "source":"NSE Indices official Historical Data CSV; user-downloaded public EOD export.",
        "data":{"observations":len(d),"history_start":d.index[0].date().isoformat(),
                "close":last,"previous_close":prev,"change_pct":(last/prev-1)*100,
                "atr14":atr_last,"sma20":sma20,"sma50":sma50,"sma200":sma200},
        "summary":{"decision":decision,"calculated_models":sum(m["status"]=="calculated" for m in models),
                   "pending_models":sum(m["status"]=="pending" for m in models),
                   "buy_votes":buy_votes,"sell_votes":sell_votes,"valid_directional_votes":valid,
                   "model_agreement_pct":abs(score)*100,"probability_status":"model outputs are not calibrated trade-win probabilities",
                   "bayesian_up_day_probability":bayes_mean,"monte_carlo_10d_up_probability":mc_up},
        "models":models,
        "setups":{"long":{"entry_trigger":entry_buy,"stop_loss":stop_buy,"targets":targets_buy,
                           "status":"conditional; require daily close confirmation"},
                  "short":{"entry_trigger":entry_sell,"stop_loss":stop_sell,"targets":targets_sell,
                           "status":"conditional; require daily close confirmation"}},
        "risk":{"atr14":atr_last,"risk_per_trade_default_pct":0.5,
                "kelly_status":"pending out-of-sample strategy validation",
                "futures_lot_size":"Confirm current NSE contract specification before sizing.",
                "options":"Premium-based risk only; Greeks and chain data are not connected."},
        "limitations":["Daily EOD data only; source is official NSE Indices CSV export; no live feed or broker integration.",
                       "VWAP, option Greeks, dealer gamma and PCR/OI remain pending until a verified feed is connected.",
                       "HMM, GARCH and Monte Carlo are estimates and require walk-forward validation.",
                       "No trade-win probability is claimed; historical frequency and simulation outputs are explicitly labelled."]
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(clean(payload), indent=2, allow_nan=False))
    print(f"NIFTY Quant snapshot written: {asof}; {len(d)} sessions; {payload['summary']['calculated_models']} calculated, {payload['summary']['pending_models']} pending.")


if __name__ == "__main__":
    main()
