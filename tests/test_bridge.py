from contextlib import redirect_stdout
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import io,json,os,sys,tempfile,subprocess
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import bridge, validate, transport, wireless as w, k70_adb


class Control(TestCase):
    def test_wait_without_pi_or_local(self):
        with tempfile.TemporaryDirectory() as d,patch.object(bridge,'REPORT',Path(d)),\
             patch.object(transport,'current',return_value=None),patch.object(transport,'wireless') as wifi,\
             patch.object(transport,'mac_adb') as mac,redirect_stdout(io.StringIO()):
            self.assertEqual(bridge.main(),0)
            s=json.loads((Path(d)/'connection.json').read_text())
            self.assertEqual((s['state'],s['route']),('WAIT_MAC_USB','NONE'))
            wifi.assert_not_called()
            mac.assert_not_called()

    def test_private_detail_excluded(self):
        with tempfile.TemporaryDirectory() as d,patch.object(bridge,'REPORT',Path(d)),\
             patch.object(bridge,'route',return_value=dict(state='PRODUCT_MISMATCH',route='PI4B_WIFI',
                     endpoint='192.168.0.1:5555',serial='DEMO_70')),redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(bridge.main(),2)
            self.assertNotIn('DEMO',buf.getvalue())
            self.assertNotIn('192.168',(Path(d)/'connection.json').read_text())

    def test_kernel_host_only(self):
        b=validate.validate()
        self.assertEqual(b['preflight_only']['patch_count'],78)
        self.assertTrue(b['preflight_only']['effective_config_equal'])
        self.assertFalse(b['image']['device_tested'])
        self.assertEqual(b['preflight_only']['phone'],'iPhone18,3')
        self.assertNotEqual(b['preflight_only']['phone'],'iPad17,3')
        self.assertGreater(b['unlinked_to_apple_cache']['bytes'],10_000_000)

    def test_project_adb_no_overrides(self):
        self.assertTrue(k70_adb.allowed(['shell','getprop','ro.product.device']))
        for args in (['-d','get-state'],['-s','OTHER','get-state'],['shell','getprop','ro.build; id'],['reboot'],['start-server']):
            self.assertFalse(k70_adb.allowed(args))

    def test_legacy_link_and_private_history(self):
        self.assertEqual(bridge.HISTORY.resolve().parent,validate.ROOT/'private')
        self.assertTrue(bridge.HISTORY.is_file())
        self.assertEqual(bridge.HISTORY.stat().st_mode & 0o077,0)
        for file in [validate.ROOT/'src/UniXNU/out/state.json',validate.ROOT/'build/iphone-config/out/state.json']:
            self.assertTrue(Path(json.loads(file.read_text())['device']).resolve().is_relative_to(validate.ROOT))


class Network(TestCase):
    serial='DEMO_70'
    address='192.168.1.100:40327'
    tls='adb-DEMO_70-xAz4._adb-tls-connect._tcp'
    connected='127.0.0.1:40327 device product:vermeer model:23113RKC6C device:vermeer transport_id:34\n'
    mdns='adb-DEMO_70-xAz4 _adb-tls-connect._tcp. 192.168.1.100:40327\n'

    def test_pi_usb_excluded(self):
        for name in ['DEMO_70','adb-OTHER-xyz._adb-tls-connect._tcp','8.8.8.8:5555']:
            self.assertIsNone(w.existing(self.connected.replace('127.0.0.1:40327',name),self.serial))

    def test_already_connected(self):
        with patch.object(w,'trusted_pi') as pi:
            pi.return_value.return_value=(0,self.connected.encode(),b'')
            with w.wireless(self.serial) as (adb,name):
                self.assertEqual(name,'127.0.0.1:40327')
            adb.assert_called_once_with(['devices','-l'])

    def test_multiple_named_targets_stop(self):
        with self.assertRaisesRegex(w.RouteError,'MULTIPLE_TARGETS'):
            w.existing(self.connected+self.connected.replace('40327','40444'),self.serial)

    def test_service_identity(self):
        line=self.tls+' device product:vermeer model:23113RKC6C device:vermeer'
        self.assertEqual(w.existing(line,self.serial),self.tls)
        with self.assertRaisesRegex(w.RouteError,'WIFI_UNAUTHORIZED'):
            w.existing(self.tls+' unauthorized',self.serial)

    def test_mac_discovers_new_port(self):
        srv=['adb-WRONG-xy._adb-tls-connect._tcp IN SRV 0 0 42011 wrong.local.',
             'adb-DEMO_70-abcd._adb-tls-connect._tcp IN SRV 0 0 40327 android.local.']
        add=['12:22 Add 2 3 android.local. 192.168.1.100 120']
        with patch.object(w,'browse',side_effect=[srv,add]) as browse:
            self.assertEqual(w.mac_mdns(self.serial),{self.address})
            self.assertEqual(browse.call_count,2)

    def test_discovery_excludes_pairing_and_other_phones(self):
        for s in [self.mdns.replace('DEMO_70','DEMO_701'),self.mdns.replace('connect','pairing'),
                  self.mdns.replace('192.168.1.100','8.8.8.8'),self.mdns.replace('40327','99999')]:
            self.assertFalse(w.pi_mdns(s,self.serial))

    def test_discover_and_close_only_own_connection(self):
        def ok(s=''):return (0,s.encode(),b'')
        with patch.object(w,'trusted_pi') as pi:
            adb=pi.return_value
            adb.side_effect=[ok(),ok(self.mdns),ok(),ok('connected to 127.0.0.1:40327'),
                             ok(self.connected),ok()]
            with w.wireless(self.serial) as (_,name):
                self.assertEqual(name,'127.0.0.1:40327')
            self.assertEqual([c.args[0] for c in adb.call_args_list],
                         [['devices','-l'],['mdns','services'],['devices','-l'],['connect',self.address],
                          ['devices','-l'],['disconnect',self.address]])

    def test_bad_ssh_key_is_not_offline(self):
        with patch.object(w,'invoke',return_value=(255,b'',b'Host key verification failed')) as invoke:
            with self.assertRaisesRegex(w.RouteError,'PI_KEY_CHANGED'): w.trusted_pi()
            self.assertEqual(invoke.call_count,1)

    def test_both_pi_addresses_checked(self):
        with patch.object(w,'invoke',return_value=(255,b'',b'Operation timed out')) as call:
            with self.assertRaisesRegex(w.RouteError,'PI_OFFLINE'): w.trusted_pi()
            self.assertEqual(call.call_count,2)
            self.assertIn(f'{w.pi_user()}@{w.PI_LOCAL_HOST}',call.call_args.args[0])
            self.assertTrue(all('-oStrictHostKeyChecking=yes' in c.args[0] for c in call.call_args_list))

    def test_ssh_host_and_version(self):
        with patch.object(w,'invoke',side_effect=[(0,b'Linux aarch64\nRaspberry Pi 4 Model B Rev 1.4',b''),
             (0,b'Android Debug Bridge version 1.0.41\nRunning on Linux 6.12 (aarch64)',b'')]) as call:
            self.assertTrue(callable(w.trusted_pi()))
            self.assertEqual(call.call_args.args[0],[str(w.PI_ENTRY),'version'])

    def test_no_discovery_guesses(self):
        with patch.object(w,'trusted_pi') as pi,patch.object(w,'mac_mdns',return_value=set()):
            pi.return_value.return_value=(0,b'',b'')
            with self.assertRaisesRegex(w.RouteError,'WIFI_NOT_FOUND'):
                with w.wireless(self.serial): self.fail()
            self.assertFalse(any('connect' in c.args[0] for c in pi.return_value.call_args_list))


class MacFallback(TestCase):
    def test_isolated_usb_lifecycle_no_server(self):
        from unittest.mock import Mock
        import mac_usb
        device=Mock()
        device.connect.return_value=True
        device._service.return_value=b'\x00\xff\x01'
        phone=transport.Phone('DEMO_70',9,'adb')
        with patch.object(mac_usb,'open_device',return_value=(device,object())), \
             patch('subprocess.Popen') as spawn, patch('socket.create_connection') as network:
            with transport.mac_adb(phone) as (adb,serial):
                self.assertEqual(serial,phone.serial)
                self.assertEqual(adb(['-s',serial,'get-state'])[1],b'device\n')
                self.assertEqual(adb(['-s',serial,'exec-out','head','-c','3','/sys/firmware/fdt'])[1],b'\x00\xff\x01')
                with self.assertRaisesRegex(w.RouteError,'USB_CHANGED'):
                    adb(['-s','OTHER','get-state'])
                with self.assertRaisesRegex(w.RouteError,'USB_COMMAND_UNSUPPORTED'):
                    adb(['-s',serial,'push','test'])
            device.close.assert_called_once()
            device._service.assert_called_once()
            spawn.assert_not_called()
            network.assert_not_called()

    def test_usb_close_if_authorization_denied_or_read_fails(self):
        from unittest.mock import Mock
        import mac_usb
        phone=transport.Phone('DEMO_70',9,'adb')
        device=Mock()
        device.connect.return_value=False
        with patch.object(mac_usb,'open_device',return_value=(device,object())):
            with self.assertRaisesRegex(w.RouteError,'USB_UNAUTHORIZED'):
                with transport.mac_adb(phone): self.fail()
            device.close.assert_called_once()
            device.connect.return_value=True
            with self.assertRaisesRegex(ValueError,'invalid geometry'):
                with transport.mac_adb(phone): raise ValueError('invalid geometry')
            self.assertEqual(device.close.call_count,2)

    def test_usb_only_never_contacts_pi(self):
        from contextlib import nullcontext
        phone=transport.Phone('DEMO_70',9,'adb',480000000)
        with patch.object(transport,'current',return_value=phone),patch.object(transport,'wireless') as pi, \
             patch.object(transport,'mac_adb',return_value=nullcontext((object(),phone.serial))), \
             patch.object(transport,'selected',return_value={'state':'ANDROID_READ'}):
            result=transport.route('fake',usb_only=True)
            self.assertEqual((result['state'],result['route']),('ANDROID_READ','MAC_USB_ADB'))
            pi.assert_not_called()

    def test_hub_and_interface_share_serial(self):
        from hashlib import sha256
        sn='DEMO_70'
        device={'IOObjectClass':'IOUSBHostDevice','USB Serial Number':sn,'idVendor':0x18d1,
                'IORegistryEntryID':9,'UsbLinkSpeed':480000000}
        interface=dict(device,IOObjectClass='IOUSBHostInterface',IORegistryEntryID=11,
                       bInterfaceClass=255,bInterfaceSubClass=66,bInterfaceProtocol=1)
        device['IORegistryEntryChildren']=[interface]
        hub={'IOObjectClass':'IOUSBHostDevice','IORegistryEntryChildren':[device]}
        actual=transport.usb_matches([hub,device],sha256(sn.encode()).hexdigest())
        self.assertEqual(actual,[transport.Phone(sn,9,'adb',480000000)])
