"""Evidence from one XNU console. No interpolation or inferred headings/gestures."""
import hashlib,math,re,sys,statistics,json
from pathlib import Path
from k70_evidence import parse
names=['accel','gyro','ambient_light','proximity','mag']
sample=re.compile(r'\[k70-ssc\] epoch=(\d+) event=sample slot=([0-4]) count=(\d+) valid=1 dsp_ts=(\d+) host_ns=(\d+) dims=(\d+) value=(-?\d+),(-?\d+),(-?\d+)')
submit=re.compile(r'\[k70-motion\] submit epoch=(\d+) slot=([0-4]) ticks=(\d+) rc=0x0 before=(\d+) after=(\d+) consumer=unconfirmed')
hid=re.compile(r'FXMOTION slot=([014]) count=(\d+) hid_time=(\d+) recv_time=(\d+) value=(-?\d+),(-?\d+),(-?\d+)')
def axes(slot,vec):
    if slot!=0:return tuple(vec)
    return tuple((1 if x>=0 else -1)*((abs(x)*100000+490332)//980665) for x in vec)
def interface(value):
    # Require two valid increasing observations. A driver's published properties,
    # a matching service or the ability to open it cannot show a handled report.
    if len(value)<2:return None
    for x,y in zip(value,value[1:]):
        if x[1]>=y[1] or x[-1]>=y[-1] or any(a>b for a,b in zip(x[2:6],y[2:6])):return None
    return dict(lines=[value[0][0],value[-1][0]],duration_ms=value[-1][-1]-value[0][-1],
                calls_delta=value[-1][2]-value[0][2],runs_delta=value[-1][3]-value[0][3],
                created_delta=value[-1][4]-value[0][4],released_delta=value[-1][5]-value[0][5],
                app_received=None)
def analyse(raw):
    blob=raw.decode('utf-8','replace');parsed=parse(blob)
    log=blob.split('\n')
    events={};queue={};reader={};counters=[0]*5
    valid=0;generation=0;attr_mask=0;rate_mask=0;cfg=0;faults=0
    attr={};counts={};invalid=set()
    for no,line in enumerate(log,1):
        line=line.strip()
        m=re.fullmatch(r'\[k70-ssc\] epoch=(\d+) event=bind svc=0x190 node=([1-9]\d*) port=([1-9]\d*) inst=0x[0-9a-f]+',line)
        if m or re.search(r'^\[k70-ssc\] .*event=down',line):
            generation=int(m[1]) if m else 0
            counts.clear();invalid.clear();valid=cfg=attr_mask=rate_mask=0;events.clear();queue.clear();reader.clear();attr.clear()
            counters=[0]*5
        if not generation:continue
        m=re.fullmatch(r'\[k70-ssc\] epoch=(\d+) event=suid slot=([0-4]) candidates=1( physical=1 offers=\d+)?',line)
        if m and int(m[1])==generation:
            bit=1<<int(m[2]);valid|=bit
            if m[3] and 1<=int(m[3].partition('offers=')[2])<=4:attr_mask|=bit
            else:attr_mask&=~bit
            i=int(m[2]);cfg&=~bit;rate_mask&=~bit;events.pop(i,None);attr.pop(i,None);counts.pop(i,None)
            reader.pop(i,None)
            for key in [k for k in queue if k[0]==i]:del queue[key]
        m=re.fullmatch(r'\[k70-ssc\] epoch=(\d+) event=config slot=([0-4]) txn=([1-9]\d*) ok=(\d+) result=(\d+) code=(\d+)( hz_milli=(\d+) bytes=\d+)?',line)
        if m and int(m[1])==generation:
            i=int(m[2]);bit=1<<i
            if valid&bit and m.groups()[3:6]==('1','0','0'):
                cfg|=bit
                if m[7] and int(m[7].split('bytes=')[1])>0 and (i==2 or int(m[8])>0):
                    rate_mask|=bit;attr[i]=(no,int(m[8]))
            else:
                cfg&=~bit;rate_mask&=~bit;events.pop(i,None);attr.pop(i,None);counts.pop(i,None)
        if line.startswith('FXMOTION_QUEUE '):
            m=re.fullmatch(r'FXMOTION_QUEUE slot=([0-4]) pass=(\d+) calls=(\d+) runs=(\d+) created=(\d+) released=(\d+) mono_ms=(\d+)',line)
            if m:
                i,*row=map(int,m.groups())
                if cfg&attr_mask&rate_mask&(1<<i) and events.get(i):counts.setdefault(i,[]).append((no,*row))
            else:
                m=re.match(r'FXMOTION_QUEUE slot=([0-4]) ',line)
                if m and counts.get(int(m[1])):invalid.add(int(m[1]))
        m=sample.fullmatch(line)
        if m:
            gen,i,c,t,h,n,*vals=map(int,m.groups())
            row=events.setdefault(i,[])
            if (gen!=generation or not cfg&(1<<i) or not min(c,t,h) or n!=(1 if i in (2,3) else 3)
                or any(vals[n:]) or (i==2 and vals[0]<0) or (i==3 and vals[0] not in (0,1))
                or (row and (row[-1][1]>=c or row[-1][2]>=t or row[-1][3]>h))):
                faults+=1;continue
            row.append((no,c,t,h,vals))
        m=submit.fullmatch(line)
        if m:
            gen,i,t,a,b=map(int,m.groups())
            if gen==generation and 0<a<=b:
                if (i,t) in queue:raise ValueError('duplicate handoff')
                queue[i,t]=(a,b,no)
        m=hid.fullmatch(line)
        if m:
            i,c,t,h,*vals=map(int,m.groups())
            if 0<t<=h and c>counters[i]:
                counters[i]=c;reader.setdefault(i,[]).append((t,tuple(vals),no))
            else:faults+=1
    rows=[]
    for i,name in enumerate(names):
        stream=events.get(i,[]);bit=1<<i
        row=dict(name=name,slot=i,advertised=bool(valid&bit),physical_attributes=bool(attr_mask&bit),
                 qmi_approved=bool(cfg&bit),config_event=attr.get(i),rows=len(stream),gesture=None,driver_queue=None if i in invalid else interface(counts.get(i,[])))
        rows.append(row)
        if not stream:continue
        a=stream[0];b=stream[-1]
        d=[y[2]-x[2] for x,y in zip(stream,stream[1:]) if x[1]+1==y[1]]
        seconds=(b[3]-a[3])/1e9
        window=min(stream,key=lambda e:abs((e[3]-a[3])/1e9-10))
        duration=(window[3]-a[3])/1e9
        handoffs=[];unverified=0;used=set()
        for line,count,ticks,h,vals in stream:
            if (i,ticks) not in queue:continue
            start,end,submit_at=queue[i,ticks];expected=axes(i,vals)
            candidates=[r for r in reader.get(i,[]) if start<=r[0]<=end and r[1]==expected and r[2] not in used]
            if len(candidates)==1 and bit&attr_mask&rate_mask and line<submit_at:
                used.add(candidates[0][2]);handoffs.append([line,submit_at,candidates[0][2]])
            else:unverified+=1
        row.update(lines=[a[0],b[0]],counter=[a[1],b[1]],seconds=round(seconds,4),
            counter_rate_hz=round((b[1]-a[1])/seconds,4) if seconds else None,
            local_tick_hz=round((b[2]-a[2])/seconds,2) if seconds else None,
            window=[a[0],window[0],window[1]-a[1]+1,round(duration,5)] if 8<=duration<=12 else None,
            adjacent_pairs=len(d),tick_range_med=[min(d),max(d),statistics.median(d)] if d else None,
            low=[min(x[4][j] for x in stream) for j in range(3)],high=[max(x[4][j] for x in stream) for j in range(3)],
            magnitude_median_milli=round(statistics.median(math.hypot(*x[4]) for x in stream),3),
            hid_reader_lines=len(reader.get(i,[])),submit_without_exact_match=unverified,
            same_frame=len(handoffs),first_matched=handoffs[:1],last_matched=handoffs[-1:],
            changes=sum(1 for x,y in zip(stream,stream[1:]) if y[1]==x[1]+1 and x[4]!=y[4]) if i in (2,3) else None)
    return dict(sha256=hashlib.sha256(raw).hexdigest(),epoch=generation,structure_errors=faults,
        attr_mask=attr_mask,rate_mask=rate_mask,parser_mask=parsed['sensor_samples'],physical_mask=parsed['sensor_physical_samples'],sensors=rows)
if __name__=='__main__':
    print(json.dumps(analyse(Path(sys.argv[1]).read_bytes()),indent=2))
