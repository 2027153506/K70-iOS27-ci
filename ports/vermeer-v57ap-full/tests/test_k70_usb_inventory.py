"""Host-only checks that temporary failures cannot replay any phone command."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'tools'))
import transport as usb
import plistlib
from unittest.mock import patch
from subprocess import TimeoutExpired
def check(snapshots,expected,n):
    with patch.object(usb,'invoke',side_effect=snapshots) as invoke,patch.object(usb.time,'sleep') as sleep,patch.object(usb.pi_probe,'matches',return_value=True):
        try:actual=usb.current('host-only')
        except usb.RouteError as e:actual=str(e)
        except (TimeoutExpired,plistlib.InvalidFileException) as e:actual=type(e)
        assert actual==expected,(actual,expected)
        assert invoke.call_count==n and sleep.call_count==n-1
        for call in invoke.call_args_list:assert call.args==(['/usr/sbin/ioreg','-a','-r','-c','IOUSBHostDevice','-l','-w0'],6)
def item(k,modes):
    return {'IORegistryEntryID':k,'USB Serial Number':'offline','idVendor':0x2717,
        'IORegistryEntryChildren':[dict(bInterfaceClass=255,bInterfaceSubClass=66,bInterfaceProtocol=m) for m in modes]}
def ok(*items):return (0,plistlib.dumps(items),b'')
bad=(1,plistlib.dumps([item(1,[3])]),b'')
if __name__=='__main__':
    a=item(1,[1]);b=item(2,[3])
    check([ok(a)],usb.Phone('offline',1,'adb'),1)
    check([bad,ok(a)],usb.Phone('offline',1,'adb'),2)
    check([bad,bad,ok(b)],usb.Phone('offline',2,'fastboot'),3)
    check([bad,bad,bad,ok(a)],'USB_QUERY_FAILED',3)
    check([ok(),ok(a)],None,1)
    check([ok(a,b),ok(a)],'MULTIPLE_TARGETS',1)
    check([ok(item(1,[1,3])),ok(a)],'USB_AMBIGUOUS',1)
    check([(0,b'broken',b''),ok(a)],plistlib.InvalidFileException,1)
    check([TimeoutExpired('ioreg',6),ok(a)],TimeoutExpired,1)
    print('9 host inventory cases, every invocation a local ioreg read')
