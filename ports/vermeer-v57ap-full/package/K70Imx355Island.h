// SPDX-License-Identifier: BSD-2-Clause-Patent
// Default to the isolated IFE0 on 19.2 MHz. Only a live, qualified
// PLL3 owner may select the board's 466 MHz root. No data path.
#pragma once
#include "K70Imx355Domain.h"
namespace K70Slot2 {
namespace IFE {
struct IslandLog {
    unsigned step,orig[2],active[2],end[2],rootBefore,rootOn,rootAfter;
    unsigned gate[3],closed[3],fail,value;
    unsigned top[2],bus[2],cap,irq[4],writer;
    int rc,close;
    bool on,off,sampled;
};
template<class Io> struct Island {
    Io &io;
    ClockSet<Io> &group;
    IslandLog &log;
    bool owned=false,rooted=false;
    unsigned gates=0;
    unsigned expected=1;
    static constexpr unsigned Rate466=0x100601;
    static constexpr unsigned cmd=Front::root[3],power=Front::bank;
    static constexpr unsigned sequence[3]={Front::gate[4],Front::gate[5],Front::gate[6]};
    int fail(int rc,unsigned r){log.fail=r;log.value=io.cc(r);return rc;}
    bool domain(bool turn,unsigned *pair){
        const auto v=io.cc(power);
        if(!up(io.cc(Top),io.cc(TopCfg)) || (v&6) || bool(v&1)!=turn || !(v&0x800))return false;
        io.set(power,(v&~1u)|unsigned(!turn));
        for(unsigned i=0;i<300;i++){
            io.wait();
            pair[0]=io.cc(power);pair[1]=io.cc(power+4);
            if(turn?up(pair[0],pair[1]):down(pair[0],pair[1]))return true;
        }
        return false;
    }
    bool stable(){
        if(!owned || !rooted || gates!=3 || !up(io.cc(Top),io.cc(TopCfg)) ||
           !up(io.cc(power),io.cc(power+4)) || !(io.cc(power)&0x800) ||
           (io.cc(cmd)&(ClkOff|3)) || (io.cc(cmd+4)&ConfigMask)!=expected)return false;
        for(unsigned gate:sequence)if((io.cc(gate)&(ClkOff|1))!=1)return false;
        return true;
    }
    int start(){return begin<1>([](){return true;});}
    template<class Parent> int start466(Parent &source){
        return begin<Rate466>([&source](){return source.idx==1 && source.stable();});
    }
private:
    template<unsigned cfg,class Guard> int begin(Guard guard){
        static_assert(cfg==1 || cfg==Rate466,"unknown IFE parent");
        if(log.step || owned || rooted || gates || !guard())return -16;
        expected=cfg;
        log.step=1;
        Quiet state={};
        if(owned || !group.opened || !state.sample(io) || (io.cc(cmd)&(ClkOff|3))!=ClkOff ||
           io.cc(cmd+4) || (io.cc(Branch[2])&(ClkOff|1))!=1)return -1;
        log.orig[0]=state.state[0];log.orig[1]=state.config[0];log.rootBefore=io.cc(cmd+4);
        if(log.orig[0]!=0x22f801 || log.orig[1]!=0x4088000)return -2;
        log.step=2;owned=true;
        if(!domain(true,log.active))return fail(-3,power);
        io.wait();
        if(!(io.cc(power)&0x800) || !guard())return fail(-4,power);
        log.step=3;rooted=true;
        if(!group.root(cmd,cfg))return fail(-5,cmd);
        log.rootOn=io.cc(cmd+4);
        for(unsigned i=0;i<3;i++){
            log.step=4+i;
            const unsigned x=sequence[i];
            if(!guard() || (io.cc(x)&(ClkOff|1))!=ClkOff)return fail(-6,x);
            bool taken=false;
            bool ok=group.gate(x,true,false,&taken);
            if(taken)++gates;
            log.gate[i]=io.cc(x);
            if(!ok)return fail(-7,x);
        }
        log.step=7;
        if(!guard() || !stable())return fail(-8,cmd);
        log.on=true;return 0;
    }
public:
    int stop(){
        int rc=0;
        while(gates){
            unsigned i=--gates,x=sequence[i];
            if((io.cc(x)&1) && !group.gate(x,false))rc=-11;
            log.closed[i]=io.cc(x);
            if((log.closed[i]&1))rc=-11;
        }
        if(rooted){
            if(expected==Rate466){
                // Do not reparent a busy block or overwrite another user.
                const unsigned now=io.cc(cmd+4);
                if(rc || (now!=expected && now!=log.rootBefore) ||
                   (io.cc(cmd)&(ClkOff|3))!=ClkOff)return -17;
            }
            if(!group.root(cmd,log.rootBefore))rc=-12;
            log.rootAfter=io.cc(cmd+4);
            if(log.rootAfter!=log.rootBefore)rc=-12;
            if(expected==Rate466 && rc)return rc;
            rooted=false;
        }
        if(owned){
            if(!(io.cc(power)&1) && !domain(false,log.end))rc=-13;
            log.end[0]=io.cc(power);log.end[1]=io.cc(power+4);
            if(!down(log.end[0],log.end[1]) || ((log.end[0]^log.orig[0])&0x800))rc=-14;
            owned=false;
        }
        Quiet q={};
        if(!q.sample(io))rc=-15;
        log.off=!rc;
        return rc;
    }
};
}
}
