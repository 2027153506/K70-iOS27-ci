"""Resume a stored, pinned iPhone restore volume. Never write a partial member to the final path."""
from concurrent.futures import ThreadPoolExecutor
import hashlib, os, sys, plistlib, time, zipfile, zlib
from types import SimpleNamespace
from pathlib import Path
from iphone_volumes import PROFILE, BASE, VOLUMES, CACHE, Ipsw, require, check_policies
from bridge import save
from unixnu.ipsw import CHUNK

def resume(source, component, jobs=6):
    name,size,csize=source.info(component)
    entry=source.zip.getinfo(name)
    require(entry.compress_type==zipfile.ZIP_STORED and size==csize and 0<size<14*(1<<30) and
            name==Path(name).name and name+'.trustcache' in PROFILE['ipsw']['sha256'],'unexpected member')
    with source.zip.open(name):
        offset=source.stream.tell()
    require(offset>0 and offset+size<=source.stream.size,'member bounds')
    pin=source.identity['Manifest'][component]
    print(name,size,offset,hex(entry.CRC),pin['Info']['HashMethod'],flush=True)
    source.cache.mkdir(parents=True,exist_ok=True)
    out=source.cache/name
    part=out.with_suffix(out.suffix+'.partial')
    data=out if out.is_file() else part
    crc,n,h,h384=0,0,hashlib.sha256(),hashlib.sha384()
    def update(x):
        nonlocal n,crc
        h.update(x);h384.update(x)
        n+=len(x);crc=zlib.crc32(x,crc)
    if data.is_file():
        with data.open('rb') as f:
            while b:=f.read(CHUNK):update(b)
    require(n<=size and (data!=out or n==size),'unexpected cached size')
    if n!=size:
        source.stream.retries=7
        def request(a):
            return source.stream._request(offset+a,offset+min(a+CHUNK,size)-1)
        start=n;ts=last=time.monotonic()
        with data.open('ab') as f,ThreadPoolExecutor(max_workers=jobs) as pool:
            indices=iter(range(n,size,CHUNK))
            queue=[]
            for _ in range(jobs):
                if (i:=next(indices,None)) is not None:queue.append(pool.submit(request,i))
            while queue:
                blob=queue.pop(0).result()
                if (i:=next(indices,None)) is not None:queue.append(pool.submit(request,i))
                require(f.write(blob)==len(blob),'local disk write')
                update(blob)
                now=time.monotonic()
                if now-last>=20 or n==size:
                    print(f'{component} {n/size:.1%} {n>>20}/{size>>20} MiB {(n-start)/(now-ts)/(1<<20):.1f} MiB/s',flush=True)
                    last=now;f.flush()
            os.fsync(f.fileno())
    require(n==size and crc==entry.CRC,'ZIP checksum or length')
    record={'component':component,'member':name,'size':size,'sha256':h.hexdigest(),'sha384':h384.hexdigest(),
            'zip_crc32':f'{crc:08x}','source':'remote','buildmanifest_digest_scope':'decrypted image, checked by verify_volumes.py'}
    sha=PROFILE['ipsw']['sha256'].get(name)
    require(not sha or sha==record['sha256'],'profile pin differs')
    if data!=out:data.replace(out)
    save(out.with_suffix(out.suffix+'.json'),record)
    print('PASS CRC32 and length',name,record['sha256'],record['zip_crc32'],flush=True)
    return out
def main():
    os.umask(0o077)
    check_policies()
    url=PROFILE['ipsw']['url']
    require(url.startswith('https://updates.cdn-apple.com/') and url.endswith('/iPhone18,3_27.0.1_24A446_Restore.ipsw'),'restore URL')
    require(len(sys.argv)==2 and sys.argv[1] in VOLUMES,'choose OS or SystemOS')
    src=Ipsw(SimpleNamespace(board=PROFILE,out_root=BASE),spec=url)
    try:
        require(src.manifest==plistlib.loads((CACHE/'BuildManifest.plist').read_bytes()),'BuildManifest changed')
        resume(src,VOLUMES[sys.argv[1]],6)
    finally:
        src.zip.close()
        src.stream.close()
if __name__=='__main__':main()
