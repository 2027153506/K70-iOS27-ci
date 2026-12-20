import unittest,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'tools'))
from k70_evidence import parse,jobs
def legacy(tag):return parse((ROOT/'reports'/f'full-{tag}-xnu-dmesg.log').read_bytes().decode('utf8','replace'),tag)
def pair():
    return ''.join(f'[k70-cam-id] pair={i} addr7=0x2f reg={j} rc=0 byte={v}\n' for i in range(2) for j,v in enumerate(['0x82','0x33']))+'[k70-cam-pmic] mode=id_only addr7=0x2f init=1 pairs=2 match=1 ldo_writes=0 cleanup=1\n'
class Replay(unittest.TestCase):
    def test_apps(self):
        self.assertTrue(legacy('bench-d2-base-r1')['bench_complete'])
        r=legacy('fix-d2-opt-r3');self.assertEqual((r['bench_steps'],r['bench_launched'],r['bench_complete']),(10,9,False))
        self.assertFalse(r['apfs']['closed']);self.assertIn(4543,r['ui_fault_lines'])
    def test_panic(self):
        self.assertEqual(legacy('fix-d4-r2')['panic_line'],8371)
        self.assertEqual(legacy('fix-d4-r3')['apfs']['dirty'],393)
        self.assertEqual(legacy('fix-d3-r1')['apfs']['dirty'],406)
        self.assertTrue(legacy('cand-final-reg-r1')['apfs']['closed'])
    def test_job(self):
        self.assertEqual(jobs('disable-jobs=a,com.apple.cameracaptured,z more=1'),{'a','z','com.apple.cameracaptured'})
        self.assertIsNone(parse('boot-args = disable-jobs=a,com.apple.cameracaptured')['cam_daemon_live'])
        self.assertTrue(parse('FXPROC name=cameracaptured pid=35 running=1')['cam_daemon_live'])
        self.assertFalse(parse('sheng-exit: backboardd[33] status 0xb')['backboardd_live'])
    def test_store(self):
        r=legacy('fix-d5-r1');self.assertFalse(r['store_24s']);self.assertEqual(r['store_lookup'],[[5635,0,'NSURLErrorDomain:-1003']])
        q=legacy('cand-final-reg-r1');self.assertEqual([v[1] for v in q['net']['FXNET_STORE']],[0,200])
        self.assertEqual(q['store_lookup'],[])
        t='FXSTORE_LAUNCH ok=1 pid=77\n'+''.join(f'FXSTORE_ALIVE sec={i} pid=77 cur=77\n' for i in range(4,25,4))+'FXSTORE_SUMMARY launched=1 survived_24s=1 pid=77'
        self.assertTrue(parse(t)['store_24s']);self.assertFalse(parse(t.replace('cur=77','cur=76'))['store_24s'])
    def test_run(self):
        for t in ['run=a\nrun=b','boot-args = k=1\nboot-args = k=1','[k70-rpc] run=z op=attach']:
            with self.assertRaises(ValueError):parse(t,'a')
    def test_dual_boot(self):
        with self.assertRaises(ValueError):parse('Darwin Kernel Version A\nDarwin Kernel Version B')
    def test_network_batch(self):
        begin='FXNET_PHASE attempt=1 en0_ipv4=1 mono_ms=101 utc=100\n'
        replies=''.join('FXNET_'+k+' status=200 bytes=70 err=none:0 attempt=1 same=1 body_ok=1 ms=23 utc=101\n'
                        for k in ('HTTP','HTTPS','STORE'))
        def complete(s):return parse(s)['network_complete_attempts']
        all_ok=begin+replies
        self.assertEqual(complete(all_ok),[1])
        for bad in (replies, replies+begin,all_ok+begin,all_ok+replies,
                    all_ok.replace('same=1','same=0',1), all_ok.replace('bytes=70','bytes=0',1),
                    all_ok.replace('body_ok=1','body_ok=1 same=0',1),all_ok.replace('STORE','HTTP'),
                    all_ok.replace('err=none:0','err=deadline'),all_ok.replace('ms=23 utc=101','ms=23'),
                    all_ok.replace('attempt=1','attempt=1 attempt=2',1),
                    all_ok.replace('attempt=1','attempt=2',2)):
            self.assertEqual(complete(bad),[])
        self.assertEqual(complete(all_ok.replace('same=1','same=0')+all_ok.replace('attempt=1','attempt=2')),[2])
    def test_window(self):
        from k70_window import trace
        sample='[k70-time] kind=0 end=4 count=4 gen=1\n[k70-ts] k=0 first=1 us=1,8400,17000,301000,0,0,0,0'
        self.assertEqual(trace(sample)['submit']['above250ms'],1)
        self.assertIsNone(trace(sample.replace('17000','0'))['submit']['p50_p95_p99_us'])
        self.assertIsNone(trace(sample)['pp_observed'])
        legacy='[k70-m2fps] reset gen=1 (flips_cum=3 fence_cum=2)\n'
        self.assertFalse(trace(legacy+sample)['reset_isolated'])
        self.assertIsNone(trace(legacy+sample)['submit']['longest_us'])
        marker='[k70-origin] gen=1 submit=3 pp=2\n'
        self.assertTrue(trace(marker+legacy+sample)['submit']['complete_interval_block'])
        self.assertFalse(trace(marker+legacy+sample.replace('gen=1','gen=2'))['submit']['complete_interval_block'])
        self.assertFalse(trace(marker+legacy+sample.replace('first=1','first=2'))['submit']['complete_interval_block'])
        tail='\n[k70-window] gen=1 submit_n=3 sum_us=300999 max_us=284000 gaps250=1 invalid=0 pp_seen=0 pp_n=0 pp_us=0 pp_max_us=0 pp_gaps=0 lost=0'
        self.assertTrue(trace(sample+tail)['submit']['agrees_with_total'])
        self.assertFalse(trace(sample+tail.replace('submit_n=3','submit_n=4'))['submit']['complete_interval_block'])
        self.assertIsNone(trace(sample+tail.replace('gaps250=1','gaps250=0'))['submit']['longest_us'])
    def test_cam(self):
        self.assertFalse(parse('ch1(0x35 id=0x2113)')['cam_pmic_wl2868c_ack'])
        self.assertTrue(parse(pair())['cam_id_stable'])
        for a,b in [('0x33','0x32'),('rc=0','rc=1'),('cleanup=1','cleanup=0'),('ldo_writes=0','ldo_writes=1')]:
            self.assertFalse(parse(pair().replace(a,b))['cam_id_stable'])
    def test_slot(self):
        t=pair()+'[k70-cam-slot] slot=2 cci=0 master=1 reset=1 id=0x355 reads=2 rc=0\n[k70-cam-frame] seq=1 ts=7 slot=2 source=sensor test_pattern=0 sof=1 eof=1 done=1 valid_bytes=10131968 stride=4112 faults=0 pixel_min=42 pixel_max=947 cache_sync=1'
        self.assertEqual(parse(t)['cam_frame_count'],1)
        for a,b in [('cci=0','cci=1'),('0x355','0x1234'),('sensor','test'),('faults=0','faults=1'),('done=1','done=0'),('pixel_max=947','pixel_max=42'),('cache_sync=1','cache_sync=0')]:
            self.assertEqual(parse(t.replace(a,b))['cam_frame_count'],0)
    def test_rpc(self):
        a='[k70-rpc] op=attach epoch=2 ctx=0x142 pd=2 sc=0x10000 tx=0 bytes=40\n'
        b='[k70-rpc] op=end epoch=2 ctx=0x142 rx_len=24 flags=0 final=1 ret=0x0'
        self.assertTrue(parse(a+b)['sensor_attach'])
        for old,new in [('flags=0','flags=1'),('0x142','0x42'),('epoch=2','epoch=3'),('ret=0x0','ret=0x80000484'),('final=1','final=0')]:
            self.assertFalse(parse(a+b.replace(old,new))['sensor_attach'])
        self.assertFalse(parse(a+'[k70-ssc] event=down\n'+b)['sensor_attach'])
    def test_ssc(self):
        self.assertFalse(parse('svc=11 0x190 blocked suid_mask=0x20')['sensors_ssc_service_found'])
        a='[k70-ssc] epoch=1 event=bind svc=0x190 node=5 port=4 inst=1\n[k70-ssc] epoch=1 event=suid slot=0 candidates=1\n[k70-ssc] epoch=1 event=config slot=0 txn=7 ok=1 result=0 code=0\n'
        b='[k70-ssc] epoch=1 event=sample slot=0 valid=1 dsp_ts=7 dims=3 value=1,2,3\n'
        self.assertEqual(parse(a+b+b)['sensor_samples'],1)
        self.assertEqual(parse(a+b+b)['sensor_consumed'],0)
        self.assertEqual(parse(a+b+'[k70-ssc] epoch=1 event=consume slot=0 dsp_ts=7 accepted=1')['sensor_claimed_consumption'],1)
        self.assertFalse(parse(a+b)['sensors_live_samples'])
        self.assertFalse(parse(a+b+'[k70-ssc] epoch=1 event=consume slot=0 dsp_ts=7 accepted=1')['sensor_consumed'])
        for old,new in [('epoch=1 event=sample','epoch=3 event=sample'),('slot=0','slot=5'),('ok=1','ok=0'),('1,2,3','NaN,0,0')]:
            self.assertFalse(parse((a+b).replace(old,new))['sensors_live_samples'])
    def test_physical_source(self):
        t=("[k70-ssc] epoch=3 event=bind svc=0x190 node=5 port=9 inst=1\n"
           "[k70-ssc] epoch=3 event=suid slot=1 candidates=1 physical=1 offers=1\n"
           "[k70-ssc] epoch=3 event=config slot=1 txn=15 ok=1 result=0 code=0 hz_milli=30000 bytes=39\n"
           "[k70-ssc] epoch=3 event=sample slot=1 count=1 valid=1 dsp_ts=37 host_ns=11 dims=3 value=1,2,3\n"
           "[k70-ssc] epoch=3 event=consume slot=1 dsp_ts=37 accepted=1 consumer=CoreMotion matched=1\n")
        self.assertEqual(parse(t)['sensor_consumed'],2)
        for key in ('physical=1','offers=1','hz_milli=30000','bytes=39','count=1','host_ns=11','matched=1','consumer=CoreMotion'):
            self.assertFalse(parse(t.replace(key,''))['sensor_consumed'])
        self.assertFalse(parse(t+t.splitlines()[1])['sensor_physical_samples'])
        self.assertFalse(parse(t+t.splitlines()[2].replace('ok=1','ok=0'))['sensor_physical_samples'])
    def test_ambiguous_session(self):
        t='FXSTORE_LAUNCH ok=1 pid=77\n'+''.join(f'FXSTORE_ALIVE sec={i} pid=77 cur=77\n' for i in range(4,25,4))+'FXSTORE_SUMMARY launched=1 survived_24s=1 pid=77\n'
        self.assertFalse(parse(t+t)['store_24s'])
        self.assertFalse(parse(t+t.splitlines()[-1])['store_24s'])
        raw=(ROOT/'reports/full-bench-d2-base-r1-xnu-dmesg.log').read_bytes().decode(errors='replace')
        self.assertFalse(parse(raw+'\nFXBENCH_DEFER session=1')['bench_complete'])
    def test_fp(self):
        t='[k70-fp] power_rc=0 reset=1 edge=1 restore=1 fw_open_rc=0 handle_valid=1 fw_bytes=512 digest=unknown'
        r=parse(t);self.assertTrue(r['fp_fw_readable']);self.assertIsNone(r['fp_tz_fw_verified']);self.assertIsNone(r['fp_match'])
        self.assertFalse(parse(t.replace('fw_open_rc=0','fw_open_rc=-5'))['fp_fw_readable'])
        self.assertFalse(parse(t.replace('edge=1','edge=0'))['fp_reset_edge'])
        self.assertIsNone(parse('fp(st=3 tz_fw=5KiB)')['fp_fw_readable'])
    def test_verification_boundary(self):
        a='[k70-gf-verify] source=modem_b verified=10 expected=10 rc=0 ms=406\n'
        b='[k70-fp] power_rc=0 reset=1 edge=1 restore=1 fw_open_rc=0 handle_valid=1 fw_bytes=15372376 digest=ok'
        self.assertTrue(parse(a+b)['fp_tz_fw_verified'])
        self.assertIsNone(parse(b)['fp_tz_fw_verified'])
        self.assertFalse(parse(a.replace('verified=10','verified=9')+b)['fp_tz_fw_verified'])
        self.assertIsNone(parse(a+b)['fp_match'])
    def test_shared_boot(self):
        from k70_replay import link_sessions
        head=dict(tag='previous',image='A',time='1',running_at_capture=True)
        tail=dict(tag='close',image='A',time='1',continuation_of='previous')
        nxt=dict(tag='new',image='B',time='2',apfs={'mount':408})
        a,b,c=link_sessions([tail.copy(),nxt.copy(),head.copy()])
        self.assertEqual((a['closed_by'],a['next_log'],a['next_mount']),('close','new','flag'))
        self.assertEqual(b['next_log'],'new')
        for fail in (dict(image='B'),dict(time='3'),dict(continuation_of='Z')):
            with self.assertRaises(ValueError):link_sessions([head.copy(),dict(tail,**fail),nxt.copy()])
        with self.assertRaises(ValueError):link_sessions([dict(head,running_at_capture=False),tail.copy()])
    def test_image4(self):
        a=legacy('fix-d4-r2')
        self.assertTrue(a['panic_seen'])
        self.assertIn(8370,a['image4_demand'])
        self.assertIn(8369,a['image4_after_mount'])
        q=legacy('r2-20261216-1149-reg2')
        self.assertEqual(q['image4_early'],[214])
        self.assertFalse(q['image4_demand'] or q['panic_seen'])
    def test_real_reverse(self):
        path=ROOT/'reports/full-r2-20261216-1149-reg1-xnu-dmesg.log'
        s=path.read_bytes().decode(errors='replace')
        r=parse(s)
        self.assertTrue(r['listener_registered'])
        self.assertGreaterEqual(r['reverse_count'],24)
        self.assertEqual(r['reverse_errors'][0][1:],[3,0x13050100,20])
        self.assertFalse(r['sensor_samples'])
        self.assertFalse(parse(s.replace('ctx=0x100000142','ctx=0x100000143'))['listener_registered'])
        self.assertFalse(parse(s.replace('handle_valid=1','handle_valid=0'))['listener_open'])
        self.assertIsNone(parse(s.replace('init2=0','init2=-1'))['listener_registered'])
if __name__=='__main__':unittest.main(verbosity=2)
