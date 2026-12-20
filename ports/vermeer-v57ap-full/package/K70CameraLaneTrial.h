// SPDX-License-Identifier: BSD-2-Clause-Patent
// Confirm the unconditional part of the OFILM DPHY2 programming with
// CLK, data input and the receiver disabled. No common, skew, reset,
// test-pattern, source, IRQ, PHY start or clock controls are exposed.
#pragma once
#include "K70CameraDphyPlan.h"
namespace K70Slot2 {
namespace Dphy {
constexpr bool zeroBeforeEach(){
    for(unsigned i=0;i<Fixed;i++)
        for(unsigned j=0;j<i;j++)
            if(lane(i).reg==lane(j).reg && lane(j).value)return false;
    return true;
}
static_assert(zeroBeforeEach(),"the only repeated fields must previously be zero");
struct LaneTrial {
    unsigned step,attempt,success,changed,waited,verified,returned,untouched,fail,saw;
    int rc,close;
    template<class Port> bool match(Port &io,const Census &map,bool final){
        if(!Settle::cold(io))return false;
        for(unsigned n=0;n<Distinct;n++){
            if(!(n%8) && !Settle::cold(io))return false;
            const auto reg=map.addresses[n];
            unsigned expected=0;
            if(!final)for(unsigned j=0;j<Fixed;j++){
                const auto cmd=lane(j);
                if(cmd.reg==reg)expected=cmd.value;
            }
            unsigned v=io.read(reg);
            if(v!=expected){fail=reg;saw=v;return false;}
        }
        return Settle::cold(io);
    }
    template<class Port> int prepare(Port &io,const Census &map){
        if(step || attempt || close || rc || map.rc || map.fields!=Distinct ||
           map.changes || map.outside || map.read[0]!=Distinct || map.read[1]!=Distinct)return -1;
        for(unsigned i=0;i<Distinct;i++)if(map.value[0][i] || map.value[1][i])return -2;
        if(!match(io,map,true))return -3;
        step=1;
        for(unsigned n=0;n<Fixed;n++){
            const auto p=lane(n);
            if(!Settle::cold(io))return -4;
            const auto was=io.read(p.reg);
            if(was){fail=p.reg;saw=was;return -5;}
            ++attempt;
            if(!io.laneField(n,false)){fail=p.reg;return -6;}
            if(p.waitUs){io.laneDelay();++waited;}
            if(!io.online() || !io.parked())return -7;
            const auto live=io.read(p.reg);
            if(live!=p.value){fail=p.reg;saw=live;return -8;}
            ++success;
            if(p.value)++changed;
        }
        step=2;
        for(unsigned i=0;i<2;i++){
            io.wait();
            if(!match(io,map,false))return -9;
            ++verified;
        }
        step=3;
        return 0;
    }
    template<class Port> int restore(Port &io,const Census &map){
        if(step>3 || !step || attempt>Fixed || returned || untouched)return -10;
        int result=0;
        for(unsigned n=attempt;n;){
            const auto p=lane(--n);
            if(!p.value)continue;
            if(!Settle::cold(io))return -11;
            const auto current=io.read(p.reg);
            if(!current){++untouched;continue;}
            if(current!=p.value || !io.laneField(n,true)){result=-12;continue;}
            if(p.waitUs)io.laneDelay();
            if(!io.online() || !io.parked())return -13;
            if(io.read(p.reg))result=-14;
            else ++returned;
        }
        io.wait();
        if(!match(io,map,true))return -15;
        return result;
    }
};
}
}
