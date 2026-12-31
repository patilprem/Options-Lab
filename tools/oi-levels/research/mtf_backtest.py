import os,json,math,glob,statistics as st,sys
D=os.environ.get('KITE_DATA','data')+'/mcp-Kite-market-'   # folder with saved Kite 5-minute candle files
NIFTY='ncazcqfchwoa nhjnciasdysx dljfqiixizcy zyaebfnbwxax xgspnhncryso aejbsxjuhthj bxxroaboazfw ffoslfotofrw uepaksmepfpu kchcpsvinzhr dvnfovxpllhe'
def load(names):
    m={}
    for f in names.split():
        for c in json.load(open(D+f+'.txt'))['data']:
            if '09:15'<=c['date'][11:16]<='15:25': m[c['date']]=c
    return [m[k] for k in sorted(m)]
def ema(xs,n):
    k=2/(n+1);o=[];e=None
    for x in xs: e=x if e is None else e+k*(x-e);o.append(e)
    return o
def rsi(cl,n=14):
    o=[50]*len(cl);g=l=0
    for i in range(1,len(cl)):
        d=cl[i]-cl[i-1];u=max(d,0);dn=max(-d,0)
        if i<=n: g+=u/n;l+=dn/n
        else: g=(g*(n-1)+u)/n;l=(l*(n-1)+dn)/n
        o[i]=100-100/(1+g/l) if l>0 else 100
    return o
def atr(b,n=14):
    o=[];a=None
    for i,c in enumerate(b):
        tr=c['high']-c['low'] if i==0 else max(c['high']-c['low'],abs(c['high']-b[i-1]['close']),abs(c['low']-b[i-1]['close']))
        a=tr if a is None else (a*(n-1)+tr)/n;o.append(a)
    return o
def agg(b,mins):
    """higher-timeframe bars; returns list and, per 5m index, the index of the last COMPLETED htf bar"""
    out=[];last=[-1]*len(b);cur=None;key=None
    for i,c in enumerate(b):
        d=c['date'];hm=int(d[11:13])*60+int(d[14:16])-555;k=(d[:10],hm//mins)
        if k!=key:
            if cur: out.append(cur)
            cur=dict(open=c['open'],high=c['high'],low=c['low'],close=c['close']);key=k
        else: cur['high']=max(cur['high'],c['high']);cur['low']=min(cur['low'],c['low']);cur['close']=c['close']
        # bar i completes the htf bar if next 5m bar belongs to a different bucket
        nxt=b[i+1]['date'] if i+1<len(b) else None
        done=nxt is None or (nxt[:10],(int(nxt[11:13])*60+int(nxt[14:16])-555)//mins)!=k
        last[i]=len(out) if done else len(out)-1
    out.append(cur);return out,last
def prep(b):
    cl=[c['close'] for c in b];P=dict(b=b,cl=cl,e9=ema(cl,9),e20=ema(cl,20),rsi=rsi(cl),atr=atr(b))
    for mins,tag in ((15,'m15'),(60,'h1')):
        hb,last=agg(b,mins);hc=[x['close'] for x in hb]
        P[tag]=dict(c=hc,e9=ema(hc,9),e21=ema(hc,21),e20=ema(hc,20),last=last)
    # day's average price, day open, bar number in day
    avg=[];dop=[];n=[];s=0;k=0;d0=None;o=None;pdh=[];pdl=[];hi=lo=None;ph=pl=None
    for c in b:
        d=c['date'][:10]
        if d!=d0: ph,pl=hi,lo;d0=d;s=0;k=0;o=c['open'];hi=c['high'];lo=c['low']
        k+=1;s+=(c['high']+c['low']+c['close'])/3;avg.append(s/k);dop.append(o);n.append(k);hi=max(hi,c['high']);lo=min(lo,c['low']);pdh.append(ph);pdl.append(pl)
    P.update(avg=avg,dop=dop,n=n,pdh=pdh,pdl=pdl);return P
def trend(P,i,tag):
    T=P[tag];j=T['last'][i]
    if j<25: return 0
    if tag=='h1': return 1 if T['c'][j]>T['e20'][j] and T['e20'][j]>T['e20'][j-3] else -1 if T['c'][j]<T['e20'][j] and T['e20'][j]<T['e20'][j-3] else 0
    return 1 if T['e9'][j]>T['e21'][j] and T['c'][j]>T['e21'][j] else -1 if T['e9'][j]<T['e21'][j] and T['c'][j]<T['e21'][j] else 0
def trig(P,i,entry):
    b=P['b'];c=b[i];a=P['atr'][i];di=0
    if entry=='pull':
        if min(x['low'] for x in b[i-3:i])<=max(P['e20'][i-3:i]) and c['close']>b[i-1]['high'] and c['close']>P['e9'][i]: di=1
        elif max(x['high'] for x in b[i-3:i])>=min(P['e20'][i-3:i]) and c['close']<b[i-1]['low'] and c['close']<P['e9'][i]: di=-1
    elif entry=='brk':
        w=b[i-12:i]
        if P['n'][i]>12 and c['close']>max(x['high'] for x in w): di=1
        elif P['n'][i]>12 and c['close']<min(x['low'] for x in w): di=-1
        if c['high']-c['low']>2.5*a: di=0
    elif entry=='orb':
        k=P['n'][i]
        if k>6:
            w=b[i-k+1:i-k+7];hh=max(x['high'] for x in w);ll=min(x['low'] for x in w)
            if c['close']>hh and b[i-1]['close']<=hh: di=1
            elif c['close']<ll and b[i-1]['close']>=ll: di=-1
    return di
def stockdir(P):
    o={}
    for i,c in enumerate(P['b']):
        px=c['close'];o[c['date']]=1 if px>P['avg'][i] and px>P['dop'][i] else -1 if px<P['avg'][i] and px<P['dop'][i] else 0
    return o
def loadf(paths):
    m={}
    for f in paths:
        for c in json.load(open(f))['data']:
            if '09:15'<=c['date'][11:16]<='15:25': m[c['date']]=c
    return [m[k] for k in sorted(m)]
def run(P,entry='pull',f=(),stopk=1.5,tgt=2.0,hold=12,other=None,cost=0.0,tend='14:30',need=None):
    b=P['b'];out=[];i=30;N=len(b)
    while i<N-1:
        c=b[i];t=c['date'][11:16];a=P['atr'][i]
        if not('09:30'<=t<=tend) or a<=0: i+=1;continue
        di=0
        if entry=='any':
            for e in ('orb','brk','pull'):
                di=trig(P,i,e)
                if di: break
        else: di=trig(P,i,entry)
        if 0:
            if min(x['low'] for x in b[i-3:i])<=max(P['e20'][i-3:i]) and c['close']>b[i-1]['high'] and c['close']>P['e9'][i]: di=1
            elif max(x['high'] for x in b[i-3:i])>=min(P['e20'][i-3:i]) and c['close']<b[i-1]['low'] and c['close']<P['e9'][i]: di=-1
        elif entry=='brk':
            w=b[i-12:i]
            if P['n'][i]>12 and c['close']>max(x['high'] for x in w): di=1
            elif P['n'][i]>12 and c['close']<min(x['low'] for x in w): di=-1
            if c['high']-c['low']>2.5*a: di=0
        elif entry=='orb':   # break of the first 30 minutes' range
            k=P['n'][i]
            if k>6:
                w=b[i-k+1:i-k+7];hh=max(x['high'] for x in w);ll=min(x['low'] for x in w)
                if c['close']>hh and b[i-1]['close']<=hh: di=1
                elif c['close']<ll and b[i-1]['close']>=ll: di=-1
        if di:
            px=c['close']
            if 'h1' in f and trend(P,i,'h1')!=di: di=0
            elif 'm15' in f and trend(P,i,'m15')!=di: di=0
            elif 'avg' in f and di*(px-P['avg'][i])<=0: di=0
            elif 'open' in f and di*(px-P['dop'][i])<=0: di=0
            elif 'rsi' in f and not (P['rsi'][i]>55 if di>0 else P['rsi'][i]<45): di=0
            elif 'norsiX' in f and (P['rsi'][i]>75 if di>0 else P['rsi'][i]<25): di=0
            elif 'near' in f and abs(px-P['e20'][i])>1.5*a: di=0
            elif 'hw' in f and other and sum(1 for O in other if O.get(c['date'])==di)<(need or len(other)): di=0
        if not di: i+=1;continue
        px=c['close'];R=stopk*a;sl=px-di*R;tg=px+di*tgt*R;res=None;j=i+1
        while j<N:
            x=b[j]
            if x['date'][:10]!=c['date'][:10]: res=di*(b[j-1]['close']-px);break
            if di*(( x['low'] if di>0 else x['high'])-sl)<=0: res=-R;break
            if di*((x['high'] if di>0 else x['low'])-tg)>=0: res=tgt*R;break
            if j-i>=hold or x['date'][11:16]>='15:15': res=di*(x['close']-px);break
            j+=1
        if res is None: break
        k=j-1 if b[j]['date'][:10]!=c['date'][:10] else j;out.append((c['date'],di,res/R-cost,R,px,b[k]['date'],i));i=j+1
    return out
def s(x):
    if len(x)<20: return f'n={len(x)} (too few)'
    r=[a[2] for a in x];m=st.mean(r);se=st.stdev(r)/math.sqrt(len(r))
    return f"n={len(r):4d} win={sum(a>0 for a in r)/len(r):4.0%} avgR={m:+.3f} t={m/se:+.1f}"
def halves(x,cut='2025-07-01'): return s([a for a in x if a[0]<cut])+'  ||  '+s([a for a in x if a[0]>=cut])
if __name__=='__main__':
    P=prep(load(NIFTY));b=P['b'];print(len(b),b[0]['date'],b[-1]['date'])
    for entry in ('pull','brk','orb'):
        print('==',entry,'   first half (train) || second half (check)')
        for f in ((),('h1',),('m15',),('h1','m15'),('h1','m15','avg'),('h1','m15','avg','open'),('h1','m15','avg','open','rsi'),('h1','m15','avg','open','norsiX','near'),('avg','open')):
            print(f'  {"+".join(f) or "no filter":28s}',halves(run(P,entry,f)))
