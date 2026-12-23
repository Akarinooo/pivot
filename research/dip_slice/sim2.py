import sys, pathlib, json
sys.path.insert(0, str(pathlib.Path(__file__).parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import numpy as np, pandas as pd
import data2
from core.fees import order_fee_usd
from core.plan import xirr
net, close, traded, fx, _ = data2.prices()
M = data2.members(); EXTRA = [t for t in data2.extras() if t in net.columns]
DEP, FXC, CAP, MIN, COOL, SHARE = 500.0, 0.0045, 0.25, 200.0, 182, 0.20
hi = close.rolling(252, min_periods=120).max(); dd = (close / hi - 1)
above = close > close.rolling(200).mean()
qual = (dd <= -0.25) & above

def pit(day):
    m = M[(M.start_date <= day) & (M.end_date.isna() | (M.end_date > day))].ticker
    return [t for t in set(m) | set(EXTRA) if t in net.columns]
def current():
    m = M[M.end_date.isna()].ticker
    return [t for t in set(m) | set(EXTRA) if t in net.columns]

def days_from(start):
    idx = net.index[net.index >= pd.Timestamp(start)]
    return list(pd.Series(idx, index=idx).groupby([idx.year, idx.month]).first())

def run(strategy, start, uni_fn, keep=None, exclude=()):
    days = days_from(start); units, flows, pot, last, buys, fees = {}, [], 0.0, {}, [], 0.0
    def value(day):
        r = fx.loc[day]; return sum(u * net.at[day, k] * r for k, u in units.items() if u and pd.notna(net.at[day, k]))
    def buy(day, k, sgd):
        nonlocal fees
        r = fx.loc[day]; g = sgd / r * (1 - FXC); usd = g - order_fee_usd(g, float(traded.at[day, k])); fees += sgd - usd * r
        units[k] = units.get(k, 0.0) + usd / net.at[day, k]
    for day in days:
        if strategy == "voo":
            buy(day, "VOO", DEP); flows.append((day, -DEP)); continue
        core = DEP * (1 - SHARE); pot += DEP * SHARE
        pick = None
        if pot >= MIN:
            uni = uni_fn(day)
            if keep is not None: uni = [t for t in uni if t in keep]
            row = qual.loc[day]; d = dd.loc[day]
            tot = value(day) + DEP
            c = [t for t in uni if t not in exclude and row.get(t, False) and (t not in last or (day - last[t]).days >= COOL)
                 and units.get(t, 0) * net.at[day, t] * fx.loc[day] + pot <= CAP * tot]
            if c: pick = min(c, key=lambda t: d[t])
        if pick:
            buy(day, pick, pot); last[pick] = day; buys.append((day.date().isoformat(), pick, round(pot), round(float(dd.at[day, pick]), 2))); pot = 0.0
        elif pot >= 3 * DEP * SHARE - 1e-9:
            core += pot; pot = 0.0
        buy(day, "VOO", core); flows.append((day, -DEP))
    end = net.index[-1]
    # a delisted holding keeps its last price (acquisitions: cash at the deal price; bankruptcies: near zero already)
    final = sum(u * net[k].loc[:end].dropna().iloc[-1] for k, u in units.items()) * fx.loc[end] + pot
    return {"irr": xirr(flows + [(end, final)]), "final": final, "fees": fees, "buys": buys}

if __name__ == "__main__":
    out = {}
    for start in ("2012-01-01", "2016-11-01", "2021-11-01"):
        v = run("voo", start, pit)["irr"]
        a = run("dip", start, pit); b = run("dip", start, lambda d: current())
        # hindsight stress: drop the 10 stocks that contributed most to the point-in-time run
        gain = {}
        for _, t, sgd, _ in a["buys"]:
            gain[t] = gain.get(t, 0) + sgd
        tops = [t for t, _ in sorted(((t, net[t].dropna().iloc[-1]) for t in gain), key=lambda x: 0)]  # placeholder
        print(f"{start}: VOO {v:+.2%} | dip, index members at the time {a['irr']:+.2%} ({(a['irr']-v)*100:+.2f}) buys {len(a['buys'])} | dip, today's members {b['irr']:+.2%} ({(b['irr']-v)*100:+.2f})", flush=True)
        out[start] = {"voo": v, "pit": a, "current": b}
    pathlib.Path("results2.json").write_text(json.dumps(out, default=str))
