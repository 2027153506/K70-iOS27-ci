"""Inspect real FD contents and repack the RAM-only menu twice. Does not contact a phone."""
from collections import Counter
from types import SimpleNamespace
from uuid import UUID
import sys,struct,zlib,os,tempfile
from pathlib import Path
from vermeer_map import (ROOT, LAB, FW, FD, FDT, MEM, TREE, REPORT, save, sha, digest, load,
                         descriptors, nodes, require, check)
from unixnu import bootimg
ESSENTIAL={'UniXNURamDiskDxe':'75ca63ad-fbae-4a06-92a0-f937c671251d',
    'DarwinBoot':'1b64af87-8415-4b57-9b16-680d70913b9f','DiskIoDxe':'6b38f7b4-ad98-40e9-9093-aca2b5a253c4',
    'Fat':'961578fe-b6b7-44c3-af35-6bc705cd2b1f','SimpleFbDxe':'dcfd1e6d-788d-4ffc-8e1b-ca2f75651a92',
    'UniXNU':'9b665204-a133-47a2-9396-9e2b370a4e25','UniXNUDxe':'29b950cf-586d-49ea-9d71-f88645ccdaf6'}
OUT=LAB/'menu/vermeer-cn-menu-only.img'
def binary_map(b):
    desc=descriptors(FW/MEM)
    marker=desc[0][0].encode()
    require(b.count(marker)==1,'memory table marker')
    p=b.index(marker)
    for i,(name,area,_) in enumerate(desc):
        label,addr,length=struct.unpack_from('<32sQQ',b,p+72*i)
        require(label.rstrip(b'\0')==name.encode() and (addr,length)==area,'firmware memory range '+name)
    return b[p:p+72*len(desc)]
def inspect_fd(raw):
    sys.path.insert(0,str(ROOT/'tools/env/uefi-deps'))
    from uefi_firmware.uefi import FirmwareFile,FirmwareVolume
    require(len(raw)==0x300000 and raw[40:44]==b'_FVH','bad firmware volume')
    mem=binary_map(raw)
    v=FirmwareVolume(raw)
    require(v.valid_header and v.process(),'cannot parse firmware contents')
    def walk(o):
        if isinstance(o,FirmwareFile):yield o
        for c in getattr(o,'objects',[]) or []:
            if c is not None:yield from walk(c)
    found={};names=[]
    for file in walk(v):
        ui=[s.name for s in file.sections if s.type==21]
        names.extend(ui)
        if len(ui)!=1 or ui[0] not in ESSENTIAL:continue
        name=ui[0]
        guid=str(UUID(bytes_le=file.guid))
        images=[s.data for s in file.sections if s.type==16]
        require(guid==ESSENTIAL[name] and len(images)==1,'unexpected module '+name)
        b=images[0]; p=struct.unpack_from('<I',b,60)[0]
        require(b[:2]==b'MZ' and b[p:p+6]==b'PE\0\0\x64\xaa' and
                struct.unpack_from('<H',b,p+24)[0]==0x20b,'not AArch64 PE32+')
        require(binary_map(b)==mem,'inconsistent module descriptor table '+name)
        found[name]=dict(ffs_guid=guid,sha256=digest(b),bytes=len(b))
    require(all(names.count(k)==1 for k in [*ESSENTIAL,'VermeerKeyInputDxe','ResetSystemRuntimeDxe']),'required modules')
    require(not {'VermeerBootMemoryDxe','RamManagerDxe','UFSDxe','DisplayDxe','ClockDxe'}.intersection(names),'prohibited in this diagnostic')
    return found, digest(mem)
def verify_image(b,fd,dtb):
    require(b[:8]==b'ANDROID!' and len(b)>4096,'not an Android image')
    size,addr,rd,_,second,_,tag,page,version,_=struct.unpack_from('<10I',b,8)
    require((rd,second,page,version,addr,tag)==(0,0,4096,0,0x8000,0x1e00000),'unexpected payload')
    require(len(b)==4096+((size+4095)//4096)*4096 and not any(b[4096+size:]),'menu image length')
    stream=zlib.decompressobj(31)
    body=stream.decompress(b[4096:4096+size],len(fd)+4096)
    require(stream.eof and stream.unused_data==dtb,'missing or altered embedded device tree')
    require(len(body)==192+len(fd) and body[192:]==fd and body[56:60]==b'ARM\x64' and
           struct.unpack_from('<QQ',body,8)==(0xa7100000,len(body)),'unrecognized ARM64 handoff')
    return {'bytes':len(b),'sha256':digest(b),'shim_bytes':192,'ramdisk_bytes':rd,'header':version,
            'fd_sha256':digest(fd),'dtb_sha256':digest(dtb),'android_v0_readback':True}
def main():
    os.umask(0o077)
    check()
    fw=load(REPORT/'vermeer-firmware.json')
    hw=load(REPORT/'vermeer-board.json')
    require(fw['fd_sha256']==sha(FD) and hw['firmware_dtb_sha256']==sha(FDT),'changed inputs')
    require(set(nodes(FDT)['/chosen'].properties)=={'phandle'},'stale boot arguments')
    modules,table=inspect_fd(FD.read_bytes())
    ctx=SimpleNamespace(board={'firmware':{'config':'vermeer'}},tree=TREE,work=LAB)
    bootimg.build(ctx,FW,FD,FDT,output=OUT)
    with tempfile.TemporaryDirectory(dir=LAB) as work:
        other=Path(work)/OUT.name
        bootimg.build(ctx,FW,FD,FDT,output=other)
        require(sha(OUT)==sha(other),'menu image is not reproducible')
    report=verify_image(OUT.read_bytes(),FD.read_bytes(),FDT.read_bytes())
    report.update(embedded_modules=modules,descriptor_table_sha256=table,all_descriptors_checked_in_modules=7,
                  image=str(OUT.relative_to(ROOT)),second_pack_identical=True,contains_xnu=False,contains_ios=False,
                  vendor_ufs_driver_present=False,hardware_tested=False,allow_flash=False)
    trial=REPORT/'vermeer-boot-trial.json'
    if trial.exists():
        r=load(trial)
        if r.get('menu_sha256')==report['sha256'] and r.get('command_accepted') and r.get('device_display_verified'):
            report.update(hardware_tested=True,display_evidence=r['display_evidence'],boot_time=r['transfer_end'])
    save(REPORT/'vermeer-menu.json',report)
    print('PASS',len(modules),'embedded AArch64 modules, static RAM tables, two identical no-ramdisk images',sha(OUT))
if __name__=='__main__':main()
