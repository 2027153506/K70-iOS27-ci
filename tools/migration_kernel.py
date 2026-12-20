"""Build the separately qualified RAM checkpoint in its own source and output trees."""
import difflib
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace
import diagnostic_kernel as base
from iphone import DRIVER, ARGS, PHONE, POLICY, KIT, link, check_policies, require
from vermeer_map import ROOT, REPORT, PORT, LAB, sha, save, load, atomic
from verify_storage import audit_fileset
from verify_console import check_image
from prelink_phone import build as prelink

PROBE = PORT / 'ram-check.c'
def profile(seconds):
    require(seconds in (12,45),'unknown checkpoint')
    long=seconds==45
    area=LAB/('ram-check-45' if long else 'ram-check')
    dev=area/'vermeer'
    out=area/'out/vermeer'/PHONE/'vermeer'
    prefix='migration-45-' if long else 'migration-'
    return SimpleNamespace(area=area,dev=dev,out=out,stage=out/'tree',kernel=out/'kernel/kernel.macho',
            seconds=seconds,marker='K70-T45' if long else 'K70-C12',tag='ram-t45' if long else 'ram-c12',
            report=REPORT/(prefix+'kernel.json'),evidence=REPORT/(prefix+'ram-check.json'),
            args=['-D',str(dev),'--os',PHONE,'--out',str(area/'out'),*ARGS[6:],
                  '--local-module','driver:ShengUfs='+str(dev/'drivers/ShengUfs')])

DEFAULT=profile(12)
AREA,KERNEL,STAGE,TAG=DEFAULT.area,DEFAULT.kernel,DEFAULT.stage,DEFAULT.tag

def probe_source(p):
    require(sha(PROBE)=='33fd0fa407e046dd808f5478ec30bc9d75a4c08e9ec90d04c87062df2dc3ffab','checkpoint template changed')
    source=PROBE.read_text()
    if p.seconds==45:
        for old,new in [('hz*12','hz*45'),('K70-C12','K70-T45'),('RESET IN 12s','RESET IN 45s')]:
            source=base.replace_once(source,old,new)
    return source.encode()
SITE = '\tinitialize_screen(NULL, kPETextScreen);\n'
# The RELEASE symbol reference is linked without board objects. Only the DEVELOPMENT
# kernel includes our board archive. Inspect the generated call again after prelink.
CALL = '#if DEVELOPMENT\n\t/* K70 RAM checkpoint, before BSD startup. */\n\textern void k70_xnu_console_checkpoint(void);\n\tk70_xnu_console_checkpoint();\n#endif\n'


def prepare(p=DEFAULT):
    AREA,DEV,OUT,STAGE,ARGS_RAM=p.area,p.dev,p.out,p.stage,p.args
    check_policies()
    require(not AREA.is_symlink() and not DEV.is_symlink(),'unexpected build path')
    DEV.mkdir(exist_ok=True,parents=True)
    link(AREA/'driver',DRIVER)
    link(AREA/'out/feeds',DRIVER.parent/'out/feeds')
    link(STAGE/'build/verified-root-24A446',POLICY)
    for path in ('configs','package','dts','feeds.toml','scripts/package.sh','scripts/policies'):
        link(DEV/path,base.DEV/path)
    for path in ('board.toml','scripts/prepare-xnu-source.py'):
        atomic(DEV/path,(base.DEV/path).read_bytes())
    for path in ('drivers','patches'):
        require(not (DEV/path).is_symlink() and (DEV/path).resolve().is_relative_to(AREA),'unsafe input path')
        shutil.copytree(base.DEV/path,DEV/path,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git','__pycache__'))
    for rel in base.PINS:
        if rel.endswith('.cpp') or rel.endswith('.h'):
            pinned=(base.BOARD/rel).read_text()
            require((DEV/rel).read_text()==base.transform(rel,pinned),'diagnostic storage source changed')
    shutil.copytree(base.STAGE/'.cache/sources',STAGE/'.cache/sources',dirs_exist_ok=True)
    script='scripts/build-sheng-source-storage.py'
    hook="    sources.append(device / 'drivers/VermeerInput/goodix_9916r.c')"
    contents=(base.DEV/script).read_text()
    require(contents==base.transform(script,(base.BOARD/script).read_text()),'storage build changed')
    revised=base.replace_once(contents,hook,hook+"\n    sources.append(device / 'drivers/VermeerCheck/ram-check.c')")
    atomic(DEV/script,revised.encode())
    atomic(DEV/'drivers/VermeerCheck/ram-check.c',probe_source(p))
    path='osfmk/kern/startup.c'
    orig=(base.STAGE/'.cache/xnu-work'/path).read_text()
    wanted=base.replace_once(orig,SITE,SITE+CALL)
    diff=''.join(difflib.unified_diff(orig.splitlines(True),wanted.splitlines(True),'a/'+path,'b/'+path))
    patches=DEV/'patches/xnu'
    atomic(patches/'k70-checkpoint.patch',diff.encode())
    atomic(patches/'series',(patches/'series').read_bytes().rstrip()+b'\nk70-checkpoint.patch\n')
    subprocess.run([sys.executable,DRIVER/'unixnu','defconfig','vermeer_defconfig',*ARGS_RAM],check=True)
    require((OUT/'.config').read_bytes()==(base.OUT/'.config').read_bytes(),'configuration drift')


def compile_kernel(p=DEFAULT):
    prepare(p)
    subprocess.run([sys.executable,DRIVER/'unixnu','build','kernel','--skip-prelink',*p.args,'-j','6'],check=True)


def check_kernel(p=DEFAULT):
    DEV,OUT,STAGE,KERNEL=p.dev,p.out,p.stage,p.kernel
    native=load(REPORT/'vermeer-native.json')
    require(sha(base.NATIVE)==native['kernel_sha256'],'baseline changed')
    require(sha(KERNEL)==load(OUT/'kernel/kernel.json')['candidate_sha256'],'kernel version mismatch')
    require((DEV/'drivers/VermeerCheck/ram-check.c').read_bytes()==probe_source(p),'marker mismatch')
    src=load(STAGE/'build/sheng-source-storage/report.json')['sources']
    for name in ('VermeerCheck/ram-check.c','VermeerInput/goodix_9916r.c','ShengUfs/NativeUfs.cpp'):
        file=DEV/'drivers'/name
        require(src[str(file)]==sha(file),'unexpected compilation input '+name)
    startup='.cache/xnu-work/osfmk/kern/startup.c'
    require((STAGE/startup).read_text()==base.replace_once((base.STAGE/startup).read_text(),SITE,SITE+CALL),
            'unexpected XNU startup source')
    require(sha(STAGE/'build/sheng-source-storage/root-policies.bin')==native['root_policies_sha256'],
            'owner policies changed')
    return native


def finish(p=DEFAULT):
    DEV,KERNEL,TAG=p.dev,p.kernel,p.tag
    native=check_kernel(p)
    proof=check_image(KERNEL,False)
    pre=prelink(native=KERNEL,reference=base.CLT_REF,tag=TAG,board_symbols=True)
    require(pre['policy_pass'] and (pre['missing'],pre['stubbed'])==(1,6),'extra prelink regression')
    final=ROOT/pre['candidate']
    audit_fileset(final.read_bytes(),native)
    after=check_image(final,True)
    require(proof['bootstrap_switch_offset']==after['bootstrap_switch_offset'],'lost console')
    save(p.report,dict(source=sha(DEV/'drivers/VermeerCheck/ram-check.c'),patch_sha256=sha(DEV/'patches/xnu/k70-checkpoint.patch'),
         native=proof,fileset=after,candidate=pre['candidate'],native_storage_closed=True,
         real_hardware_run=False,checkpoint=p.marker,reset_seconds=p.seconds,allow_flash=False))


if __name__=='__main__':
    os.umask(0o077)
    args=sys.argv[1:]
    selected=profile(45) if args[:1]==['--long'] else DEFAULT
    if selected.seconds==45:args=args[1:]
    if args==[]:
        compile_kernel(selected)
    elif args!=['--finish']:
        raise SystemExit('usage: migration_kernel.py [--long] [--finish]')
    finish(selected)
