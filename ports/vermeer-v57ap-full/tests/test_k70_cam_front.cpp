// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline checks only. There are no hardware samples or frames here.
#include "K70Imx355Front.h"
#include <cstdio>
#include <cassert>
using namespace K70Slot2;
struct ReadOnly {
    unsigned calls=0;
    unsigned cc(unsigned off){
        assert(off<0x20000 && !(off&3));
        ++calls;
        if(off==Front::bank)return 1;
        if(off==Front::bank+4)return 1u<<15;
        for(auto g:Front::gate)if(off==g)return 1u<<31;
        for(auto root:Front::root)if(off==root || off==root+4)return 0;
        for(auto p:Front::pll)if(off>=p && off<=p+0x38)return 0;
        assert(false);return ~0u;
    }
};
int main(){
    static_assert(Front::sids[0]==0x800 && Front::sids[1]==(0x800|0x20),"IFE coverage");
    ReadOnly io; Front::State s={};s.sample(io);
    assert(io.calls==47 && s.idle());
    for(auto &g:s.gates){g|=1;assert(!s.idle());g&=~1u;}
    for(auto &c:s.cmd){c|=1;assert(!s.idle());c=0;}
    for(auto &p:s.p){p.mode=1;assert(!s.idle());p.mode=0x80000000;assert(!s.idle());p.mode=0;p.op=1;assert(!s.idle());p.op=0;}
    for(unsigned i=0;i<2;i++){
        Front::Observe route;
        route.consider(i,0x1c8,45,0);route.consider(i,Front::ppids[i],1024,0);
        route.consider(2,Front::ppids[i],14,0);
        assert(!route.picked());
        route.consider(i,Front::ppids[i],12,3);route.consider(i,Front::ppids[i],5,6);
        assert(route.picked() && route.writer==3 && route.slot==12);
        route.consider(i,Front::ppids[i],31,0);
        assert(route.picked() && route.writer==0 && route.slot==31);
        route.consider(i,Front::ppids[i],32,0);assert(!route.picked());
        Front::Shared a={{4,0,0x87,0x80,0,0,7},0,2,0};
        for(unsigned mv=0;mv<65536;mv++){
            a.a.lo=uint8_t(mv);a.a.hi=uint8_t(mv>>8);
            assert(Front::same(a,a,i)==(i==0?(880<=mv && mv<=912):mv==1200));
        }
        a.a.lo=i?176:112;a.a.hi=i?4:3;
        assert(Front::same(a,a,i));
        auto b=a;b.owner=1;assert(!Front::same(a,b,i));
        assert(Front::same(b,b,i));b.owner=8;assert(!b.valid(i));
        b=a;b.a.enable=0;assert(!Front::same(a,b,i));
        b=a;b.a.status=3;assert(!Front::same(a,b,i));
        b=a;b.rc=-1;assert(!Front::same(a,b,i));
        b=a;b.apid++;assert(!Front::same(a,b,i));
        b=a;b.a.mode=6;assert(!Front::same(a,b,i));
    }
    puts("PASS: receiver layout, busy clocks and shared rails. Host only, no DMA or frames");
}
