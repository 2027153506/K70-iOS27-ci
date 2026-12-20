// SPDX-License-Identifier: BSD-2-Clause-Patent
// The only two consumers required from the shared CPHY_RX clock are
// CSIPHY2 and CSID_CSIPHY_RX. All eight sibling votes must stay off.
#pragma once
#include "K70CameraDual.h"
namespace K70Slot2 {
namespace Receiver {
constexpr unsigned Cmd=Front::root[0],A=Front::gate[0],B=Front::gate[2];
constexpr unsigned Config=(1u<<20)|(1u<<8)|5;
static_assert(Cmd==0x11290 && A==0x15d1c && B==0x15ab4 && B==Rx::peer[0] && Config==0x100105);
struct Result {
    unsigned step,attempt,active,checks,unwound,first,after,on[2],off[2],selected,retired;
    int rc,close;
};
template<class Pair,bool AllowSensor=false> struct Joint {
    Pair &p;
    Result &s;
    bool selected=false;
    unsigned claims=0;
    bool sourced=false;
    bool mclk(){
        const unsigned v=p.b.cc(Branch[5]);
        if constexpr(AllowSensor){
            if(sourced)return claims==3 && selected && s.step==4 && !s.rc && !s.close &&
                p.g.opened && p.g.gates==6 && p.g.r.loaded && (v&(ClkOff|1))==1 &&
                (p.b.cc(Roots[4]+4)&ConfigMask)==1;
        }
        return !sourced && v==ClkOff;
    }
    bool peers(){
        for(auto gate:Rx::peer)if(gate!=B && (p.b.cc(gate)&1))return false;
        return true;
    }
    bool powered(){
        if(!p.timerLive || !p.coreLive || !p.timer.root || !p.timer.gate || !p.core.root || !p.core.gate ||
           p.s.steps!=4 || p.s.shutdown || !p.stable() || !peers() ||
           !mclk() || (p.b.cc(Branch[2])&(ClkOff|1))!=1)return false;
        for(unsigned j=1;j<3;j++){
            const auto cmd=Front::root[j],gate=Front::gate[2*j-1];
            if((p.b.cc(cmd)&(ClkOff|3)) || p.b.cc(cmd+4)!=(j==1?Rate::TimerCfg:0x100105u) ||
              (p.b.cc(gate)&(ClkOff|1))!=1)return false;
        }
        return p.stable();
    }
    bool matches(unsigned mask){
        if(mask==2 || mask>3 || !powered())return false;
        for(unsigned i=0;i<2;i++){
            const auto v=p.b.cc(i?B:A);
            if(mask&(1u<<i)){if((v&(ClkOff|1))!=1)return false;}
            else if(v!=ClkOff)return false;
        }
        if(p.b.cc(Cmd+4)!=(selected?Config:0u))return false;
        return (mask?!(p.b.cc(Cmd)&(ClkOff|3)):p.b.cc(Cmd)==ClkOff) && powered();
    }
    bool stable(){
        return claims==3 && selected && matches(3);
    }
    int start(){
        if(s.step || selected || claims || s.attempt || !matches(0))return -1;
        s.step=1;p.b.wait();
        if(!matches(0))return -2;
        s.first=p.b.cc(Cmd);selected=true;
        if(!p.g.root(Cmd,Config))return -3;
        s.selected=p.b.cc(Cmd+4);
        if(!matches(0))return -4;
        s.step=2;
        for(unsigned i=0;i<2;i++){
            const unsigned gate=i?B:A;
            const unsigned bit=1u<<i;
            if(!matches(bit-1))return -5;
            s.attempt|=bit;bool took=false;
            const bool ok=p.g.gate(gate,true,false,&took);
            if(took)claims|=bit;
            s.on[i]=p.b.cc(gate);
            if(!ok || !took || !matches((bit<<1)-1))return -6;
            s.active|=bit;
        }
        s.step=3;
        for(unsigned j=0;j<3;j++){
            p.b.wait();
            if(!stable())return -7;
            ++s.checks;
        }
        s.step=4;return 0;
    }
    int stop(){
        if(sourced)return -15;
        if(!selected && !claims)return 0;
        if(!up(p.b.cc(Top),p.b.cc(TopCfg)))return -8;
        for(unsigned j=2;j;){
            const unsigned i=--j,gate=i?B:A,bit=1u<<i;
            if(!(claims&bit))continue;
            if((p.b.cc(gate)&1) && !p.g.gate(gate,false))return -9;
            s.off[i]=p.b.cc(gate);
            if(s.off[i]!=ClkOff)return -10;
            claims&=~bit;s.unwound|=bit;
        }
        const unsigned cfg=p.b.cc(Cmd+4);
        if(!selected || !peers() || p.b.cc(A)!=ClkOff || p.b.cc(B)!=ClkOff ||
           (cfg!=Config && cfg) || p.b.cc(Cmd)!=ClkOff)return -11;
        if(!p.g.root(Cmd,0))return -12;
        s.after=p.b.cc(Cmd);s.retired=p.b.cc(Cmd+4);
        if(s.after!=ClkOff || s.retired || !peers())return -13;
        selected=false;
        return matches(0)?0:-14;
    }
};
}
}
