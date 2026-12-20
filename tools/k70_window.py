"""Analyse observed software events. Never infer visible refresh or a user gesture."""
import re,math,sys,json
from pathlib import Path
def trace(blob):
    rows=[{},{}];end=[0,0];generations=set();conflict=0;windows=[0,0]
    resets=[int(x) for x in re.findall(r'^\[k70-m2fps\] reset gen=(\d+) ',blob,re.M)]
    origins=[int(x) for x in re.findall(r'^\[k70-origin\] gen=(\d+) submit=\d+ pp=\d+',blob,re.M)]
    isolated=(not resets and not origins) or len(resets)==1 and resets==origins
    for line in blob.split('\n'):
        m=re.fullmatch(r'\[k70-time\] kind=([01]) end=(\d+) count=(\d+) gen=(\d+)',line.strip())
        if m:
            key,limit,n,g=map(int,m.groups())
            if n!=min(limit,128) or end[key]>limit:conflict+=1
            generations.add(g);end[key]=limit;windows[key]+=1;continue
        m=re.fullmatch(r'\[k70-ts\] k=([01]) first=(\d+) us=([\d,]+)',line.strip())
        if not m:continue
        k,seq=int(m[1]),int(m[2])
        values=list(map(int,m[3].split(',')))
        if len(values)!=8 or seq<max(1,end[k]-127):conflict+=1;continue
        for i,t in enumerate(values,seq):
            if i>end[k]:continue
            if i in rows[k] and rows[k][i]!=t:conflict+=1
            rows[k][i]=t
    summary=[]
    for text in blob.split('\n'):
        if not text.startswith('[k70-window] '):continue
        fields={k:int(v) for k,v in re.findall(r'([a-z0-9_]+)=(\d+)(?:\s|$)',text)}
        if fields.get('gen') in generations:summary.append(fields)
    def analyze(k):
        a=rows[k]
        if not a:return None
        first,last=min(a),max(a)
        d=[a[i]-a[i-1] for i in a if i-1 in a and 0<a[i-1]<a[i]]
        invalid=sum(1 for i in a if not a[i] or (i-1 in a and a[i]<=a[i-1]))
        gaps=last-first+1-len(a)+end[k]-last;d.sort()
        ok=(isolated and (not resets or set(resets)==generations) and first==1 and
            not(invalid or gaps or conflict or len(generations)!=1) and len(d)>0)
        check=None
        if summary:
            s=summary[-1]
            keys=('pp_n','pp_us','pp_max_us','pp_gaps') if k else ('submit_n','sum_us','max_us','gaps250')
            check=(all(s.get(a)==b for a,b in zip(keys,[len(d),sum(d),max(d,default=0),sum(x>250000 for x in d)]))
                   and (not k or (s.get('pp_seen')==len(a) and s.get('lost')==0)) and s.get('invalid')==0)
            ok=ok and check
        return dict(agrees_with_total=check,first_seq=first,last_seq=last,missing=gaps,invalid=invalid,observations=len(a),intervals=len(d),
            above250ms=sum(x>250000 for x in d) if ok else None,above12500us=sum(x>12500 for x in d) if ok else None,longest_us=max(d,default=None) if ok else None,
            p50_p95_p99_us=([d[math.ceil(q*len(d))-1] for q in (.5,.95,.99)] if ok else None),
            complete_interval_block=ok)
    head=re.findall(r'^\[k70-origin\] gen=(\d+) submit=(\d+) pp=(\d+)',blob,re.M)
    outstanding=int(head[0][1])-int(head[0][2]) if isolated and len(head)==1 else None
    return dict(initial_counter_difference=outstanding,reset_isolated=isolated,reset_markers=resets,origin_markers=origins,generations=sorted(generations),conflicts=conflict,dumps=windows,submit=analyze(0),pp_observed=analyze(1),
        human_action=None,input_delay=None,visible_frame_rate=None)
if __name__=='__main__':print(json.dumps(trace(Path(sys.argv[1]).read_bytes().decode(errors='replace')),indent=2))
