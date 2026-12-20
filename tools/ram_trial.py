"""Build and independently read back a one-time K70 console experiment. No device I/O."""
import bisect
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import tomllib
from types import SimpleNamespace

import handoff
from loader_test import exercise
from migration_kernel import AREA, KIT, DEFAULT, profile, probe_source, check_kernel
from verify_console import check_image
from verify_storage import audit_fileset
from vermeer_map import (ROOT, PORT, REPORT, FW, FD, FDT, TREE, atomic, check, digest, load,
                         nodes, require, save, sha)
from vermeer_menu import OUT as MENU, bootimg, inspect_fd, verify_image
from vermeer_payload import (MACHO, CONFIG, readback, write_volume, assemble_adt, parse_adt, trust_bundle,
                             policies, validate_adt)
from unixnu.payload import check_args, check_native_root

DEST=AREA/'trial'
IMAGE=DEST/'vermeer-temporary-console.img'
FAT=DEST/'console.fat'
EVIDENCE=REPORT/'migration-ram-check.json'
ARGUMENTS=('-v','serial=3','debug=0x14e','use_contiguous_hint=0','kt_fixed_zones=120','-no_slto_panic')
LINE=check_args(ARGUMENTS)
TITLE='K70 RAM Console Test'
CONFIG_DATA=f"""version = 1
[boot]
timeout = 4
default = "xnu"
[kits]
autoload = false
[[entry]]
id = "xnu"
title = "{TITLE}"
type = "xnu"
path = "Payloads/kernel.macho"
args = "{LINE}"
[[entry]]
id = "reset"
title = "Restart"
type = "action"
action = "reset"
[[entry]]
id = "shutdown"
title = "Power off"
type = "action"
action = "shutdown"
""".encode()


def config(raw):
    entries=[dict(id='xnu',type='xnu',title=TITLE,path='Payloads/kernel.macho',args=LINE),
             dict(id='reset',type='action',title='Restart',action='reset'),
             dict(id='shutdown',type='action',title='Power off',action='shutdown')]
    require(raw==CONFIG_DATA and tomllib.loads(raw.decode())==dict(version=1,boot=dict(timeout=4,default='xnu'),
            kits=dict(autoload=False),entry=entries),'unexpected action, boot argument, or extra file')
    require(not any(x in raw for x in (b'ufs',b'partition',b'root=',b'initrd',b'install',b'K70-C12',b'K70-T45')),
            'only the kernel may show the checkpoint')


def replay_adt(fresh,stored,pin):
    # generate() intentionally obtains new entropy. Bind the saved seed to its
    # original digest and require byte identity everywhere else in the ADT.
    require(digest(stored)==pin,'saved ADT digest changed')
    new=parse_adt(fresh)['/chosen']['random-seed']
    old=parse_adt(stored)['/chosen']['random-seed']
    require(len(new)==len(old)==256 and old!=new and fresh.count(new)==1 and stored.count(old)==1
            and fresh.replace(new,old,1)==stored,'ADT changed outside the original random seed')
    return stored


def branch(word,pc):
    require(word>>26==0b100101,'expected direct AArch64 BL')
    return pc+4*(((word & 0x3ffffff)^0x2000000)-0x2000000)


def check_long_multiplier(words):
    # Read counter frequency into x9. Multiply by 45, compare the elapsed ticks
    # with that value before returning, and loop on CNTVCT_EL0 while below it.
    code=[0x528005ab,0x9b0b7d29,0xeb09015f,0x54fffee2,0xd503203f,
          0xd5033fdf,0xd53be04a,0xcb08014a,0xeb09015f,0x54ffff63,0x17fffff0]
    return words[1:2]==[0xd53be009] and words[15:26]==code


def inspect_checkpoint(path,fileset,selected=DEFAULT):
    proof=check_image(path,fileset)
    sys.path.insert(0,str(KIT))
    from kc_image import Image
    raw=path.read_bytes()
    m=Image(raw)
    if fileset:
        m=Image(raw,m.entries['com.apple.kernel'][1])
    symbols=m.symbols()
    starts=m.function_starts()
    def unique(name):
        found=[a for a,labels in symbols.items() if name in labels]
        require(len(found)==1 and found[0] in starts,'missing or ambiguous '+name)
        return found[0]
    def body(addr):
        require(addr in starts,'not a function')
        end=starts[bisect.bisect_right(starts,addr)]
        require(0<end-addr<=1024,'bad function size')
        return [w for (w,) in struct.iter_unpack('<I',m.read(addr,end-addr))]
    def calls(addr):
        return [branch(w,addr+4*i) for i,w in enumerate(body(addr)) if w>>26==0b100101]
    site=int(proof['switch_call_address'],16)+16
    checkpoint=unique('_k70_xnu_console_checkpoint')
    require(branch(struct.unpack('<I',m.read(site,4))[0],site)==checkpoint,
            'checkpoint must immediately follow text-mode initialization')
    targets=calls(checkpoint)
    require(len(targets)==15 and len(set(targets[:-2]))==1 and len(set(targets))==3 and
            calls(targets[0])==[unique('_vcputc')]*2,'unexpected output code')
    wait=body(targets[-2])
    reset=body(targets[-1])
    require(sum(w&~31==0xd53be040 for w in wait)==3 and sum(w&~31==0xd53be000 for w in wait)==1
            and not calls(targets[-2]),'counter read missing')
    if selected.seconds==12:
        require(0x8b090529 in wait and 0xd37ef529 in wait,'12 s multiplier missing')
    else:
        require(selected.seconds==45 and selected.marker=='K70-T45','unknown timer')
        require(check_long_multiplier(wait),'45 s multiplier missing')
    expected=[0xd503245f,0xd2800001,0xd2800002,0xd2800003,0x52800120,0x72b08000,
              0xd5033f9f,0xd4000003,0xd503205f,0x17ffffff]
    require(reset[:len(expected)]==expected,'PSCI reset or no-return fallback missing')
    require(raw.count(('XNU CONSOLE REACHED   ['+selected.marker+']').encode())==1 and
            raw.count(('INTERNAL STORAGE OFF   |   RESET IN %ds'%selected.seconds).encode())==1,
            'unexpected console marker')
    return dict(call_at=hex(site),marker_at=hex(checkpoint),console_lines=len(targets)-2,
                counter_reads=3,interval_seconds=selected.seconds,psci_system_reset=True,no_return=True,
                image_sha256=proof['image_sha256'])


def inputs(selected=DEFAULT):
    TAG,KERNEL=selected.tag,selected.kernel
    native=check_kernel(selected)
    report=load(selected.report)
    pre=load(REPORT/('iphone-prelink-'+TAG+'.json'))
    path=ROOT/pre['candidate']
    require(path==ROOT/'build/iphone-prelink'/TAG/'kernel.experimental.macho'
            and report['source']==digest(probe_source(selected)) and report['candidate']==pre['candidate']
            and report['checkpoint']==selected.marker and report['reset_seconds']==selected.seconds
            and pre['native_sha256']==sha(KERNEL)==report['native']['image_sha256']
            and pre['sha256']==sha(path)==report['fileset']['image_sha256']
            and pre['policy_pass'] and (pre['missing'],pre['stubbed'],pre['retained_kexts'])==(1,6,35)
            and not pre['allow_flash'] and not pre['boot_verified'] and not pre['allow_boot']
            and report['native_storage_closed'] and not native['controller_enabled'],'wrong experiment')
    require(audit_fileset(path.read_bytes(),native)['returns_false_before_io'],'unsafe storage entry')
    check_native_root(path,ARGUMENTS)
    first=inspect_checkpoint(KERNEL,False,selected)
    second=inspect_checkpoint(path,True,selected)
    return path,dict(native=first,fileset=second)


def wrapper(blob,fat,menu):
    require(blob[:8]==b'ANDROID!' and len(blob)==len(menu)+len(fat) and len(fat)==96<<20,
            'incorrect RAM trial size')
    fields=struct.unpack_from('<10I',blob,8)
    prev=struct.unpack_from('<10I',menu,8)
    require(fields==(*prev[:2],len(fat),0x1000000,*prev[4:]) and fields[7:9]==(4096,0),
            'unexpected boot header')
    # Only the two ramdisk fields and the boot image SHA-1 identifier may differ.
    require(blob[:16]==menu[:16] and blob[24:576]==menu[24:576] and blob[596:len(menu)]==menu[596:]
            and blob[len(menu):]==fat,'changed firmware, command line, or ramdisk')
    import hashlib
    h=hashlib.sha1()
    for section in (blob[4096:4096+fields[0]],fat,b''):
        h.update(section)
        h.update(struct.pack('<I',len(section)))
    require(h.digest()==blob[576:596],'bad Android image identifier')


def firmware():
    check()
    menu=MENU.read_bytes()
    tested=load(REPORT/'vermeer-boot-trial.json')
    ref=load(REPORT/'vermeer-menu.json')
    require(tested['device_display_verified'] and tested['menu_sha256']==digest(menu)==ref['sha256']
            and set(nodes(FDT)['/chosen'].properties)=={'phandle'},'menu baseline changed')
    verified=verify_image(menu,FD.read_bytes(),FDT.read_bytes())
    require(all(v==ref[k] for k,v in verified.items()) and
           inspect_fd(FD.read_bytes())==(ref['embedded_modules'],ref['descriptor_table_sha256']),
           'firmware module mismatch')
    return menu


def prepare(recheck=False,selected=DEFAULT):
    AREA,STAGE,EVIDENCE=selected.area,selected.stage,selected.evidence
    DEST=AREA/'trial'
    IMAGE=DEST/'vermeer-temporary-console.img'
    FAT=DEST/'console.fat'
    require(not DEST.is_symlink() and DEST.resolve().parent==AREA.resolve(),'bad trial path')
    DEST.mkdir(exist_ok=True)
    config(CONFIG_DATA)
    path,proof=inputs(selected)
    menu=firmware()
    subprocess.run([sys.executable,ROOT/'src/UniXNU/drivers/DarwinBoot/Test/test-kernel-parser.py',path],check=True)
    with tempfile.TemporaryDirectory(dir=DEST) as scratch:
        tmp=Path(scratch)
        trust,entries=trust_bundle(tmp)
        intended={CONFIG:CONFIG_DATA,MACHO:path.read_bytes(),MACHO+'.adt':assemble_adt(),
                  MACHO+'.vroot':policies(),MACHO+'.trustcache':trust}
        stage=tmp/'in'
        if recheck:
            volume=FAT
        else:
            for name,data in intended.items():
                atomic(stage/name,data)
            for item in [stage,*stage.rglob('*')]:
                os.utime(item,(1704067200,1704067200))
            volume=tmp/'check.fat'
            write_volume(stage,volume,'K70CHECK',96)
        data=readback(volume)
        if recheck:
            key=MACHO+'.adt'
            intended[key]=replay_adt(intended[key],data[key],load(EVIDENCE)['members'][key])
        require(data==intended,'FAT contents differ')
        config(data[CONFIG])
        report=validate_adt(data[MACHO+'.adt'])
        report.update(handoff.verify(data[MACHO],data[MACHO+'.adt'],data[MACHO+'.trustcache'],data[MACHO+'.vroot']))
        require(report['segments']==10 and report['map_orderings']==120 and
                report['window_bytes']==1<<30 and report['low_only_rejected'],'memory model')
        report.update(fat_sha256=sha(volume),trust_entries=entries,checkpoint=proof)
        loader=exercise(tmp,STAGE,volume,report,LINE)
        require(loader['driver_sha256']==load(REPORT/'vermeer-loader.json')['driver_sha256']
                and loader['xnu_abi_sha256']==load(REPORT/'vermeer-loader.json')['xnu_abi_sha256'],
                'loader or boot ABI changed')
        ctx=SimpleNamespace(board={'firmware':{'config':'vermeer'}},tree=TREE,work=tmp)
        first=IMAGE if recheck else tmp/'first/boot.img'
        second=tmp/'second/boot.img'
        for candidate in ([second] if recheck else [first,second]):
            bootimg.build(ctx,FW,FD,FDT,ramdisk=volume,output=candidate)
        require(sha(first)==sha(second),'non-reproducible or modified image')
        wrapper(first.read_bytes(),volume.read_bytes(),menu)
        report.update(file=str(IMAGE.relative_to(ROOT)),sha256=sha(first),bytes=first.stat().st_size,
                      ramdisk_bytes=volume.stat().st_size,identity_checked=True,loader=loader,
                      kernel_args=LINE,menu_title=TITLE,menu_baseline_sha256=digest(menu),
                      members={k:digest(v) for k,v in data.items()},allow_flash=False,
                      internal_storage_enabled=False,system_volumes_attached=False,userspace_supported=False,
                      validation='offline only, before one temporary diagnostic',marker=selected.marker)
        if recheck:
            require(load(EVIDENCE)==report,'different validation or output')
        else:
            first.chmod(0o400)
            volume.chmod(0o400)
            first.replace(IMAGE)
            volume.replace(FAT)
            save(EVIDENCE,report)
    print('PASS two equivalent packs, tested menu firmware, read-only memory test,',
          report['bytes'],'bytes,',report['sha256'])
    return report


if __name__=='__main__':
    os.umask(0o077)
    args=sys.argv[1:]
    selected=profile(45) if args[:1]==['--long'] else DEFAULT
    if selected.seconds==45:args=args[1:]
    if args not in (['build'],['verify']):
        raise SystemExit('usage: ram_trial.py [--long] build|verify')
    prepare(args[0]=='verify',selected)
