"""All inputs are on the host. No test uses a physical USB transport."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
import sys,io,tempfile,struct,json,zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import pi_probe
from boot_snapshot import ALLOWED
import vermeer_map as vm
from vermeer_menu import verify_image,OUT,binary_map
from vermeer_payload import check_config,SPEC,parse_adt,validate_adt,assemble_adt
from root_medium import layout_lib,excluded,parser_check,header,planned_rows
from ipsw_member import resume
from iphone import PROFILE
from verify_storage import audit_fileset
from verify_port import check_device,record
from verify_console import console_switch
from root_options import count_pages,dependency_path,ZERO

class Board(TestCase):
    def test_nonzero_extent_count(self):
        block=bytes(range(32))
        self.assertEqual(count_pages(ZERO*8),(0,0))
        self.assertEqual(count_pages(block*3+ZERO*2+block+ZERO+block*2),(6,3))
        for table in (b'',block[:-1],ZERO+b'x'):
            with self.assertRaises(ValueError):count_pages(table)
    def test_dependency_cycle(self):
        entries={'disk':{'OSBundleLibraries':{'host':True}},'host':{'OSBundleLibraries':{'disk':True,'bus':True}}}
        self.assertEqual(dependency_path(entries,'disk','bus'),['disk','host','bus'])
        self.assertEqual(dependency_path(entries,'host','absent'),[])
    def test_failed_usb_variants_stay_offline(self):
        routes=record('vermeer-root-options')
        self.assertFalse(routes['ram']['fits_sparse_input'] or routes['usb']['usb_activated'])
        self.assertEqual(routes['ram']['nonzero_page_bytes'],15383535616)
        self.assertEqual({n:v['policy_pass'] for n,v in routes['usb']['variants'].items()},
            {'diagnostic':True,'scsi-only':True,'usb-storage-only':False,'usb-lab':False})
        self.assertEqual(routes['usb']['variants']['diagnostic']['sha256'],
                         record('vermeer-payload')['members']['EFI/UniXNU/Payloads/kernel.macho']['sha256'])
    def test_xnu_console_mode_and_calls(self):
        base=0x1000
        screen,switch=0x1400,0x0800
        def call(i,addr):
            return 0x94000000|(((addr-base)//4-i)&0x3ffffff)
        words=[0xd2800000,0x52800081,call(2,screen),call(3,switch),0xd2800000,0x52800061,call(6,screen)]
        body=struct.pack('<7I',*words)
        self.assertEqual(console_switch(body,base,screen,switch),12)
        for i in range(len(words)):
            broken=bytearray(body)
            broken[4*i]^=1
            with self.assertRaises(ValueError):console_switch(broken,base,screen,switch)
    def test_no_user_volumes(self):
        self.assertEqual(len(ALLOWED),14)
        self.assertEqual(sum(ALLOWED.values()),881328128)
        self.assertFalse(set(ALLOWED)&{'userdata','super','metadata','persist','unixnu','modem','efs'})
    def test_null_getvar_is_not_finished(self):
        def run(args,timeout):
            k=args[-1];value=b'vermeer' if k=='product' else b''
            return 0,b'',k.encode()+b': '+value+b'\nFinished. Total time: 0.000s\n'
        self.assertEqual(pi_probe.fastboot(run)['vars'],{'product':'vermeer'})
    def test_boundaries(self):
        self.assertTrue(vm.inside((10,8),(10,8)))
        self.assertFalse(vm.inside((10,9),(10,8)))
        self.assertFalse(vm.overlap((0,4096),(4096,4096)))
        self.assertTrue(vm.overlap((0,4097),(4096,4096)))
    def test_hardware_gaps(self):
        t=vm.nodes(vm.HANDSET/'live.dtb')
        old=vm.conflicts(vm.alloc(vm.descriptors(vm.UPSTREAM/vm.MEM)),vm.reservations(t))
        self.assertEqual([e['bytes'] for e in old],[51<<20])
        self.assertEqual(vm.conflicts(vm.alloc(vm.descriptors(vm.FW/vm.MEM)),vm.reservations(t)),[])
    def test_fdt_privacy(self):
        src=vm.nodes(vm.STOCK/'merged.dtb')
        obj=vm.nodes(vm.FDT)
        self.assertEqual(set(obj),set(src))
        self.assertEqual(set(obj['/chosen'].properties),{'phandle'})
        self.assertNotIn('/hypervisor',obj)
        self.assertEqual([n for n in obj if obj[n].properties!=src[n].properties and n not in ('','/chosen','/memory')],[])
    def test_no_active_device_nodes(self):
        h=vm.nodes(vm.HW)
        enabled=[n.strings('unixnu,adt-name')[0] for n in h.values() if n.enabled() and 'unixnu,adt-name' in n.properties]
        self.assertEqual(enabled,['intc'])
        self.assertFalse(h['/soc/spi@a90000/goodix@0'].enabled())
    def test_trial_return(self):
        trial=check_device()
        self.assertTrue(trial['bootloader_unlocked'] and trial['same_android_gpts'])
        self.assertFalse(trial['ios_device_boot'] or trial['flash'])
    def test_changed_menu_metadata(self):
        data=bytearray(OUT.read_bytes());struct.pack_into('<I',data,16,4096)
        with self.assertRaises(ValueError):verify_image(data,vm.FD.read_bytes(),vm.FDT.read_bytes())
    def test_changed_menu_dtb(self):
        b=OUT.read_bytes()
        with self.assertRaises(ValueError):verify_image(b,vm.FD.read_bytes(),vm.HW.read_bytes())
    def test_wrong_memory_table(self):
        with self.assertRaises(ValueError):binary_map((vm.UPSTREAM/vm.FD.relative_to(vm.FW)).read_bytes())
    def test_nonselectable_xnu(self):
        b=SPEC.read_bytes()
        check_config(b)
        for a,c in [(b'autoload = false',b'autoload = true'),(b'default = "reset"',b'default = "xnu"'),
                    (b'timeout = -1',b'timeout = 0'),(b'action = "shutdown"',b'action = "tools"')]:
            with self.assertRaises(ValueError):check_config(b.replace(a,c))
    def test_adt_bad_count(self):
        with self.assertRaises(ValueError):parse_adt(b'\xff'*8)
    def test_adt_corruption(self):
        adt=assemble_adt()
        for obj in (adt[:-1],adt+b'x',adt.replace(b'iPhone18,3',b'iPhone18,4')):
            with self.assertRaises(ValueError):validate_adt(obj)
    def test_real_storage_defaults_rejected(self):
        self.assertEqual(excluded(layout_lib())['partition_content_reads'],0)
    def test_production_layout_negative_cases(self):
        rows,total=planned_rows()
        self.assertEqual(total,16633561088)
        self.assertEqual(parser_check(layout_lib(),header(rows,total),rows,total)['malformed_rejected'],7)
    def test_wrong_kernel_rejected(self):
        candidate=vm.ROOT/record('iphone-prelink-reviewed')['candidate']
        with self.assertRaises(ValueError):audit_fileset(candidate.read_bytes(),record('vermeer-native'))

class ResumeOffline(TestCase):
    def fixture(self,cache,prefix,expected_crc):
        name='043-69319-711.dmg.aea'
        content=b'local-byte-test'*27
        offset=120
        class Stream:
            size=offset+len(content)
            def tell(self):return offset
            def _request(self,start,end):
                if start<offset+len(prefix):raise AssertionError('resume overwrites existing bytes')
                return content[start-offset:end-offset+1]
        z=SimpleNamespace(getinfo=lambda _:SimpleNamespace(compress_type=zipfile.ZIP_STORED,CRC=expected_crc),
                          open=lambda _:io.BytesIO())
        obj=SimpleNamespace(info=lambda _:(name,len(content),len(content)),cache=cache,
             zip=z,stream=Stream(),identity={'Manifest':{'OS':{'Info':{'HashMethod':'sha2-384'},'Digest':b'x'*48}}})
        path=cache/name
        path.with_suffix('.aea.partial').write_bytes(prefix)
        return obj,content,path
    def test_resume(self):
        import zlib
        with tempfile.TemporaryDirectory() as t:
            content=b'local-byte-test'*27
            src,data,out=self.fixture(Path(t),content[:70],zlib.crc32(content))
            self.assertEqual(resume(src,'OS',1),out)
            self.assertEqual(out.read_bytes(),data)
    def test_resume_invalid_prefix(self):
        import zlib
        with tempfile.TemporaryDirectory() as t:
            src,data,out=self.fixture(Path(t),b'bad',zlib.crc32(b'local-byte-test'*27))
            with self.assertRaises(ValueError):resume(src,'OS',1)
            self.assertFalse(out.exists())
