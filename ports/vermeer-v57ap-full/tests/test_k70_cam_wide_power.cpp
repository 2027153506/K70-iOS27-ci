// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only register bounds, load order, rollback, and lost ACK cases.
#include "K70CameraWidePower.h"
#include <cstdio>
#include <cassert>
#include <initializer_list>
using namespace K70Slot2;
struct Bus {
    unsigned calls=0,cut=0,writes=0,n=0;
    uint64_t now=5;
    uint8_t regs[15]={0x82,0x33,0,88,88,162,162,162,162,162,0,0,0,0,128};
    bool pin=false,vio=false,digital=false,lost=false;
    bool fail(){return ++calls==cut;}
    bool ready(){return !fail();}
    bool resetLow(){if(fail())return false;pin=true;return true;}
    bool resetIsLow(){return pin;}
    bool vioOn(){assert(pin && !vio && !digital && regs[14]==0xe0);vio=true;return !fail();}
    bool vioReady(){return vio && !fail();}
    bool digOn(){assert(pin && vio && !digital && regs[14]==0xe0);digital=true;return !fail();}
    bool digReady(){return digital && !fail();}
    bool digOff(){assert(pin && vio && regs[14]==0xe0);digital=false;return !fail();}
    bool vioOff(){assert(pin && !digital && regs[14]==0xe0);vio=false;return !fail();}
    bool restorePin(){pin=false;return !fail();}
    void hubFault(){assert(false);}
    bool get(uint8_t r,uint8_t &v){
        assert(WideRails::readable(r) && ++n<=96);
        if(fail())return false;
        v=regs[r];return true;
    }
    bool put(uint8_t r,uint8_t old,uint8_t v,uint8_t en){
        assert(++n<=96 && pin && !vio && !digital && en==regs[14] && old==regs[r]);
        assert(WideRails::allowed(r,old,v,en) && regs[8]==162);
        if(r==14)assert(regs[9]==200 && !(en&31) && !(v&31));
        if(r==9)assert(en==128);
        const bool e=fail();
        if(!e || lost){regs[r]=v;++writes;}
        return !e;
    }
    uint64_t time(){return ++now;}
    void waitMs(unsigned ms){now+=ms*1000;}
};
static unsigned run(unsigned cut,bool lost){
    Bus b;b.cut=cut;b.lost=lost;
    SupplyRecord s={};WidePower<Bus> w(b,s);
    int a=w.raise();
    if(!a){
        assert(b.regs[14]==224 && b.regs[9]==200 && s.on && b.pin && b.vio && b.digital);
        assert(w.raise() && b.writes==3 && s.pairs==2);
        assert(s.at[2]-s.at[1]>=1000 && s.at[3]-s.at[2]>=1000 && s.at[4]-s.at[3]>=1000);
    }
    int z=w.lower();
    assert(!b.pin && !b.vio && !b.digital && b.regs[14]==128 && b.regs[9]==162);
    assert((!cut)==(!a && !z && s.off));
    if(!cut){
        assert(s.codesRestored && s.pinsRestored && b.writes==6 && s.at[7]-s.at[6]>=1000);
        assert(s.enable[0]==128 && s.enable[1]==192 && s.enable[2]==224 && s.enable[3]==192 && s.enable[4]==128);
    }
    return b.calls;
}
int main(){
    unsigned count=0;
    for(unsigned a=0;a<256;a++)for(unsigned b=0;b<256;b++){
        count+=WideRails::allowed(14,a,b,a);
        count+=WideRails::allowed(9,a,b,128);
        assert(!WideRails::allowed(8,a,b,a));
        assert(!WideRails::allowed(14,a,b,a^1));
        assert(!WideRails::allowed(9,a,b,192));
    }
    assert(count==6);
    for(unsigned i:{0u,1u,8u,9u,14u})for(unsigned j=0;j<8;j++){
        Bus b;SupplyRecord s={};WidePower<Bus> w(b,s);
        b.regs[i]^=1u<<j;
        assert(w.raise() && !b.writes && !b.pin);
        (void)w.lower();assert(!b.writes);
    }
    const unsigned n=run(0,false);
    for(unsigned i=1;i<=n;i++){run(i,false);run(i,true);}
    printf("offline OVX8000, 6 legal transitions, 40 bad initial states, %u injection sites twice\n",n);
}
