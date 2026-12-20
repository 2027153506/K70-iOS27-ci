// SPDX-License-Identifier: BSD-2-Clause-Patent
// A single downstream clock. CSI2PHYTIMER uses PLL0_EVEN / 1.5.
// CSID uses PLL0_MAIN / 3 and requires a live IFE0 on XO. No RX
// branches, PHY controllers, lane selectors or decoder registers.
#pragma once
#include "K70CameraPhy.h"
namespace K70Slot2 {
namespace Rate {
constexpr unsigned TimerCmd=0x15bec,TimerGate=0x15d18,TimerCfg=(1u<<20)|(2u<<8)|2;
static_assert(TimerCmd==Front::root[1] && TimerGate==Front::gate[1] && TimerCfg==0x100202,
              "vermeer csi2phytimer");
struct Log {
    unsigned phase,cfg,active,command,stopped,final,ended,rooted,opened,restored;
    int rc,close;
};
template<class Io,class Owner,bool decoder=false,bool simultaneous=false> struct Dedicated {
    static constexpr unsigned Cmd=decoder?Front::root[2]:TimerCmd;
    static constexpr unsigned TargetGate=decoder?Front::gate[3]:TimerGate;
    static constexpr unsigned Config=decoder?0x100105:TimerCfg;
    static_assert(!decoder || (Cmd==0x13ca8 && TargetGate==0x13dd4),"CSID0, not CPHY_RX");
    Io &b;
    ClockSet<Io> &group;
    Owner &owner;
    Log &s;
    bool root=false,gate=false;
    bool separate(){
        if constexpr(simultaneous)return owner.neighbours(decoder);
        if(!group.opened || !up(b.cc(Top),b.cc(TopCfg)) ||
           (b.cc(Branch[2])&(ClkOff|1))!=1 || (b.cc(Branch[5])&1))return false;
        const unsigned domain=b.cc(Front::bank),cfg=b.cc(Front::bank+4);
        if(decoder){
            if(!up(domain,cfg) || !(domain&0x800) || b.cc(Front::root[3]+4)!=1 ||
               (b.cc(Front::root[3])&(ClkOff|3)))return false;
        }else if(!down(domain,cfg))return false;
        for(unsigned i=0;i<7;i++){
            const unsigned x=Front::gate[i];
            if(x==TargetGate)continue;
            if(decoder && i>=4){
                if((b.cc(x)&(ClkOff|1))!=1)return false;
            }else if(b.cc(x)&1)return false;
        }
        for(unsigned x:Rx::peer)if(b.cc(x)&1)return false;
        return !b.cc(0x3004) && !(b.cc(0x3000)&0x80000005u);
    }
    bool initial(){
        return owner.idx==0 && owner.stable() && separate() && b.cc(Cmd)==ClkOff && !b.cc(Cmd+4) && b.cc(TargetGate)==ClkOff;
    }
    bool stable(){
        return gate && root && owner.idx==0 && owner.stable() && separate() && (b.cc(TargetGate)&(ClkOff|1))==1 &&
            !(b.cc(Cmd)&(ClkOff|3)) && b.cc(Cmd+4)==Config;
    }
    int start(){
        if(s.phase || gate || root || !initial())return -1;
        s.phase=1;b.wait();if(!initial())return -2;
        s.rooted=1;root=true;
        if(!group.root(Cmd,Config))return -3;
        s.phase=2;s.cfg=b.cc(Cmd+4);
        if(!owner.stable() || !separate() || s.cfg!=Config || b.cc(TargetGate)!=ClkOff || b.cc(Cmd)!=ClkOff)return -4;
        bool taken=false;
        bool ok=group.gate(TargetGate,true,false,&taken);
        gate=taken;s.opened=unsigned(taken);
        s.phase=3;s.active=b.cc(TargetGate);s.command=b.cc(Cmd);
        if(!ok || !stable())return -5;
        b.wait();if(!stable())return -6;
        s.phase=4;return 0;
    }
    int stop(){
        if(!root && !gate)return 0;
        if(!up(b.cc(Top),b.cc(TopCfg)))return -7;
        if(gate && (b.cc(TargetGate)&1) && !group.gate(TargetGate,false))return -8;
        s.stopped=b.cc(TargetGate);
        if(s.stopped!=ClkOff)return -9;
        gate=false;
        const unsigned v=b.cc(Cmd+4);
        if(!root || (v!=Config && v) || b.cc(Cmd)!=ClkOff || !separate())return -10;
        if(!group.root(Cmd,0))return -11;
        s.final=b.cc(Cmd+4);s.ended=b.cc(Cmd);
        if(s.final || s.ended!=ClkOff)return -12;
        root=false;s.restored=1;return 0;
    }
};
template<class Io,class Owner> using Timer=Dedicated<Io,Owner,false>;
template<class Io,class Owner> using Decoder=Dedicated<Io,Owner,true>;
}
}
