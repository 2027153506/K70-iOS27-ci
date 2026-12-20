"""Protocol tests only. No result here is attributed to a phone or owner."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts'))
from read_k70_panel import read
a='[k70-panel-start] g=3 opened=1 first=9020 cap=4096'
h='[k70-panel-window] g=3 n=2 other=0 done=2 timeout=0 replace=0 overflow=0 lost=0 absent=0 stray=0 collision=0 first=1 count=2'
b='[k70-panel] g=3 n=1 f=0 wait=2,4 us=10000,9511,11000,12900,13000,13111,20401,20600 rd=ffff0100,101 wr=c80,1'
c='[k70-panel] g=3 n=2 f=0 wait=0,0 us=20556,0,20900,22540,22900,23000,28000,28400 rd=101,11015 wr=c80,1'
def parse(*q):
    return read(('\r\n'.join(q)+'\r\n').encode(),3)
def invalid(*q):
    try:parse(*q)
    except ValueError:return True
    return False
s=parse(a,h,b,c,b,c)
assert s['brackets']==2 and s['periods']==1 and s['complete'] and not s['passed']
assert s['intervals'][0]==dict(seq=2,submit_delta=9889,min_delta=7400,max_delta=7999,te_delta=1)
assert not s['owner_gesture'] and s['input_to_photon'] is None and s['panel_present_fps'] is None
assert parse(a,h,c)['gaps']==[1]
assert not parse(a,h,b,c.replace('23000','10000'))['complete']
assert not parse(a,h,b,c.replace('20556,0','20556,20999'))['complete']
assert not parse(a,h,b,c.replace('f=0','f=8'))['complete']
assert not parse(a,h.replace('collision=0','collision=1'),b,c)['complete']
for raw in ((a,h,b,c,c.replace('23000','23001')),(a,a.replace('9020','9021'),h),
            (a,h,b,c.replace('n=2','n=3')),(a,h.replace('done=2','done=1'),b,c),
            (a,h.replace('count=2','count=3'),b,c),(a,h.replace('overflow=0','overflow=1')),
            (a,h,b,c.replace('wr=c80','wr=1c809')),(a.replace('opened=1','opened=0'),h),
            (a,h.replace('g=3','g=4'),b,c),(a,h,b,c,h.replace('timeout=0','timeout=9'))):
    assert invalid(*raw)
poll='[k70-panel-poll] g=3 polls=10 observed=2 confirmed=1 contradictions=0'
assert parse(a,poll,h,b,c)['monitor']==dict(polls=10,observed=2,confirmed=1,contradictions=0)
assert parse(a,poll,h,b,c,poll)['complete']
assert not parse(a,h.replace('other=0','other=1'),b,c)['complete']
assert not parse(a,h,poll.replace('contradictions=0','contradictions=1'),b,c)['complete']
assert not parse(a,h,b.replace('20600','28100'),c)['complete']
assert invalid(a,h.replace('done=2','done=3'),b,c)
assert invalid(a,h,b,c,poll,poll.replace('polls=10','polls=9'))
assert invalid(a,h,b,c,poll.replace('confirmed=1','confirmed=3'))
assert invalid(a,h,b,c,poll.replace('polls=10','polls=97'))
assert invalid(a,h,b,c,poll.replace('polls=10','polls=1'))
try:
    read(('\r\n'.join((a,h,b,c))+'\r\n').encode(),3,require_poll=True)
    assert False
except ValueError:pass
print('HOST ONLY: panel pages, wrap, missing records, time brackets, polling receipts and contradictory counts')
