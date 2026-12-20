// SPDX-License-Identifier: BSD-2-Clause-Patent
// Immutable slot and clock selection. Host only.
#include "K70Imx355Clocks.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
int main(){
    constexpr auto p=K70Ports::selected;
    constexpr unsigned address[]={16,16,26,55},id[]={0x5650,0x5616,0x0355,0x02e0};
    constexpr unsigned sda[]={110,74,112,114},rst[]={118,120,117,119};
    assert(p.slot==K70_AUX_SLOT && p.addr==address[p.slot] && p.id==id[p.slot]);
    assert(p.physical()==0xac15000+p.cci*4096 && (p.m==1)==(p.slot==2));
    assert(Pins[1]==sda[p.slot] && Pins[2]==sda[p.slot]+1 && Pins[0]==100+p.mclk && Pins[3]==rst[p.slot]);
    assert(Roots[3]==0x13900+p.cci*0x130 && Roots[4]==0x15000+p.mclk*0x130);
    assert(Branch[4]==Roots[3]+0x12c && Branch[5]==Roots[4]+0x12c);
    for(unsigned i=0;i<4;i++)for(unsigned f=0;f<8192;f++){
        Pin state={f,0,0xe2};
        const bool exceptional=(p.slot==1 && i==3);
        assert(standbyFront(state,i)==(exceptional && f==0x801));
        assert(initialPad(state,i)==(exceptional?f==0x801:f==1));
        if(f==0x801)assert(!available(state));
        state.out=2;assert(!initialPad(state,i));
        state.out=0;state.irq|=1;assert(!initialPad(state,i));
    }
    printf("PASS: host slot %u CCI%u M%u MCLK%u, wiring only\n",p.slot,p.cci,p.m,p.mclk);
}
