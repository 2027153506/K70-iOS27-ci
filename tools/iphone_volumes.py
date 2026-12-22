"""Read only the two OS volumes from Apple's pinned iPhone18,3 IPSW to the Mac."""
import json, os, plistlib, sys, hashlib, shutil, tarfile
from pathlib import Path
from types import SimpleNamespace
from iphone import CACHE, PROFILE, ROOT, SRC, IOS, POLICY, check_policies
from validate import require, digest
sys.path.insert(0,str(IOS/'scripts'))
from unixnu.ipsw import Ipsw
from unixnu.util import sha256_file

BASE=ROOT/'build/iphone-volumes'
VOLUMES={'OS':'OS','SystemOS':'Cryptex1,SystemOS'}
def verify_tool():
    path=ROOT/'tools/env/ios-tools/ipsw'
    archive=ROOT/'cache/ipsw_3.1.761_macOS_arm64.tar.gz'
    expected='5c2b714ac5dbb3f9487402766626a59304aa101d65c4ed1ded908f15bd55f816'
    require(sha256_file(archive)==expected,'unexpected ipsw release archive')
    with tarfile.open(archive) as tar:
        require(tar.extractfile('ipsw').read()==path.read_bytes(),'unexpected ipsw binary')
    return path
def fetch(selected=None):
    from ipsw_member import resume
    check_policies()
    binary=verify_tool()
    wanted=VOLUMES if not selected else {k:VOLUMES[k] for k in selected}
    require(bool(wanted) and set(wanted)<=set(VOLUMES),'unknown volume selection')
    os.environ['PATH']=str(binary.parent)+os.pathsep+os.environ['PATH']
    os.environ['UNIXNU_IPSW_JOBS']='6'
    url=PROFILE['ipsw']['url']
    require(url.startswith('https://updates.cdn-apple.com/') and url.endswith('/iPhone18,3_27.0.1_24A446_Restore.ipsw'),'wrong restore URL')
    require(shutil.disk_usage(ROOT).free>50*(1<<30),'Insufficient disk space')
    source=Ipsw(SimpleNamespace(board=PROFILE,out_root=BASE),spec=url)
    require(source.manifest==plistlib.loads((CACHE/'BuildManifest.plist').read_bytes()),'IPSW manifest changed')
    try:
        for label,component in wanted.items():
            name,size,csize=source.info(component)
            require(name+'.trustcache' in PROFILE['ipsw']['sha256'] and name==Path(name).name and size<14*(1<<30),'wrong image name/size')
            print(label,name,size,csize,flush=True)
            resume(source,component)
    finally:
        source.zip.close()
        source.stream.close()
    for label,component in wanted.items():
        p=source.disk_image(component)
        print(label,p.name,p.stat().st_size,sha256_file(p),flush=True)
if __name__=='__main__':
    os.umask(0o077)
    requested=[a.upper() for a in sys.argv[1:]] or None
    sys.exit(fetch(requested))
