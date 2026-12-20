"""Host-only checks of the K70 transfer, content and one-time trial boundaries."""
from copy import deepcopy
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import migration_stage as stage
import verify_stage as verify
import ram_trial as trial
import migration_guard as guard
import migration_kernel as kernel
import verify_migration as audit


class Transfer(TestCase):
    def test_exact_index(self):
        self.assertEqual(stage.sha(stage.INDEX),stage.INDEX_PIN)
        data=stage.validate_index(stage.load(stage.INDEX))
        self.assertEqual(sum(item['bytes'] for item in data['parts']),stage.SIZE)
        self.assertEqual(len(data['parts']),124)

    def test_index_refuses_missing_part(self):
        data=stage.load(stage.INDEX)
        data['parts'].pop()
        with self.assertRaises(ValueError): stage.validate_index(data)

    def test_index_refuses_misordered_or_truncated_parts(self):
        for key,value in [('name','media-001.bin'),('name','../../init_boot_b'),('bytes',1),('sha256','XYZ')]:
            data=stage.load(stage.INDEX)
            data['parts'][0][key]=value
            with self.subTest(key=key,value=value), self.assertRaises(ValueError): stage.validate_index(data)

    def test_index_refuses_different_volume(self):
        data=stage.load(stage.INDEX)
        data['windows'][0][1]+=4096
        with self.assertRaises(ValueError): stage.validate_index(data)

    def test_no_overwrite_or_untrusted_path(self):
        shell=Mock(return_value='0'*64)
        push=Mock()
        for name in ['.owner','../../x','/dev/block/by-name/boot_b','volume-check-12345678']:
            with self.assertRaises(ValueError): stage.publish(shell,push,'',name,b'abc',stage.digest(b'abc'))
        shell.assert_not_called()
        with self.assertRaises(ValueError):
            stage.publish(shell,push,'','index.json',b'abc',stage.digest(b'abc'))
        push.assert_not_called()

    def test_resumable_matching_part(self):
        pin=stage.digest(b'abc')
        push=Mock()
        self.assertFalse(stage.publish(Mock(return_value=pin),push,'','media-000.bin',b'abc',pin))
        push.assert_not_called()

    def test_aggregate_and_apple_digests(self):
        data=stage.load(verify.HOST)
        self.assertEqual(verify.validate_result(data,'darwin'),4028928)
        with self.assertRaises(ValueError):verify.validate_result(data,'linux')
        for label in ['OS','SystemOS']:
            for field,value in [('verified_root_signature',False),('table_sha256',''),('sha384',''),
                                 ('sha256',''),('volume_uuid',''),('blocks',0),('signed_header_sha256','')]:
                bad=deepcopy(data)
                bad['volumes'][label][field]=value
                with self.subTest(label=label,field=field), self.assertRaises(ValueError):
                    verify.validate_result(bad,'darwin')


class Trial(TestCase):
    def test_second_return_for_known_phone(self):
        proof=audit.trial('45-',guard.check_long_return())
        self.assertEqual(proof['unchanged_partition_hashes'],14)
        self.assertEqual(proof['guest_execution'],'unconfirmed')
        self.assertIs(proof['marker_seen'],False)
        self.assertTrue(guard.get('45-display')['menu_matches_payload'])
        self.assertLess(proof['estimated_to_android_kernel_seconds'],45)

    def test_second_boot_not_a_replay(self):
        valid=guard.get
        def substitute(name):
            return valid('boot' if name=='45-boot' else name)
        with patch.object(guard,'get',side_effect=substitute),self.assertRaises(ValueError):
            guard.check_long_return()

    def test_no_markers_in_menu(self):
        for ident in (b'K70-C12',b'K70-T45',b'XNU CONSOLE REACHED'):
            self.assertNotIn(ident,trial.CONFIG_DATA)
            self.assertNotIn(ident,trial.MENU.read_bytes())

    def test_stage_instrumentation_is_offline(self):
        diag=guard.get('display-build')
        self.assertTrue(diag['host_only'])
        self.assertFalse(diag['device_transfer'] or diag['allow_flash'] or diag['hardware_verified'])
        self.assertEqual(diag['ramdisk_sha256'],guard.get('45-ram-check')['fat_sha256'])
        self.assertNotIn(diag['sha256'],{guard.get(tag+'boot')['sha256'] for tag in ('','45-')})
        self.assertEqual(len(diag['stages']),9)
        self.assertEqual(len(diag['host_test']['simulated_frames']),3)
        self.assertEqual(len([line for line in diag['host_test']['output'] if line.startswith('FAILURE HANDLED ')]),12)

    def test_loader_stops_before_real_entry(self):
        replay=guard.get('menu-dispatch')
        self.assertEqual(replay['image_sha256'],guard.get('45-boot')['sha256'])
        self.assertEqual(replay['resolved_kernel'],trial.MACHO)
        self.assertEqual(replay['timeout_seconds'],4)
        self.assertEqual(replay['menu_default'],'xnu')
        self.assertTrue(replay['simulated_efi'])
        self.assertFalse(replay['actual_hardware_handoff_verified'] or replay['guest_executed'])

    def test_complete_record_does_not_assert_boot(self):
        record=guard.get('acceptance')
        self.assertEqual(record['verified_device_scans'],3)
        self.assertFalse(record['installed_ios'] or record['booted_ios_userspace'] or record['xnu_console_observed'])
        self.assertEqual(record['timing_comparison']['expected_checkpoint_delay_difference_seconds'],33)
        self.assertFalse(record['timing_comparison']['timing_alone_confirms_xnu'])

    def test_variant_isolation(self):
        first,second=kernel.profile(12),kernel.profile(45)
        self.assertNotEqual(first.area,second.area)
        self.assertNotEqual(first.evidence,second.evidence)
        self.assertNotEqual(first.tag,second.tag)
        src=kernel.probe_source(second)
        self.assertEqual(src.replace(b'K70-T45',b'K70-C12').replace(b'hz*45',b'hz*12')
                         .replace(b'RESET IN 45s',b'RESET IN 12s'),kernel.probe_source(first))
        with self.assertRaises(ValueError):kernel.profile(25)

    def test_timer_multiplier(self):
        words=[0,0xd53be009]+[0]*13+[0x528005ab,0x9b0b7d29,0xeb09015f,0x54fffee2,0xd503203f,
                   0xd5033fdf,0xd53be04a,0xcb08014a,0xeb09015f,0x54ffff63,0x17fffff0]
        self.assertTrue(trial.check_long_multiplier(words))
        for at in (1,15,16,21,24):
            bad=words.copy()
            bad[at]^=1
            self.assertFalse(trial.check_long_multiplier(bad))

    def test_original_trial_records(self):
        state=guard.check_return()
        proof=audit.trial('',state)
        self.assertEqual(proof['unchanged_partition_hashes'],14)
        self.assertEqual(proof['guest_execution'],'unconfirmed')
        self.assertIsNone(proof['marker_seen'])

    def test_fastboot_success_not_console_evidence(self):
        def invalid(name):
            value=guard.get(name)
            if name=='display':value.update(xnu_marker_seen=True,guest_execution='console_seen')
            return value
        with patch.object(audit,'get',side_effect=invalid),self.assertRaises(ValueError):
            audit.trial('',{})

    def test_unconfirmed_is_not_early_kernel_success(self):
        def invalid(name):
            value=guard.get(name)
            if name=='display':value['guest_execution']='console_seen'
            return value
        with patch.object(audit,'get',side_effect=invalid),self.assertRaises(ValueError):audit.trial('',{})

    def test_content_and_file_reader(self):
        self.assertEqual(audit.check_storage()['bytes'],stage.SIZE)
        stats=audit.check_seeks()
        self.assertEqual(stats['negative_cases'],16)
        self.assertEqual(stats['build'],'24A446')
        self.assertFalse(stats['launchd_executed'])

    def test_reject_different_phone_content(self):
        def damaged(name):
            value=guard.get(name)
            if name=='seek-linux':value['volumes']['OS']['apfs']['inspected_files']['launchd_sha256']='0'*64
            return value
        with patch.object(audit,'get',side_effect=damaged),self.assertRaises(ValueError):audit.check_seeks()

    def test_fresh_entropy_vs_modified_adt(self):
        x,y=trial.assemble_adt(),trial.assemble_adt()
        self.assertNotEqual(x,y)
        self.assertEqual(trial.replay_adt(x,y,stage.digest(y)),y)
        with self.assertRaises(ValueError): trial.replay_adt(x,y,stage.digest(x))
        bad=y.replace(b'V57AP',b'V56AP',1)
        with self.assertRaises(ValueError): trial.replay_adt(x,bad,stage.digest(bad))

    def test_fastboot_geometry(self):
        ref=stage.load(stage.REPORT/'ksu-transition.json')['getvar']
        guard.check_fastboot(ref,102526976)
        for key in ['current-slot','slot-successful:b','unlocked','is-userspace','secure','product',
                    'slot-unbootable:b','partition-size:boot_b','battery-soc-ok','partition-size:userdata']:
            modified=dict(ref)
            del modified[key]
            with self.subTest(key=key), self.assertRaises(ValueError):guard.check_fastboot(modified,102526976)
        with self.assertRaises(ValueError):guard.check_fastboot(ref,1<<30)

    def test_boot_partition_baseline(self):
        ref=guard.get('before')
        guard.check_phone(ref)
        for key in ['boot_b','init_boot_a','init_boot_b','vbmeta_b']:
            modified=deepcopy(ref)
            modified['hashes'][key]='0'*64
            with self.subTest(key=key),self.assertRaises(ValueError):guard.check_phone(modified)

    def test_offline_handset_receipt(self):
        self.assertEqual(guard.check_media('handset')['sha256'],stage.PIN)

    def test_only_expected_menu(self):
        trial.config(trial.CONFIG_DATA)
        for old,new in [(b'-v',b'-v native-ufs-root=1'),(b'-v',b'-v rd=disk0s1'),
                        (b'false',b'true'),(b'kernel.macho',b'other'),(b'reset',b'install'),
                        (b'4\n',b'0\n'),(b'K70 RAM Console Test',b'K70-C12')]:
            with self.subTest(replacement=new),self.assertRaises(ValueError):
                trial.config(trial.CONFIG_DATA.replace(old,new))

    def test_only_bl(self):
        self.assertEqual(trial.branch(0x94000002,0x100),0x108)
        self.assertEqual(trial.branch(0x97ffffff,0x100),0xfc)
        for word in [0x14000001,0xd65f03c0,0xd503201f]:
            with self.assertRaises(ValueError): trial.branch(word,0x100)

    def test_reject_no_initrd_or_mutated_header(self):
        with self.assertRaises(ValueError):trial.wrapper(b'ANDROID!',b'',b'ANDROID!')
        with self.assertRaises(ValueError):trial.wrapper(bytes(4096),b'',b'')
