"""Calibrate only from a matched, clean boot and an independent system time check."""
from datetime import datetime
import json,hashlib,statistics,sys,re
from pathlib import Path
p=Path(sys.argv[1])
def read(s):return p.with_name(p.name+'-'+s).read_bytes()
boot=json.loads(read('boot.json'))
report=json.loads(read('summary.json'))
assert report['protected'] and report['apfs']['closed'] and report['apfs']['mount'] and not report['safety_stop']
assert report['args_seen'] and report['image_sha256']==boot['image_sha256'] and boot['command_accepted']
idx=[json.loads(s) for s in read('time.jsonl').splitlines()]
log=read('xnu-dmesg.log')
assert hashlib.sha256(log).hexdigest()==report['log_sha256']
def stamp(end):
    s=next(s for s,_,n,key in idx if n>=end and key=='rx')
    return int(datetime.fromisoformat(s).timestamp())
pairs=[(int(m[1]),stamp(m.end())) for m in re.finditer(rb'^\[k70-rtc\] read=1 seconds=(\d+) offset=0 sum=\1\r?$',log,re.M)]
assert len(pairs)>=5 and pairs[-1][0]-pairs[0][0]>=90
assert all(i[0]<j[0] for i,j in zip(pairs,pairs[1:]))
delta=[s-t for t,s in pairs]
assert max(delta)-min(delta)<=1
checks=[(int(m[1]),stamp(m.end())) for m in re.finditer(rb'^FXNET_HTTPS status=200 bytes=[1-9]\d* err=none:0 attempt=\d+ same=1 body_ok=1 ms=\d+ utc=(\d{10})\r?$',log,re.M)]
assert len(checks)>=2 and all(abs(u-v)<=2 for u,v in checks)
with Path(sys.argv[2]).open('x') as dest:
    print('// Generated from',p.name,report['log_sha256'],file=dest)
    print('static constexpr unsigned kRtcCounter = %du;'%pairs[-1][0],file=dest)
    print('static constexpr unsigned kRtcOffset = %du;'%int(statistics.median(delta)),file=dest)
print(len(pairs),'PMK8550 reads, delta span',max(delta)-min(delta),'sec,',len(checks),'independent HTTPS clock matches')
