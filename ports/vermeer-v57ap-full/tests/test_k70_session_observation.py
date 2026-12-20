"""Only offline replay. No phone access or synthetic device claims."""
import sys,unittest
from pathlib import Path
root=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(root/'tools'),str(Path(__file__).resolve().parents[1]/'scripts')]
from k70_owner_capture import analyze,lag,snapshots
from check_vermeer_modules import PROFILES,profile
batch='r2-20261216-1149'
def trial(n): return (root/'reports'/('full-'+batch+'-'+n+'-xnu-dmesg.log')).read_bytes()
class Replay(unittest.TestCase):
    def test_irq_defer(self):
        a=analyze(trial('test1'),'idle')
        self.assertIsNone(a['action_confirmed'])
        self.assertEqual(a['hid_reports'],0)
        self.assertEqual(a['irq_to_hid']['n'],0)
        self.assertFalse(a['window']['submit']['complete_interval_block'])
    def test_snapshots(self):
        raw=trial('mot4').decode(errors='replace')
        self.assertGreater(snapshots(raw)['observations'],2)
        self.assertIsNone(snapshots(raw+raw))
    def test_counter_corruption(self):
        raw=trial('test1').decode(errors='replace')
        self.assertIsNone(lag(raw.replace('bins=0,0','bins=1,0'),0))
        self.assertIsNone(lag(raw.replace('consistent=1','consistent=0'),1))
    def test_ota_module_boundaries(self):
        for i,row in enumerate(PROFILES):
            b=(root/'reports'/batch/'ref'/('com.qti.sensormodule.vermeer_'+row[0]+'.bin')).read_bytes()
            self.assertFalse(profile(b,i)['approved'])
            for t,j in ((b[:-1],i),(b,(i+1)%4)):
                with self.assertRaises(ValueError):profile(t,j)
if __name__=='__main__':unittest.main(verbosity=2)
