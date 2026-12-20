// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only event metadata and rejection checks. No pixel input/output.
#include "K70CameraReceipt.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
using namespace K70Imx;
static void check(unsigned bad,bool split){
    StreamIrq::Journal j{};
    j.gen=1;
    Arrival::Sequence t{};
    ModeReceipt cfg{ModeCount,ModeCount,0,true,true,1,true};
    unsigned n=0;
    uint64_t host=3327139063,hardware=2661711019;
    for(unsigned k=0;k<2;k++){
        Mapped m{Memory::base(k),Alloc,1,true,true};
        auto &a=j.records[n++],&b=j.records[n++];
        a.e={host,0x100,0x3ff,0xe11dd0,0,0,0,0};
        a.pre=a.e.top;a.first=hardware;a.last=k?hardware-36737:0;
        a.shortPacket={bad==1?0u:53+k,12,1};a.written=11;
        assert(!t.observe(a,m,1,0));
        b.e={host+754104,split?0x100u:0x2100u,0xff,0xee8,split?0u:0x4000u,0,unsigned(Memory::base(k)>>8),0};
        b.pre=b.e.top;b.first=hardware;b.last=hardware+603170;b.written=split?11:15;
        assert(t.observe(b,m,1,31421000)==(split?0:1));
        if(split){
            auto &d=j.records[n++];d=b;d.e.tick+=1;d.pre=d.e.top=0x2000;
            d.e.done=0x4000;d.e.rdi=0;d.written=7;
            assert(t.observe(d,m,1,31421042)==1);
        }
        host+=799884;hardware+=639907;
    }
    j.count=n;
    unsigned fs=split?3:2;
    switch(bad){
        case 2:cfg.orientationRead=false;break;
        case 3:cfg.firstFault=1;break;
        case 4:cfg.orientation=4;break;
        case 5:cfg.patternOff=false;break;
        case 6:j.late=1;break;
        case 7:j.gen=2;break;
        case 8:j.gate=StreamIrq::Journal::Open;break;
        case 9:j.records[fs].shortPacket.header=53;break;
        case 10:j.records[fs].shortPacket.header=0;break;
        case 11:j.records[fs].e.rx&=~0x200u;break;
        case 12:j.records[fs].e.tick=j.records[1].e.tick;break;
        case 13:j.records[n-1].e.consumed--;break;
        case 14:j.records[n-1].last--;break;
        case 15:j.records[n-1].e.faults=1;break;
        case 16:j.records[n-1].post=1;break;
        case 17:t.single++;break;
        case 18:t.previous++;break;
        case 19:t.error=-1;break;
        case 20:j.count--;break;
        case 21:j.records[fs].result=-1;break;
        case 22:j.records[fs].shortPacket.header=55;break;
        case 23:j.records[fs].shortPacket.seen=0;break;
        case 25:j.records[fs].written=1;break;
        case 26:j.records[fs].last--;break;
        case 27:t.usec[0]=0;break;
        case 28:t.priorTick++;break;
        case 29:j.records[0].last=4;break;
        case 30:cfg.verified--;break;
        case 31:cfg.standby=false;break;
        case 32:j.records[n-1].e.rx|=0x1000u;break;
    }
    Receipt::Pair p{};
    bool got=p.collect(j,t,cfg,1,bad==24?1:2);
    if(bad>1){assert(!got && !p.n);return;}
    assert(got && p.n==2 && !p.collect(j,t,cfg,1,2));
    assert(p.numbering==(bad?FrameTag::Pair::Disabled:FrameTag::Pair::Adjacent));
    for(auto &f:p.frame){
        const auto &c=f.completed;
        assert(ordered(c) && c.orientation==1 && c.times.dma-c.times.eof==(split?1:0));
        assert(f.qEnd-f.qStart==603170);
    }
}
int main(){
    for(unsigned i=0;i<=32;i++){check(i,false);check(i,true);}
    std::puts("host receipts: 4 accepted metadata paths, 62 failures, no pixels");
}
