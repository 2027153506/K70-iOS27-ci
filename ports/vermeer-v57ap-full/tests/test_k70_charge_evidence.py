from pathlib import Path
import sys,re,unittest
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'tools'))
from k70_charge_evidence import sessions
class Log(unittest.TestCase):
    def setUp(self):
        self.data=(ROOT/'reports/r2-20261216-1149/intake1.log').read_bytes()
    def test_clean(self):
        p=sessions(self.data)[0]['parts']
        self.assertEqual([(a['exported'],a['complete']) for a in p],[(94,True),(3,True)])
        self.assertIsNone(p[0]['windows'][0]['mean_usb_w'])
        self.assertEqual(p[0]['wall_flag'],0)
    def test_truncation(self):
        self.assertFalse(sessions(self.data.split(b'[k70-chglog] end')[0])[0]['parts'][0]['complete'])
        self.assertFalse(sessions(self.data.replace(b'#11 t=',b'#10 t='))[0]['parts'][0]['complete'])
        self.assertFalse(sessions(self.data.replace(b'n=94/94',b'n=94/95'))[0]['parts'][0]['complete'])
    def test_validity(self):
        bad=re.sub(rb'valid=0x[0-9a-f]+',b'valid=0x0',self.data)
        self.assertIsNone(sessions(bad)[0]['parts'][0]['peak_input_w'])
        stale=re.sub(rb'observed=\d+',b'observed=1',self.data)
        self.assertEqual(sessions(stale)[0]['parts'][0]['observed_cycles'],0)
    def test_no_bridge(self):
        segment=lambda d:sessions(d)[0]['parts'][0]
        original=segment(self.data)
        self.assertEqual(original['auth_flag'],0)
        # Real #10 -> #11 -> #12 samples are 16 and 15 ms apart.
        at=self.data.index(b'#11 t=')
        end=self.data.index(b'\n',at)
        bad=self.data[:at]+re.sub(rb'valid=0x[0-9a-f]+',b'valid=0x0',self.data[at:end])+self.data[end:]
        self.assertEqual(original['windows'][0]['covered_ms']-segment(bad)['windows'][0]['covered_ms'],31)
        self.assertFalse(segment(self.data.replace(b'cycle=11 ',b'cycle=9 ',1))['complete'])
if __name__=='__main__':unittest.main(verbosity=2)
