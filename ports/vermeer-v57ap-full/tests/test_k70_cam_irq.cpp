// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline interrupt admission only. No image memory or real completions.
#include "K70Imx355Rdi.h"
#include <cassert>
#include <cstdio>
using namespace K70Imx;
struct ReadPort {
    unsigned index=0,invalid=0,top=0x100,path=0x10,finish=0;
    bool current(unsigned g){return g==8 && !(invalid==1 && index);}
    uint64_t ticks(){assert(!index++);return invalid==2?0:110;}
    unsigned csid(unsigned reg) {
        switch(index++){
        case 1:assert(reg==0x7c);return top;
        case 2:assert(reg==0x9c);return 0;
        case 3:assert(reg==0xec);return path;
        case 4:assert(reg==0x8c);return finish;
        case 7:case 8:assert(reg==0x7c);return invalid==3?0:top;
        default:assert(false);return ~0u;
        }
    }
    unsigned vfe(unsigned reg){
        if(index++==5){assert(reg==0xc28);return 0x4000;}
        assert(index==7 && reg==0x2574 && finish==0x4000);return 0x778;
    }
    unsigned faults(){assert(index++==(finish?7u:6u));return invalid==4?0x100:0;}
};
int main(){
    for(unsigned i=0;i<5;i++){
        ReadPort p;p.invalid=i;
        Edge e={};assert(!e.latch(p,7) && !e.latch(p,0) && !p.index);
        if(i>0 && i<4){assert(!e.latch(p,8) && !e.tick && !e.top);continue;}
        assert(e.latch(p,8) && e.unsafe()==(i==4) && !e.latch(p,8));
        assert(e.tick==110 && e.bus==0x4000 && e.rdi==0x10 && !e.done && !e.consumed && p.index==8);
    }
    ReadPort p;p.top=0x2000;p.path=0;p.finish=0x4000;
    Edge e={};assert(e.latch(p,8) && !e.unsafe() && e.consumed==0x778 && p.index==9);
    for(unsigned i=0;i<32;i++) {
        unsigned bit=1u<<i;
        Edge x={};x.top=bit;assert(x.unsafe()==bool(bit&0x180003));
        x={};x.rx=bit;assert(x.unsafe()==bool(bit&Irq780::RxErrors));
        x={};x.rdi=bit;assert(x.unsafe()==bool(bit&0x10186005));
        x={};x.bus=bit;assert(x.unsafe()==bool(bit&0xd0000000));
    }
    std::puts("HOST ONLY: CSID780/VFE780 reads, epochs, torn IRQ, fault and address guards");
}
