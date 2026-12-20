// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer slot 2, CSIPHY 2.1.2, one four-lane non-combo D-PHY.
// IRQ masks remain at zero. This stage owns neither the source nor a writer.
#pragma once
#include "K70CameraLaneTrial.h"
namespace K70Slot2 {
namespace Dphy {
constexpr unsigned laneMask=(1u<<0)|(1u<<2)|(1u<<4)|(1u<<6)|(1u<<7);
constexpr Word controls[]={
    {Rx::Common,1,1},{Rx::Lane,laneMask,0},{0x1084,0,0},
    {0x108c,0,1},{0x101c,0x7a,0},{Rx::Ctrl,1,0}
};
constexpr unsigned controlCount=sizeof(controls)/sizeof(*controls);
static_assert(laneMask==0xd5 && controlCount==6 && Fixed==87 && Settle::ticks==28);
inline bool transition(unsigned reg,unsigned from,unsigned to){
    if(reg&3)return false;
    if(reg==Rx::Common && ((from==1 && to==2)||(from==2 && to==1)))return true;
    const auto matches=[&](Word c){
        return c.reg==reg && ((!from && to==c.value) || (from==c.value && !to));
    };
    if(reg>=Rx::Common){
        for(auto c:controls)if(matches(c))return true;
        return false;
    }
    for(unsigned i=0;i<Fixed;i++)if(matches(lane(i)))return true;
    return false;
}
struct Activation {
    unsigned step,commands,lanes,checked,waited,released,stable,reset,restored,cleared;
    unsigned fault,before,want,got,hot[2],quiet[2],first,after,dirty;
    int rc,close;
};
// Do not use the clock-only reset observation as the active PHY state.
// Every write has an exact expected previous value. Teardown works on a
// prefix of the program, even if the last write never reached hardware.
template<class P> struct Session {
    P &p; Activation &s;
    bool note(unsigned reg,unsigned pre,unsigned expected,unsigned actual){
        if(!s.fault){s.fault=reg+1;s.before=pre;s.want=expected;s.got=actual;}
        return false;
    }
    bool muted(){
        if(!p.owned() || p.read(0x1028))return false;
        for(unsigned i=0;i<Rx::IrqWords;i++)if(p.read(0x102c+4*i))return false;
        return true;
    }
    bool empty(){
        if(!muted())return false;
        for(const auto &c:controls)if(p.read(c.reg))return false;
        for(unsigned n=0;n<WithSkew;n++){
            auto r=lane(n).reg;
            unsigned x=p.read(r);
            if(x)return note(r,0,0,x);
        }
        return p.owned();
    }
    bool store(Word c,unsigned before){
        if(!p.owned())return false;
        auto prev=p.read(c.reg);
        if(prev!=before)return note(c.reg,before,c.value,prev);
        if(!p.replace(c.reg,before,c.value))return note(c.reg,before,c.value,prev);
        if(c.waitUs){p.delay(c.waitUs);++s.waited;}
        auto now=p.read(c.reg);
        return now==c.value || note(c.reg,before,c.value,now);
    }
    bool lineState(unsigned mode){
        if(!muted() || p.read(Rx::Common)!=mode)return false;
        for(unsigned i=1;i<controlCount;i++)
            if(p.read(controls[i].reg)!=controls[i].value)return false;
        return p.owned();
    }
    bool fixed(){
        for(unsigned j=0;j<Fixed;j++){
            const auto c=lane(j);
            if(c.value && p.read(c.reg)!=c.value)return false;
        }
        return p.owned();
    }
    int start(){
        if(s.step || s.commands || s.lanes || s.released || s.rc || s.close || s.dirty || !empty())return -1;
        s.step=1;
        p.delay(20);
        if(!empty())return -2;
        s.first=p.read(Rx::Status);
        s.step=2;
        for(unsigned i=0;i<controlCount;i++){
            if(!muted() || (i && p.read(Rx::Common)!=1))return -3;
            ++s.commands;
            if(!store(controls[i],0))return -4;
        }
        s.step=3;
        for(unsigned j=0;j<Fixed;j++){
            if(!(j%8) && !lineState(1))return -5;
            ++s.lanes;
            if(!store(lane(j),0))return -6;
            ++s.checked;
        }
        s.step=4;
        if(!lineState(1) || !fixed())return -7;
        s.released=1;
        if(!store({Rx::Common,2,0},1))return -8;
        s.step=5;
        for(unsigned i=0;i<2;i++){
            p.delay(20);
            if(!lineState(2) || !fixed())return -9;
            s.hot[i]=p.read(Rx::Status);
            s.quiet[i]=p.read(Rx::Status+4*(Rx::IrqWords-1));
            ++s.stable;
        }
        s.step=6;return 0;
    }
    bool live(){return s.step==6 && s.stable==2 && !s.reset && lineState(2);}
    bool remove(Word c){
        if(!p.owned())return false;
        auto current=p.read(c.reg);
        if(!current)return true; // reset or interrupted store
        if(!c.value || current!=c.value)return note(c.reg,c.value,0,current);
        if(!store({c.reg,0,0},c.value))return false;
        ++s.cleared;return true;
    }
    int stop(){
        if(!s.commands)return 0;
        if(s.commands>controlCount || s.lanes>Fixed || s.restored || !p.owned())return -11;
        if(s.released){
            if(p.read(Rx::Common)==2 && !store({Rx::Common,1,1},2))return -12;
            if(p.read(Rx::Common)!=1)return -13;
            s.reset=1;
        }
        if((s.lanes || s.commands>1) && p.read(Rx::Common)!=1)return -14;
        // Keep reset asserted while unwinding all lane and common writes.
        // Never change a foreign value. Continue independent cleanup.
        for(unsigned j=s.lanes;j>0;j--){
            const auto c=lane(j-1);
            if(c.value && !remove(c))++s.dirty;
        }
        for(unsigned j=s.commands;j>1;j--)
            if(controls[j-1].value && !remove(controls[j-1]))++s.dirty;
        if(s.dirty || !p.owned() || p.read(Rx::Lane) || p.read(Rx::Ctrl))return -15;
        if(!remove(controls[0]))return -16;
        p.delay(20);
        if(!empty())return -17;
        s.after=p.read(Rx::Status);s.restored=1;
        return 0;
    }
};
} // namespace Dphy
} // namespace K70Slot2
