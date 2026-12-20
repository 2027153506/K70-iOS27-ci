// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer, full CSID0 RDI0 only. Never derive WM completion from a VFE
// interrupt. Do not service a different path, reset or an earlier stream.
#pragma once
#include "K70CameraRdiArm.h"
namespace K70Slot2 {
namespace RdiIrq {
namespace I=K70Imx::Irq780;
constexpr unsigned Commit=0x14, Qsof=0x594, Qeof=0x5a4, Shape=0x588, Ping=0x520, Pong=0x524;
constexpr unsigned MaxDepth=32;
struct Observation {
    K70Imx::Edge edge;
    uint64_t first,last;
    unsigned generation,shape,ping,pong;
};
// The status register can include unrelated latched sources even though
// their gates are closed. A mixed or empty interrupt cannot retire an IOVA.
inline bool subscribed(const K70Imx::Edge &e){
    if(!e.tick || !e.top || (e.top&~RdiArm::Sources) || (e.done&~I::Group12) ||
       (e.rdi&~RdiArm::Rdi) || (e.rx&~I::RxErrors))return false;
    if(bool(e.top&I::TopPath)!=bool(e.rdi) ||
       bool(e.top&I::TopDone)!=bool(e.done) ||
       bool(e.top&RdiArm::RxTop)!=bool(e.rx))return false;
    return true;
}
template<class IO> inline bool stamp(IO &io,unsigned off,uint64_t &out){
    const unsigned high=io.csid(off+4);
    const unsigned low=io.csid(off);
    if(io.csid(off+4)!=high)return false;
    out=(uint64_t(high)<<32)|low;
    return true;
}
template<class IO> inline bool same(IO &io,const K70Imx::Edge &e,unsigned g){
    return io.current(g) && io.csid(I::Top)==e.top && io.csid(I::Rx)==e.rx &&
        io.csid(I::Done)==e.done && io.csid(I::Rdi)==e.rdi &&
        io.vfe(I::Bus)==e.bus && (!e.done || io.vfe(I::Consumed)==e.consumed) &&
        io.faults()==e.faults && io.csid(I::Top)==e.top && io.current(g);
}
// Called only with this CSID exclusively owned and a permanently registered
// SPI. All registers and memory must be wired before the SPI is enabled.
// The port has exactly four scoped W1C operations and a common commit.
template<class IO> int capture(IO &io,unsigned g,Observation &o){
    if(!g || o.generation || o.edge.tick || !io.current(g))return -1;
    Observation now={};now.generation=g;
    auto &e=now.edge;
    if(!e.latch(io,g) || !subscribed(e))return -2;
    if(e.unsafe() || e.bus)return -3;
    const unsigned path=e.rdi&I::PathBits;
    if((path && e.done) || path==I::PathBits || (e.done && !e.consumed))return -4;
    if((path || e.done) && !stamp(io,Qsof,now.first))return -5;
    if((path==8 || e.done) && !stamp(io,Qeof,now.last))return -6;
    if(e.done){
        now.shape=io.csid(Shape);
        now.ping=io.csid(Ping);
        now.pong=io.csid(Pong);
    }
    if(!same(io,e,g))return -7;
    const unsigned bits[]={e.top,e.rx,e.done,e.rdi};
    for(unsigned i=0;i<4;++i)if(bits[i]){
        if(!io.current(g) || !io.clear(g,i,bits[i]))return -8;
    }
    if(!io.current(g) || !io.commit(g) || !io.current(g) || io.faults() || !io.current(g))return -9;
    o=now;
    return 0;
}
// Keep wall-clock units independent: Edge::tick is time of interrupt,
// the sensor path timestamps below are raw hardware counter readings.
struct Timeline {
    uint64_t first=0,last=0,previous=0,arrival=0;
    unsigned gen=0;
    bool valid(const Observation &o){
        const auto &e=o.edge;
        if(!o.generation || gen!=o.generation || !subscribed(e) || e.unsafe() || e.bus ||
           e.tick<=arrival || (e.done && (e.rdi&I::PathBits)))return false;
        switch(e.rdi&I::PathBits){
        case 0x10:
            if(!o.first || first || last || o.first<=previous || o.last)return false;
            first=o.first;break;
        case 8:
            if(!first || last || first!=o.first || o.last<=first)return false;
            last=o.last;break;
        case 0:
            if(e.done){
                if(!e.consumed || !first || !last || o.first!=first || o.last!=last)return false;
                previous=last;first=last=0;
            }else if(!e.rdi || e.rdi!=RdiArm::Update || o.first || o.last)return false;
            break;
        default:return false;
        }
        arrival=e.tick;return true;
    }
};
}
}
