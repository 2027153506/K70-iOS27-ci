// SPDX-License-Identifier: BSD-2-Clause-Patent
// The first available slot changes after the platform clients start.
// Never claim a masked SID, bypass entry, live mapping or different client.
#pragma once
#include "K70CameraContext.h"
namespace K70Slot2 {
namespace IFE {
constexpr unsigned RouteFault=0x20000;
template<unsigned First> struct StreamWritesAt {
    static_assert(First==6 || First==9,"not an observed allocation");
    static constexpr unsigned first=First;
    static bool assigned(const sm8550_apps_smmu_domain &d){
        return d.count==2 && d.bank==Bank && d.asid==Asid &&
            d.slots[0]==First && d.slots[1]==First+1 && d.free_slots==(First==6?97u:94u) &&
            d.sids[0]==Front::sids[0] && d.sids[1]==Front::sids[1];
    }
    unsigned writes,opened,selected,closed,verified;
    template<class T> bool allowed(T &io,unsigned off,unsigned value,bool running){
        if(writes>=8 || !io.holdsDomain() || !io.off())return false;
        for(unsigned i=0;i<2;i++){
            const unsigned a=(First+i)*4,match=0x800+a,target=0xc00+a;
            if(off!=match && off!=target)continue;
            const unsigned sid=0x80000000u|Front::sids[i];
            const auto orig=io.read(match),bank=io.read(target);
            if((orig && orig!=sid) || (bank!=RouteFault && bank!=Bank))return false;
            const unsigned bit=1u<<i;
            if(off==target && value==RouteFault){
                if(!(opened&bit) || (closed&bit))return false;
                closed|=bit;
            }else if(off==match && !value){
                if(bank!=RouteFault || !(closed&bit) || (verified&bit))return false;
                verified|=bit;
            }else{
                if(running || closed || !io.noFault() || orig)return false;
                if(off==target && value==Bank && bank==RouteFault && !(opened&bit))opened|=bit;
                else if(off==match && value==sid && (opened&bit) && !(selected&bit) && bank==Bank)selected|=bit;
                else return false;
            }
            ++writes;return true;
        }
        return false;
    }
    bool complete()const{return writes==8 && opened==3 && selected==3 && closed==3 && verified==3;}
};
using StreamWrites=StreamWritesAt<6>;
using PoweredStreamWrites=StreamWritesAt<9>;
}
}
