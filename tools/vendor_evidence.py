"""Collect just the public OTA verification material and vendor hardware descriptors."""
import sys, re, hashlib, time
from bridge import PRIVATE, REPORT, locked_main, target, now, save, atomic, capture_name
from transport import route
from validate import digest, require

SOURCES = {
    'update-key.pem':'/system/etc/update_engine/update-payload-key.pub.pem',
    'otacerts.zip':'/system/etc/security/otacerts.zip',
    'display.xml':'/odm/etc/mdss_dsi_n11_42_02_0a_dsc_cmd_mi.xml',
    'panel-info.sh.txt':'/odm/etc/init.panel_info.sh',
}
BASICS = """getprop ro.build.fingerprint
getprop ro.build.date.utc
getprop ro.build.version.security_patch
getprop ro.boot.dtbo_idx
getprop ro.boot.dtb_idx
getprop ro.vendor.build.fingerprint
getprop ro.boot.boot_devices
getprop ro.boot.hardware.revision
ls -l /odm/etc/touch/
ls -l /vendor/lib/modules/goodix_core.ko
sha256sum /vendor/lib/modules/goodix_core.ko
for f in /vendor/lib/modules/goodix_core.ko; do
 strings "$f" 2>/dev/null | grep -iE '^(vermagic|description|alias=spi|version=|firmware=|xiaomi,vermeer|goodix,|gt[0-9]|goodix_.*(bin|cfg)$)' | head -65
done
ls -d /proc/device-tree/soc/*gmu* /proc/device-tree/soc/*ufshc* /proc/device-tree/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/* /proc/device-tree/reserved-memory/*splash* 2>/dev/null
ls -1 /proc/device-tree/soc/*mdss*/* 2>/dev/null | grep -i 'n11' | head -8
ls -d /proc/device-tree/soc/*/spi@a90000/goodix@0
echo VENDOR_DONE"""
def capture(run,serial):
    rc, data, _=run(['shell',BASICS],20)
    if rc or not data.rstrip().endswith(b'VENDOR_DONE'): return {'state':'READ_INCOMPLETE'}
    info={'state':'VENDOR_READ','time':now(),'facts':data.decode(errors='replace').replace(serial,'[redacted]'),'files':{}}
    payload={}
    for name,source in SOURCES.items():
        rc,buf,_=run(['exec-out','head','-c','2097152',source],15)
        if rc or not buf or buf.startswith(b'head:') or len(buf)>=2097152: continue
        info['files'][name]={'source':source,'sha256':digest(buf),'bytes':len(buf)}
        payload[name]=buf
    return dict(info,payload=payload)
def main():
    r=route(target(),read=capture,allow_fastboot=False,usb_only=True)
    if r['state']!='VENDOR_READ':
        print(r['state']);return 1
    folder=PRIVATE/capture_name('android')/'vendor'
    for name,data in r.pop('payload').items(): atomic(folder/name,data)
    save(folder/'summary.json',r)
    print(r['facts'][:2150])
    print({k:v['bytes'] for k,v in r['files'].items()})
    return 0
if __name__=='__main__': sys.exit(locked_main(main))
