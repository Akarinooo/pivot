"""Transparent, rule-based signals. Not financial advice."""
import numpy as np
import pandas as pd


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n).mean()
    return 100 - 100 / (1 + up / dn)


def position_signal(px: pd.Series, bench: pd.Series, bench_name="SPY"):
    """Score a holding and return (label, score, reasons)."""
    px = px.dropna()
    last, reasons, score = px.iloc[-1], [], 0
    sma50, sma200 = px.rolling(50).mean().iloc[-1], px.rolling(200).mean().iloc[-1]
    r = rsi(px).iloc[-1]
    rs = (px / bench.reindex(px.index)).dropna()
    rs_trend = rs.iloc[-1] / rs.iloc[-63] - 1 if len(rs) > 63 else 0
    hi_52w = px.iloc[-252:].max()  # trailing 52-week high, independent of caller's history window
    dd = last / hi_52w - 1

    if last > sma50:
        score += 1; reasons.append("Above 50-day trend")
    else:
        score -= 1; reasons.append("Below 50-day trend")
    if not np.isnan(sma200):
        if sma50 > sma200:
            score += 1; reasons.append("50d > 200d (uptrend)")
        else:
            score -= 2; reasons.append("50d < 200d (downtrend)")
    if r > 75:
        score -= 1; reasons.append(f"RSI {r:.0f}: overbought, consider trimming")
    elif r < 30:
        score += 1; reasons.append(f"RSI {r:.0f}: oversold")
    if rs_trend > 0.03:
        score += 1; reasons.append(f"Beating {bench_name} by {rs_trend:+.1%} over 3 months")
    elif rs_trend < -0.03:
        score -= 1; reasons.append(f"Lagging {bench_name} by {rs_trend:+.1%} over 3 months")
    if dd < -0.20:
        score -= 1; reasons.append(f"{dd:.0%} below its high")

    label = "HOLD" if score >= 2 else "WATCH" if score >= -1 else "TRIM / EXIT"
    return label, score, reasons


def rotation_table(close: pd.DataFrame, volume: pd.DataFrame, themes: dict, bench="SPY"):
    """Per-theme momentum, relative strength vs SPY, and a dollar-volume flow proxy."""
    close = close.ffill()
    b = close[bench] / close[bench].iloc[0]
    rows = []
    for theme, tickers in themes.items():
        t = [x for x in tickers if x in close.columns]
        if not t:
            continue
        norm = (close[t] / close[t].iloc[0]).mean(axis=1)
        rel = norm / b
        dollar_vol = (close[t] * volume[t]).sum(axis=1)
        rows.append({
            "Theme": theme,
            "1M %": norm.iloc[-1] / norm.iloc[-21] - 1,
            "3M %": norm.iloc[-1] / norm.iloc[-63] - 1,
            "RS vs SPY (1M)": rel.iloc[-1] / rel.iloc[-21] - 1,
            "Flow proxy": dollar_vol.iloc[-10:].mean() / dollar_vol.iloc[-60:].mean() - 1,
        })
    df = pd.DataFrame(rows).set_index("Theme")
    rs_up, flow_up = df["RS vs SPY (1M)"] > 0, df["Flow proxy"] > 0
    df["Rotation"] = np.select([rs_up & flow_up, ~rs_up & flow_up, rs_up],
                               ["Inflow", "Distribution", "Leading"], default="Lagging")
    return df.sort_values("RS vs SPY (1M)", ascending=False)
