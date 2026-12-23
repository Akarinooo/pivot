import sys, pathlib; sys.path.insert(0, ".")
import numpy as np, pandas as pd, sim2 as S
def go(dep, share, start, exclude=()):
    S.DEP, S.SHARE = dep, share
    return S.run("dip", start, S.pit, exclude=exclude) if share else S.run("voo", start, S.pit)
end = S.net.index[-1]
for start in ("2012-01-01", "2016-11-01", "2021-11-01"):
    base = go(500, 0.2, start)
    contrib = {}
    for d, t, sgd, _ in base["buys"]:
        d = pd.Timestamp(d); contrib[t] = contrib.get(t, 0) + sgd * (S.net[t].loc[:end].dropna().iloc[-1] / S.net.at[d, t] - S.net.at[end, "VOO"] / S.net.at[d, "VOO"])
    top5 = set(sorted(contrib, key=lambda t: -contrib[t])[:5])
    print(f"--- start {start}")
    for name, dep, sh in (("A now: 400 VOO + 100 slice", 500, 0.2), ("B: 300 VOO + 200 slice", 500, 0.4),
                          ("C: 500 VOO + 100 slice (S$600)", 600, 1/6), ("all VOO S$500", 500, 0), ("all VOO S$600", 600, 0)):
        r = go(dep, sh, start); r5 = go(dep, sh, start, exclude=top5) if sh else r
        inv = dep * len(S.days_from(start))
        print(f"{name:32s} put in S${inv:>8,.0f}  end S${r['final']:>9,.0f}  return {r['irr']:+.2%}/yr  | without top-5 winners: end S${r5['final']:>9,.0f} {r5['irr']:+.2%}/yr", flush=True)
