// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70Imx355Power.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2;
struct Board{
    unsigned op=0,fail=0,applied=0;
    uint64_t us=1;
    uint8_t r[15]={0x82,0x33,0,88,88,162,162,162,162,162,0,0,0,0,128};
    bool reset=false,vio=false,rejected=false,loseAck=false;
    bool trip(){return ++op==fail;}
    bool ready(){return !trip();}
    bool resetLow(){if(trip())return false;reset=true;return true;}
    bool resetIsLow(){return reset;}
    bool vioOn(){assert(reset && !vio && r[14]==128);vio=true;return !trip();}
    bool vioReady(){return vio && !trip();}
    bool vioOff(){assert(r[14]==128);vio=false;return !trip();}
    void hubFault(){assert(false);}
    bool restorePin(){reset=false;return !trip();}
    uint64_t time(){return us++;}
    void waitMs(unsigned n){us+=n*1000;}
    bool get(uint8_t index,uint8_t &v){
        if(trip())return false;
        v=r[index];return true;
    }
    bool put(uint8_t index,uint8_t from,uint8_t v,uint8_t en){
        assert(reset && from==r[index] && en==r[14] && transition(index,from,v,en));
        if(index==14){assert(vio && r[5]==150 && r[4]==88 && ((v^from)==2 || (v^from)==4));}
        if(index==5)assert(r[14]==128);
        if(trip()){
            if(!loseAck)return false;
            r[index]=v;++applied;return false;
        }
        ++applied;r[index]=v;return true;
    }
};
int main(){
    unsigned allowed=0;
    for(unsigned a=0;a<256;a++)for(unsigned b=0;b<256;b++){
        allowed+=transition(14,a,b,a);
        assert(!transition(4,a,b,128) && !transition(3,a,b,128));
        assert(!transition(5,a,b,132));
    }
    assert(allowed==4);
    Board normal;SupplyRecord rec={};Power<Board> p={normal,rec};
    assert(!p.raise() && normal.reset && normal.vio && normal.r[14]==134 && normal.r[5]==150);
    assert(rec.at[2]-rec.at[1]>=1000 && rec.at[3]-rec.at[2]>=1000 && rec.at[4]-rec.at[3]>=5000);
    unsigned up=normal.op;
    assert(!p.lower() && rec.on && rec.off && !normal.reset && !normal.vio);
    assert(normal.r[14]==128 && normal.r[5]==162 && normal.applied==6);
    for(unsigned i=0;i<2;i++)for(unsigned k=1;k<=normal.op;k++){
        Board io;io.fail=k;io.loseAck=i;
        SupplyRecord rr={};Power<Board> test={io,rr};
        const int rc=test.raise();
        const int end=test.lower();
        assert(rc || end);
        if(k<=up){
            assert(rc<0 && !io.vio && !io.reset && io.r[14]==128 && io.r[5]==162);
        }else assert(end && !rr.off && !io.vio && !io.reset && io.r[14]==128 && io.r[5]==162);
    }
    for(unsigned j=0;j<5;j++){
        Board io;constexpr uint8_t indices[]={0,1,14,4,5};
        ++io.r[indices[j]];SupplyRecord r={};Power<Board> check={io,r};
        assert(check.raise() && !io.reset && !io.vio && !io.applied);
        check.lower();assert(!io.applied);
    }
    printf("PASS: local only, 65536 enable transitions, %u failure points with and without lost ACK, no hardware input\n",normal.op);
}
