"""Device-side acceptance for the already captured K70. This performs only bounded reads."""
import os,sys,re,struct
from verify_stock import HANDSET,FOLDER,VERSION,load
from boot_snapshot import ALLOWED,sha
from bridge import REPORT,locked_main,save,now,target,PRIVATE,capture_name
from transport import route
from validate import require
from ksu_check import baseline
META="""id -u
getprop ro.build.version.incremental
getprop sys.boot_completed
cat /sys/devices/system/cpu/present
for n in 0 1 2 3 4 5 6 7; do
 f=/sys/devices/system/cpu/cpu$n/regs/identification/midr_el1
 if [ -r "$f" ]; then echo MIDR $n $(cat "$f"); fi
done
echo K70_META_DONE"""
KEYS=['ro.product.device','ro.product.model','ro.soc.model','ro.boot.slot_suffix','ro.boot.flash.locked',
      'ro.boot.vbmeta.device_state','ro.boot.verifiedbootstate','sys.boot_completed','ro.build.version.incremental']
def capture(run,serial):
    def text(cmd,timeout=15):
        rc,out,_=run(['exec-out',cmd],timeout)
        require(rc==0 and len(out)<32768,'unexpected output')
        return out.decode(errors='strict').strip().replace(serial,'[redacted]')
    manifest=load(FOLDER/'manifest.json')
    require(manifest['state']=='SNAPSHOT_VERIFIED' and manifest['os']==VERSION and
            manifest==load(REPORT/'boot-snapshot.json') and set(manifest['images'])==set(ALLOWED),'invalid backup')
    props=dict(zip(KEYS,text('\n'.join('getprop '+k for k in KEYS)).splitlines(),strict=True))
    require([props[k] for k in KEYS[:4]]==['vermeer','23113RKC6C','SM8550',manifest['active_slot']] and
            props[KEYS[-1]]==VERSION and props['sys.boot_completed']=='1','wrong board, slot or Android state')
    values=text(META)
    require(values.startswith('0\n'+VERSION+'\n1\n0-7\n') and values.endswith('K70_META_DONE') and
            len(re.findall(r'(?m)^MIDR \d 0x[0-9a-f]+$',values))==8,'root or CPU capture not available')
    paths=['/dev/block/by-name/'+name for name in ALLOWED]
    hashes=text('sha256sum /sys/firmware/fdt '+' '.join(paths),100)
    pairs=re.findall(r'(?m)^([a-f0-9]{64})\s+(/[^\s]+)$',hashes)
    data={path:d for d,path in pairs}
    require(len(pairs)==len(data)==len(paths)+1 and set(data)==set(paths+['/sys/firmware/fdt']),'incomplete hashes')
    source=PRIVATE/capture_name('android')
    require(data['/sys/firmware/fdt']==sha(source/'live.dtb')==load(source/'readback.json')['fdt'],'FDT changed since capture')
    expected=baseline(manifest)
    for name,size in ALLOWED.items():
        f=FOLDER/(name+'.img')
        require(f.stat().st_size==size and sha(f)==manifest['images'][name]['sha256']
                and data['/dev/block/by-name/'+name]==expected[name],
                'device or local backup changed at '+name)
    suffix,done,uptime=text('getprop ro.boot.slot_suffix; getprop sys.boot_completed; cut -d. -f1 /proc/uptime').splitlines()
    require(done=='1' and suffix==props['ro.boot.slot_suffix'] and uptime.isdecimal(),'end state changed')
    return dict(state='RUNTIME_VERIFIED',time=now(),android=props,uid=0,uptime_seconds=int(uptime),values=values,
                changed_from_stock=[k for k,h in expected.items() if h!=manifest['images'][k]['sha256']],
                unchanged_fdt=True,unchanged_image_count=len(paths),mac_backup_bytes=sum(ALLOWED.values()),
                user_data_read=False,device_write_commands=0,reboot_commands=0,ios_boot=False)
def main():
    result=route(target(),read=capture,usb_only=True,allow_fastboot=False)
    if result['state']!='RUNTIME_VERIFIED':
        print(result['state']);return 1
    values=result.pop('values')
    save(PRIVATE/capture_name('android')/'hw-extra.json',dict(time=result['time'],route=result['route'],state='META_READ',values=values))
    save(REPORT/(capture_name('vermeer-runtime')+'.json'),result)
    print('PASS',result['route'],'uid=0','sys.boot_completed=1',result['android']['ro.boot.slot_suffix'],
          result['unchanged_image_count'],'match current baseline, FDT matched, differences from original',
          result['changed_from_stock'],result['time'])
    return 0
if __name__=='__main__':sys.exit(locked_main(main))
