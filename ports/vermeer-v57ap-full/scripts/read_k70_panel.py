"""Associate accepted display requests with PP observation bounds. Never label them photons."""
import hashlib,json,math,re,sys
from pathlib import Path
START=re.compile(r'\[k70-panel-start\] g=(\d+) opened=(\d+) first=(\d+) cap=(\d+)')
POLL=re.compile(r'\[k70-panel-poll\] g=(\d+) polls=(\d+) observed=(\d+) confirmed=(\d+) contradictions=(\d+)')
WINDOW=re.compile(r'\[k70-panel-window\] g=(\d+) n=(\d+) other=(\d+) done=(\d+) timeout=(\d+) replace=(\d+) overflow=(\d+) lost=(\d+) absent=(\d+) stray=(\d+) collision=(\d+) first=(\d+) count=(\d+)')
ROW=re.compile(r'\[k70-panel\] g=(\d+) n=(\d+) f=(\d+) wait=(\d+),(\d+) us=(\d+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+) rd=([\da-f]+),([\da-f]+) wr=([\da-f]+),([\da-f]+)')
def summary(nums):
    if not nums:return None
    v=sorted(nums)
    return dict(n=len(v),min=v[0],max=v[-1],**{'p'+str(n):v[math.ceil(len(v)*n/100)-1] for n in (50,95,99)})
def read(data,gen,require_poll=False):
    if not __debug__ or gen<1:raise ValueError('need an explicit generation in checked mode')
    def find(rx):
        for n,line in enumerate(data.decode('utf8','replace').splitlines(),1):
            s=rx.fullmatch(line.strip())
            if s and int(s[1])==gen:yield (n,s)
    starts=list(find(START))
    if not starts or len({s.groups() for _,s in starts})!=1:raise ValueError('ambiguous or missing generation')
    base=starts[0][1]
    _,armed,origin,capacity=map(int,base.groups())
    if armed!=1 or not origin or not 0<capacity<=4096:raise ValueError('not recording')
    headers=list(find(WINDOW))
    if not headers or len({s.groups()[:-2] for _,s in headers})!=1:raise ValueError('inconsistent frozen windows')
    keys='generation accepted other done timeout replaced overflow lost absent stray collisions'.split()
    h=dict(zip(keys,map(int,headers[0][1].groups()[:-2]),strict=True))
    lo=h['overflow']+1
    hi=h['accepted']
    if lo!=max(1,hi-capacity+1) or hi>0xffffffff or h['done']+h['timeout']+h['absent']>hi:raise ValueError('invalid retention')
    polls=list(find(POLL))
    if require_poll and not polls:raise ValueError('missing polling receipts')
    extra={}
    if polls:
        if len({s.groups() for _,s in polls})!=1:raise ValueError('inconsistent poll counts')
        _,n,observed,confirmed,conflict_count=map(int,polls[0][1].groups())
        if not (confirmed<=observed<=h['done'] and observed<=n<=48*hi):
            raise ValueError('invalid polling totals')
        extra['monitor']=dict(polls=n,observed=observed,confirmed=confirmed,contradictions=conflict_count)
    advertised=set()
    for line,s in headers:
        first,count=map(int,s.groups()[-2:])
        if not lo<=first<=hi+1 or count>16 or count!=min(16,hi-first+1):raise ValueError('page bounds')
        advertised.update(range(first,first+count))
    entries,seen,conflict={},set(),set()
    for line,s in find(ROW):
        g,n,flags,retries,wait,*times=map(int,s.groups()[:13])
        rd0,rd1,wr0,wr1=(int(x,16) for x in s.groups()[13:])
        if n<lo or n>hi or n not in advertised or max(rd0,rd1)>0xffffffff or max(wr0,wr1)>65535 or max(times)>0xffffffffffffffff:raise ValueError('entry not inside a declared page')
        if n in seen:
            if entries[n]['raw']!=s.group(0):conflict.add(n)
            continue
        seen.add(n)
        v,hid,work,gpu,idle,post,low,high=times
        ok=not flags and origin<=v<=work<=gpu<=idle<=post<=high and idle<=low<=high and (not hid or origin<=hid<=v)
        row=dict(line=line,seq=n,raw=s.group(0),qualified=ok,flags=flags,retries=retries,defer=wait)
        if ok:
            row.update(validated=v,submit=post,lower=low,upper=high,completion_uncertainty=high-low,
                validation_to_work=work-v,work_to_fence=gpu-work,fence_to_idle=idle-gpu,idle_to_submit=post-idle,
                prior_hid_context=bool(hid),read_frame=rd0>>16,read_line=rd0&65535,write_line=wr0,
                end_frame=rd1>>16,end_read_line=rd1&65535,end_write_line=wr1,
                te_advance=((rd1>>16)-(rd0>>16))&65535)
        entries[n]=row
    if conflict:raise ValueError('conflicting copies of a record')
    valid=[entries[n] for n in sorted(entries) if entries[n]['qualified']]
    if len(valid)>h['done']:raise ValueError('more valid rows than completions')
    gaps=sorted(set(range(lo,hi+1))-seen)
    pairs=[]
    for a,b in zip(valid,valid[1:]):
        if b['seq']!=a['seq']+1 or b['submit']<=a['submit'] or b['upper']<a['upper']:continue
        pairs.append(dict(seq=b['seq'],submit_delta=b['submit']-a['submit'],
            min_delta=max(0,b['lower']-a['upper']),max_delta=b['upper']-a['lower'],
            te_delta=(b['read_frame']-a['read_frame'])&65535))
    aggregate={k:summary([row[k] for row in valid]) for k in
        ('validation_to_work','work_to_fence','fence_to_idle','idle_to_submit','completion_uncertainty','retries','defer')}
    for k in ('submit_delta','min_delta','max_delta','te_delta'):aggregate[k]=summary([row[k] for row in pairs])
    clean=(not gaps and len(valid)==hi==h['done'] and bool(pairs) and len(pairs)==hi-1
           and not h['other'] and not any(h[k] for k in keys[4:])
           and all(b['lower']>=a['upper'] for a,b in zip(valid,valid[1:]))
           and not (polls and conflict_count))
    return dict(sha256=hashlib.sha256(data).hexdigest(),start=starts[0][0],page_lines=[n for n,s in headers],
        window=h,gaps=gaps,complete=clean,brackets=len(valid),periods=len(pairs),stats=aggregate,
        per_request=[entries[n] for n in sorted(entries)],intervals=pairs,units='us except counters',
        panel_present_fps=None,input_to_photon=None,owner_gesture=False,passed=False,**extra)
if __name__=='__main__':
    out=read(Path(sys.argv[1]).read_bytes(),int(sys.argv[2]))
    with Path(sys.argv[3]).open('x') as f:json.dump(out,f,indent=2)
    print(out['window'],out['brackets'],out['periods'],out['complete'])
