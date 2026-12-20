"""Compile a separate K70 source kernel with storage entry points closed at build time."""
import json, pathlib, re, os, sys, shutil, subprocess, difflib
from iphone import ROOT, SRC, BOARD, DEVICE, DRIVER, TREE, KIT, ARGS, PROFILE, POLICY, PHONE, link, check_policies, require, digest
from bridge import save, atomic, REPORT
from verify_symbols import CLT_REF
from prelink_phone import build as prelink
LAB=ROOT/'build/vermeer-v57ap/xnu'
DEV=LAB/'vermeer'
OUT=LAB/'out/vermeer'/PHONE/'vermeer'
STAGE=OUT/'tree'
NATIVE=OUT/'kernel/kernel.macho'
S=DEV/'drivers/ShengUfs'
TOUCH=ROOT/'ports/vermeer-v57ap-input'
ARGS_DIAG=['-D',str(DEV),'--os',PHONE,'--out',str(LAB/'out'),*ARGS[6:],'--local-module','driver:ShengUfs='+str(S)]
PINS={'drivers/ShengUfs/NativeUfs.cpp':'d558aa74bd3c519621b0475d9d842b64439d2834a5879ec29be5dc6ddc0c93cc',
      'drivers/ShengUfs/RootCommands.h':'f78ef0c3ba7437e2b4773c1e1875dd9f6b6b504330b298e91020e20d0685bfa4',
      'scripts/build-sheng-source-storage.py':'7400a56304bd556fef24be261a4923e7d11b31a551c456865fd5ce5323521af8'}
def replace_once(s,a,b):
    require(s.count(a)==1,'ambiguous location '+a)
    return s.replace(a,b)
def transform(rel,s):
    if rel.endswith('NativeUfs.cpp'):
        s=replace_once(s,'const char *gRootPartitionName = "userdata";','const char *gRootPartitionName = "unixnu";')
        p=s.index('  // vermeer: the root image lives in its own GPT partition')
        q=s.index('  native_ufs_root_step = 1;',p)
        s=s[:p]+'''  // Diagnostic builds never initialize the controller, even with an explicit argument.
  if (!K70ControllerEnabled ()) return false;
'''+s[q:]
        s=replace_once(s,'namespace {\nconst char *gRootPartitionName', 'namespace {\nstatic constexpr bool K70ControllerEnabled () { return false; }\nconst char *gRootPartitionName')
        for function in ['bool NativeUfs::start (IOService *provider)','static bool hostBringUp (const char **why)']:
            match=function+'\n{\n'
            s=replace_once(s,match,match+'  if (!K70ControllerEnabled ()) return false;\n')
    elif rel.endswith('RootCommands.h'):
        for name in ['hostStoreOpen','hostLogOpen','hostWrite4k','hostSyncCache']:
            found=re.findall(r'(?m)^static (?:bool|IOReturn) '+name+r' \([^\n]*\)\n\{\n',s)
            require(len(found)==1,'missing driver site '+name)
            result='false' if name.endswith('Open') else 'kIOReturnNotWritable'
            s=replace_once(s,found[0],found[0]+'  if (!K70ControllerEnabled ()) return '+result+';\n')
    elif rel.endswith('build-sheng-source-storage.py'):
        insert='    objects, inputs = [], {}'
        s=replace_once(s,insert,"    sources.append(device / 'drivers/VermeerInput/goodix_9916r.c')\n"+insert)
    else:raise ValueError(rel)
    return s
def prepare():
    check_policies()
    DEV.mkdir(parents=True,exist_ok=True)
    link(LAB/'driver',DRIVER)
    link(LAB/'out/feeds',DRIVER.parent/'out/feeds')
    link(STAGE/'build/verified-root-24A446',POLICY)
    for name in ['configs','package','dts','patches','feeds.toml','scripts/package.sh','scripts/policies']:
        link(DEV/name,DEVICE/name)
    atomic(DEV/'board.toml',(DEVICE/'board.toml').read_bytes())
    require(not (DEV/'drivers').is_symlink() and not S.is_symlink() and S.resolve().is_relative_to(LAB),'bad driver path')
    shutil.copytree(BOARD/'drivers/ShengUfs',S,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git','__pycache__'))
    for name in ['goodix_9916r.c','goodix_9916r.h']:
        atomic(DEV/'drivers/VermeerInput'/name,(TOUCH/name).read_bytes())
    # Reuse only the pinned, Git-verified public headers from the successful first build.
    sources=TREE/'.cache/sources'
    shutil.copytree(sources,STAGE/'.cache/sources',dirs_exist_ok=True)
    index=(sources/'xnu-restored-headers.json').read_bytes()
    require(digest(index)=='251b51b6b5a0c387724cd2c38351a1f72f4e2412870d1e6202b13a0546e21131','header source list')
    for entry in json.loads(index):
        name=entry['name']
        data=(TREE/'.cache/xnu-work/EXTERNAL_HEADERS/TrustCache'/name).read_bytes()
        require(digest(data)==entry['sha256'],'public header digest')
        atomic(STAGE/'.cache/sources/trust-headers'/name,data)
    prepare_source=(SRC/'UniXNU/scripts/prepare-xnu-source.py').read_text()
    original="    data = fetch(entry['download_url'])"
    cached="    local = CACHE.parent / 'trust-headers' / name\n    data = local.read_bytes() if destination.name == 'TrustCache' and local.is_file() else fetch(entry['download_url'])"
    atomic(DEV/'scripts/prepare-xnu-source.py',replace_once(prepare_source,original,cached).encode())
    changes=''
    for rel,expected in PINS.items():
        source=(BOARD/rel).read_bytes()
        require(digest(source)==expected,'source mismatch '+rel)
        a=source.decode(); b=transform(rel,a)
        changes+=''.join(difflib.unified_diff(a.splitlines(True),b.splitlines(True),'a/'+rel,'b/'+rel))
        atomic(DEV/rel,b.encode())
    atomic(LAB/'diagnostic.patch',changes.encode())
    subprocess.run([sys.executable,DRIVER/'unixnu','defconfig','vermeer_defconfig',*ARGS_DIAG],check=True)
    r=json.loads(subprocess.check_output([sys.executable,DRIVER/'unixnu','status','--json',*ARGS_DIAG]))
    require(r['board']['ipsw']['product']=='iPhone18,3' and r['board']['root']==PROFILE['root'] and pathlib.Path(r['output'])==OUT,'profile')
    require(not {'userdata','bootimg','payload','firmware'}.intersection(r['board']),'unrequested storage policy')
    save(REPORT/'vermeer-diagnostic-config.json',r)
def native():
    prepare()
    subprocess.run([sys.executable,DRIVER/'unixnu','build','kernel','--skip-prelink',*ARGS_DIAG,'-j','6'],check=True)
def finish():
    report=json.loads((STAGE/'build/sheng-source-storage/report.json').read_text())
    require((STAGE/'drivers/ShengUfs').resolve()==S and report['sources'][str(S/'NativeUfs.cpp')]==digest((S/'NativeUfs.cpp').read_bytes()),'wrong storage module')
    require(report['sources'][str(DEV/'drivers/VermeerInput/goodix_9916r.c')]==digest((TOUCH/'goodix_9916r.c').read_bytes()),'wrong decoder source')
    policy=(STAGE/'build/sheng-source-storage/root-policies.bin').read_bytes()
    require(policy==(TREE/'build/sheng-source-storage/root-policies.bin').read_bytes(),'policy changed')
    require(digest(NATIVE.read_bytes())==json.loads((OUT/'kernel/kernel.json').read_text())['candidate_sha256'],'wrong kernel digest')
    # Inspect compiled instructions and symbols before a prelink is considered.
    syms=subprocess.check_output(['nm','-n',NATIVE],text=True)
    exports=[l.split()[-1] for l in syms.splitlines() if ' _k70_9916_' in l]
    require(len(exports)==6,'missing decoder symbols '+str(exports))
    binary=NATIVE.read_bytes()
    require(b'vermeer-root-partition\0' not in binary,'partition override retained')
    match=re.search(r'(?m)^([a-f0-9]+) [TtSs] __ZN9NativeUfs5startEP9IOService$',syms)
    require(match,'NativeUfs::start symbol')
    from verify_storage import inspect_start
    evidence=inspect_start(binary,int(match[1],16))
    save(REPORT/'vermeer-native.json',dict(kernel_sha256=digest(binary),size=len(binary),decoder_symbols=exports,
         build_patch=digest((LAB/'diagnostic.patch').read_bytes()),root_policies_sha256=digest(policy),
         storage_start=evidence,controller_enabled=False,spi_io=False,hardware_tested=False))
    summary=prelink(native=NATIVE,reference=CLT_REF,tag='diagnostic',board_symbols=True)
    require(summary['policy_pass'],'prelink regressions')
if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)==1:native()
    elif sys.argv[1:]!=['--finish']:raise SystemExit('usage: diagnostic_kernel.py [--finish]')
    finish()
