import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'tools'))
from k70_motion_evidence import analyse
# Only offline negative cases for the parser. No device IO or generated sensor input.
class Tests(unittest.TestCase):
 def setUp(self):
    self.a=b"""[k70-ssc] epoch=3 event=bind svc=0x190 node=5 port=23 inst=0x1
[k70-ssc] epoch=3 event=suid slot=0 candidates=1 physical=1 offers=1
[k70-ssc] epoch=3 event=config slot=0 txn=2 ok=1 result=0 code=0 hz_milli=30000 bytes=39
[k70-ssc] epoch=3 event=sample slot=0 count=1 valid=1 dsp_ts=9 host_ns=34600 dims=3 value=9807,0,0
[k70-motion] submit epoch=3 slot=0 ticks=9 rc=0x0 before=830 after=839 consumer=unconfirmed
FXMOTION slot=0 count=1 hid_time=832 recv_time=920 value=1000,0,0
"""
 def test_exact(self):
    self.assertEqual(analyse(self.a)['sensors'][0]['same_frame'],1)
 def test_mismatch(self):
    for x,y in [(b'ticks=9',b'ticks=10'),(b'rc=0x0',b'rc=0xffffffed'),(b'hid_time=832',b'hid_time=842'),
                (b'recv_time=920',b'recv_time=800'),(b'value=1000',b'value=1001'),(b'FXMOTION slot=0',b'FXMOTION slot=1'),
                (b'epoch=3 event=sample',b'epoch=4 event=sample'),(b'code=0',b'code=3'),(b' before=',b' bad='),
                (b'event=suid',b'event=logical'),(b'dims=3',b'dims=1')]:
        self.assertFalse(analyse(self.a.replace(x,y))['sensors'][0].get('same_frame'),x)
 def test_reader_only(self):
    self.assertFalse(analyse(self.a.split(b'[k70-motion]')[0]+b'FXMOTION_OPEN slot=0 create=1 rc=0x0\n')['sensors'][0]['same_frame'])
 def test_queue(self):
    q=b"FXMOTION_QUEUE slot=0 pass=0 calls=1 runs=1 created=5 released=1 mono_ms=101\n"
    t=b"FXMOTION_QUEUE slot=0 pass=5 calls=3 runs=3 created=5 released=3 mono_ms=9090\n"
    def check(z):return analyse(self.a+z)['sensors'][0]['driver_queue']
    self.assertEqual(check(q+t)['runs_delta'],2)
    self.assertIsNone(check(q+t)['app_received'])
    for z in (q,t+q,q+q,q+t.replace(b'runs=3',b'runs=0'),q+t.replace(b'calls=3',b'calls=-1'),
              q+b'FXMOTION_QUEUE slot=0 pass=1 iface=0\n'+t,q+b'[k70-ssc] epoch=3 event=down\n'+t):
        self.assertIsNone(check(z))
 def test_legacy_limits(self):
    for a,b in [(b' physical=1 offers=1',b''),(b' offers=1',b' offers=0'),(b'hz_milli=30000',b'hz_milli=0'),(b'bytes=39',b'bytes=0')]:
        result=analyse(self.a.replace(a,b))
        self.assertFalse(result['sensors'][0].get('same_frame'))
        self.assertFalse(result['physical_mask'])
 def test_down(self):
    self.assertFalse(analyse(self.a+b'[k70-ssc] epoch=3 event=down\n')['sensors'][0]['rows'])
if __name__=='__main__':unittest.main(verbosity=2)
