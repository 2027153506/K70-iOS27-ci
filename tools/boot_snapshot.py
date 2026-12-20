"""Private read-only rollback material from the pinned K70. Never copy user volumes."""
import hashlib, json, os, re, struct, sys, time, zlib
from pathlib import Path
from bridge import locked_main, target, now, save, atomic, PRIVATE, REPORT, capture_name
from transport import route
from validate import require, digest

MIB=1<<20
SIZES={'init_boot':8*MIB,'vbmeta':131072,'vbmeta_system':131072,'dtbo':24*MIB,
       'vendor_boot':96*MIB,'boot':192*MIB,'recovery':100*MIB}
ALLOWED={f'{p}_{s}':sz for s in 'ba' for p,sz in SIZES.items()}
import local_machine
# 本机适配：上游写死 256 GB 机型尺寸，本机是 512 GB 机型；未确认的磁盘显式报错。
BLOCKS=local_machine.require_verified_blocks()
UNIT=4096

def sha(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def gpt_header(blob,here,last):
    require(len(blob)==UNIT and blob[:8]==b'EFI PART','invalid GPT signature')
    rev,sz,expected=struct.unpack_from('<3I',blob,8)
    require(92<=sz<=UNIT and rev==0x10000,'unsupported GPT version')
    header=bytearray(blob[:sz]); header[16:20]=bytes(4)
    require(zlib.crc32(header)==expected,'GPT header checksum')
    own,other,first,end=struct.unpack_from('<4Q',header,24)
    at,count,width,crc=struct.unpack_from('<QIII',header,72)
    require(own==here and other==last and 1<first<=end<max(here,last),'GPT geometry')
    require(width==128 and 0<count<=1024,'entry table bounds')
    n=(width*count+UNIT-1)//UNIT
    # The stock secondary entry array is followed by unused reserved LBAs.
    require((here==1 and at==2 and at+n<=first) or
            (last==1 and at>end and here-32<=at and at+n<=here),'GPT entry range outside metadata')
    return at,count,n,crc,first,end

def get_gpt(read,disk,folder):
    last=BLOCKS[disk]//UNIT-1
    def blocks(start,n):
        require(disk in BLOCKS and n<=32 and (start<=2 or start>=last-32),'only GPT sectors')
        b=read(f'dd if=/dev/block/{disk} bs={UNIT} skip={start} count={n} 2>/dev/null',14)
        require(len(b)==UNIT*n,'short GPT read')
        return b
    copies=[]
    for label,i,other in [('main',1,last),('backup',last,1)]:
        h=blocks(i,1)
        at,count,n,crc,first,end=gpt_header(h,i,other)
        table=blocks(at,n)
        require(zlib.crc32(table[:count*128])==crc,'GPT table checksum')
        copies.append((h[56:72],table[:count*128],first,end))
        atomic(folder/(disk+'-'+label+'.header'),h)
        atomic(folder/(disk+'-'+label+'.entries'),table)
    require(copies[0]==copies[1],'primary/secondary GPT discrepancy')
    entries={}
    occupied=[]
    for idx in range(count):
        row=table[idx*128:idx*128+128]
        if not any(row[:16]): continue
        name=row[56:128].decode('utf-16-le').rstrip('\0')
        lo,hi=struct.unpack_from('<QQ',row,32)
        require(name and name not in entries and first<=lo<=hi<=end,'GPT entry geometry')
        entries[name]={'node':disk+str(idx+1),'first_lba':lo,'last_lba':hi,'bytes':(hi-lo+1)*UNIT}
        occupied.append((lo,hi))
    occupied.sort()
    require(all(a[1]<b[0] for a,b in zip(occupied,occupied[1:])),'GPT overlaps')
    return dict(logical_block_bytes=UNIT,matched_gpt_copies=True,entry_count=len(occupied),
                last_usable=end,last_occupied=occupied[-1][1],free_end_lbas=end-occupied[-1][1],entries=entries)

def collect(run,serial):
    def read(cmd,timeout=30):
        rc,b,_=run(['exec-out',cmd],timeout)
        require(not rc,'USB operation failed')
        return b
    def line(cmd,timeout=30):return read(cmd,timeout).decode().strip()
    require(line('id -u')=='0','root was not granted')
    osver=line('getprop ro.build.version.incremental')
    slot=line('getprop ro.boot.slot_suffix')
    require(osver==local_machine.VERSION and slot in ('_a','_b'),'build or slot changed')
    folder=PRIVATE/capture_name('boot-snapshot')/osver
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    gpts={}
    for disk,length in BLOCKS.items():
        require(line(f'blockdev --getsize64 /dev/block/{disk}')==str(length) and
                line(f'blockdev --getss /dev/block/{disk}')==str(UNIT),'storage size mismatch')
        gpts[disk]=get_gpt(read,disk,folder)
    entries={k:v for g in gpts.values() for k,v in g['entries'].items()}
    save(folder/'gpt.json',gpts)
    print('GPT verified',[(k,v['entry_count'],v['free_end_lbas']) for k,v in gpts.items()],flush=True)
    meta={'state':'SNAPSHOT_VERIFIED','time':now(),'os':osver,'active_slot':slot,'images':{},
          'gpt':{d:{k:v for k,v in g.items() if k!='entries'} for d,g in gpts.items()},
          'layout':{k:v for k,v in entries.items() if k in set(ALLOWED)|{'userdata','super','unixnu'}},
          'phone_writes':False,'user_files_copied':False,'restore_tested':False}
    for name,sz in ALLOWED.items():
        node='/dev/block/by-name/'+name
        require(entries[name]['bytes']==sz,'unexpected GPT size for '+name)
        require(line('readlink -f '+node)=='/dev/block/'+entries[name]['node'],'wrong partition')
        require(line('blockdev --getsize64 '+node)==str(sz),'unexpected size for '+name)
        out=folder/(name+'.img')
        start=time.monotonic()
        remote=line('sha256sum '+node,60).split()[0]
        require(re.fullmatch('[0-9a-f]{64}',remote),'no device hash')
        if out.exists():
            require(out.stat().st_size==sz and sha(out)==remote,'local snapshot differs for '+name)
        else:
            part=out.with_suffix('.part')
            with part.open('wb') as stream:
                for offset in range(0,sz,8*MIB):
                    amount=min(sz-offset,8*MIB)
                    b=read(f'dd if={node} bs={UNIT} skip={offset//UNIT} count={amount//UNIT} 2>/dev/null',40)
                    require(len(b)==amount,'short read from '+name)
                    stream.write(b)
                stream.flush();os.fsync(stream.fileno())
            require(part.stat().st_size==sz and sha(part)==remote,'SHA-256 mismatch for '+name)
            part.replace(out)
        meta['images'][name]={'bytes':sz,'sha256':remote,'mac_matches_phone':True}
        print(name,sz,'verified',round(time.monotonic()-start,2),'s',flush=True)
        save(folder/'progress.json',dict(meta,state='IN_PROGRESS'))
    require(line('getprop ro.boot.slot_suffix')==slot,'slot changed during capture')
    meta['completed_at']=now()
    return meta

def main():
    r=route(target(),read=collect,usb_only=True,allow_fastboot=False)
    if r['state']!='SNAPSHOT_VERIFIED':
        print(r['state']);return 1
    key=capture_name('boot-snapshot')
    save(PRIVATE/key/r['os']/'manifest.json',r)
    save(REPORT/(key+'.json'),r)
    save(PRIVATE/key/r['os']/'progress.json',r)
    print(r['state'],len(r['images']),sum(a['bytes'] for a in r['images'].values()))
    return 0
if __name__=='__main__': sys.exit(locked_main(main))
