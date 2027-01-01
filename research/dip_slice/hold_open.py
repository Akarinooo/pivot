"""Does a dip call need to be acted on at once? Each call since 2011, bought 0-7 trading days later, 12 months vs VOO.\nRun from this folder: python hold_open.py"""
import sys,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import numpy as np,pandas as pd,data2,time
t0=time.time(); net,close,traded,fx,_=data2.prices(); print('data',close.shape,round(time.time()-t0),'s')
M=data2.members();EX=[t for t in data2.extras() if t in net.columns]
idx=close.index; mem=pd.DataFrame(False,index=idx,columns=close.columns)
for r in M.itertuples():
    if r.ticker in mem: mem.loc[(idx>=r.start_date)&((idx<r.end_date) if pd.notna(r.end_date) else True),r.ticker]=True
mem[EX]=True
hi=close.rolling(252,min_periods=210).max();dd=close/hi-1;vs=close/close.rolling(200).mean()-1
q=((dd<=-.25)&(vs>0)&mem&close.notna()).values;D=dd.values;V=vs.values;C=close.values;X=net.values
v=net['VOO'].values;cols=list(close.columns);n=len(idx);rows=[]
for j,t in enumerate(cols):
    if t=='VOO':continue
    last=-999
    for i in np.flatnonzero(q[:,j]):
        if i-last<126 or i+11>=n or idx[i]<pd.Timestamp('2011-06-01'):continue
        last=i;r={'t':t,'d':idx[i],'dd':D[i,j],'vs':V[i,j]}
        for k in range(1,11):r[f'q{k}']=q[i+k,j];r[f'D{k}']=D[i+k,j];r[f'V{k}']=V[i+k,j]
        for k in range(0,11):
            a=i+k;e=a+252
            r[f'x{k}']=X[e,j]/X[a,j]-v[e]/v[a] if e<n and np.isfinite(X[e,j]) and np.isfinite(X[a,j]) else np.nan
        rows.append(r)
E=pd.DataFrame(rows);
print('calls',len(E),'with a full year',int(E.x1.notna().sum()))
print('rule no longer met k trading days later:',{k:f"{1-E[f'q{k}'].mean():.0%}" for k in(1,2,3,5,7,10)})
print('gone at some point within 7 days:',f"{1-E[[f'q{k}' for k in range(1,8)]].all(axis=1).mean():.0%}")
def st(x,d):
    ok=x.notna();x=x[ok];m=x.groupby(d[ok].dt.to_period('Q')).mean();return f"n={len(x):5d} mean {x.mean():+.1%} median {x.median():+.1%} beat {(x>0).mean():.0%} worst10 {x.quantile(.1):+.0%} (qtr-avg {m.mean():+.1%} se {m.std()/len(m)**.5:.1%})"
def half(x,d):return ' | '.join(f"{a}-{b} {x[(d.dt.year>=a)&(d.dt.year<=b)].mean():+.1%}" for a,b in((2011,2018),(2019,2026)))
for nm,k in(('same close',0),('next day, any',1),('3 days later, any',3),('5 days later, any',5),('7 days later, any',7)):print(f'{nm:38s}',st(E[f'x{k}'],E.d),half(E[f'x{k}'],E.d))
for k in(1,3,5,7):
    on=E[f'q{k}'].astype(bool);print(f'day {k} rule STILL met                 ',st(E[f'x{k}'][on],E.d[on]));print(f'day {k} rule gone (today: hidden)     ',st(E[f'x{k}'][~on],E.d[~on]))
for k in(1,3,5,7):
  for nm,b in(('rebounded above -20%',E[f'D{k}']>-.20),('between -25 and -20',(E[f'D{k}']>-.25)&(E[f'D{k}']<=-.20)),('0-5% under avg',(E[f'V{k}']<=0)&(E[f'V{k}']>-.05)),('5%+ under avg',E[f'V{k}']<=-.05)):
    if k in(3,7):print(f'day {k} {nm:30s}',st(E[f'x{k}'][b],E.d[b]))
# the kept-open variant: calls stay until -20% rebound or 5% under average
for k in(1,3,5,7):
    keep=np.ones(len(E),bool)
    for m in range(1,k+1):keep&=((E[f'D{m}']<=-.20)&(E[f'V{m}']>-.05)).values
    print(f'day {k} kept open with bands: open {keep.mean():.0%}',st(E[f'x{k}'][keep],E.d[keep]))
print(round(time.time()-t0),'s')
