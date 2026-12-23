import json, pathlib, pickle, warnings
warnings.filterwarnings("ignore")
import pandas as pd, yfinance as yf
HERE = pathlib.Path(__file__).parent
def members():
    d = pd.read_csv(HERE / "sp_start_end.csv")
    d["start_date"] = pd.to_datetime(d.start_date); d["end_date"] = pd.to_datetime(d.end_date)
    d = d[(d.end_date >= "2011-01-01") | d.end_date.isna()]
    d["ticker"] = d.ticker.str.replace(".", "-", regex=False)
    return d
def extras():
    L = json.load(open(HERE / "index_lists.json")); return sorted(set(L["ndx"]) - set(L["sp500"]))
def prices():
    f = HERE / "px2.pkl"
    if f.exists(): return pickle.loads(f.read_bytes())
    tick = sorted(set(members().ticker) | set(extras()) | {"VOO"})
    parts = []
    for i in range(0, len(tick), 100):
        df = yf.download(tick[i:i + 100], start="2010-01-01", auto_adjust=False, actions=True, progress=False, threads=True)
        parts.append(df)
    df = pd.concat(parts, axis=1)
    fx = yf.download("SGD=X", start="2010-01-01", progress=False, auto_adjust=True)["Close"]
    fx = fx.iloc[:, 0] if isinstance(fx, pd.DataFrame) else fx
    close, divs, spl = df["Close"], df["Dividends"], df["Stock Splits"].replace(0, 1.0).fillna(1.0)
    net = {}
    for t in close.columns:
        c = close[t].dropna()
        if len(c) < 300: continue
        d = divs[t].reindex(c.index).fillna(0.0)
        net[t] = c.iloc[0] * ((c + d * 0.70) / c.shift(1)).fillna(1.0).cumprod()
    net = pd.DataFrame(net).loc["2010-01-04":]
    net = net[net.index.dayofweek < 5]
    net = net.loc[net["VOO"].notna()]
    close = close[net.columns].reindex(net.index)
    after = spl[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
    traded = (close * after.reindex(net.index)[net.columns])
    fx = fx.reindex(net.index).ffill().bfill()
    out = (net, close, traded, fx, len(tick))
    f.write_bytes(pickle.dumps(out)); return out
if __name__ == "__main__":
    net, close, traded, fx, n = prices()
    m = members()
    removed = m[m.end_date.notna()].ticker.unique()
    have = set(net.columns)
    print("requested", n, "with data", len(have), "| removed-from-index since 2011:", len(removed), "with data", sum(t in have for t in removed))
