"""Mac USB attachment gates the job. Android prefers Pi Wi-Fi, Fastboot uses only USB."""
from dataclasses import dataclass
from pathlib import Path
import plistlib
import subprocess
import time

import pi_probe
from mac_usb import direct as mac_adb
from wireless import RouteError, invoke, wireless

FASTBOOT=Path('/opt/homebrew/bin/fastboot')
FALLBACK={'PI_OFFLINE','WIFI_NOT_FOUND','WIFI_CONNECT_FAILED','WIFI_TIMEOUT'}


@dataclass(frozen=True)
class Phone:
    serial: str
    entry: int
    mode: str
    link_bps: int | None = None


def usb_devices(records):
    """The macOS IOService tree can nest a phone below several USB hubs.

    IOUSBHostInterface inherits the device's serial and vendor. It must never
    be counted as another phone or treated as a physical transport.
    """
    for item in records:
        if item.get('IOObjectClass', 'IOUSBHostDevice') == 'IOUSBHostDevice' and 'bInterfaceClass' not in item:
            yield item
        yield from usb_devices(item.get('IORegistryEntryChildren', ()))


def usb_matches(records,digest):
    hits=[]
    seen=set()
    for d in usb_devices(records):
        if d.get('idVendor') not in (0x2717,0x18d1): continue
        s=d.get('USB Serial Number') or d.get('kUSBSerialNumberString')
        if not isinstance(s,str) or not pi_probe.matches(s,digest): continue
        protocols={i.get('bInterfaceProtocol') for i in d.get('IORegistryEntryChildren',[])
                   if (i.get('bInterfaceClass'),i.get('bInterfaceSubClass'))==(255,66)}
        if {1,3}<=protocols: raise RouteError('USB_AMBIGUOUS')
        fast=3 in protocols or (d['idVendor']==0x18d1 and d.get('idProduct')==0xd00d and 1 not in protocols)
        mode='fastboot' if fast else ('adb' if 1 in protocols else 'other')
        rate=d.get('UsbLinkSpeed')
        entry=d['IORegistryEntryID']
        if entry not in seen:
            hits.append(Phone(s,entry,mode,rate if type(rate) is int and rate>0 else None))
            seen.add(entry)
    return hits


def current(digest):
    # ioreg may exit nonzero during a hub update. Discard incomplete
    # snapshots. Only the local inventory read may be repeated here.
    for attempt in range(3):
        rc,buf,_=invoke(['/usr/sbin/ioreg','-a','-r','-c','IOUSBHostDevice','-l','-w0'],6)
        if not rc:
            break
        if attempt == 2:
            raise RouteError('USB_QUERY_FAILED')
        time.sleep(.15*(attempt+1))
    hits=usb_matches(plistlib.loads(buf),digest)
    if len(hits)>1: raise RouteError('MULTIPLE_TARGETS')
    return hits[0] if hits else None


def selected(adb,name,phone,digest,read):
    def run(args,timeout=14):
        return adb(['-s',name,*args],timeout)
    identity=pi_probe.identify(run,phone.serial)
    if identity!='MATCH': return {'state':identity}
    if current(digest)!=phone: return {'state':'USB_CHANGED'}
    return read(run,phone.serial)


def route(digest, read=pi_probe.android, *, allow_fastboot=True, usb_only=False):
    info={'route':'NONE'}
    try:
        phone=current(digest)
        if phone is None: return dict(info,state='WAIT_MAC_USB')
        info['usb_link_bps']=phone.link_bps
        if phone.mode=='fastboot':
            if not allow_fastboot: return dict(info,state='FASTBOOT_MODE')
            info['route']='MAC_USB_FASTBOOT'
            def getvar(args,timeout):
                return invoke([str(FASTBOOT),'-s',phone.serial,*args],timeout)
            result=pi_probe.fastboot(getvar)
        elif usb_only:
            if phone.mode!='adb': return dict(info,state='USB_NO_ADB_INTERFACE')
            if current(digest)!=phone: return dict(info,state='USB_CHANGED')
            info['route']='MAC_USB_ADB'
            with mac_adb(phone) as (adb,name):
                result=selected(adb,name,phone,digest,read)
        else:
            info['route']='PI4B_WIFI'
            connected=False
            try:
                with wireless(phone.serial) as (adb,name):
                    connected=True
                    result=selected(adb,name,phone,digest,read)
            except subprocess.TimeoutExpired:
                if connected: raise
                result={'state':'WIFI_TIMEOUT'}
            except RouteError as exc:
                if connected or str(exc) not in FALLBACK: raise
                result={'state':str(exc)}
            if not connected and result['state'] in FALLBACK:
                info['wireless_failure']=result['state']
                if current(digest)!=phone: return dict(info,state='USB_CHANGED')
                if phone.mode!='adb': return dict(info,state='USB_NO_ADB_INTERFACE')
                info['route']='MAC_USB_ADB'
                with mac_adb(phone) as (adb,name):
                    result=selected(adb,name,phone,digest,read)
        if current(digest)!=phone: return dict(info,state='USB_CHANGED')
        return {**info,**result}
    except RouteError as e:
        return dict(info,state=str(e))
    except subprocess.TimeoutExpired:
        return dict(info,state='READ_TIMEOUT')
    except (OSError,ValueError,KeyError,plistlib.InvalidFileException) as e:
        return dict(info,state='TRANSPORT_ERROR',error=type(e).__name__)
