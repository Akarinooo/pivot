import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import numpy as np, pandas as pd
import sim2 as S
end = S.net.index[-1]
for start in ("2012-01-01", "2016-11-01"):
    v = S.run("voo", start, S.pit)["irr"]
    a = S.run("dip", start, S.pit)
    contrib = {}
    for d, t, sgd, _ in a["buys"]:
        d = pd.Timestamp(d)
        last = S.net[t].loc[:end].dropna().iloc[-1]
        x = sgd * (last / S.net.at[d, t] - S.net.at[end, "VOO"] / S.net.at[d, "VOO"])
        contrib[t] = contrib.get(t, 0) + x
    top = sorted(contrib, key=lambda t: -contrib[t])
    print(start, "top contributors:", [(t, round(contrib[t])) for t in top[:8]], "| worst:", [(t, round(contrib[t])) for t in top[-4:]])
    for k in (5, 10):
        r = S.run("dip", start, S.pit, exclude=set(top[:k]))
        print(f"  without top {k}: {(r['irr'] - v) * 100:+.2f} pts/yr")
    allu = sorted(set(S.M.ticker) | set(S.EXTRA)); rng = np.random.default_rng(7); ex = []
    for i in range(40):
        keep = set(rng.choice(allu, size=len(allu) // 2, replace=False))
        ex.append(S.run("dip", start, S.pit, keep=keep)["irr"] - v)
    ex = np.array(ex) * 100
    print(f"  40 random halves: median {np.median(ex):+.2f}, beat VOO {np.mean(ex > 0):.0%}, worst {ex.min():+.2f}, 10th pct {np.percentile(ex, 10):+.2f}", flush=True)
