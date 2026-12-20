"""Stand-alone, read-only host block fixture for K70 root validation. No disk, slot or flash operations."""
import os,sys,struct,hashlib,zlib,ctypes,subprocess,tempfile,shutil
from pathlib import Path
from verify_volumes import (VROOT, ART, LIB, SSL, read, COMPONENTS, sha256_file, compile_verifier,
        POLICY, ROOT, REPORT, require, save, digest)
from vermeer_map import LAB, PORT, atomic
from verify_stock import FOLDER
from diagnostic_kernel import S
from iphone import BOARD
MIB=1<<20
SECTOR=4096
OUT=LAB/'root-lab'
FILE=OUT/'vermeer-readonly.blocks'
HOST=OUT/'layout.dylib'
class View(ctypes.Structure):
    _fields_=[('hashes',ctypes.c_void_p),('image_bytes',ctypes.c_uint64),('block_count',ctypes.c_uint64),
              ('generation',ctypes.c_uint64),('uuid',ctypes.c_uint8*16),('image_sha256',ctypes.c_uint8*32)]
def layout_lib():
    OUT.mkdir(parents=True,exist_ok=True)
    require((S/'RootLayout.h').read_bytes()==(BOARD/'drivers/ShengUfs/RootLayout.h').read_bytes(),'different root parser')
    subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror','-DOPENSSL_SUPPRESS_DEPRECATED',
        '-dynamiclib','-I',SSL/'include','-I',S,PORT/'host-layout.cpp','-L',SSL/'lib','-lcrypto','-o',HOST],check=True)
    lib=ctypes.CDLL(str(HOST))
    lib.k70_parse.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_uint64,
           ctypes.POINTER(ctypes.c_uint64),ctypes.c_void_p]
    return lib
def parse(lib,header,table,manifest=None,start=0):
    require(len(header)==4096 and len(table) in (4096,8192,12288,16384) and
            (manifest is None or len(manifest)==4096),'invalid mock buffer sizes')
    summary=(ctypes.c_uint64*5)()
    rows=ctypes.create_string_buffer(8*80)
    status=lib.k70_parse(header,table,len(table),manifest,start,summary,rows)
    require(summary[1]==0,'driver attempted to read an unexpected block')
    parsed=[]
    if status==0:
        for i in range(summary[2]+summary[3]):
            name,offset,size,sha=struct.unpack_from('<32sQQ32s',rows,i*80)
            parsed.append((name.rstrip(b'\0').decode(),offset,size,sha.hex()))
    return status,list(summary),parsed
def excluded(lib):
    header=(FOLDER/'sda-main.header').read_bytes()
    table=(FOLDER/'sda-main.entries').read_bytes()
    status,summary,_=parse(lib,header,table)
    require(status==-2 and summary[:2]==[2,0],'real Android LUN0 must be rejected at GPT stage')
    return dict(real_primary_gpt_rejected=True,metadata_reads=summary[0],partition_content_reads=0,
                requested_label='unixnu',source='private backup of sda primary metadata, memory buffers only')
def fake_layout(total):
    # Deliberately non-deployable in-memory geometry. No device dimensions or identifiers.
    data=256
    count=total//SECTOR
    array=bytearray(SECTOR)
    array[:16]=b'host fixture 01!'
    array[16:32]=b'host fixture 02!'
    struct.pack_into('<QQ',array,32,data,data+count-1)
    array[56:68]='unixnu'.encode('utf-16le')
    gpt=bytearray(SECTOR)
    struct.pack_into('<8sIIIIQQQQ16sQIII',gpt,0,b'EFI PART',0x10000,92,0,0,1,data+count+8,6,data+count-1,
                     b'host fixture 03!',2,32,128,zlib.crc32(array))
    struct.pack_into('<I',gpt,16,zlib.crc32(gpt[:92]))
    return bytes(gpt),bytes(array),data
def planned_rows():
    expected=[]
    off=MIB
    for is_table in (False,True):
        for name in ('OS','SystemOS'):
            h=(POLICY/name/'manifest.header.bin').read_bytes()
            size,count=struct.unpack_from('<QQ',h,24)
            label=name+'.vroot' if is_table else name
            length=count*32 if is_table else size
            hashed=h[88:120].hex() if is_table else h[56:88].hex()
            expected.append((label,off,length,hashed))
            off=(off+length+MIB-1)//MIB*MIB
    return expected,off
def header(rows,total):
    block=bytearray(SECTOR)
    struct.pack_into('<8sIIQ',block,0,b'SHNGROOT',2,len(rows),total)
    for i,(label,off,size,sha) in enumerate(rows):
        unit,flags=(4096,3) if label.endswith('.vroot') else (512,1)
        struct.pack_into('<32sQQII32s',block,24+128*i,label.encode(),off,size,unit,flags,bytes.fromhex(sha))
    block[4064:]=hashlib.sha256(block[:4064]).digest()
    return bytes(block)
def parser_check(lib,manifest,rows,total):
    h,t,start=fake_layout(total)
    result,summary,actual=parse(lib,h,t,manifest,start)
    require(result==0 and summary==[3,0,2,2,total] and actual==rows,'production root layout mismatch '+str((result,summary)))
    for pos,fmt,value,expected in [(8,'<I',7,2),(24+32,'<Q',1,4),(24+128+32,'<Q',MIB,6),
                                  (24+128,'<32s',b'OS',5),(24+52,'<I',0,7)]:
        bad=bytearray(manifest)
        struct.pack_into(fmt,bad,pos,value)
        bad[-32:]=hashlib.sha256(bad[:4064]).digest()
        require(parse(lib,h,t,bytes(bad),start)[0]==expected,'bad manifest accepted')
    require(parse(lib,h,t,manifest[:4064]+bytes(32),start)[0]==3,'bad manifest hash')
    require(parse(lib,h,t[:-1]+b'x',manifest,start)[0]==-1,'bad GPT CRC')
    return dict(parsed_windows=2,parsed_objects=2,malformed_rejected=7,driver_sha256=sha256_file(S/'RootLayout.h'))
def build_file(rows,total):
    require(not FILE.is_symlink() and OUT.resolve().parent==LAB.resolve(),'bad output path')
    require(shutil.disk_usage(OUT).free>total+2*MIB,'disk capacity')
    for name in COMPONENTS:
        report=read(REPORT/('vermeer-root-'+name+'.json'))
        require(report['real_c_signature_and_block_verification'] and report['host_only'] and
                report['apfs_volume_uuid_in_apsb'] and all(v[1]==240 for v in report['apfs_volume_uuid_in_apsb']),'unverified source')
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        new=Path(tmp)/FILE.name
        with new.open('xb') as target:
            target.truncate(total)
            target.write(header(rows,total))
            for name,offset,size,sha in rows:
                source=ART/(name if name.endswith('.vroot') else name+'.raw')
                require(source.stat().st_size==size,'unexpected source length')
                target.seek(offset);hashed=hashlib.sha256()
                with source.open('rb') as f:
                    while b:=f.read(8*MIB):
                        hashed.update(b);target.write(b)
                require(hashed.hexdigest()==sha,'source digest '+name)
            target.flush();os.fsync(target.fileno())
        new.chmod(0o400)
        new.replace(FILE)
def verify_file(lib,rows,total):
    require(not FILE.is_symlink() and FILE.is_file() and FILE.stat().st_size==total and
            (FILE.stat().st_mode&0o222)==0,'medium must be a read-only host file')
    crypto=ctypes.CDLL(str(LIB))
    crypto.vr_host_open.argtypes=[ctypes.c_char_p,ctypes.c_size_t,ctypes.c_char_p,ctypes.c_uint64,ctypes.POINTER(View)]
    crypto.vr_host_block.argtypes=[ctypes.POINTER(View),ctypes.c_uint64,ctypes.c_char_p,ctypes.c_size_t]
    whole=hashlib.sha256();samples=0;rejections=0
    with FILE.open('rb') as f:
        block=f.read(SECTOR)
        require(block==header(rows,total),'wrong recorded manifest')
        report=parser_check(lib,block,rows,total)
        whole.update(block)
        for name,offset,size,sha in rows:
            pad=f.read(offset-f.tell())
            require(not any(pad),'nonzero alignment bytes')
            whole.update(pad)
            hashrow=hashlib.sha256();left=size
            while left:
                data=f.read(min(8*MIB,left))
                require(data,'unexpected EOF')
                left-=len(data);hashrow.update(data);whole.update(data)
            require(hashrow.hexdigest()==sha,'readback digest '+name)
        pad=f.read()
        require(not any(pad),'nonzero end padding');whole.update(pad)
        for i in range(2):
            name,offset,size,_=rows[i]
            _,off,n,_=rows[i+2]
            f.seek(off)
            envelope=(POLICY/name/'manifest.header.bin').read_bytes()+f.read(n)
            key=(POLICY/name/'trusted-key.bin').read_bytes()
            view=View()
            require(crypto.vr_host_open(envelope,len(envelope),key,1,ctypes.byref(view))==0,'table authentication')
            require(view.block_count==size//SECTOR and view.image_bytes==size,'view size')
            for ix in [0,1,view.block_count//2,view.block_count-2,view.block_count-1]:
                f.seek(offset+ix*SECTOR)
                raw=f.read(SECTOR)
                require(len(raw)==SECTOR and crypto.vr_host_block(ctypes.byref(view),ix,raw,len(raw))==0,'block recheck')
                samples+=1
                bad=bytes([raw[0]^1])+raw[1:]
                require(crypto.vr_host_block(ctypes.byref(view),ix,bad,len(bad))!=0,'altered block accepted')
                rejections+=1
            for index in (160,len(envelope)-1):
                invalid=bytearray(envelope);invalid[index]^=1
                require(crypto.vr_host_open(bytes(invalid),len(invalid),key,1,ctypes.byref(view))!=0,'changed signature or table')
                rejections+=1
    report.update(image_sha256=whole.hexdigest(),bytes=total,fixture=str(FILE.relative_to(ROOT)),read_only=True,
         isolated_header=True,host_only=True,windows=rows,verified_samples=samples,damaged_inputs_rejected=rejections,
         android_partitions_used=False,physical_storage_supported=False,hardware_tested=False)
    return report
def main():
    os.umask(0o077)
    lib=layout_lib()
    result=excluded(lib)
    rows,total=planned_rows()
    if sys.argv[1:]==['--layout']:
        result.update(parser_check(lib,header(rows,total),rows,total),planned_size=total,fixture_header_only=True)
        save(REPORT/'vermeer-root-layout.json',result)
    else:
        require(sys.argv[1:] in ([],['--verify']),'arguments')
        if not sys.argv[1:]:build_file(rows,total)
        result.update(verify_file(lib,rows,total))
        if sys.argv[1:]:require(read(REPORT/'vermeer-root-medium.json')==json_normalized(result),'changed medium')
        else:save(REPORT/'vermeer-root-medium.json',result)
    print('PASS actual saved GPT stops before data, simulated root layout accepted,',total,'bytes,',result.get('image_sha256','layout only'))
def json_normalized(obj):
    import json
    return json.loads(json.dumps(obj))
if __name__=='__main__':main()
