"""Read-only decode of the vermeer OFILM sensor controls, no hardware I/O.
The optional output is the standby initialization table only. A generated
mode or initialization table never grants power, reset or stream access.
"""
from pathlib import Path
import sys,json,hashlib,struct
from read_imx355_mode import extract

def controls(raw):
    if not __debug__:raise ValueError('validation required')
    info=extract(raw)
    base,length=struct.unpack_from('<II',raw,0xb8)
    assert base+length<=len(raw) and (base-204)%60==0
    sym={}
    for offset in range(204,base,60):
        index,name,_,_,_,loc,size=struct.unpack_from('<I32s5I',raw,offset)
        assert index not in sym and loc+size<=length
        sym[index]=(name.rstrip(b'\0'),raw[base+loc:base+loc+size])
    def part(i,name):
        k,v=sym[i]
        if k!=name.encode('ascii'):raise ValueError('unexpected symbol '+str(i))
        return v
    def words(i,name):return tuple(x[0] for x in struct.iter_unpack('<I',part(i,name)))
    driver=words(2,'sensorDriverData')
    assert driver[105:109]==(1,669,1,673) and driver[127:131]==(1,698,1,816)
    assert driver[68:70]==(1,59)
    assert words(59,'resolutionInfo')==(1,60,3,61)
    selected=words(61,'resolutionData')
    assert selected[8:10]==(1,65) and selected[12:14]==(3672,2614)
    assert selected[18]==288000000 and selected[25]==4 and selected[28]==28 and selected[32:34]==(54,75)
    assert words(698,'initSettings')==(0,38,699,0,814,0,815)
    assert words(816,'testPatternData')==(0,10,1,817)
    def commands(i,count):
        table=part(i,'regSetting')
        assert len(table)==count*40
        pairs=[]
        for k,addr,reg,n,data,aw,dw,op,delay,ref in struct.iter_unpack('<10I',table):
            assert (k,n,aw,dw,op,delay)==(0,1,2,1,0,1) and not part(addr,'slaveAddr')
            assert words(ref,'delayUs')==(0,)
            value,=words(data,'registerData')
            assert value<=255 and reg<=65535 and not any(a==reg for a,b in pairs)
            pairs.append((reg,value))
        return pairs
    assert commands(driver[106],1)==[(0x100,1)] and commands(driver[108],1)==[(0x100,0)]
    assert commands(817,1)==[(0x600,0)]
    init,mode=commands(699,38),commands(75,54)
    for k,v in init+mode:
        assert k not in (0x100,0x103,0x104) and not 0x600<=k<=0x61f
    assert len(set(r for r,v in init+mode))==92
    def seal(rows):return hashlib.sha256(b''.join(struct.pack('>HB',r,v) for r,v in rows)).hexdigest()
    assert seal(init)=='15c8b0d4131f277a1d7e1b2c0e6851f35c99fbcb1d421b58cd51410e6d1bad3c'
    assert seal(mode)==info['registers_sha256']=='9cca8b27a6292e23105112952994583b6625101d56a549a8dca0309192e00685'
    assert init[0:2]==[(0x136,19),(0x137,51)] and init[-1]==(0x106,1)
    result=dict(module_sha=info['source_sha256'],initial_count=len(init),mode_count=len(mode),initial_sha=seal(init),
                mode_sha=seal(mode),link_lane_bits=info['link_rate_register']*1000000//selected[25],
                test_pattern=0,stream_commands_in_table=0,registers_written=0)
    return result,init

def header(rows):
    lines=['// Generated from the pinned K70 OFILM profile by verify_imx355_controls.py.',
           '// Initialization only. Never emits a stream or test-pattern command.',
           '#pragma once','#include "K70Imx355Mode.h"','namespace K70Imx {','constexpr Reg initVermeer[]={']
    lines.extend('    {0x%04x,0x%02x},'%(r,v) for r,v in rows)
    return '\n'.join(lines+['};','static_assert(sizeof(initVermeer)/sizeof(Reg)==38,"vermeer");','}',''])

def run():
    mode,src,dest=sys.argv[1:]
    report,rows=controls(Path(src).read_bytes())
    data=header(rows).encode('ascii')
    if mode=='emit':
        with Path(dest).open('xb') as f:f.write(data)
    elif mode=='check':
        if data!=Path(dest).read_bytes():raise ValueError('initialization table mismatch')
    else:raise ValueError('unknown mode')
    print(json.dumps(dict(report,header_sha=hashlib.sha256(data).hexdigest()),indent=2))
if __name__=='__main__':run()
