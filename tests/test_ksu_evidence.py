"""Offline checks only, including failure paths for the dual set of boot evidence."""
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import ksu_check as k


class Evidence(TestCase):
    def test_ksu_image_and_release(self):
        info=k.check_local()
        self.assertEqual(info['original_cpio_entries_preserved'],16)
        self.assertTrue(info['stock_avb_digest_matches_original'])
        self.assertFalse(info['stock_avb_digest_matches_candidate'])
        self.assertEqual(info['config'],'bundled=1')

    def test_current_baseline_keeps_stock(self):
        snapshot=k.load(k.FOLDER/'manifest.json')
        expected=k.baseline(snapshot)
        self.assertEqual([n for n,h in expected.items() if h!=snapshot['images'][n]['sha256']],['init_boot_b'])
        self.assertEqual(expected['init_boot_b'],k.PATCHED)
        self.assertEqual(snapshot['images']['init_boot_b']['sha256'],k.ORIGINAL)
        self.assertEqual(k.check_history()['su_uid'],0)

    def test_ramdisk_wrong_size_and_footer(self):
        source=k.CANDIDATE.read_bytes()
        for data in (source[:-1],source[:-64]+bytes(64),source[:44]+b'a'+source[45:]):
            with self.assertRaises(ValueError):
                k.ramdisk(data)

    def test_reject_unverified_history(self):
        original=k.load
        def bad_report(path):
            data=original(path)
            if Path(path).name==name:
                tamper(data)
            return data
        def change_table(data):data['gpt_matches']['sda']=False
        def change_other(data):data['hashes']['boot_b']='f'*64
        def same_boot(data):data['boot_id_sha256']=original(k.REPORT/'ksu-before.json')['boot_id_sha256']
        def wrong_target(data):data['target']='init_boot_a'
        def no_su(data):data['su_uid']=2000
        def no_auth(data):data['adb_auth_required']=False
        def no_early_su(data):data[:]=[data[-1]]
        with patch.object(k,'load',side_effect=bad_report):
            for kind,tamper in (('after',change_table),('after',change_other),('after',same_boot),
                                ('flash',wrong_target),('acceptance',no_su),('acceptance',no_auth),
                                ('restart',no_early_su)):
                name='ksu-'+kind+'.json'
                with self.subTest(tamper=tamper.__name__),self.assertRaises(ValueError):
                    k.check_history()
