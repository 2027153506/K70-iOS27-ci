"""Read only the manifest and profile-pinned members of the official iPhone archive."""
import hashlib,json,os,plistlib,sys,tomllib,urllib.parse,zipfile
from pathlib import Path
os.umask(0o077)
root=Path(__file__).resolve().parents[1]
profile=root/'src/UniXNU-ios/profiles/os/ios-27.0.1-24A446-v57ap/profile.toml'
spec=tomllib.loads(profile.read_text())['ipsw']
url=urllib.parse.urlparse(spec['url'])
if url.scheme!='https' or url.hostname!='updates.cdn-apple.com' or url.path.split('/')[-1]!='iPhone18,3_27.0.1_24A446_Restore.ipsw':
    raise SystemExit('Unexpected iPhone firmware source')
sys.path.insert(0,str(root/'src/UniXNU-ios/scripts'))
from unixnu.ipsw import RangeFile
out=root/'cache/iphone18_3-24A446'
out.mkdir(exist_ok=True)
def sha(data):return hashlib.sha256(data).hexdigest()
def save(name,data):
    dest=out/name
    tmp=dest.with_suffix(dest.suffix+'.tmp')
    tmp.write_bytes(data)
    os.replace(tmp,dest)
    print(name,len(data),sha(data),flush=True)
with RangeFile(spec['url'],block=2<<20,retries=3) as rf,zipfile.ZipFile(rf) as z:
    if z.getinfo('BuildManifest.plist').file_size>100_000_000:raise ValueError('Manifest exceeds limit')
    b=z.read('BuildManifest.plist')
    m=plistlib.loads(b)
    if m['ProductBuildVersion']!='24A446' or m['ProductVersion']!='27.0.1' or 'iPhone18,3' not in m['SupportedProductTypes']:
        raise ValueError('Different firmware build')
    identities=[i for i in m['BuildIdentities'] if i['Info'].get('DeviceClass')=='v57ap' and int(str(i['ApChipID']),0)==spec['chip_id'] and int(str(i['ApBoardID']),0)==spec['board_id']]
    if not identities: raise ValueError('Device class mismatch')
    save('BuildManifest.plist',b)
    summary={'product':spec['product'],'build':spec['build'],'version':spec['version'],'device':spec['device_class'],'members':{}}
    for name,pin in sorted(spec['sha256'].items(),key=lambda item:item[0].startswith('kernelcache')):
        names=[x for x in z.namelist() if Path(x).name==name]
        if len(names)!=1 or name!=Path(name).name or z.getinfo(names[0]).file_size>160_000_000:raise ValueError('Missing or oversized member '+name)
        cached=out/name
        if not cached.is_file() or sha(cached.read_bytes())!=pin:
            payload=z.read(names[0])
            if sha(payload)!=pin:raise ValueError('Member SHA mismatch '+name)
            save(name,payload)
        summary['members'][name]=pin
    save('inventory.json',(json.dumps(summary,indent=2)+'\n').encode())
