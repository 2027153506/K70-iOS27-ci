"""Extract a bounded mode description from the verified vermeer module. No device I/O."""
import hashlib,struct,pathlib,sys,json
def extract(data,header=None):
    digest=hashlib.sha256(data).hexdigest()
    if digest!='0efca627158b3848a4f754e700c7af4b37e677dfc9e31e4f6903b3492a66f485':
        raise ValueError('unreviewed sensor module')
    base,sz=struct.unpack_from('<II',data,0xb8)
    assert base==0xddd0 and base+sz<=len(data)
    sym={}
    for off in range(0xcc,base,60):
        k,n,ver,pad,mode,pos,size=struct.unpack_from('<I32s5I',data,off)
        assert pos+size<=sz and k not in sym
        sym[k]=data[base+pos:base+pos+size]
    def words(k):return struct.unpack('<%dI'%(len(sym[k])//4),sym[k])
    addr,aw,dw,reg,expected,mask=struct.unpack_from('<6I',sym[2],0x2c)
    assert (addr,aw,dw,reg,expected)==(0x34,2,2,22,853)
    power={0:'MCLK',1:'VANA',2:'VDIG',3:'VIO',8:'RESET'}
    up,down=([[power[k],v,delay] for k,v,delay in struct.iter_unpack('<3I',sym[t])] for t in [42,43])
    assert up==[['RESET',0,0],['VIO',1,1],['VANA',1,1],['VDIG',1,5],['RESET',1,0],['MCLK',19200000,8]]
    mode=words(65)
    assert mode[:8]==(1,66,43,0,0,3280,2464,10)
    regs={}
    for r in struct.iter_unpack('<10I',sym[75]):
        value=int.from_bytes(sym[r[4]],'little')
        if r[2] in regs or value>255 or r[2] in (0x100,0x600,0x601):raise ValueError('ambiguous or stream/test control')
        regs[r[2]]=value
    def val(r):return regs[r]<<8|regs[r+1]
    assert (val(0x34c),val(0x34e),val(0x112),regs[0x114])==(3280,2464,0xa0a,3)
    if header is not None:
        if (len(regs)!=54 or any(a in (0x103,0x104) or 0x600<=a<=0x61f for a in regs) or
            hashlib.sha256(b''.join(struct.pack('>HB',r,v) for r,v in regs.items())).hexdigest()
                !='9cca8b27a6292e23105112952994583b6625101d56a549a8dca0309192e00685'):
            raise ValueError('mode table drift')
        with pathlib.Path(header).open('x') as f:
            print('#pragma once\n#include "K70Imx355Mode.h"\nnamespace K70Imx {',file=f)
            print('static constexpr Reg vermeer355[] = {',file=f)
            for r,v in regs.items():print('    {0x%04x,0x%02x},'%(r,v),file=f)
            print('};\n}',file=f)
    return dict(source_sha256=digest,slot=2,cci=0,master=1,addr7=addr>>1,id_register=reg,expected=expected,
      phy=2,lane_descriptor=int.from_bytes(sym[27],'little'),power_up=up,power_down=down,format_dt=mode[2],virtual_channel=words(66)[0],
      lane_count=4,width=mode[5],height=mode[6],bits=mode[7],line_length=val(0x342),frame_length=val(0x340),
      bytes_per_row=mode[5]*10//8,mode_register_count=len(regs),link_rate_register=val(0x820),
      registers_sha256=hashlib.sha256(b''.join(struct.pack('>HB',r,v) for r,v in regs.items())).hexdigest(),
      power_approved=False,stream_approved=False)
if __name__=='__main__':print(json.dumps(extract(pathlib.Path(sys.argv[1]).read_bytes(),*sys.argv[2:]),indent=2))
