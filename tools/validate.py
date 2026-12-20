"""Independent structural checks. No fastboot, ADB or phone operations."""
import hashlib,struct,json,subprocess,tomllib,zlib,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'src'
OS='ipados-27.0.1-24A446'
PHONE='ios-27.0.1-24A446-v57ap'
def digest(b):return hashlib.sha256(b).hexdigest()
def require(cond,msg):
    if not cond: raise ValueError(msg)
def load(path):return tomllib.loads(path.read_text())
def revision(path):
    return subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'],text=True).strip()
def info(name,b):
    return {'name':name,'bytes':len(b),'sha256':digest(b)}
def validate(root=ROOT):
    src=root/'src'
    base=src/'UniXNU/out/vermeer'/OS/'vermeer'
    results={}
    pins={'UniXNU':'95ad78129203442c3c14c02336303adbddf8d0a3',
          'UniXNU-vermeer':'54e34f6fd3b12170ff8001e179c6b05048b6d0d9',
          'uefi-vermeer':'1942071ab62043de5801b6515f94d9e1f22c52dc',
          'UniXNU-sm8550-common':'a9f45dc60c035084b95463781538380f4c3606c9',
          'UniXNU-ios':'70fdf142c8a435ce7bd01a0d67b6a33bc8cb7276',
          'UniXNU-fuxi':'fb51eeeb4ab31a9861b2fe5ee432de9ffa4c785b'}
    for name,v in pins.items():require(revision(src/name)==v,'Unexpected revision '+name)
    results['revisions']=pins
    b=load(src/'UniXNU-vermeer/board.toml')
    a=load(src/'UniXNU/profiles/os'/OS/'profile.toml')
    p=load(src/'UniXNU-ios/profiles/os'/PHONE/'profile.toml')
    require(b['board']['os_profile']==OS and a['ipsw']['product']=='iPad17,3' and p['ipsw']['product']=='iPhone18,3','OS profile mismatch')
    require(a['os']['xnu_revision']==p['os']['xnu_revision']==revision(src/'UniXNU/out/feeds/xnu-3199e8bc'),'kernel source mismatch')
    results['profiles']={'reference':OS,'target':PHONE,'open_source_xnu':p['os']['xnu_version']}
    results['efi']=[]
    for n in ['UniXNU','UniXNUDxe','UniXNURamDiskDxe','XnuTest','HelloPayload','SampleDriver']:
        file=base/'package/Build/Out/AARCH64-DEBUG'/(n+'.efi')
        data=file.read_bytes()
        off=struct.unpack_from('<I',data,60)[0]
        require(data[:2]==b'MZ' and data[off:off+6]==b'PE\x00\x00\x64\xaa','Not AArch64 PE: '+n)
        results['efi'].append(info(n,data))
    fd=(src/'uefi-vermeer/Build/vermeerPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd').read_bytes()
    require(len(fd)==3145728 and b'_FVH' in fd[:128],'Unexpected UEFI firmware volume')
    results['fd']=info('SILICIUM_UEFI.fd',fd)
    stock=(src/'UniXNU-vermeer/firmware/dtb/vermeer.dtb').read_bytes()
    require(digest(stock)=='b983bc0d5d3b21b3eeb6dd2cb1531082501228a724815cbc3112f842fd7a958c','Stock reference DTB mismatch')
    dt=(root/'build/dt/vermeer.dtb').read_bytes()
    require(dt[:4]==bytes.fromhex('d00dfeed') and b'xiaomi,vermeer\0' in dt and b'qcom,sm8550\0' in dt,'DTB identity error')
    results['device_tree']=info('source vermeer.dtb',dt)
    img=(root/'build/reference/vermeer-menu-only.reference.img').read_bytes()
    ks,addr,rs,_,ss,_,tag,page,version,_=struct.unpack_from('<10I',img,8)
    require(img[:8]==b'ANDROID!' and (rs,ss,page,version,addr,tag)==(0,0,4096,0,32768,0x1e00000),'Menu image has unexpected payload or header')
    require(len(img)==page+((ks+page-1)//page)*page and len(img)<192*1024*1024,'Unexpected image size')
    gz=zlib.decompressobj(31)
    blob=gz.decompress(img[page:page+ks])
    require(gz.eof and gz.unused_data==stock and blob.endswith(fd) and blob[56:60]==b'ARM\x64','Firmware/DTB mismatch')
    results['image']={**info('UEFI menu only, reference DTB',img),'ramdisk':rs,'shim_bytes':len(blob)-len(fd),'device_tested':False}
    results['source_preflight']=(root/'logs/k70-preflight.log').read_text().strip().splitlines()[-1]
    require('78 patches' in results['source_preflight'],'Patch preflight failed')
    kernel=base/'kernel/kernel.macho'
    require(kernel.is_file(),'No source-built kernel')
    buf=kernel.read_bytes()
    k=json.loads((kernel.parent/'kernel.json').read_text())
    require(buf[:8]==bytes.fromhex('cffaedfe0c000001') and (struct.unpack_from('<I',buf,8)[0]&0xffffff)==2 and struct.unpack_from('<I',buf,12)[0]==2,'Missing arm64e MH_EXECUTE')
    require(k['mode']=='native-only' and k['prelink_skipped'] and not k['kernelcache_kexts_added'] and not k['boot_verified'],'Unexpected kernel stage')
    require(k['candidate_sha256']==digest(buf) and k['candidate_bytes']==len(buf),'Kernel digest mismatch')
    results['unlinked_to_apple_cache']=info('XNU source only',buf)
    target=json.loads((root/'reports/iphone-preflight.json').read_text())
    require(target['board']=='vermeer' and target['phone']=='iPhone18,3' and target['ios']=='27.0.1' and target['host_only'],'Wrong target')
    require(target['ordered_patch_hashes_equal'] and target['patch_count']==78 and target['effective_config_equal'],'Driver preflight differs')
    results['preflight_only']=target
    apple=root/'cache/iphone18_3-24A446'
    results['verified_phone_members']=[]
    for n,sha in p['ipsw']['sha256'].items():
        f=apple/n
        if not f.is_file():continue
        require(digest(f.read_bytes())==sha,'iPhone component hash error '+n)
        results['verified_phone_members'].append(n)
    require(len(results['verified_phone_members'])==4,'Missing component')
    return results
if __name__=='__main__':
    os.umask(0o077)
    d=validate()
    (ROOT/'reports/build.json').write_text(json.dumps(d,indent=2)+'\n')
    print('PASS',len(d['efi']),'AArch64 EFI applications/drivers, FD',d['fd']['bytes'],'menu',d['image']['bytes'],'ramdisk',d['image']['ramdisk'],'iPhone inputs',len(d['verified_phone_members']))
