// SPDX-License-Identifier: BSD-2-Clause-Patent
// Passive timing readback with CSIPHY2 powered down. An unchanging value
// can be a reset default or a read-as-zero field, never proof of reception.
#pragma once
#include "K70CameraPhy.h"
namespace K70Slot2 {
namespace Settle {
constexpr unsigned reg[5]={0xe08,0x008,0x408,0x808,0xc08};
constexpr unsigned rate=720000000;
constexpr unsigned long long boardTiming=5600000000ULL,unit=200000000ULL;
constexpr unsigned ticks=boardTiming/unit;
static_assert(boardTiming%unit==0 && ticks==28 && reg[0]<Rx::Common,"vermeer DPHY2");
constexpr bool allowed(unsigned a){
    for(auto x:reg)if(a==x)return true;
    return false;
}
static_assert(!allowed(Rx::Lane) && !allowed(Rx::Ctrl) && !allowed(Rx::Common),"timing fields only");
template<class P> bool cold(P &p){
    if(!p.online() || !p.parked() || p.read(Rx::Common) || p.read(Rx::Ctrl) ||
       p.read(Rx::Lane) || p.read(Rx::Common+0x28))return false;
    for(unsigned j=0;j<Rx::IrqWords;j++)
        if(p.read(Rx::Status+4*j)!=255 || p.read(0x102c+4*j))return false;
    return p.online() && p.parked();
}
struct Census {
    unsigned data[2][5],done[2],same,outside;
    int rc;
    template<class P> int collect(P &p,const Rx::Identification &id,const Rx::Probe &off){
        if(done[0] || done[1] || id.rc || id.close || !id.cold || !id.restored || !id.verified ||
           id.count!=2 || id.raw[0]!=0x40010000 || id.raw[1]!=id.raw[0] || !off.maskedOff())return -1;
        for(unsigned pass=0;pass<2;pass++){
            if(pass)p.wait();
            if(!cold(p))return -2;
            for(unsigned i=0;i<5;i++){
                if(!p.online() || !p.parked() || !allowed(reg[i]))return -3;
                const auto v=p.read(reg[i]);
                data[pass][i]=v;++done[pass];
                if(v&~255u)outside|=1u<<i;
                if(pass && v==data[0][i])same|=1u<<i;
            }
            if(!cold(p))return -4;
        }
        if(outside)return -5;
        return same==31?0:-6;
    }
};
// The approved capture requires one known settle count in all five
// fields. This diagnostic never starts a lane. It only tests storage of
// the low bytes at their observed zero defaults and restores them.
struct Trial {
    unsigned step,attempted,verified,repaired,transfers;
    unsigned active[5],after[5],bad,seen;
    int rc,close;
    template<class P> bool consistent(P &p,unsigned mask){
        if(!cold(p))return false;
        for(unsigned i=0;i<5;i++){
            if(!p.online() || !p.parked())return false;
            unsigned v=p.read(reg[i]);
            if(v!=((mask&(1u<<i))?ticks:0u)){bad=reg[i];seen=v;return false;}
        }
        return cold(p);
    }
    template<class P> int apply(P &p,const Census &c){
        if(step || attempted || c.rc || c.same!=31 || c.outside ||
           c.done[0]!=5 || c.done[1]!=5)return -10;
        for(auto &series:c.data)for(unsigned v:series)if(v)return -11;
        step=1;
        for(unsigned i=0;i<5;i++){
            if(!consistent(p,verified))return -12;
            attempted|=1u<<i;
            ++transfers;
            if(!p.timingWrite(reg[i],0,ticks))return -13;
            if(!p.online() || !p.parked())return -14;
            active[i]=p.read(reg[i]);
            if(active[i]!=ticks){bad=reg[i];seen=active[i];return -15;}
            verified|=1u<<i;
        }
        step=2;
        p.wait();
        if(!consistent(p,31))return -16;
        step=3;return 0;
    }
    template<class P> int restore(P &p){
        if(!attempted)return 0;
        for(unsigned j=5;j>0;){
            const auto i=--j;
            if(!(attempted&(1u<<i)) || (repaired&(1u<<i)))continue;
            if(!cold(p))return -20;
            const unsigned current=p.read(reg[i]);
            if(current!=ticks && current!=0)return -21;
            if(current==ticks){
                ++transfers;
                if(!p.timingWrite(reg[i],ticks,0))return -22;
            }
            if(!p.online() || !p.parked())return -23;
            after[i]=p.read(reg[i]);
            if(after[i])return -24;
            repaired|=1u<<i;
        }
        return repaired==attempted && consistent(p,0)?0:-25;
    }
};
}
}
