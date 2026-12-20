"""Mac-only validation of unchanged OS disks and v57ap signed block policies. No disk attach."""
import os, sys, struct, uuid, hashlib, json, ctypes, subprocess, shutil, plistlib, bz2, zlib
from pathlib import Path
from iphone import ROOT, SRC, IOS, CACHE, PROFILE, POLICY, check_policies, require, revision, digest
from iphone_volumes import BASE as VOLUMES, VOLUMES as COMPONENTS
from bridge import REPORT, atomic, save
from unixnu import udif
from unixnu.util import sha256_file
VROOT=SRC/'UniXNU/kits/VerifiedRoot'
ART=VOLUMES/'verified'
DMG=VOLUMES/'ipsw/24A446'
SSL=Path('/opt/homebrew/opt/openssl@3')
LIB=ART/'libVerifiedRoot.dylib'
B=4096
CHUNK=8<<20
def read(p):return json.loads(p.read_text())
def identity():
    manifest=plistlib.loads((CACHE/'BuildManifest.plist').read_bytes())
    s=PROFILE['ipsw']
    require(manifest['ProductBuildVersion']==s['build'] and manifest['ProductVersion']==s['version'] and
            s['product'] in manifest['SupportedProductTypes'],'wrong build')
    return next(i['Manifest'] for i in manifest['BuildIdentities'] if i['Info']['DeviceClass']==s['device_class']
        and i['Info']['RestoreBehavior']=='Erase' and int(i['ApChipID'],16)==s['chip_id'] and int(i['ApBoardID'],16)==s['board_id'])
def compile_verifier():
    require(revision(VROOT)=='974f043d0c71ba2e60331483a41c6c6d35274ee3','unexpected VerifiedRoot source')
    ART.mkdir(parents=True,exist_ok=True)
    subprocess.run(['xcrun','clang','-std=c11','-O2','-Wall','-Wextra','-Werror','-dynamiclib',
        '-I',VROOT/'include','-I',SSL/'include',VROOT/'src/verified_root.c',VROOT/'tests/openssl_provider.c',
        '-L',SSL/'lib','-lcrypto','-o',LIB],check=True)
def original(name):
    entry=identity()[COMPONENTS[name]]
    filename=entry['Info']['Path']
    require(filename==Path(filename).name and filename+'.trustcache' in PROFILE['ipsw']['sha256'],'disk identity')
    return (DMG/filename).with_suffix('')
def uncompressed(im):
    if not im.chunks:
        with im.path.open('rb') as f:
            while data:=f.read(CHUNK):yield data
        return
    lib=ctypes.CDLL('/usr/lib/libcompression.dylib')
    decode=lib.compression_decode_buffer
    decode.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_int]
    decode.restype=ctypes.c_size_t
    size=im.path.stat().st_size
    with im.path.open('rb') as f:
        for at,n,kind,offset,stored in im.chunks:
            require(0<=n<=im.size-at and 0<=stored<=size-offset,'chunk out of bounds')
            if kind in (udif.ZERO_FILL,udif.IGNORE):
                for i in range(0,n,CHUNK):yield bytes(min(n-i,CHUNK))
                continue
            require(stored<=128<<20 and n<=128<<20,'unexpectedly large compressed chunk')
            f.seek(offset);data=f.read(stored)
            require(len(data)==stored,'truncated dmg')
            if kind==udif.ZLIB:data=zlib.decompress(data)
            elif kind==udif.BZIP2:data=bz2.decompress(data)
            elif kind==udif.LZFSE:
                out=ctypes.create_string_buffer(n+1)
                require(decode(out,n+1,data,len(data),None,0x801)==n,'LZFSE output size')
                data=out.raw[:n]
            else:require(kind==udif.RAW,'unsupported UDIF encoding '+hex(kind))
            require(len(data)==n,'UDIF block length')
            yield data
def materialize(name):
    dmg=original(name)
    header=(POLICY/name/'manifest.header.bin').read_bytes()
    im=udif.Image(dmg)
    require(im.size==struct.unpack_from('<Q',header,24)[0],'wrong raw image size')
    raw=ART/(name+'.raw')
    if im.chunks:
        if not raw.exists() or raw.stat().st_size!=im.size or sha256_file(raw)!=header[56:88].hex():
            part=raw.with_suffix('.raw.new')
            h=hashlib.sha256()
            with part.open('wb') as out:
                for chunk in uncompressed(im):
                    h.update(chunk)
                    out.write(chunk)
            require(part.stat().st_size==im.size and h.digest()==header[56:88],'raw image mismatch')
            part.replace(raw)
    else:
        # Same filesystem. A hard link to the unchanged, exact-size original avoids duplicating 6 GiB.
        if raw.exists():require(raw.samefile(dmg) or sha256_file(raw)==header[56:88].hex(),'stale raw disk')
        else:os.link(dmg,raw)
    return raw
def verify(name):
    check_policies()
    raw=materialize(name)
    src=POLICY/name
    header=(src/'manifest.header.bin').read_bytes()
    trusted=(src/'trusted-key.bin').read_bytes()
    magic,version,hs,block,flags,size,count=struct.unpack_from('<8s4I2Q',header)
    volume_uuid=str(uuid.UUID(bytes=header[40:56])).upper()
    require((magic,version,hs,block,flags)==(b'VROOT01\0',1,160,B,0) and size==count*B==raw.stat().st_size,'signed geometry')
    require(volume_uuid==PROFILE['root'][name.lower()+'_volume_uuid'] and digest(trusted)==header[120:152].hex(),'signed volume or anchor')
    require(struct.unpack_from('<Q',header,152)[0]==1,'generation')
    print('Checking',name,size,count,volume_uuid,flush=True)
    manifest=identity()[COMPONENTS[name]]
    image=hashlib.sha256();raw384=hashlib.sha384();table=bytearray();apfs=[];physical=0
    with raw.open('rb') as f:
        while buf:=f.read(CHUNK):
            if not physical:
                require(buf[32:36]==b'NXSB' and struct.unpack_from('<IQ',buf,36)==(B,count),'APFS geometry')
            image.update(buf);raw384.update(buf)
            cursor=buf.find(header[40:56])
            while cursor>=0:
                head=cursor//B*B
                if buf[head+32:head+36]==b'APSB':apfs.append([physical+head,cursor-head])
                cursor=buf.find(header[40:56],cursor+16)
            physical+=len(buf)
            view=memoryview(buf)
            for i in range(0,len(buf),B):table.extend(hashlib.sha256(view[i:i+B]).digest())
    require(physical==size and image.digest()==header[56:88] and len(table)==count*32 and
            hashlib.sha256(table).digest()==header[88:120],'image or table hash mismatch')
    require(apfs and all(pos==240 for _,pos in apfs),'volume UUID missing from APFS superblock')
    dmg=original(name)
    dmg384=raw384.digest()
    if not raw.samefile(dmg):
        with dmg.open('rb') as f:dmg384=hashlib.file_digest(f,'sha384').digest()
    require(manifest['Info']['HashMethod']=='sha2-384' and manifest['Digest'] in (raw384.digest(),dmg384),
            'decrypted volume differs from BuildManifest')
    table_path=ART/(name+'.vroot')
    atomic(table_path,table)
    envelope=ART/(name+'.manifest.bin')
    atomic(envelope,header+table)
    result=ART/(name+'.verification.json')
    subprocess.run([sys.executable,VROOT/'tools/verify_image.py','--library',LIB,'--manifest',envelope,
        '--trusted-key',src/'trusted-key.bin','--image',raw,'--volume-uuid',volume_uuid,
        '--minimum-generation','1','--output',result],check=True)
    checked=read(result)
    require(checked==read(src/'verification.json'),'upstream result mismatch')
    info=read(original(name).with_suffix('.dmg.json'))
    archive=read(original(name).with_suffix('.dmg.aea.json'))
    require(info['member']==archive['member']==manifest['Info']['Path'] and info['aea_sha256']==archive['sha256'],'archive linkage')
    report=dict(checked,table_sha256=digest(table),table_bytes=len(table),header_sha256=digest(header),
        source=PROFILE['ipsw']['url'],archive_member=info['member'],archive_sha256=info['aea_sha256'],
        decrypted_dmg_sha256=info['sha256'],apfs_volume_uuid_in_apsb=apfs,
        full_raw_sha384_matches_buildmanifest_digest=raw384.digest()==manifest['Digest'],
        decrypted_dmg_sha384_matches_buildmanifest_digest=dmg384==manifest['Digest'],
        buildmanifest_sha384=manifest['Digest'].hex(),
        verified_root_commit=revision(VROOT),signer='pinned upstream owner policy, not an Apple device boot ticket',
        block_bytes=B,raw_file=str(raw.relative_to(ROOT)),table_file=str(table_path.relative_to(ROOT)))
    save(REPORT/('vermeer-root-'+name+'.json'),report)
    print('PASS',name,'signed image and table',report['image_sha256'],report['table_sha256'],'APSB hits',len(apfs))
if __name__=='__main__':
    os.umask(0o077)
    require(len(sys.argv)>1 and all(k in COMPONENTS for k in sys.argv[1:]),'supply OS and/or SystemOS')
    compile_verifier()
    for k in sys.argv[1:]:verify(k)
