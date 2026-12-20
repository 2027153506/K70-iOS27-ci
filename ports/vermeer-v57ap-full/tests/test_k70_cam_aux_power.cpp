// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline failure injection for rollback only. No endpoint or frame data.
#include "K70CameraAuxPower.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
template<unsigned S> struct AuxTest {
    unsigned count=0,stop=0,writes=0;
    uint64_t us=1;
    uint8_t bytes[15]={0x82,0x33,0,88,88,162,162,162,162,162,0,0,0,0,128};
    bool ack=false,low=false,vio=false;
    bool trip(){return ++count==stop;}
    bool ready(){return !trip();}
    bool resetLow(){if(trip())return false;low=true;return true;}
    bool resetIsLow(){return low;}
    bool vioOn(){
        assert(!vio && low && bytes[14]==(S==1?0x91:0x80));
        vio=true;return !trip();
    }
    bool vioReady(){return vio && !trip();}
    bool vioOff(){
        assert(low && bytes[14]==(S==1?0x91:0x80));
        vio=false;return !trip();
    }
    bool restorePin(){low=false;return !trip();}
    void hubFault(){assert(false);}
    bool get(uint8_t index,uint8_t &v){
        assert(AuxRails<S>::readable(index));
        if(trip())return false;
        v=bytes[index];return true;
    }
    bool put(uint8_t reg,uint8_t from,uint8_t to,uint8_t en){
        assert(AuxRails<S>::allowed(reg,from,to,en) && low && from==bytes[14]);
        assert(vio==(S==3) && reg==14);
        bool lost=trip();
        if(lost && !ack)return false;
        ++writes;bytes[14]=to;return !lost;
    }
    uint64_t time(){return us++;}
    void waitMs(unsigned n){us+=n*1000;}
};
template<unsigned S> void run(){
    unsigned allowed=0;
    for(unsigned a=0;a<256;a++)for(unsigned b=0;b<256;b++){
        allowed+=AuxRails<S>::allowed(14,a,b,a);
        assert(!AuxRails<S>::allowed(14,a,b,a^1));
        for(unsigned reg=0;reg<14;reg++)assert(!AuxRails<S>::allowed(reg,a,b,a));
    }
    assert(allowed==(S==1?4:2));
    using Test=AuxTest<S>;using Unit=AuxPower<S,Test>;
    Test normal;SupplyRecord log={};Unit round(normal,log);
    assert(!round.raise() && log.on && normal.low && normal.vio && normal.bytes[14]==(S==1?145:136));
    assert(log.at[1]>=log.at[0]+1000 && log.at[2]>=log.at[1]+1000 && log.at[4]>=log.at[2]+1000);
    unsigned early=normal.count;
    assert(!round.lower() && log.off && normal.bytes[14]==128 && !normal.low && !normal.vio && normal.writes==allowed);
    for(unsigned k=1;k<=normal.count;k++)for(unsigned j=0;j<2;j++){
        Test t;t.stop=k;t.ack=j;SupplyRecord r={};Unit u(t,r);
        int up=u.raise(),end=u.lower();
        assert(up || end);
        assert(k<=early?up!=0:(end && !r.off));
        assert(!t.low && !t.vio && t.bytes[14]==128);
    }
    for(unsigned reg=0;reg<15;reg++){
        if(!AuxRails<S>::readable(reg))continue;
        Test t;SupplyRecord r={};Unit u(t,r);
        ++t.bytes[reg];assert(u.raise() && !t.writes && !t.low && !t.vio);
        (void)u.lower();assert(!t.writes);
    }
    printf("host slot %u: %u allowed enable transitions, %u fault positions with and without lost ACK\n",S,allowed,normal.count);
}
int main(){run<1>();run<3>();}
