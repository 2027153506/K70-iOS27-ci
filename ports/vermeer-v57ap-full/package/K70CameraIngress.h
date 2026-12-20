// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer full CSID0 only. Select DPHY2 on four lanes while every data
// path is disabled, validate the wrapper, then restore both selectors.
// The executing port must not provide a way to start CSID, PHY or VFE.
#pragma once
#include "K70CameraLink.h"
namespace K70Slot2 {
namespace Ingress {
constexpr unsigned Camera=Link::Internal|Link::Output;
constexpr unsigned RxOff=Csid::disconnected,RxDphy=Csid::laneWord;
static_assert((RxDphy^RxOff)==(3u<<20) && Camera==0x101,"only DPHY2 and internal IFE");
struct Evidence {
    int rc,close;
    unsigned stage,attempted,verified,restored;
    unsigned before[2],after[2],live[2],peer[4];
};
template<class Port, bool Programmed=false> struct Switch {
    Port &io;Evidence &s;
    bool changed[2]={};
    bool quiet(unsigned path,unsigned input){
        if(!io.usable() || !io.shut() || io.csid(0)!=Csid::decoderVersion ||
           io.csid(0x80)!=1 || io.vfe(0x2500)!=0x10 || !Retired::consumed(io.vfe(0x2574)))return false;
        constexpr unsigned regs[]={0x7c,0x8c,0x90,0x9c,0xa0,0xec,0xf0};
        for(unsigned reg:regs)if(io.csid(reg))return false;
        for(unsigned i=0;i<Csid::Words;++i)
            if(io.csid(Csid::pathSetup[i].offset)!=(Programmed?Csid::pathSetup[i].value:Csid::idlePath[i]))return false;
        if constexpr(Programmed)if(!io.geometryReady())return false;
        Link::State k={};
        if(k.read(io) || k.active || k.commands || k.other || k.dual || k.ecc!=1 ||
            k.route!=path || k.rx!=input)return false;
        for(unsigned a:k.irq)if(a)return false;
        // Sibling wrapper registers have independent fields. Never write them.
        return io.peer(4)==1 && io.peer(8)==1 && !io.peer(16) && !io.peer(20) && io.shut();
    }
    bool transition(unsigned i,unsigned from,unsigned to){
        if(i>=2 || !io.usable() || !io.shut())return false;
        const unsigned before=i?io.wrapper(Link::Route):io.csid(Csid::Wires);
        if(before!=from)return false;
        if(i){
            if(!((from==1 && to==Camera) || (from==Camera && to==1)))return false;
        }else if(!((from==RxOff && to==RxDphy) || (from==RxDphy && to==RxOff)))return false;
        ++s.attempted;
        if(!io.select(i,from,to) || !io.usable())return false;
        return to==(i?io.wrapper(Link::Route):io.csid(Csid::Wires));
    }
    int start(){
        if(s.stage || s.attempted || changed[0] || changed[1] || !io.usable() || !io.shut())return -1;
        s.stage=1;
        s.before[0]=io.csid(Csid::Wires);s.before[1]=io.wrapper(Link::Route);
        constexpr unsigned peers[]={4,8,16,20};
        for(unsigned i=0;i<4;i++)s.peer[i]=io.peer(peers[i]);
        if(!quiet(1,RxOff))return -2;
        io.pause();
        if(!quiet(1,RxOff) || s.before[0]!=RxOff || s.before[1]!=1 ||
           s.peer[0]!=1 || s.peer[1]!=1 || s.peer[2] || s.peer[3])return -3;
        s.stage=2;changed[0]=true;
        if(!transition(0,RxOff,RxDphy))return -4;
        s.live[0]=io.csid(Csid::Wires);
        if(!quiet(1,RxDphy))return -5;
        ++s.verified;s.stage=3;changed[1]=true;
        if(!transition(1,1,Camera))return -6;
        s.live[1]=io.wrapper(Link::Route);
        io.pause();
        if(!quiet(Camera,RxDphy))return -7;
        ++s.verified;s.stage=4;
        return 0;
    }
    int stop(){
        if(!changed[0] && !changed[1])return 0;
        if(!io.usable() || !io.shut())return -8;
        if(changed[1]){
            if(io.wrapper(Link::Route)!=1 &&
               (!quiet(Camera,RxDphy) || !transition(1,Camera,1)))return -9;
            if(!quiet(1,RxDphy))return -10;
            s.after[1]=io.wrapper(Link::Route);
            if(s.after[1]!=1)return -11;
            changed[1]=false;++s.restored;
        }
        if(changed[0]){
            if(io.csid(Csid::Wires)!=RxOff &&
               (!quiet(1,RxDphy) || !transition(0,RxDphy,RxOff)))return -12;
            if(!quiet(1,RxOff))return -13;
            s.after[0]=io.csid(Csid::Wires);
            if(s.after[0]!=RxOff)return -14;
            changed[0]=false;++s.restored;
        }
        return 0;
    }
};
}
}
