// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer IFE0, full CSID0 and wrapper. Profile 8 reads only.
// Check every path sharing the PHY selector; a disabled RDI0
// is not enough to prove IPP, PPP and RDI1..4 are idle.
#pragma once
#include "K70CameraCsid.h"
namespace K70Slot2 {
namespace Link {
constexpr unsigned Wrapper=0xacb6000,Decoder=0xacb7000,Offset=Decoder-Wrapper;
constexpr unsigned Route=0,Dual=0xc,Internal=1,Output=0x100;
constexpr unsigned Paths[]={0x300,0xb00,0x500,0x600,0x700,0x800,0x900};
constexpr unsigned FrontIrq[]={0x34,0x38,0x44,0x48,0xc18,0xc1c,0xc28,0xc2c};
struct State {
    unsigned route,dual,rx,ecc,active,commands,other,irq[8];
    template<class IO> int read(IO &io){
        if(!io.usable() || io.csid(0)!=Csid::decoderVersion)return -1;
        route=io.wrapper(Route);dual=io.wrapper(Dual);
        rx=io.csid(Csid::Wires);ecc=io.csid(Csid::Ecc);
        active=commands=other=0;
        for(unsigned i=0;i<7;i++){
            unsigned v=io.csid(Paths[i]);
            if(v&Csid::PathOn)active|=1u<<i;
            if(v && i!=2)other|=1u<<i;
            if(io.csid(Paths[i]+4))commands|=1u<<i;
        }
        for(unsigned i=0;i<8;i++)irq[i]=io.vfe(FrontIrq[i]);
        if(!io.usable() || route==~0u || dual==~0u || rx==~0u || ecc==~0u)return -2;
        return 0;
    }
    bool equal(const State &s)const{
        if(route!=s.route || dual!=s.dual || rx!=s.rx || ecc!=s.ecc || active!=s.active ||
           commands!=s.commands || other!=s.other)return false;
        for(unsigned i=0;i<8;i++)if(irq[i]!=s.irq[i])return false;
        return true;
    }
};
struct Observation {
    State samples[2];
    unsigned seen;
    int rc;
    template<class IO> int observe(IO &io){
        if(seen)return -3;
        for(unsigned i=0;i<2;i++){
            if(i)io.pause();
            int ret=samples[i].read(io);
            if(ret)return ret;
            ++seen;
        }
        const State &s=samples[0];
        if(!s.equal(samples[1]))return -4;
        if(s.active || s.commands || s.rx!=Csid::disconnected || s.dual)return -5;
        if(s.irq[2] || s.irq[3] || s.irq[6] || s.irq[7])return -6;
        return 0;
    }
};
}
}
