// SPDX-License-Identifier: BSD-2-Clause-Patent
// The wrapper and decoder are mapped separately, exactly one 4 KiB page
// each. No offset in one bank can index the other.
#pragma once
#include "K70CameraHeader.h"
namespace K70Slot2 {
namespace Packet {
static_assert(Link::Wrapper==0xacb6000 && Link::Decoder==0xacb7000 && Link::Offset==0x1000);
enum class Bank { Wrapper, Decoder, Vfe };
template<class Backend> struct HeaderPort {
    Backend &b;
    bool usable(){return b.valid();}
    unsigned wrapper(unsigned r){return (r==Link::Route || r==Link::Dual)?b.read(Bank::Wrapper,r):~0u;}
    unsigned peer(unsigned r){return (r==4 || r==8 || r==16 || r==20)?b.read(Bank::Wrapper,r):~0u;}
    unsigned csid(unsigned r){return !(r&3) && r<0xd00?b.read(Bank::Decoder,r):~0u;}
    unsigned vfe(unsigned r){return !(r&3) && r<=0x2574?b.read(Bank::Vfe,r):~0u;}
    void pause(){b.pause();}
    bool shut(){
        if(!usable() || csid(0)!=Csid::decoderVersion || csid(0x80)!=1 ||
           csid(Csid::VcDt) || csid(Csid::Ctrl) || vfe(0x2500)!=0x10 ||
           !Retired::address(vfe(0x2504)) || !Retired::consumed(vfe(0x2574)))return false;
        for(unsigned r:Link::Paths)if(csid(r) || csid(r+4))return false;
        return usable();
    }
    bool select(unsigned i,unsigned from,unsigned to){
        if(i>1 || !shut() || csid(Control) || csid(Status) || csid(0x7c) || csid(0xec) ||
           wrapper(Link::Dual) || csid(Csid::Ecc)!=1)return false;
        if(i==1){
            if(csid(Csid::Wires)!=Ingress::RxDphy || wrapper(0)!=from ||
               !((from==1 && to==Ingress::Camera) || (from==Ingress::Camera && to==1)))return false;
            return b.set(Bank::Wrapper,Link::Route,from,to);
        }
        if(wrapper(0)!=1 || csid(Csid::Wires)!=from ||
           !((from==Ingress::RxOff && to==Ingress::RxDphy) ||
             (from==Ingress::RxDphy && to==Ingress::RxOff)))return false;
        return b.set(Bank::Decoder,Csid::Wires,from,to);
    }
    bool selector(unsigned from,unsigned to){
        if(!shut() || wrapper(Link::Route)!=Ingress::Camera || wrapper(Link::Dual) ||
           csid(Csid::Wires)!=Ingress::RxDphy || csid(Csid::Ecc)!=1 || csid(Control)!=from ||
           !((!from && to==Select) || (from==Select && !to)))return false;
        return b.set(Bank::Decoder,Control,from,to);
    }
};
}
}
