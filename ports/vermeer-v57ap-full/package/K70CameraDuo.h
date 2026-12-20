// SPDX-License-Identifier: BSD-2-Clause-Patent
// One bounded two-frame burst. The third destination remains a guard,
// never a source of preview data. Absolute events are never interpolated.
#pragma once
#include "K70CameraArrival.h"
#include "K70CameraLayout.h"
#include "K70CameraPacket.h"
#include "K70Imx355Memory.h"
namespace K70Slot2 {
namespace Duo {
struct Difference {
    uint64_t absolute;
    unsigned changed,count;
};
inline bool compare(const uint8_t *one,const uint8_t *two,size_t length,unsigned stride,
                    Difference &d){
    using namespace K70Imx;
    if(!one || !two || length!=Bytes || stride!=Stride || d.count || d.changed || d.absolute)return false;
    const auto a=reinterpret_cast<uintptr_t>(one),b=reinterpret_cast<uintptr_t>(two);
    if((a<b?b-a:a-b)<length || a>UINTPTR_MAX-length || b>UINTPTR_MAX-length)return false;
    for(unsigned y=0;y<Height;y++){
        auto left=one+y*Stride,right=two+y*Stride;
        for(unsigned x=0;x<Payload;x+=5){
            for(unsigned k=0;k<4;k++){
                unsigned u=(unsigned(left[x+k])<<2)|((left[x+4]>>(2*k))&3);
                unsigned v=(unsigned(right[x+k])<<2)|((right[x+4]>>(2*k))&3);
                d.absolute+=Layout::diff(u,v);
                d.changed+=u!=v;++d.count;
            }
        }
    }
    return d.count==Width*Height;
}
struct Gate {
    unsigned step,words,header,footer,entry,update,strobe,readback,after;
    int rc;
    bool crossing(const StreamIrq::Journal &journal,unsigned firstAddr){
        if(step || words || rc || journal.failure() || __atomic_load_n(&journal.late,__ATOMIC_ACQUIRE) ||
           journal.state()!=StreamIrq::Journal::Open || journal.size()!=2)return false;
        const auto &a=journal.records[0],&b=journal.records[1];
        if(!a.line() || a.result || a.e.done || (a.e.rdi&24)!=16 || a.post || !(a.e.rx&Packet::Event) ||
           a.written!=11 || !a.first || a.last || !a.count || a.count>=K70Imx::Height ||
           !b.line() || b.result || b.post || (b.e.rdi&24)!=8 || b.written!=15 ||
           b.e.done!=K70Imx::Irq780::Group12 || !firstAddr || b.e.consumed!=firstAddr ||
           b.e.tick<=a.e.tick || b.first!=a.first || b.last<=a.first ||
           b.last-a.first<590000 || b.last-a.first>620000 ||
           b.count<K70Imx::Height+2 || b.count>K70Imx::Height+4)return false;
        Packet::Raw q{b.count,0,0,a.header,0,a.footer};
        if(!q.completeLine())return false;
        words=b.count;header=a.header;footer=a.footer;step=1;
        return true;
    }
    bool ready()const{
        return !rc && step==4 && words && entry==1 && update==1 && strobe==1 && readback==1;
    }
};
inline unsigned number(unsigned word){
    if(!word)return 0;
    for(unsigned i=0;i<K70Imx::Memory::Buffers;i++)
        if(K70Imx::Memory::base(i)==(uint64_t(word)<<8))return i+1;
    return 4;
}
inline bool near(unsigned count,const Gate &g){
    const unsigned base=g.ready()?g.words:0;
    return !g.rc && count>=base+1950 && count<=base+2468;
}
template<class Port> int advance(Port &io,Gate &gate){
    // The entire operation is confined to the first blanking interval.
    // The slot is pre-mapped and already in device ownership.
    if(gate.step!=1 || gate.rc || !io.between() || !io.address())return -1;
    gate.entry=1;gate.step=2;
    if(!io.between() || !io.readback())return -2;
    gate.readback=1;
    if(!io.between() || !io.update())return -3;
    gate.update=1;gate.step=3;
    if(!io.between() || !io.resetPacket())return -4;
    gate.strobe=1;gate.step=4;
    return 0;
}
}
}
