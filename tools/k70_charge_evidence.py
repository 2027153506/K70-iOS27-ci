"""K70 chglog integrity and duration analysis. No charger-brand or authentication inference."""
from pathlib import Path
import json,re,sys,hashlib
HEADER=re.compile(r"^\[k70-chglog\] (active|frozen_wall|frozen_last): (?:empty|gen=(\d+) n=(\d+)/(\d+) dur=(\d+)ms wall=(\d))")
ROW=re.compile(r'^\[k70-chglog\]\s+#(\d+) t=(\d+)ms dt=(\d+) cycle=(\d+) observed=(\d+) valid=(0x[0-9a-f]+) ev=(\d+) on=(\d+) soc=(\d+)% .*?usb=(\d+)mV/(\d+)mA .*?bat=(\d+)mV/(-?\d+)mA T=(-?\d+\.\d+)C tl=(-?\d+) .*? ucsi=\d+/0x[0-9a-f]+$')
def sessions(data):
 out=[];batch=None;item=None
 for ln,x in enumerate(data.decode('utf-8','replace').split('\n'),1):
  x=x.strip()
  if x.startswith('[k70-chglog] ring seq='):
   if batch is not None:out.append(batch)
   batch={'begin':ln,'end':None,'parts':[]};item=None
  if batch is None:continue
  m=HEADER.match(x)
  if m:
   item=None
   if m[2]:
    auth=re.search(r'\bauth_pass=([01])\b',x)
    item=dict(source=m[1],line=ln,gen=int(m[2]),count=int(m[3]),total=int(m[4]),duration=int(m[5]),wall_flag=int(m[6]),auth_flag=int(auth[1]) if auth else None,samples=[])
    batch['parts'].append(item)
  m=ROW.match(x)
  if item and m:
   v=list(map(int,m.groups()[:5]))+[int(m[6],16)]+list(map(int,m.groups()[6:13]))+[float(m[14]),int(m[15])]
   item['samples'].append(v)
  if x=='[k70-chglog] end':
   batch['end']=ln;out.append(batch);batch=item=None
 if batch is not None:out.append(batch)
 for b in out:
  for p in b['parts']:
   r=p.pop('samples')
   failures=[]
   if not b['end']:failures.append('missing end')
   if not r or len(r)!=p['count']:failures.append('incomplete export')
   if p['count']!=p['total']:failures.append('older samples overwritten')
   if any(z[0]!=y[0]+1 or z[1]<y[1] or z[1]-y[1]!=z[2] for y,z in zip(r,r[1:])):failures.append('gap or time inconsistency')
   if r and r[-1][1]-r[0][1]!=p['duration']:failures.append('duration mismatch')
   # Use only unique observed cycles. Never use the advertised power_max as USB input power.
   seen=set();good=[];previous=0
   for v in r:
    seq,t,dt,cycle,observed,mask,ev,on,soc,mv,ma,bmv,bma,temp,tl=v
    required=sum(1<<i for i in [2,3,4,5,7,9,10])
    if cycle<previous:failures.append('cycle moved backwards')
    previous=cycle
    if not cycle or cycle in seen:continue
    seen.add(cycle)
    if on!=1 or not observed or observed>t or t-observed>2000 or mask&required!=required:continue
    if not (0<mv and 0<ma and 0<bmv and soc<=100):continue
    good.append((t,mv*ma/1e6,bmv*bma/1e6,soc,temp,cycle,seq,observed))
   p.update(exported=len(r),problems=failures,complete=not failures,observed_cycles=len(good),
            peak_input_w=max((v[1] for v in good),default=None),max_gap_ms=max((v[0]-u[0] for u,v in zip(good,good[1:])),default=None))
   if good:p.update(soc=[good[0][3],good[-1][3]],temperature_c=[min(v[4] for v in good),max(v[4] for v in good)])
   p['windows']=[]
   for a,z in [(0,60000),(60000,360000)]:
    start=r[0][1] if r else 0
    span=0;area=[0.,0.]
    for u,v in zip(good,good[1:]):
     # Limit a left-hand estimate to two expected diagnostic periods. Report actual coverage.
     part=max(0,min(v[0],start+z)-max(u[0],start+a))
     # Never extend a previous sample across a missing/invalid cycle or
     # across a second record of an already observed charger state.
     if (v[5]!=u[5]+1 or v[6]!=u[6]+1 or v[7]<=u[7] or
         v[0]-u[0]>4000 or not part):continue
     span+=part
     for j in range(2):area[j]+=u[j+1]*part
    p['windows'].append(dict(offset=a,covered_ms=span,required_ms=z-a,mean_usb_w=round(area[0]/span,4) if span==z-a and not failures else None,mean_net_battery_w=round(area[1]/span,4) if span==z-a and not failures else None))
 return out
if __name__=='__main__':
 data=Path(sys.argv[1]).read_bytes()
 print(json.dumps(dict(sha256=hashlib.sha256(data).hexdigest(),charge=sessions(data),original_charger_test=None),indent=2))
