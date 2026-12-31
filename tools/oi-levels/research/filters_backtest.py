from mtf_backtest import *
import datetime as dt, bisect, random
F={}
for f in ('files.json','files_a.json','files_b.json'): F.update(json.load(open(f)))
F['NIFTY']=[D+f+'.txt' for f in NIFTY.split()]
B={k:loadf(v) for k,v in F.items()}
def dayroll(b):
    """per bar: true vwap (if volume), day open, prev day h/l/c"""
    o={};d0=None;hi=lo=cl=None;ph=pl=pc=None
    for c in b:
        d=c['date'][:10]
        if d!=d0: ph,pl,pc=hi,lo,cl;d0=d;pv=v=0;op=c['open'];hi=c['high'];lo=c['low']
        pv+=(c['high']+c['low']+c['close'])/3*c['volume'];v+=c['volume'];hi=max(hi,c['high']);lo=min(lo,c['low']);cl=c['close']
        o[c['date']]=dict(px=cl,vwap=pv/v if v else None,open=op,ph=ph,pl=pl,pc=pc)
    return o
X={k:dayroll(v) for k,v in B.items()}
TEN=['HDFCBANK','ICICIBANK','RELIANCE','INFY','BHARTIARTL','LT','TCS','SBIN','AXISBANK','KOTAKBANK']
BANKS=['HDFCBANK','ICICIBANK','SBIN','AXISBANK','KOTAKBANK']
sd={k:stockdir(prep(B[k])) for k in ('HDFCBANK','ICICIBANK','RELIANCE')}
HW={'NIFTY':['HDFCBANK','ICICIBANK','RELIANCE'],'SENSEX':['HDFCBANK','ICICIBANK','RELIANCE'],'BANKNIFTY':['HDFCBANK','ICICIBANK']}
T=('h1','m15','avg','open','hw')
TR={n:run(prep(B[n]),'any',T,2,2,24,other=[sd[k] for k in HW[n]],need=2,tend='13:30') for n in HW}
# VIX daily closes for a point-in-time 20-day median
vd={};
for c in B['VIX']: vd[c['date'][:10]]=c['close']
vk=sorted(vd)
def vmed(d): j=bisect.bisect_left(vk,d);w=[vd[k] for k in vk[max(0,j-20):j]];return st.median(w) if len(w)>=10 else None
def feats(n,t):
    d,di,r,R,px=t[:5];x=X[n][d];v=X['VIX'].get(d);f={}
    names=BANKS if n=='BANKNIFTY' else TEN
    big=HW[n];g=lambda k:(lambda q:None if not q or not q['vwap'] else di*(q['px']-q['vwap'])>0)(X[k].get(d))
    h=[g(k) for k in big]; f['big stocks beyond true VWAP']=None if None in h else sum(h)>=2
    f['ALL big stocks beyond true VWAP']=None if None in h else all(h)
    w=[g(k) for k in names]; f['breadth: 70%+ of 10 (5 banks) agree']=None if None in w else sum(w)>=0.7*len(w)
    if x['pc']:
        f['beyond previous close']=di*(px-x['pc'])>0
        f['beyond previous day high/low']=px>x['ph'] if di>0 else px<x['pl']
        wall=x['ph'] if di>0 else x['pl'];f['no prev-day level within 1R ahead']=not 0<di*(wall-px)<R
    if v:
        f['VIX rising today']=v['px']>v['open'];f['VIX agrees with direction']=di*(v['px']-v['open'])<0
        m=vmed(d[:10]);f['VIX above its 20-day median']=None if m is None else v['px']>m
    return f
def ms(r): return (st.mean(r),st.stdev(r)/math.sqrt(len(r))) if len(r)>=20 else (None,None)
def show(k,b):
    a,sa=ms(k);c,sc=ms(b)
    if a is None or c is None: return f'{len(k):4d}/{len(b):4d} too few'
    return f'keep {len(k):4d} {a:+.3f}  block {len(b):4d} {c:+.3f}  diff {a-c:+.3f} t={(a-c)/math.hypot(sa,sc):+.1f}'
if __name__=='__main__':
    CUT='2025-07-01'
    for n in ('NIFTY','SENSEX','BANKNIFTY'): print(n,'baseline',halves(TR[n]))
    fs=[(n,t,feats(n,t)) for n in TR for t in TR[n]]
    for name in list(feats('NIFTY',TR['NIFTY'][60])):
        print('\n#',name)
        for n in ('NIFTY','SENSEX','BANKNIFTY'):
            z=[(t[0],t[2],f.get(name)) for m,t,f in fs if m==n and f.get(name) is not None]
            row=[]
            for lo,hi in (('0',CUT),(CUT,'9'),('0','9')):
                q=[a for a in z if lo<=a[0]<hi];row.append(show([a[1] for a in q if a[2]],[a[1] for a in q if not a[2]]))
            print(f'  {n:9s} H1 {row[0]}\n            H2 {row[1]}\n           ALL {row[2]}')
    print('\n# futures, about 2 months only')
    for n,fu in (('NIFTY','NIFTYFUT'),('BANKNIFTY','BANKNIFTYFUT')):
        fx=X[fu];b=B[fu];ix={c['date']:i for i,c in enumerate(b)};k1,b1,k2,b2=[],[],[],[]
        for t in TR[n]:
            q=fx.get(t[0]);i=ix.get(t[0])
            if not q or i is None or i<12: continue
            (k1 if t[1]*(q['px']-q['vwap'])>0 else b1).append(t[2]);(k2 if b[i]['oi']>b[i-12]['oi'] else b2).append(t[2])
        f=lambda r:f'n={len(r)} avg={st.mean(r):+.2f}R' if r else 'n=0'
        print(' ',n,'beyond futures VWAP: keep',f(k1),'block',f(b1),'| futures OI rising last hour: keep',f(k2),'block',f(b2))
    # ---- as option buying: ATM weekly, Black-Scholes at VIX, round-trip cost in premium points
    N=lambda z:.5*(1+math.erf(z/math.sqrt(2)))
    def bs(S,K,Tm,v,cp):
        if Tm<=0: return max(cp*(S-K),0)
        d1=(math.log(S/K)+v*v/2*Tm)/(v*math.sqrt(Tm));return cp*(S*N(cp*d1)-K*N(cp*(d1-v*math.sqrt(Tm))))
    def wd(n,d): return (3 if d<'2025-09-01' else 1) if n=='NIFTY' else (4 if d<'2025-01-01' else 1 if d<'2025-09-01' else 3)
    print('\n# priced as buying the nearest ATM weekly option (model, IV=VIX), premium points after costs')
    for n,step,cost in (('NIFTY',50,2.0),('SENSEX',100,8.0)):
        res=[]
        for t in TR[n]:
            d=dt.datetime.fromisoformat(t[0][:19])+dt.timedelta(minutes=5);e=dt.datetime.fromisoformat(t[5][:19])+dt.timedelta(minutes=5)
            v0=X['VIX'].get(t[0]);v1=X['VIX'].get(t[5])
            if not v0 or not v1: continue
            dte=(wd(n,t[0])-d.weekday())%7;ex=dt.datetime.combine(d.date()+dt.timedelta(days=dte),dt.time(15,30));Y=365*86400
            K=round(t[4]/step)*step;S1=t[4]+t[1]*t[2]*t[3]
            p0=bs(t[4],K,(ex-d).total_seconds()/Y,v0['px']/100,t[1]);p1=bs(S1,K,(ex-e).total_seconds()/Y,v1['px']/100,t[1])
            res.append((t[0],dte,p1-p0-cost,p0,t[1]*(S1-t[4])))
        def o(q): r=[a[2] for a in q];m=st.mean(r);se=st.stdev(r)/math.sqrt(len(r));return f'n={len(r):4d} win={sum(x>0 for x in r)/len(r):.0%} avg={m:+.1f} (t={m/se:+.1f}) on avg premium {st.mean(a[3] for a in q):.0f}'
        print(' ',n,'all      ',o(res));print('     before costs',f'{st.mean(a[2] for a in res)+cost:+.1f}','index pts',f'{st.mean(a[4] for a in res):+.1f}')
        print('     H1',o([a for a in res if a[0]<CUT]),'\n     H2',o([a for a in res if a[0]>=CUT]))
        print('     expiry day',o([a for a in res if a[1]==0]),'\n     other days',o([a for a in res if a[1]>0]))
