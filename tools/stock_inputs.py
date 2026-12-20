"""Vendor board inputs from selected signed OTA ranges only. No USB or flashing."""
import bz2, hashlib, lzma, os, struct, subprocess, sys, re
from uuid import UUID
from concurrent.futures import ThreadPoolExecutor
from verify_stock import CACHE,URL,metadata,require,digest,load,atomic,save,REPORT
TARGETS=('uefi','imagefv','qupfw')
PANEL='Panel_N11_42_02_0a_dsc_cmd.xml'
FILES={'uefiplat.cfg':'dde58710-41cd-4306-dbfb-3fa90bb1d2dd',
       'SecParti.cfg':'a1e235de-e825-4591-9623-c43175811826',
       PANEL:'ffeae931-57ca-449b-ae6a-a9d68a7a8790'}
def firmware_files(fv):
    sys.path.insert(0,str(CACHE.parents[1]/'tools/env/uefi-deps'))
    from uefi_firmware.uefi import FirmwareFile, FirmwareVolume
    require(fv[40:44]==b'_FVH','missing UEFI volume')
    root=FirmwareVolume(fv)
    require(root.valid_header and root.process(),'invalid firmware volume')
    def walk(o):
        if isinstance(o,FirmwareFile):yield o
        for c in getattr(o,'objects',[]) or []:
            if c is not None:yield from walk(c)
    result={}
    for file in walk(root):
        for name in [s.name for s in file.sections if s.type==21 and s.name in FILES]:
            guid=str(UUID(bytes_le=file.guid))
            sections=[s.data for s in file.sections if s.type==25]
            require(guid==FILES[name] and name not in result and len(sections)==1,'unexpected raw section')
            data=sections[0]
            atomic(CACHE/'RawFiles'/name,data)
            result[name]={'ffs_guid':guid,'bytes':len(data),'sha256':digest(data)}
    require(set(result)==set(FILES),'missing panel or memory data')
    text=(CACHE/'RawFiles'/PANEL).read_text()
    timing={}
    for name in ['HorizontalActive','VerticalActive','DSILanes','DSIRefreshRate','DSIDSCMajor','DSIDSCMinor',
                 'DSIDSCSliceWidth','DSIDSCSliceHeight','DSIDSCSlicePerPacket','DSIBitClockFrequency']:
        values=re.findall(r'<'+name+r'>([a-fA-F0-9x]+)</'+name+'>',text)
        require(len(values)==1,'missing timing '+name)
        timing[name]=int(values[0],0)
    require(timing['HorizontalActive']==1440 and timing['VerticalActive']==3200 and
            timing['DSIRefreshRate']==60<<16 and '<DSIDSCEnable>True</DSIDSCEnable>' in text,'panel timing')
    result[PANEL]['timing']=timing
    return result
def extract(part):
    info=part.new_partition_info
    require(part.partition_name in TARGETS and 0<info.size<=8<<20,'unexpected firmware partition')
    path=CACHE/(part.partition_name+'.bin')
    if path.exists() and hashlib.sha256(path.read_bytes()).digest()==info.hash: return path
    require('--offline' not in sys.argv,'missing or changed local firmware component')
    offset=load(CACHE/'location.json')['data_start']
    lo=min(o.data_offset for o in part.operations)
    hi=max(o.data_offset+o.data_length for o in part.operations)
    require(0<hi-lo<=8<<20 and offset+hi<=load(CACHE/'location.json')['size'],'range limit')
    req=f'{offset+lo}-{offset+hi-1}'
    blob=subprocess.check_output(['curl','-fsSL','--proto','=https','--retry','3','--max-time','65',
                                  '--range',req,'--max-filesize',str(hi-lo),URL])
    require(len(blob)==hi-lo,'range size')
    image=bytearray(info.size)
    consumed=[]
    for op in part.operations:
        at=op.data_offset-lo
        data=blob[at:at+op.data_length]
        require(hashlib.sha256(data).digest()==op.data_sha256_hash,'operation hash')
        require(op.type in (0,1,8),'unexpected delta op')
        raw=lzma.decompress(data) if op.type==8 else bz2.decompress(data) if op.type==1 else data
        pos=0
        for e in op.dst_extents:
            start=e.start_block*4096
            n=e.num_blocks*4096
            require(0<n<=info.size-start and pos+n<=len(raw),'destination outside image')
            consumed.append((start,start+n))
            image[start:start+n]=raw[pos:pos+n];pos+=n
        require(pos==len(raw),'extra data')
    consumed.sort()
    require(consumed[0][0]==0 and consumed[-1][1]==info.size and
            all(x[1]==y[0] for x,y in zip(consumed,consumed[1:])),'gapped operations')
    require(hashlib.sha256(image).digest()==info.hash,'signed firmware hash')
    atomic(path,image)
    return path
def main():
    os.umask(0o077)
    m,_=metadata()
    entries={p.partition_name:p for p in m.partitions}
    with ThreadPoolExecutor(3) as pool:
        paths=list(pool.map(extract,[entries[k] for k in TARGETS]))
    report={p.stem:{'bytes':p.stat().st_size,'sha256':digest(p.read_bytes())} for p in paths}
    elf=paths[0].read_bytes()
    # Signed Qualcomm image uses an ELF64 wrapper with EM_ARM (40), not EM_AARCH64.
    require(elf[:7]==b'\x7fELF\x02\x01\x01' and struct.unpack_from('<HH',elf,16)==(2,40),'stock UEFI wrapper')
    pht=struct.unpack_from('<Q',elf,32)[0]
    entsize,n=struct.unpack_from('<HH',elf,54)
    require((pht,entsize,n)==(64,56,3) and pht+entsize*n<=len(elf),'unexpected program table')
    segments=[]
    for i in range(n):
        kind,flags,at,va,pa,fs,ms,align=struct.unpack_from('<II6Q',elf,pht+i*entsize)
        if kind!=1:continue
        require(fs<=ms and at+fs<=len(elf),'bad stock segment')
        segments.append(dict(base=hex(pa),size=hex(ms),offset=at,bytes=fs))
    require(segments==[dict(base='0xa7000000',size='0x2cd000',offset=4096,bytes=0x2cd000)],'unknown firmware load range')
    report['uefi']['segments']=segments
    report['uefi']['files']=firmware_files(elf[4096:4096+0x2cd000])
    save(REPORT/'stock-components.json',report)
    print('PASS',', '.join(TARGETS),segments[0],', '.join(FILES))
if __name__=='__main__':main()
