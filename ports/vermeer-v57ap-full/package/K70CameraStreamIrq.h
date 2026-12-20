// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exclusive CSID0 / RDI0 cohort. Preserve every latched status word.
// Informational lane/input bits can latch without their IRQ masks. An
// unexpected, unowned, or error source is never acknowledged as a frame.
#pragma once
#include "K70CameraIrqPort.h"
#include "K70CameraFrameTag.h"
namespace K70Slot2 {
namespace StreamIrq {
namespace I=K70Imx::Irq780;
// The 780 FRAME_DROP_{EOF,EOL,SOL,SOF} markers are bits 5..8. They
// are separate from the dropped-frame status on bit 18. Retain raw bits.
// Never acknowledge group change, frame drop, malformed dimensions,
// overflow or CCIF fault as a normal boundary.
constexpr unsigned RxInfo=0x1ff,BoundaryInfo=0x1e0,Group1=0x10000;
// CSID780 CSI2_RX status 0x9c bit 27 is RST_DONE. The same bit
// in RDI0 status 0xec is a width violation and must remain fatal.
constexpr unsigned ResetDone=1u<<27;
static_assert(!(ResetDone&(RxInfo|I::RxErrors|FrameTag::Status)) && !(ResetDone&0xe19ff8));
constexpr unsigned PathInfo=0x601e00|0x8000|Group1|BoundaryInfo;
static_assert((PathInfo&0x60000)==0,"group change and frame drop are not informational");
constexpr unsigned Top=I::TopPath|I::TopDone|RdiArm::RxTop;
constexpr unsigned Events=I::PathBits|RdiArm::Update;
constexpr unsigned Limit=16;
static_assert(!(PathInfo&(Events|I::RdiErrors)) && !(RxInfo&I::RxErrors),"reject errors");
struct Sample {
    K70Imx::Edge e;
    uint64_t first,last;
    unsigned ping,pong,shape,count,errors,crc,pre,post,written,header,footer;
    int result;
    FrameTag::Tag shortPacket;
    unsigned strobeAck;
    unsigned allowedRx()const{
        return RxInfo|(shortPacket.seen==1?FrameTag::Status:0u)|(strobeAck==1?ResetDone:0u);
    }
    bool known()const{
        return e.tick && !(e.top&~Top) && !(e.rx&~allowedRx()) && !(e.rdi&~(PathInfo|Events)) &&
            !(e.done&~I::Group12) && !e.bus && !e.faults && !errors && !crc;
    }
    bool line()const{
        return known() && (e.top&(I::TopDone|I::TopPath)) &&
            bool(e.top&I::TopDone)==bool(e.done) &&
            bool(e.top&I::TopPath)==bool(e.rdi&Events) &&
            (!(e.top&RdiArm::RxTop) || e.rx);
    }
    // Called only on the owner thread, after the producer has closed.
    // The original raw words above remain unmodified in the journal.
    bool event(RdiIrq::Observation &o,unsigned gen)const{
        if(!gen || result || !line())return false;
        o={};o.generation=gen;o.edge=e;
        o.edge.rx=0;
        o.edge.top&=I::TopDone|I::TopPath;
        o.edge.rdi&=Events;
        if((o.edge.rdi&I::PathBits) || e.done)o.first=first;
        if((o.edge.rdi&8) || e.done)o.last=last;
        if(e.done){o.ping=ping;o.pong=pong;o.shape=shape;}
        return RdiIrq::subscribed(o.edge);
    }
};
template<class IO> int latch(IO &io,Sample &a){
    if(!io.valid())return -1;
    a.e.tick=io.ticks();
    a.e.top=io.csid(I::Top);
    a.e.rx=io.csid(I::Rx);
    a.e.rdi=io.csid(I::Rdi);
    a.e.done=io.csid(I::Done);
    a.e.bus=io.vfe(I::Bus);
    a.e.consumed=io.vfe(I::Consumed);
    a.e.faults=io.faults();
    a.pre=io.csid(I::Top);
    a.count=io.csid(0x240);a.errors=io.csid(0x244);a.crc=io.csid(0x248);
    if(a.e.rx&0x100){a.header=io.csid(0x220);a.footer=io.csid(0x228);}
    if((a.e.rx&FrameTag::Status) && io.csid(Packet::Control)==FrameTag::Select){
        auto &p=a.shortPacket;
        p.header=io.csid(FrameTag::Head);p.ecc=io.csid(FrameTag::Parity);
        if(io.csid(FrameTag::Head)==p.header && io.csid(FrameTag::Parity)==p.ecc &&
           io.csid(Packet::Control)==FrameTag::Select && p.ecc!=~0u && p.header!=~0u)p.seen=1;
    }
    a.ping=io.csid(RdiIrq::Ping);a.pong=io.csid(RdiIrq::Pong);a.shape=io.csid(RdiIrq::Shape);
    if(!RdiIrq::stamp(io,RdiIrq::Qsof,a.first) || !RdiIrq::stamp(io,RdiIrq::Qeof,a.last))return -2;
    return io.valid()?0:-3;
}
template<class IO> int acknowledge(IO &io,Sample &a,bool idle){
    if(!io.valid() || !a.known() || (!idle && !a.line()) || a.written || a.pre!=a.e.top ||
       io.faults() || io.csid(I::Top)!=a.e.top || io.csid(I::Done)!=a.e.done ||
       io.vfe(I::Bus) || io.vfe(I::Consumed)!=a.e.consumed)return -4;
    // New informational bits can arrive while reading an active line.
    // Acknowledge only the sampled subset. Never clear a new event.
    auto rx=io.csid(I::Rx),path=io.csid(I::Rdi);
    if((rx&a.e.rx)!=a.e.rx || (path&a.e.rdi)!=a.e.rdi ||
       (rx&~a.allowedRx()) || ((path^a.e.rdi)&~PathInfo) ||
       (a.shortPacket.seen && (io.csid(Packet::Control)!=FrameTag::Select ||
        io.csid(FrameTag::Head)!=a.shortPacket.header || io.csid(FrameTag::Parity)!=a.shortPacket.ecc)) ||
       io.csid(I::Top)!=a.e.top || !io.valid())return -5;
    const unsigned bits[]={a.e.top,a.e.rx,a.e.done,a.e.rdi};
    for(unsigned i=0;i<4;i++)if(bits[i]){
        if(!io.clear(i,bits[i]))return -6;
        a.written|=1u<<i;
    }
    if(a.written && !io.commit())return -7;
    a.post=io.csid(I::Top);
    return io.valid() && !io.faults()?0:-8;
}
// One permanent producer. No callbacks, heap access, or data pointers.
// Reading any sample requires publication of its slot. On failure mask
// first and retain the failing observation, including the unmodified bits.
struct Journal {
    enum Gate:unsigned {Closed,Open,Inside,Closing};
    unsigned gate,count,gen,late;
    unsigned rearm;
    int error;
    Sample records[Limit];
    unsigned state()const{return __atomic_load_n(&gate,__ATOMIC_ACQUIRE);}
    unsigned size()const{return __atomic_load_n(&count,__ATOMIC_ACQUIRE);}
    int failure()const{return __atomic_load_n(&error,__ATOMIC_ACQUIRE);}
    bool open(unsigned g){
        if(!g || gen || state()!=Closed || count || error || late || rearm)return false;
        gen=g;__atomic_store_n(&gate,unsigned(Open),__ATOMIC_RELEASE);return true;
    }
    unsigned strobeState()const{return __atomic_load_n(&rearm,__ATOMIC_ACQUIRE);}
    // The worker publishes this only after the actual write and I/O
    // barrier. Never infer ownership solely from a hardware status bit.
    bool strobed(unsigned generation,unsigned before){
        if(!generation || generation!=gen || state()!=Open || size()!=2 ||
           before&~RxInfo || failure() || __atomic_load_n(&late,__ATOMIC_ACQUIRE))return false;
        const auto &a=records[0],&b=records[1];
        if(!a.line() || !b.line() || a.result || b.result || a.written!=11 || b.written!=15 ||
           a.post || b.post || (a.e.rdi&24)!=16 || (b.e.rdi&24)!=8 ||
           a.e.done || b.e.done!=I::Group12 || !b.e.consumed || !a.first ||
           b.first!=a.first || b.last<=a.first || b.last-a.first<590000 || b.last-a.first>620000 ||
           b.count<2466 || b.count>2468)return false;
        unsigned idle=0;
        return __atomic_compare_exchange_n(&rearm,&idle,1u,false,__ATOMIC_RELEASE,__ATOMIC_RELAXED);
    }
    bool fence(const Sample &s)const{
        if(state()!=Inside || size()!=2 || strobeState()!=1 || failure() ||
           __atomic_load_n(&late,__ATOMIC_ACQUIRE) || s.written || s.strobeAck ||
           !(s.e.rx&ResetDone) || !(s.e.rx&Packet::Event) || s.e.done ||
           s.e.top!=I::TopPath || (s.e.rdi&24)!=16 || s.e.faults || s.e.bus ||
           s.e.rdi&~(PathInfo|Events) || s.errors || s.crc)return false;
        const auto &b=records[1];
        Packet::Raw p{s.count,0,0,s.header,0,s.footer};
        return p.completeLine() && s.first>b.last && s.last==b.last &&
            s.first-b.first>=630000 && s.first-b.first<=650000 &&
            s.e.tick>b.e.tick && s.e.consumed==b.e.consumed &&
            s.count>b.count && s.count-b.count<K70Imx::Height;
    }
    int fail(int rc){
        int none=0;__atomic_compare_exchange_n(&error,&none,rc,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
        return failure();
    }
    template<class IO> int interrupt(IO &io){
        unsigned before=Open;
        if(!__atomic_compare_exchange_n(&gate,&before,unsigned(Inside),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)){
            __atomic_add_fetch(&late,1u,__ATOMIC_RELEASE);io.mask();return fail(-9);
        }
        const auto i=size();
        int rc=failure();
        if(!rc && (i>=Limit || gen!=io.epoch()))rc=-10;
        if(!rc){
            auto &s=records[i];
            rc=latch(io,s);
            if(!rc && fence(s)){
                const auto selector=io.csid(Packet::Control);
                if((selector==Packet::Select || selector==FrameTag::Select) &&
                   io.csid(Packet::Header)==s.header && io.csid(Packet::Footer)==s.footer &&
                   !io.csid(Packet::Corrections) && !io.csid(Packet::CrcErrors))s.strobeAck=1;
            }
            if(!rc)rc=acknowledge(io,s,false);
            if(!rc && s.strobeAck){
                if((io.csid(I::Rx)&ResetDone) || !(s.written&2u))rc=-12;
                else __atomic_store_n(&rearm,2u,__ATOMIC_RELEASE);
            }
            s.result=rc;
            if(rc)fail(rc);
            __atomic_store_n(&count,i+1,__ATOMIC_RELEASE);
        }
        if(rc || failure()){io.mask();rc=fail(rc?rc:-11);}
        before=Inside;
        if(!__atomic_compare_exchange_n(&gate,&before,unsigned(Open),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
            __atomic_store_n(&gate,unsigned(Closed),__ATOMIC_RELEASE);
        return rc;
    }
    bool close(){
        unsigned s=state();
        if(s==Open && __atomic_compare_exchange_n(&gate,&s,unsigned(Closed),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
            return true;
        if(s==Inside)__atomic_compare_exchange_n(&gate,&s,unsigned(Closing),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
        return state()==Closed;
    }
};
}
}
