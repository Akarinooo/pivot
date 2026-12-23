"""Did the HOLD / WATCH / TRIM signal actually help in the past?
For each holding, replay the signal weekly over ~2 years and measure the next N trading days'
return versus its benchmark. TRIM is "right" when the stock then lagged; HOLD when it then led."""
import pandas as pd

from core.analysis import position_signal


def replay(px: pd.Series, bench: pd.Series, bench_name: str, horizon=20, step=5):
    px, bench = px.dropna(), bench.reindex(px.dropna().index).ffill()
    rows = []
    for i in range(210, len(px) - horizon, step):  # need 200 days of history before the first signal
        label, score, _ = position_signal(px.iloc[: i + 1], bench.iloc[: i + 1], bench_name)
        excess = (px.iloc[i + horizon] / px.iloc[i] - 1) - (bench.iloc[i + horizon] / bench.iloc[i] - 1)
        rows.append({"date": px.index[i], "signal": label, "score": score, "excess": excess})
    return pd.DataFrame(rows)


def summarize(df: pd.DataFrame):
    out = {}
    for label in ("HOLD", "WATCH", "TRIM / EXIT"):
        d = df[df["signal"] == label]
        if d.empty:
            out[label] = {"n": 0, "avg_excess": None, "hit_rate": None}
            continue
        hit = (d["excess"] < 0).mean() if label == "TRIM / EXIT" else (d["excess"] > 0).mean() if label == "HOLD" else None
        out[label] = {"n": int(len(d)), "avg_excess": float(d["excess"].mean()), "hit_rate": None if hit is None else float(hit)}
    return out


def run(close: pd.DataFrame, holdings: list[tuple[str, str, str]], horizon=20):
    """holdings: (ticker, benchmark_ticker, benchmark_name)."""
    per, frames = [], []
    for t, b, bname in holdings:
        if t not in close or b not in close or close[t].dropna().shape[0] < 260:
            continue
        df = replay(close[t], close[b], bname, horizon)
        if df.empty:
            continue
        frames.append(df)
        last_trim = df[df["signal"] == "TRIM / EXIT"]["date"].max()
        per.append({"ticker": t, **{k.replace(" / ", "_").lower(): v for k, v in summarize(df).items()},
                    "last_trim": None if pd.isna(last_trim) else last_trim.date().isoformat()})
    overall = summarize(pd.concat(frames)) if frames else {}
    return {"horizon_days": horizon, "overall": overall, "holdings": per}
