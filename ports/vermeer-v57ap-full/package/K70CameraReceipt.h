// SPDX-License-Identifier: BSD-2-Clause-Patent
// Metadata only. Called by the owner after the journal is closed and the
// payload has been checked. Never use DMA addresses as camera identifiers.
#pragma once
#include "K70CameraArrival.h"
#include "K70Imx355Memory.h"
namespace K70Slot2 {
namespace Receipt {
struct Stamp {
    K70Imx::Completed completed;
    uint64_t qStart,qEnd;
    FrameTag::Tag wire;
};
struct Pair {
    Stamp frame[2];
    unsigned n;
    FrameTag::Pair numbering;
    // IRQ observations are absolute host ticks. The two hardware
    // counters are kept out of the presentation-time clock domain.
    bool collect(const StreamIrq::Journal &j,const Arrival::Sequence &t,
                 const K70Imx::ModeReceipt &mode,unsigned gen,unsigned verified){
        using namespace K70Imx;
        if(!gen || n || verified!=2 || !mode.orientationRead || mode.orientation>3 ||
           !mode.standby || !mode.patternOff || mode.wrote!=ModeCount || mode.verified!=ModeCount ||
           mode.firstFault || j.gen!=gen || j.failure() || j.late ||
           j.state()!=StreamIrq::Journal::Closed || !t.closed() || t.seen!=2 ||
           j.size()<4 || j.size()>StreamIrq::Limit)return false;
        Pair p{};
        uint64_t prev=0;
        unsigned joined=0;
        for(unsigned i=0;i<j.size();i++){
            const auto &s=j.records[i];const auto &e=s.e;
            const auto mask=1u|(e.rx?2u:0u)|(e.done?4u:0u)|(e.rdi?8u:0u);
            if(s.result || s.pre!=e.top || s.post || !s.line() || e.unsafe() ||
               s.written!=mask || e.tick<=prev)return false;
            prev=e.tick;
            const unsigned kind=e.rdi&Irq780::PathBits;
            if(!kind && !e.done && (e.rdi&RdiArm::Update))continue;
            if(p.n==2)return false;
            auto &f=p.frame[p.n];auto &c=f.completed;auto &a=c.times;
            if(kind==16){
                if(!s.first || a.sof || e.done || !(e.rx&Packet::Event) ||
                   (s.last && (!p.n || s.last!=p.frame[p.n-1].qEnd)) ||
                   !(e.rx&FrameTag::Status) || !s.shortPacket.start())return false;
                if(p.n && (s.first<=p.frame[0].qEnd || s.first-p.frame[0].qStart<630000 ||
                           s.first-p.frame[0].qStart>650000))return false;
                a.sof=e.tick;f.qStart=s.first;f.wire=s.shortPacket;continue;
            }
            if(!a.sof || f.qStart!=s.first || s.last<=s.first ||
               s.last-s.first!=t.ticks[p.n] || s.last-s.first<590000 ||
               s.last-s.first>620000 || t.usec[p.n]<30000 || t.usec[p.n]>33000)return false;
            if(kind==8 && !a.eof){
                a.eof=e.tick;f.qEnd=s.last;
                if(!e.done)continue;
                ++joined;
            }else if(kind || !a.eof || f.qEnd!=s.last)return false;
            if(e.done!=Irq780::Group12 ||
               (uint64_t(e.consumed)<<8)!=Memory::base(p.n))return false;
            a.dma=e.tick;
            c.epoch=gen;c.index=p.n;c.sequence=p.n+1;c.length=Bytes;c.orientation=mode.orientation;
            if(!ordered(c))return false;
            ++p.n;
        }
        if(p.n!=2 || joined!=t.together || t.single+joined!=2 ||
           prev!=t.priorTick || p.frame[1].qEnd!=t.previous || p.frame[1].qStart!=t.priorFirst ||
           p.frame[1].completed.times.sof<=p.frame[0].completed.times.dma)return false;
        p.numbering=FrameTag::match(p.frame[0].wire,p.frame[1].wire);
        if(p.numbering!=FrameTag::Pair::Adjacent && p.numbering!=FrameTag::Pair::Disabled)return false;
        *this=p;
        return true;
    }
};
}
}
