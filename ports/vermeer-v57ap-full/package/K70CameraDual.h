// SPDX-License-Identifier: BSD-2-Clause-Patent
// Joint clock check with both independently proven parents. No external
// signal: the shared RX selector and gate, the MCLK pad, the PHY and the
// RDI data path stay untouched. MM/MXC power remains with the video owner.
#pragma once
#include "K70CameraTimer.h"
#include "K70Imx355Island.h"
namespace K70Slot2 {
namespace Dual {
struct State {
    Rate::Log timer,core;
    unsigned steps,verified,shutdown;
    int rc,close;
};
template<class Io,class Owner,class Island> struct Pair {
    Io &b;
    ClockSet<Io> &g;
    Owner &source0,&source3;
    Island &ife;
    State &s;
    static constexpr unsigned idx=0;
    bool timerLive=false,coreLive=false;
    Rate::Dedicated<Io,Pair,false,true> timer{b,g,*this,s.timer};
    Rate::Dedicated<Io,Pair,true,true> core{b,g,*this,s.core};
    bool fabric(){
        if(!g.opened || g.global!=6)return false;
        for(unsigned i=0;i<6;i++){
            const auto value=b.gcc(Gates[i]);
            if(value==~0u || !(value&1) || ((value^g.r.globalRunning[i])&3) ||
               (i<4 && !(value&2) && (value&ClkOff)))return false;
        }
        return true;
    }
    bool stable(){
        return fabric() && source0.idx==0 && source3.idx==1 && source0.stable() &&
               source3.stable() && ife.stable() && b.cc(Front::root[3]+4)==IFE::Island<Io>::Rate466;
    }
    bool neighbours(bool decoder){
        if(!g.opened || !up(b.cc(Top),b.cc(TopCfg)) || (b.cc(Branch[2])&(ClkOff|1))!=1 ||
           b.cc(Branch[5])!=ClkOff || b.cc(Front::root[0])!=ClkOff || b.cc(Front::root[0]+4) ||
           b.cc(Front::gate[0])!=ClkOff || b.cc(Front::gate[2])!=ClkOff || !ife.stable())return false;
        for(unsigned off:Rx::peer)if(b.cc(off)&1)return false;
        if(decoder && !timerLive)return false;
        auto cmd=decoder?Rate::TimerCmd:Front::root[2];
        auto gate=decoder?Rate::TimerGate:Front::gate[3];
        if(decoder?timerLive:coreLive){
            const auto expected=decoder?Rate::TimerCfg:0x100105u;
            return !(b.cc(cmd)&(ClkOff|3)) && b.cc(cmd+4)==expected &&
                (b.cc(gate)&(ClkOff|1))==1 && (decoder?timer.root && timer.gate:core.root && core.gate);
        }
        return b.cc(cmd)==ClkOff && !b.cc(cmd+4) && b.cc(gate)==ClkOff;
    }
    bool both(){
        if(!timerLive || !coreLive || !timer.stable() || !core.stable() || !stable())return false;
        ++s.verified;return true;
    }
    int start(){
        if(s.steps || s.shutdown || !stable() || !neighbours(false))return -1;
        s.steps=1;
        s.timer.rc=timer.start();
        if(s.timer.rc || !timer.stable())return -2;
        timerLive=true;s.steps=2;
        s.core.rc=core.start();
        if(s.core.rc)return -3;
        coreLive=true;s.steps=3;
        if(!both())return -4;
        b.wait();
        if(!both())return -5;
        s.steps=4;
        return 0;
    }
    int stop(){
        if(s.shutdown)return -6;
        s.core.close=core.stop();
        if(s.core.close || core.root || core.gate)return -7;
        coreLive=false;
        s.shutdown=1;
        s.timer.close=timer.stop();
        if(s.timer.close || timer.root || timer.gate)return -8;
        timerLive=false;
        s.shutdown=2;
        return 0;
    }
};
}
}
