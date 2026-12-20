// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only status words. No frames or device commands are generated.
#include "K70CameraStreamIrq.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
using namespace K70Slot2;
using namespace K70Slot2::StreamIrq;
struct Port {
    Journal *j=nullptr;
    unsigned v[0x600/4]{},b=0,c=0,f=0,acks=0,commits=0,masks=0,g=1;
    unsigned bad=0;
    bool live=true;
    uint64_t time=1;
    void mask(){++masks;}
    bool valid(){return live;}
    unsigned epoch(){return g;}
    unsigned faults(){return f;}
    uint64_t ticks(){return time++;}
    unsigned csid(unsigned reg){assert(!(reg&3) && reg<0x600);return v[reg/4];}
    unsigned vfe(unsigned reg){assert(reg==I::Consumed || reg==I::Bus);return reg==I::Bus?b:c;}
    bool clear(unsigned i,unsigned bits){
        if(j){assert(!j->close());j=nullptr;}
        assert(i<4 && bits && v[RdiIrq::status[i]/4]==bits);
        if(bad==i+1)return false;
        v[RdiIrq::status[i]/4]&=~bits;
        ++acks;return true;
    }
    bool commit(){++commits;return bad!=5;}
    void set(unsigned top,unsigned path,unsigned done=0){
        v[I::Top/4]=top;v[I::Rdi/4]=path;v[I::Rx/4]=0xff;v[I::Done/4]=done;
    }
};
static void trace(){
    Journal j{};Port p{};
    assert(!j.open(0) && j.open(1) && !j.open(1));
    p.set(I::TopPath,RdiArm::Update);assert(!j.interrupt(p));
    p.set(I::TopPath,0x10|PathInfo);p.v[RdiIrq::Qsof/4]=43;
    assert(!j.interrupt(p));
    p.set(I::TopPath,8);p.v[RdiIrq::Qeof/4]=44;
    assert(!j.interrupt(p));
    p.c=0x100000;p.set(I::TopDone,0,I::Group12);
    assert(!j.interrupt(p));
    assert(j.close() && !j.open(2) && !j.failure() && j.size()==4 && !j.late);
    RdiIrq::Timeline times{};times.gen=1;
    for(unsigned i=0;i<4;i++){
        RdiIrq::Observation o{};
        assert(j.records[i].event(o,1) && times.valid(o));
    }
    assert(times.previous==44 && p.commits==4 && !p.masks);
    unsigned prior=p.acks;
    assert(j.interrupt(p) && j.size()==4 && j.late==1 && p.acks==prior && p.masks==1);
}
static void resetTrial(unsigned fault){
    // qstaged2 IRQ metadata (no pixels). Reset access is owned only
    // across the first blank and the following SOF, once and on VC0.
    Journal j{};Port p{};
    assert(j.open(1) && !j.strobed(1,0));
    p.time=3333575158;
    p.set(0x100,0xe11dd0);p.v[I::Rx/4]=0x1ff;
    p.v[0x240/4]=5;p.v[RdiIrq::Qsof/4]=2666859854;
    p.v[0x220/4]=(43u<<16)|4100;p.v[0x228/4]=0x3a113a11;
    assert(!j.interrupt(p) && !j.strobed(1,0));
    p.time=3334329041;p.c=0x100000;p.set(0x2100,0xee8,0x4000);
    p.v[0x240/4]=2467;p.v[RdiIrq::Qeof/4]=2667463024;
    assert(!j.interrupt(p) && !j.strobed(2,0xff) && !j.strobed(1,ResetDone));
    if(fault!=1)assert(j.strobed(1,0xff) && !j.strobed(1,0xff));
    p.time=3334374993;p.set(0x100,0xe11dd0);p.v[I::Rx/4]=0x80001ff;
    p.v[0x240/4]=2472;p.v[RdiIrq::Qsof/4]=2667499761;
    p.v[Packet::Control/4]=Packet::Select;
    switch(fault){
        case 2:p.v[I::Rdi/4]|=ResetDone;break;
        case 3:p.v[I::Rx/4]|=1u<<19;break;
        case 4:p.v[I::Rx/4]&=~0x100u;break;
        case 5:p.v[I::Rdi/4]|=8;break;
        case 6:p.v[0x228/4]--;break;
        case 7:p.v[0x220/4]--;break;
        case 8:p.v[RdiIrq::Qeof/4]--;break;
        case 9:p.v[RdiIrq::Qsof/4]-=25000;break;
        case 10:p.v[0x240/4]=2467;break;
        case 11:p.c++;break;
        case 12:p.v[Packet::Control/4]=0;break;
        case 13:p.v[0x244/4]=1;break;
        case 14:p.f++;break;
        case 15:p.v[I::Rx/4]|=1u<<22;break;
        case 16:p.v[I::Rdi/4]|=1u<<18;break;
        case 17:p.v[I::Done/4]=I::Group12;break;
        case 18:p.time=3334329041;break;
        case 19:p.v[0x248/4]=1;break;
        case 20:p.b=1;break;
        case 21:p.v[0x240/4]=5000;break;
    }
    const unsigned writes=p.acks;
    int rc=j.interrupt(p);
    if(fault){
        assert(rc && j.failure() && p.acks==writes && p.masks && j.strobeState()!=2);return;
    }
    assert(!rc && j.strobeState()==2 && p.acks==writes+3 && j.records[2].strobeAck==1);
    p.set(0x2100,0xee8,0x4000);p.v[I::Rx/4]|=ResetDone;
    assert(j.interrupt(p) && p.acks==writes+3 && p.masks);
}
int main(){
    trace();
    for(unsigned i=0;i<=21;i++)resetTrial(i);
    std::puts("host RX strobe: one qualified second SOF, replay and 21 errors rejected");
    {
        // Same bits as the first actual ISR. Terminal SOF+EOF without
        // separate IRQs still cannot prove one complete frame.
        Port first{};Journal j{};assert(j.open(1));
        first.set(0x100,0xe11dd0);first.v[I::Rx/4]=0x1ff;
        first.v[RdiIrq::Qsof/4]=2663686417;
        assert(!j.interrupt(first) && j.size()==1 && j.close());
        assert(j.records[0].e.rdi==0xe11dd0 && j.records[0].written==11);
        RdiIrq::Observation one{};RdiIrq::Timeline series{};series.gen=1;
        assert(j.records[0].event(one,1) && series.valid(one) && series.first && !series.last);
        Port end{};end.set(0x2100,0xe11ff8,0x4000);end.v[I::Rx/4]=0x1ff;
        Sample terminal{};
        assert(!latch(end,terminal) && !acknowledge(end,terminal,true));
        assert(terminal.event(one,1) && !series.valid(one));
        for(unsigned b:{0x20000u,0x40000u,0x2000u,0x4000u,0x80000u,0x100000u}){
            terminal.e.rdi=0xe11dd0|b;
            assert(!terminal.known());
        }
    }
    unsigned rejects=0;
    for(unsigned bad=0;bad<7;++bad){
        Port p{};Sample a{};
        p.set(I::TopPath,16);
        p.v[I::Rx/4]=0x3ff;
        p.v[Packet::Control/4]=bad==1?Packet::Select:FrameTag::Select;
        p.v[FrameTag::Head/4]=bad==2?~0u:27u;
        p.v[FrameTag::Parity/4]=bad==3?~0u:9u;
        assert(!latch(p,a));
        if(bad==4)p.v[FrameTag::Head/4]++;
        if(bad==5)p.v[FrameTag::Parity/4]++;
        if(bad==6)p.v[Packet::Control/4]=0;
        if(bad)assert(acknowledge(p,a,false) && !p.acks && !p.commits);
        else assert(a.shortPacket.start() && a.shortPacket.id()==27 &&
                    !acknowledge(p,a,false) && p.commits==1 && p.acks==3);
    }
    std::puts("host short latch: 6 refused selector/metadata changes");
    for(unsigned i=0;i<4;i++)for(unsigned bit=0;bit<32;bit++){
        const unsigned allowed[]={Top,RxInfo,I::Group12,PathInfo|Events};
        if(allowed[i]&(1u<<bit))continue;
        Journal j{};Port p{};assert(j.open(1));
        p.set(I::TopPath,0x10);
        p.v[RdiIrq::status[i]/4]|=1u<<bit;
        assert(j.interrupt(p) && j.failure() && !p.acks && !p.commits && p.masks==1);
        ++rejects;
    }
    for(unsigned i=0;i<12;i++){
        Journal j{};Port p{};assert(j.open(1));
        p.set(I::TopPath|I::TopDone,8,I::Group12);p.c=0x100000;
        if(!i)p.g=2;
        if(i>0 && i<6)p.bad=i;
        if(i==6)p.b=1;
        if(i==7)p.f=1;
        if(i==8)p.live=false;
        if(i==9)p.v[0x244/4]=1;
        if(i==10)p.v[0x248/4]=1;
        if(i==11)p.time=0;
        assert(j.interrupt(p) && j.failure() && p.masks && j.close());
    }
    Journal full{};Port p{};assert(full.open(1));
    for(unsigned n=0;n<Limit;n++){
        p.set(I::TopPath,RdiArm::Update);
        assert(!full.interrupt(p));
    }
    assert(full.interrupt(p) && full.size()==Limit && full.failure() && p.masks);
    Journal closing{};Port h{};assert(closing.open(1));
    h.j=&closing;h.set(I::TopPath,8);
    assert(!closing.interrupt(h) && closing.state()==Journal::Closed && closing.size()==1);
    std::printf("host CSID journal: %u unknown bits rejected, 12 faults, full and closing gates\n",rejects);
}
