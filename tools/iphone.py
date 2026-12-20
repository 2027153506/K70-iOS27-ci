"""Build the K70 source kernel with the v57ap profile in an isolated output directory."""
import json, os, shutil, subprocess, sys
from pathlib import Path
from types import SimpleNamespace
from validate import ROOT, SRC, PHONE, digest, require, load, revision, validate

LAB=ROOT/'build/iphone-config'
BASE=SRC/'UniXNU'
IOS=SRC/'UniXNU-ios'
BOARD=SRC/'UniXNU-vermeer'
DRIVER=LAB/'driver'
DEVICE=LAB/'vermeer'
OUT=LAB/'out/vermeer'/PHONE/'vermeer'
TREE=OUT/'tree'
POLICY=SRC/'UniXNU-fuxi/scripts/policies'/PHONE
KIT=IOS/'kits/XnuPrelink'
CACHE=ROOT/'cache/iphone18_3-24A446'
PROFILE=load(IOS/'profiles/os'/PHONE/'profile.toml')
DECODED=CACHE/'kernelcache.decompressed'
KIT_REV='34c80648e10bb08c13c44502e165fab37342049f'
ARGS=['-D',str(DEVICE),'--os',PHONE,'--out',str(LAB/'out'),
      '--local-module','soc:sm8550='+str(SRC/'UniXNU-sm8550-common'),
      '--local-module','kit:XnuPrelink='+str(KIT)]
def link(dest,source):
    source=source.resolve(strict=True)
    dest.parent.mkdir(exist_ok=True,parents=True)
    if dest.is_symlink() and dest.resolve()==source: return
    require(not dest.exists() and not dest.is_symlink(), 'Unexpected path: '+str(dest))
    dest.symlink_to(os.path.relpath(source,dest.parent))
def check_policies():
    for vol in ['OS','SystemOS']:
        path=POLICY/vol
        report=json.loads((path/'verification.json').read_text())
        hdr=(path/'manifest.header.bin').read_bytes()
        key=(path/'trusted-key.bin').read_bytes()
        require(len(hdr)==544 and hdr[56:88].hex()==report['image_sha256']==PROFILE['root'][vol.lower()+'_image_sha256'],'wrong image header')
        require(len(key)==395 and digest(key)==report['trusted_key_sha256'] and
                report['volume_uuid']==PROFILE['root'][vol.lower()+'_volume_uuid'],'wrong owner or UUID')
    require(json.loads((POLICY/'prelink-regression.json').read_text())['kernelcache_sha256']==
            PROFILE['kernel']['prelink']['kernelcache_sha256'],'wrong regression profile')
def prepare():
    subprocess.run([sys.executable,ROOT/'tools/target.py'],check=True)
    validate()
    check_policies()
    require(revision(KIT)==KIT_REV, 'Initialize the pinned UniXNU-ios/kits/XnuPrelink')
    # Use the existing K70 core, scripts and drivers. No tablet policy header or partition map.
    link(LAB/'out/feeds',BASE/'out/feeds')
    link(DEVICE/'package',BOARD/'package')
    for source in (BASE/'scripts').iterdir():
        if source.name not in ('unixnu','policies','__pycache__'):
            link(DRIVER/'scripts'/source.name,source)
    for name in ('build-sheng-source-storage.py','package.sh'):
        link(DEVICE/'scripts'/name,BOARD/'scripts'/name)
    link(TREE/'build/verified-root-24A446',POLICY)
    link(DEVICE/'scripts/policies'/PHONE,POLICY)
    subprocess.run(['bash',DEVICE/'scripts/package.sh','--no-deps','--check',*ARGS],stdout=(ROOT/'logs/iphone-check.log').open('w'),check=True)
    report=json.loads(subprocess.check_output([sys.executable,DRIVER/'unixnu','status','--json',*ARGS]))
    require(report['board']['ipsw']['product']=='iPhone18,3' and report['board']['root']==PROFILE['root'],'wrong root inputs')
    require(not {'userdata','payload','firmware','bootimg'}.intersection(report['board']), 'storage or boot payload configured')
    require(Path(report['output'])==OUT, 'wrong output')
    (ROOT/'reports/iphone-resolved.json').write_text(json.dumps(report,indent=2)+'\n')
def native():
    prepare()
    subprocess.run([sys.executable,DRIVER/'unixnu','build','kernel','--skip-prelink',*ARGS,'-j','6'],check=True)
def decode():
    sys.path.insert(0,str(IOS/'scripts'))
    from unixnu.ipsw import kernelcache
    kernel=CACHE/'kernelcache.release.v57'
    require(digest(kernel.read_bytes())==PROFILE['ipsw']['sha256'][kernel.name], 'iPhone member hash')
    def read(name):
        require(name=='KernelCache','unexpected local member')
        return kernel.read_bytes()
    result=kernelcache(SimpleNamespace(board=PROFILE),SimpleNamespace(cache=CACHE,read=read))
    require(result==DECODED and digest(result.read_bytes())==PROFILE['kernel']['prelink']['kernelcache_sha256'],'bad decoded kernelcache')
    print('iPhone18,3 24A446 kernelcache',result.stat().st_size, digest(result.read_bytes()))
if __name__=='__main__':
    os.umask(0o077)
    actions={'native':native,'decode':decode}
    if len(sys.argv)!=2 or sys.argv[1] not in actions: sys.exit('expected native or decode')
    actions[sys.argv[1]]()
