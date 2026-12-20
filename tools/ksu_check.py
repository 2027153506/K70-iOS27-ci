"""Read-only audit for the separate K70 KernelSU maintenance session. Never flashes or reboots."""
import hashlib
import json
import os
import re
import shlex
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from boot_snapshot import ALLOWED, BLOCKS, get_gpt, sha
from bridge import PRIVATE, REPORT, locked_main, now, save, target
from transport import route
from validate import ROOT, digest, require
from verify_stock import FOLDER, VERSION, load

CACHE = ROOT / 'cache/ksu-v3.3.1'
STOCK = FOLDER / 'init_boot_b.img'
LAB = PRIVATE / 'kernel-su' / VERSION
CANDIDATE = LAB / 'ksu-3.3.1-init_boot_b.img'
ORIGINAL = '68a99ee8311e3ae35f27c10ab0906ea3fa33e0fcd8752d09105cee19f4275fdd'
PATCHED = 'c9fd663c97135554beaf190d712667d839eb1d410edfe06962096dc91a44727a'
KERNEL = '5.15.178-android13-8-00021-g6f2f96be86b9-ab13729987'
KMI = 'android13-5.15'
APK = 'KernelSU_v3.3.1_32680-release.apk'
KO = 'lkm-aarch64-android13-5.15_kernelsu.ko'
INIT = 'ksuinit-aarch64'
DAEMON = '4f7d5fd65631915ea579ff406bd9cbe58217f2c91dac6527f5b2f28ad4508171'
PINS = {APK:'b4a059ace71de2fa65cc7f12b1c58d55fc23ab25e057ee4230ce779742abe450',
        KO:'70da6b2b93329441b81d18581671ff4e0580984630095bc155b295d07e9802fd',
        INIT:'365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d',
        'ksud-aarch64-apple-darwin':'6ccadcf7a903f7dbceae053d1793722e18ae401abfdd39b96bf9661658a3c4ed'}


def ramdisk(b):
    require(len(b) == 8388608 and b[:8] == b'ANDROID!' and b[8:12] == bytes(4)
            and struct.unpack_from('<I',b,40)[0] == 4 and not any(b[44:4096]), 'wrong init_boot header')
    n = struct.unpack_from('<I',b,12)[0]
    magic,major,minor,osize,at,size = struct.unpack_from('>4sIIQQQ',b,len(b)-64)
    require(magic == b'AVBf' and (major,minor) == (1,0) and osize == at == (4096+n+4095)&~4095
            and size == 832 and at+size <= len(b)-64 and b[at:at+4] == b'AVB0', 'footer')
    require(not any(b[4096+n:at]) and not any(b[at+size:-64]), 'unexpected padding')
    c = subprocess.check_output(['lz4','-dc'],input=b[4096:4096+n],timeout=8)
    files = {}
    pos = 0
    while True:
        require(c[pos:pos+6] == b'070701', 'unexpected cpio magic')
        m = [int(c[i:i+8],16) for i in range(pos+6,pos+110,8)]
        name = c[pos+110:pos+109+m[11]].decode()
        start = (pos+110+m[11]+3)&~3
        end = start+m[6]
        require(name and m[11] < 1024 and '/' != name[0] and '..' not in name.split('/')
                and name not in files and end <= len(c) and c[pos+109+m[11]] == 0, 'invalid entry')
        pos = (end+3)&~3
        if name == 'TRAILER!!!':
            require(not m[6] and not any(c[pos:]),'trailing archive')
            break
        files[name] = (m[1], m[2], m[3], c[start:end])
    return files,b[at:at+size],n


def check_local():
    release = load(CACHE/'release.json')
    require(release['tag_name']=='v3.3.1' and release['html_url']=='https://github.com/tiann/KernelSU/releases/tag/v3.3.1',
            'unexpected KernelSU release')
    for name,h in PINS.items():
        asset = next(x for x in release['assets'] if x['name']==name)
        require(asset['digest']=='sha256:'+h and sha(CACHE/name)==h,'release digest '+name)
    with zipfile.ZipFile(CACHE/APK) as z:
        require(digest(z.read('lib/arm64-v8a/libksud.so')) == DAEMON, 'Android userspace mismatch')
    manifest = load(FOLDER/'manifest.json')
    require(manifest['active_slot']=='_b' and manifest['os']==VERSION and
            manifest['images']['init_boot_b']['sha256']==sha(STOCK)==ORIGINAL and
            load(REPORT/'stock-verification.json')['images']['init_boot_b']['signed_range_matches'],
            'stock image does not match OTA')
    require(sha(CANDIDATE)==PATCHED and not CANDIDATE.is_symlink(), 'unexpected candidate')
    a,b = STOCK.read_bytes(),CANDIDATE.read_bytes()
    orig,meta,old_size = ramdisk(a)
    patched,meta2,new_size = ramdisk(b)
    require(a[:12]+a[16:4096] == b[:12]+b[16:4096] and meta==meta2 and
            not any(meta[120:124]),'changed command line, AVB flags or metadata')
    require(len(orig)==16 and set(patched)==set(orig)|{'init.real','kernelsu.ko','ksu_config'}
            and all(patched['init.real' if k=='init' else k]==v for k,v in orig.items()),'stock payload changed')
    for name,ref in [('init',INIT),('kernelsu.ko',KO)]:
        require(patched[name]==(0o100755,0,0,(CACHE/ref).read_bytes()), 'different release '+name)
    require(patched['ksu_config']==(0o100644,0,0,b'bundled=1'), 'unexpected privilege or debug configuration')
    boot = FOLDER/'boot_b.img'
    require(sha(boot)==manifest['images']['boot_b']['sha256'] and
            b'Linux version '+KERNEL.encode()+b' ' in boot.read_bytes(), 'wrong kernel release')
    # The stock hash covers the original ramdisk only. Do not re-sign or alter vbmeta.
    vb = (FOLDER/'vbmeta_b.img').read_bytes()
    require(digest(vb)==manifest['images']['vbmeta_b']['sha256'] and vb[:4]==b'AVB0' and
            vb[120:124]==bytes(4), 'vbmeta differs')
    descriptor = meta[256:464]
    require(descriptor in vb and struct.unpack_from('>QQ',descriptor)==(2,192), 'wrong parent descriptor')
    size,algo,n,s,h,flags = struct.unpack_from('>Q32sIIII',descriptor,16)
    require((algo.rstrip(b'\0'),n,s,h,flags)==(b'sha256',9,32,32,0) and descriptor[132:141]==b'init_boot',
            'unexpected AVB partition')
    salt,expected = descriptor[141:173],descriptor[173:205]
    require(hashlib.sha256(salt+a[:size]).digest()==expected and hashlib.sha256(salt+b[:size]).digest()!=expected,
            'stock digest interpretation')
    result=dict(scope='host image check only',version=VERSION,kmi=KMI,kernel=KERNEL,release=release['html_url'],
                release_assets=PINS,android_ksud_sha256=DAEMON,partition='init_boot_b',bytes=len(a),
                stock_sha256=ORIGINAL,candidate_sha256=PATCHED,original_cpio_entries_preserved=len(orig),
                old_ramdisk_bytes=old_size,new_ramdisk_bytes=new_size,config='bundled=1',original_init_preserved=True,
                avb_flags_unchanged=True,stock_avb_digest_matches_original=True,stock_avb_digest_matches_candidate=False,
                original_backup=str(STOCK.relative_to(ROOT)),candidate=str(CANDIDATE.relative_to(ROOT)))
    save(REPORT/'ksu-image-check.json',result)
    print('PASS official 3.3.1 assets and local ramdisks, all 16 stock entries retained, original AVB digest only covers stock')
    return result


def check_history():
    """Require the authorized change to match the observed reboot and both full hash sets."""
    def record(name):
        return load(REPORT/('ksu-'+name+'.json'))
    before, transition, flash, restart, after, proof = map(record,
        ('before', 'transition', 'flash', 'restart', 'after', 'acceptance'))
    require(load(REPORT/'vermeer-return.json')['time'] < before['time'] < transition['at'] <= transition['time']
            <= flash['begin'] <= flash['reboot_at'] < restart[-1]['time'] <= after['time'] <= proof['observed_at'],
            'KSU session chronology')
    require(transition['getvar']['product']=='vermeer' and transition['getvar']['current-slot']=='b'
            and transition['getvar']['unlocked']=='yes' and transition['getvar']['is-userspace']=='no'
            and int(transition['getvar']['partition-size:init_boot_b'],0)==8388608, 'Fastboot preflight')
    require(flash['target']=='init_boot_b' and flash['attempts']==1 and flash['flash_rc']==flash['reboot_rc']==0
            and flash['image_sha256']==PATCHED and flash['original_sha256']==ORIGINAL
            and flash['flash_output'].count('Writing')==1 and "Writing 'init_boot_b'" in flash['flash_output']
            and flash['flash_output'].count('OKAY')==2 and 'OKAY' in flash['reboot_output']
            and not any(flash[k] for k in ('slot_change_requested','wipe_requested','vbmeta_change_requested',
                                              'forced_adb','allow_shell_override')), 'unexpected write scope')
    require(restart[-1]['state']=='ANDROID_BOOTED' and restart[-1]['new_boot'] and restart[-1]['slot']=='_b'
            and any(r['state']=='ANDROID_STARTING' and r.get('uid')=='0' and r.get('su')=='/system/bin/su'
                    for r in restart), 'no independent boot-time observation')
    stock = load(FOLDER/'manifest.json')
    orig = {k:stock['images'][k]['sha256'] for k in ALLOWED}
    expected = dict(orig,init_boot_b=PATCHED)
    require(orig['init_boot_b']==ORIGINAL and sha(CANDIDATE)==PATCHED and sha(STOCK)==ORIGINAL
            and before['hashes']==orig and after['hashes']==expected and before['changed_from_stock']==[]
            and after['changed_from_stock']==['init_boot_b'], 'KSU hash difference')
    require(before['android']==after['android'] and before['boot_id_sha256']!=after['boot_id_sha256']
            and after['boot_id_changed'] and after['android']['ro.boot.slot_suffix']=='_b'
            and after['android']['ro.build.version.incremental']==VERSION, 'not the same OS or not rebooted')
    for entry in (before,after):
        require(entry['verified'] and entry['route']=='MAC_USB_ADB' and entry['uid']==0
                and entry['selinux']=='Enforcing' and entry['android']['ro.adb.secure']=='1'
                and entry['android']['sys.boot_completed']=='1' and entry['gpt_matches']=={'sda':True,'sde':True}
                and entry['kernel']==KERNEL and entry['kmi']==KMI and entry['manager_matches_release']
                and entry['daemon_matches_apk'] and entry['version_code']==32680, 'KSU device evidence')
    require(proof['state']=='KSU_SU_VERIFIED' and proof['route']=='MAC_USB_ADB' and proof['su_uid']==0
            and proof['su_version']=='3.3.1:KernelSU' and proof['actual_init_boot_b']==PATCHED
            and proof['changed_partitions']==['init_boot_b'] and proof['adb_auth_required']
            and proof['selinux']=='Enforcing' and not proof['auto_shell_override']
            and proof['observed_before_boot_completed'] and proof['independent_reconnect'],
            'missing post-reboot su check')
    return dict(at=proof['observed_at'],changed_from_stock=['init_boot_b'],unchanged_from_stock=len(ALLOWED)-1,
                android_booted=True,slot='b',version=proof['su_version'],su_uid=0,adb_auth_required=True,
                selinux=proof['selinux'],ota_verified=False)


def baseline(snapshot):
    """Original evidence stays stock. Later checks use the verified, single-partition delta."""
    hashes={k:snapshot['images'][k]['sha256'] for k in ALLOWED}
    if (REPORT/'ksu-acceptance.json').is_file():
        check_history()
        require(hashes['init_boot_b']==ORIGINAL and snapshot==load(FOLDER/'manifest.json'),'wrong stock baseline')
        hashes['init_boot_b']=PATCHED
    return hashes


def capture(run,serial):
    def raw(cmd,timeout=20):
        rc,data,_=run(['exec-out',cmd],timeout)
        require(rc==0 and len(data)<=(1<<20),'failed device read')
        return data
    def read(cmd,timeout=20):
        return raw(cmd,timeout).decode().strip().replace(serial,'[redacted]')
    keys=['ro.product.device','ro.product.model','ro.build.version.incremental','ro.boot.slot_suffix',
          'sys.boot_completed','ro.boot.vbmeta.device_state','ro.boot.flash.locked','ro.adb.secure','ro.debuggable']
    props=dict(zip(keys,read('\n'.join('getprop '+k for k in keys)).splitlines(),strict=True))
    require(list(props.values())==['vermeer','23113RKC6C',VERSION,'_b','1','unlocked','0','1','0'],'model, OS, slot or ADB policy')
    uid=read('id -u')
    if uid!='0' and read('command -v su') and read('su -c "id -u"')=='0':
        base=raw
        def raw(cmd,timeout=20):
            return base('su -c '+shlex.quote(cmd),timeout)
    require(read('id -u')=='0','root not available')
    facts=read('uname -r; getenforce; bootctl get-current-slot; bootctl get-active-boot-slot; '
               'bootctl get-snapshot-merge-status; bootctl is-slot-marked-successful 1; echo $?; '
               'readlink -f /dev/block/by-name/init_boot_b; blockdev --getsize64 /dev/block/by-name/init_boot_b').splitlines()
    require(facts==[KERNEL,'Enforcing','1','1','none','0','/dev/block/sde59','8388608'],'kernel, slot, security or geometry')
    apk=read('pm path me.weishu.kernelsu')
    require(re.fullmatch(r'package:/data/app/[^\s]+/base\.apk',apk),'manager path')
    require(read('sha256sum '+shlex.quote(apk[8:])).split()[0]==PINS[APK] and
            read('sha256sum /data/adb/ksud').split()[0]==DAEMON, 'manager or userspace differs from release')
    info=read('su -v; su -V; /data/adb/ksud boot-info current-kmi; /data/adb/ksud boot-info default-partition; '
              '/data/adb/ksud boot-info slot-suffix').splitlines()
    require(info==['3.3.1:KernelSU','32680',KMI,'init_boot','_b'],'unexpected KernelSU version or target')
    manifest=load(FOLDER/'manifest.json')
    paths=['/dev/block/by-name/'+k for k in ALLOWED]
    lines=read('sha256sum '+' '.join(paths),105).splitlines()
    pairs=[line.split() for line in lines]
    require([pair[1] for pair in pairs]==paths and all(len(pair)==2 for pair in pairs),'truncated readback')
    hashes={Path(p).name:h for h,p in pairs}
    diff=[k for k,h in hashes.items() if manifest['images'][k]['sha256']!=h]
    original_gpt=load(FOLDER/'gpt.json')
    with tempfile.TemporaryDirectory() as dest:
        matching={k:get_gpt(raw,k,Path(dest))==original_gpt[k] for k in BLOCKS}
    pct=int(read('cat /sys/class/power_supply/battery/capacity'))
    require(read('getprop sys.boot_completed; getprop ro.boot.slot_suffix')=='1\n_b','USB state changed')
    return dict(state='KSU_READ',time=now(),android=props,uid=0,initial_uid=int(uid),su_version=info[0],
                version_code=int(info[1]),kmi=info[2],kernel=facts[0],selinux=facts[1],merge_state=facts[4],
                target=info[3]+info[4],battery_percent=pct,manager_matches_release=True,
                daemon_matches_apk=True,uptime_seconds=int(read('cut -d. -f1 /proc/uptime')),
                boot_id_sha256=digest(read('cat /proc/sys/kernel/random/boot_id').encode()),
                gpt_matches=matching,hashes=hashes,changed_from_stock=diff)


def read_device(stage):
    require(stage in ('before','after','restored'),'invalid check mode')
    data=route(target(),read=capture,usb_only=True,allow_fastboot=False)
    if data['state']!='KSU_READ':
        print(data)
        return 1
    ok=(data['changed_from_stock']==(['init_boot_b'] if stage=='after' else []) and
        data['hashes']['init_boot_b']==(PATCHED if stage=='after' else ORIGINAL) and all(data['gpt_matches'].values()))
    if stage!='before':
        prior=load(REPORT/'ksu-before.json')
        data['boot_id_changed']=data['boot_id_sha256']!=prior['boot_id_sha256']
        ok=ok and data['boot_id_changed'] and prior['android']==data['android']
    data['verified']=ok
    dest=REPORT/('ksu-'+stage+'.json')
    if dest.exists() and load(dest).get('verified'):
        dest=dest.with_name(dest.stem+'-latest.json')
    save(dest,data)
    print(stage, data['time'],data['route'],'verified',ok,'UID',data['uid'],data['su_version'],'changes',
          data['changed_from_stock'],'GPTs',data['gpt_matches'], 'battery',data['battery_percent'],flush=True)
    return 0 if ok else 1


if __name__=='__main__':
    os.umask(0o077)
    check_local()
    if len(sys.argv)>1:
        if len(sys.argv)!=2 or sys.argv[1] not in ('before','after','restored'):
            raise SystemExit('usage: ksu_check.py [before|after|restored]')
        sys.exit(locked_main(lambda:read_device(sys.argv[1])))
