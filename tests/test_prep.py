from pathlib import Path
import hashlib,sys,tempfile,unittest,json,subprocess,struct,os
from unittest.mock import patch
from contextlib import ExitStack
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import bridge,pi_probe as probe,board,validate,transport,wireless
from contextlib import nullcontext
import plistlib
def sha(s):return hashlib.sha256(s.encode()).hexdigest()
class Port(unittest.TestCase):
    serial='DEMO_70'
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        for f in ['adb','fastboot']:(self.root/f).touch()
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(transport,'invoke',side_effect=self.cmd))
        self.stack.enter_context(patch.object(transport,'wireless',side_effect=self.network))
        self.local=self.stack.enter_context(patch.object(transport,'mac_adb',side_effect=self.local_adb))
        self.records=[]
        self.failure=None
        self.identity=self.serial
        self.remote='127.0.0.1:39287'
        self.stack.enter_context(patch.object(bridge,'REPORT',self.root/'reports'))
        self.stack.enter_context(patch.object(bridge,'PRIVATE',self.root/'private'))
        self.state='device'
        self.model='vermeer'
        self.fast=False
        self.commands=[]
        self.fdt=False
        self.present()
    def present(self,name=1,sn=serial,vendor='2717'):
        self.records=[d for d in self.records if d['IORegistryEntryID']!=name]
        self.records.append({'IORegistryEntryID':name,'USB Serial Number':sn,'idVendor':int(vendor,16),
                             'IORegistryEntryChildren':[{'bInterfaceClass':255,'bInterfaceSubClass':66,'bInterfaceProtocol':1}]})
    def network(self,s):
        self.assertEqual(s,self.serial)
        if self.failure: raise wireless.RouteError(self.failure)
        return nullcontext((lambda args,t=12:self.cmd(['pi-wifi',*args],t),self.remote))
    def local_adb(self,phone):
        if self.state!='device': raise wireless.RouteError('USB_UNAUTHORIZED')
        return nullcontext((lambda args,t=12:self.cmd(['mac-adb',*args],t),self.serial))
    def cmd(self,args,timeout=9):
        name=Path(args[0]).name
        if name=='ioreg':
            if self.fast: self.records[0]['IORegistryEntryChildren'][0]['bInterfaceProtocol']=3
            return (0,plistlib.dumps(self.records),b'')
        a=args[1:]
        self.commands.append((name,a))
        def ok(t):return (0,t.encode(),b'')
        self.assertEqual(a[:2],['-s',self.remote if name=='pi-wifi' else self.serial])
        if name=='fastboot':
            self.assertEqual(a[2],'getvar')
            self.assertIn(a[3],probe.GETVARS)
            values={'product':self.model,'unlocked':'yes','partition-size:boot_a':'0xc000000'}
            if a[3] in values:return (0,b'',(a[3]+': '+values[a[3]]+'\nFinished.').encode())
            return (1,b'',b'missing')
        if a[2]=='exec-out':
            self.assertEqual(a[3:],['head','-c','4194304','/sys/firmware/fdt'])
            if self.fdt:return 0,(validate.ROOT/'src/UniXNU-vermeer/firmware/dtb/vermeer.dtb').read_bytes(),b''
            return 1,b'',b'not readable'
        self.assertEqual(a[2],'shell')
        if a[-1].endswith('ro.serialno'):return ok(self.model+'\n23113RKC6C\n'+self.identity)
        if a[-1].startswith('getprop'):
            return ok('\n'.join([self.model,'23113RKC6C','SM8550','DEMO_OS','16','0','unlocked','orange','_b','','ufs','kalama','arm64-v8a']))
        self.assertEqual(a[-1],probe.PROBE)
        return ok('MemTotal: 15557256 kB\nAdreno740v2\n3: goodix_ts\nPART boot_a sde14 393216\nPART userdata sda29 \nK70_PROBE_DONE')
    def check(self):return transport.route(sha(self.serial))
    def test_serial_digest(self):
        self.assertFalse(probe.matches('WRONG',sha(self.serial)))
        self.assertTrue(probe.matches(self.serial,sha(self.serial)))
        self.assertEqual(len(bridge.target()),64)
    def test_other_phone_ignored(self):
        self.present(sn='OTHER')
        self.assertEqual(self.check()['state'],'WAIT_MAC_USB')
        self.assertFalse(any('-s' in a for _,a in self.commands))
    def test_wifi_priority(self):
        d=self.check()
        self.assertEqual((d['state'],d['route']),('ANDROID_READ','PI4B_WIFI'))
        self.assertTrue(all(name=='pi-wifi' for name,args in self.commands))
        self.local.assert_not_called()
    def test_failover_after_unreachable(self):
        for failure in sorted(transport.FALLBACK):
            self.failure=failure
            d=self.check()
            self.assertEqual(d['state'],'ANDROID_READ')
            self.assertEqual(d['route'],'MAC_USB_ADB')
            self.assertEqual(d['wireless_failure'],failure)
        self.assertTrue(all(name=='mac-adb' for name,args in self.commands))
    def test_ambiguous_or_untrusted_no_fallback(self):
        for failure in ('PI_KEY_CHANGED','PI_LOGIN_REQUIRED','WIFI_UNAUTHORIZED','MULTIPLE_TARGETS','WRONG_HOST','PI_TOOL_ERROR'):
            self.failure=failure
            self.assertEqual(self.check()['state'],failure)
        self.local.assert_not_called()
    def test_wrong_wireless_serial(self):
        self.identity='OTHER'
        self.assertEqual(self.check()['state'],'PRODUCT_MISMATCH')
        self.assertEqual(len(self.commands),1)
        self.local.assert_not_called()
    def test_changed_usb_before_fallback(self):
        self.failure='PI_OFFLINE'
        with patch.object(transport,'current',side_effect=[transport.Phone(self.serial,1,'adb'),None]):
            self.assertEqual(self.check()['state'],'USB_CHANGED')
        self.local.assert_not_called()
    def test_no_local_if_charging_only(self):
        self.failure='WIFI_NOT_FOUND'
        self.records[0]['IORegistryEntryChildren']=[]
        self.assertEqual(self.check()['state'],'USB_NO_ADB_INTERFACE')
        self.local.assert_not_called()
    def test_wifi_even_if_usb_interface_disabled(self):
        self.records[0]['IORegistryEntryChildren']=[]
        self.assertEqual(self.check()['state'],'ANDROID_READ')
        self.local.assert_not_called()
    def test_lost_usb_discards_capture(self):
        phone=transport.Phone(self.serial,1,'adb')
        with patch.object(transport,'current',side_effect=[phone,phone,None]):
            result=self.check()
        self.assertEqual(result['state'],'USB_CHANGED')
        self.assertNotIn('readback',result)
    def test_unauthorized(self):
        self.failure='WIFI_CONNECT_FAILED'
        self.state='unauthorized'
        self.assertEqual(self.check()['state'],'USB_UNAUTHORIZED')
        self.assertFalse(any('-s' in a for _,a in self.commands))
    def test_mismatched_model(self):
        self.model='rothko'
        self.assertEqual(self.check()['state'],'PRODUCT_MISMATCH')
    def test_untrusted_vendor(self):
        self.present(vendor='ffff')
        self.assertEqual(self.check()['state'],'WAIT_MAC_USB')
    def test_duplicate_identity(self):
        self.present(2)
        self.assertEqual(self.check()['state'],'MULTIPLE_TARGETS')
    def test_android_capture(self):
        d=self.check()
        self.assertEqual(d['state'],'ANDROID_READ')
        self.assertNotIn(self.serial,json.dumps(d))
        bridge.capture(d)
        b=json.loads((bridge.REPORT/'android-board.json').read_text())
        self.assertEqual(b['observed_bytes']['boot_a'],192*2**20)
        self.assertIsNone(b['observed_bytes']['userdata'])
        self.assertFalse(b['allow_boot'] or b['allow_flash'])
        self.assertIsNone(json.loads((bridge.REPORT/'android-compare.json').read_text())['handset'])
    def test_link_speed_belongs_to_matched_phone(self):
        self.records[0]['UsbLinkSpeed']=480000000
        self.present(2,sn='OTHER')
        self.records[1]['UsbLinkSpeed']=10000000000
        d=self.check()
        self.assertEqual(d['usb_link_bps'],480000000)
        bridge.capture(d)
        text=(bridge.REPORT/'android-usb.md').read_text()
        self.assertIn('480 Mbps',text)
        self.assertNotIn('10000 Mbps',text)
        self.assertNotIn(self.serial,text)
    def test_fastboot_getvars_only(self):
        self.fast=True
        d=self.check()
        self.assertEqual(d['state'],'FASTBOOT_READ')
        self.assertEqual(d['route'],'MAC_USB_FASTBOOT')
        self.local.assert_not_called()
        self.assertTrue(all(cmd=='fastboot' for cmd,_ in self.commands))
        bridge.capture(d)
        self.assertEqual(bridge.summary(d)['observed_bytes']['boot_a'],192*2**20)
        self.assertFalse(any('shell' in args for name,args in self.commands))
    def test_fastboot_mismatch(self):
        self.fast=True
        self.model='fuxi'
        self.assertEqual(self.check()['state'],'PRODUCT_MISMATCH')
        self.assertEqual(len([1 for _,a in self.commands if 'getvar' in a]),1)
    def test_fdt_is_private(self):
        self.fdt=True
        bridge.capture(self.check())
        self.assertEqual((bridge.PRIVATE/'android/live.dtb').stat().st_mode&0o777,0o600)
        self.assertFalse(any(p.suffix=='.dtb' for p in bridge.REPORT.iterdir()))
        self.assertEqual(json.loads((bridge.REPORT/'android-compare.json').read_text())['changed_from_reference'],[])
    def test_fdt_invalid(self):
        f=self.root/'invalid.dtb'
        f.write_bytes(b'wrong')
        with self.assertRaises(ValueError):board.board(f)
    def test_sealed_trial_preserves_original_snapshots(self):
        bridge.save(bridge.REPORT/'vermeer-boot-trial.json',{'command_accepted':True})
        self.fdt=True
        for fast,key in [(False,'android'),(True,'fastboot')]:
            self.fast=fast
            old=[bridge.PRIVATE/key/'readback.json',bridge.REPORT/(key+'-board.json')]
            if not fast:old.append(bridge.PRIVATE/key/'live.dtb')
            for path in old:bridge.atomic(path,b'original')
            bridge.capture(self.check())
            for path in old:self.assertEqual(path.read_bytes(),b'original')
            self.assertTrue((bridge.REPORT/(key+'-latest-board.json')).exists())
            self.assertTrue((bridge.PRIVATE/(key+'-latest')/'readback.json').exists())
        self.assertTrue((bridge.PRIVATE/'android-latest/live.dtb').exists())
        self.assertIn('Fastboot 模式不读取',(bridge.REPORT/'fastboot-latest-usb.md').read_text())
    def test_first_complete_return_is_preserved(self):
        name='vermeer-return'
        self.assertEqual(bridge.capture_name(name,after_return=True),name)
        bridge.save(bridge.REPORT/'vermeer-boot-trial.json',{'command_accepted':True})
        self.assertEqual(bridge.capture_name('boot-snapshot'),'boot-snapshot-latest')
        self.assertEqual(bridge.capture_name(name,after_return=True),name)
        for state in ('ANDROID_RETURNED','ANDROID_RETURN_VERIFIED'):
            bridge.save(bridge.REPORT/(name+'.json'),{'state':state})
            expected=name+'-latest' if state=='ANDROID_RETURN_VERIFIED' else name
            self.assertEqual(bridge.capture_name(name,after_return=True),expected)
    def test_apple_profiles_separate(self):
        b=board.compare()
        self.assertEqual(b['target']['product'],'iPhone18,3')
        self.assertEqual(b['upstream']['product'],'iPad17,3')
        self.assertNotEqual(b['stock_reference']['gmu'][0],b['xnu_reference']['gmu'][1])
        self.assertEqual(b['stock_reference']['se4spi'],'ok')
        self.assertEqual(b['stock_reference']['se4i2c'],'disabled')
    def test_images(self):
        v=validate.validate()
        self.assertEqual(v['image']['ramdisk'],0)
        self.assertEqual(len(v['efi']),6)
        self.assertEqual(len(v['verified_phone_members']),4)
    def test_local_tools_blocked(self):
        for name in ['adb','fastboot']:
            self.assertEqual(subprocess.run([validate.ROOT/'bin/host',name,'version'],capture_output=True).returncode,77)
    def test_no_phone_writes(self):
        for tok in ('reboot','erase','flashing','oem unlock','dd if=','settings put','fastboot boot','su -c','adb push'):
            self.assertNotIn(tok,"".join(Path(m.__file__).read_text() for m in (probe,transport,wireless)))
    def test_deb_integrity(self):
        cache=validate.ROOT/'cache/pi'
        pins=json.loads((cache/'packages.json').read_text())
        self.assertEqual(len(pins),12)
        for n,d in pins.items():self.assertEqual(hashlib.sha256((cache/(n+'.deb')).read_bytes()).hexdigest(),d['SHA256'])
if __name__=='__main__':unittest.main()
