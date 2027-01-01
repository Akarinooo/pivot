# Dip-slice backtest

Regenerates the figures in `core/slice_evidence.json` (shown on Evidence, Plan and each slice order).

- `data2.py`: prices since 2010 for every S&P 500 member since 2011 (point-in-time membership from
  `sp_start_end.csv`, github.com/fja05680/sp500) plus Nasdaq-100 names outside the S&P 500 (`index_lists.json`,
  13 Nov 2026). Total return after 30% dividend tax. Cached to `px2.pkl` (not committed).
- `sim2.py`: monthly S$ deposits, 20% (or `SHARE`) saved for the slice, S$200 minimum, deepest qualifying dip
  among index members on that day, 6-month cooldown, 25% single-stock cap, sweep to VOO after 3 months. Real fees and
  0.45% FX. Prints excess return vs all-VOO for 2012, 2016 and 2021 starts.
- `robust2.py`: 40 random half-lists, and without the top 5 / top 10 contributors.
- `hold_open.py`: does a dip call need acting on at once? Each call bought 0 to 7 trading days later (about a minute
  after the first download).
- `options.py`: the 400/100, 300/200 and S$600 deposit options.

Run from this folder: `python sim2.py`, `python robust2.py`, `python options.py`. Then update
`core/slice_evidence.json` with the printed numbers; every sentence in the app is generated from that file.

Known limits: 210 of 345 companies removed from the S&P 500 since 2011 have no Yahoo prices (mostly takeovers and
bankruptcies); Nasdaq-100 extras use today's list; no factor regression or Nasdaq-100-fund comparison yet.
