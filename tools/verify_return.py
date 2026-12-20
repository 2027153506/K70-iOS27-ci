"""Read-only evidence on return from a K70 RAM boot. Never reboots or modifies a connected device."""
import sys,struct,re,os,json
from bridge import target,REPORT,PRIVATE,save,now,locked_main,atomic,capture_name
from transport import route
from verify_stock import load,require,sha,digest,HANDSET,FOLDER,VERSION
from boot_snapshot import ALLOWED,get_gpt,BLOCKS
from vermeer_runtime import KEYS
from ksu_check import baseline
from vermeer_map import nodes
from tempfile import TemporaryDirectory
from pathlib import Path

def capture(run,serial):
    def raw(cmd,timeout=20):
        rc,b,_=run(['exec-out',cmd],timeout)
        require(not rc and len(b)<=(4<<20),'read failed')
        return b
    def text(cmd,timeout=20):
        return raw(cmd,timeout).decode(errors='strict').strip().replace(serial,'[redacted]')
    if text('getprop sys.boot_completed')!='1':return dict(state='ANDROID_STARTING')
    props=dict(zip(KEYS,text('\n'.join('getprop '+k for k in KEYS)).splitlines(),strict=True))
    require([props[k] for k in KEYS[:4]]==['vermeer','23113RKC6C','SM8550','_b'] and
            props[KEYS[-1]]==VERSION and props['sys.boot_completed']=='1','board, build or slot differs')
    summary=dict(state='ANDROID_RETURNED',android=props,uptime_seconds=int(text('cut -d. -f1 /proc/uptime')),
                 time=now(),unchanged_image_count=None,partition_writes=0,reboot_commands=0)
    uid=text('id -u')
    if uid!='0' and text('command -v su') and text('su -c "id -u"')=='0':
        import shlex
        original=raw
        def raw(cmd,timeout=20):return original('su -c '+shlex.quote(cmd),timeout)
        uid=text('id -u')
    if uid!='0':
        summary.update(uid=int(uid),image_checks='not available after restart')
        return summary
    summary['uid']=0
    files=['/dev/block/by-name/'+n for n in ALLOWED]
    lines=text('sha256sum /sys/firmware/fdt '+' '.join(files),100).splitlines()
    require(len(lines)==len(files)+1,'unexpected result count')
    hashes={k:h for h,k in (line.split() for line in lines)}
    snap=load(FOLDER/'manifest.json')
    expected=baseline(snap)
    summary['baseline_changes_from_stock']=[k for k,h in expected.items() if h!=snap['images'][k]['sha256']]
    changed=[]
    for name,size in ALLOWED.items():
        p=FOLDER/(name+'.img')
        require(p.stat().st_size==size and sha(p)==snap['images'][name]['sha256'],'Mac copy changed')
        if hashes['/dev/block/by-name/'+name]!=expected[name]:changed.append(name)
    summary.update(unchanged_image_count=len(ALLOWED)-len(changed),changed_images=changed)
    # Recompute the GPT CRCs on fresh, bounded sectors. The saved GPT contains no user data blocks.
    with TemporaryDirectory() as scratch:
        current={disk:get_gpt(raw,disk,Path(scratch)) for disk in BLOCKS}
    old=load(FOLDER/'gpt.json')
    summary.update(matching_gpts={disk:g==old[disk] for disk,g in current.items()})
    blob=raw('head -c 4194304 /sys/firmware/fdt')
    require(digest(blob)==hashes['/sys/firmware/fdt'] and struct.unpack_from('>II',blob)==(0xd00dfeed,len(blob)),'FDT readback')
    file=HANDSET/(capture_name('after-menu',after_return=True)+'.dtb')
    atomic(file,blob)
    a,b=nodes(HANDSET/'live.dtb'),nodes(file)
    board=['','/reserved-memory','/memory','/soc/gpio_keys/vol_up','/soc/interrupt-controller@17100000',
           '/soc/ufshc@1d84000','/soc/qcom,gmu@3d69000','/soc/qcom,kgsl-3d0@3d00000',
           '/soc/qcom,qupv3_1_geni_se@ac0000/spi@a90000/goodix@0']
    for path in board:
        if path=='/memory':require(a[path].cells('reg')==b[path].cells('reg'),'RAM differs')
        else:require(a[path].properties==b[path].properties,'board property differs at '+path)
    fixed=lambda t:{k:n.properties for k,n in t.items() if k.startswith('/reserved-memory/')}
    require(fixed(a)==fixed(b),'changed memory reservations')
    summary.update(unchanged_board_hardware=True,reservations_checked=len(fixed(b)),
                   same_fdt_bytes=sha(file)==sha(HANDSET/'live.dtb'))
    require(text('getprop sys.boot_completed; getprop ro.boot.slot_suffix')=='1\n_b','Android state changed')
    if not changed and all(summary['matching_gpts'].values()):summary['state']='ANDROID_RETURN_VERIFIED'
    else:summary['state']='STORAGE_CHANGED'
    return summary
def main():
    result=route(target(),read=capture,usb_only=True,allow_fastboot=False)
    print(now(),result['route'],result['state'],flush=True)
    if result['state'] in ('ANDROID_RETURNED','ANDROID_RETURN_VERIFIED','STORAGE_CHANGED'):
        save(REPORT/(capture_name('vermeer-return',after_return=True)+'.json'),result)
        save(REPORT/'connection.json',dict(state='ANDROID_READ',route=result['route'],time=result['time'],
            usb_link_bps=result.get('usb_link_bps'),after_menu=result['state']))
        print('HyperOS',result['android']['ro.build.version.incremental'],'slot',result['android']['ro.boot.slot_suffix'],
          'sys.boot_completed=1','unchanged images',result['unchanged_image_count'],'GPTs',result.get('matching_gpts'))
    return 0 if result['state']=='ANDROID_RETURN_VERIFIED' else 1
if __name__=='__main__':sys.exit(locked_main(main))
