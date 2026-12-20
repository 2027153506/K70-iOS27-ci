// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host only: interface has no writes, frame source or data channel.
#include "K70CameraSettle.h"
#include <cassert>
#include <cstdio>
using namespace K70Slot2;
struct Guard {
    unsigned reads=0,block=99,bad=999,edge=999;
    bool enabled=true,drift=false;
    bool parked(){return enabled && reads!=block;}
    bool online(){return enabled;}
    void wait(){drift=true;}
    unsigned read(unsigned a) {
        assert(online());
        if(a==Rx::Common || a==Rx::Lane || a==Rx::Ctrl || a==Rx::Common+0x28)return 0;
        if(a>=Rx::Status && a<Rx::Status+4*Rx::IrqWords)return 255;
        if(a>=0x102c && a<0x102c+4*Rx::IrqWords)return 0;
        assert(Settle::allowed(a) && reads<10 && parked());
        const unsigned i=reads++%5;
        assert(a==Settle::reg[i]);
        return i==bad?0x100:i==edge && drift?2:0;
    }
};
struct Test {
    Guard g{};
    Rx::Identification id{};
    Rx::Probe off{};
    Settle::Census c{};
    Test(){
        id.count=2;id.verified=id.restored=id.cold=true;
        id.raw[0]=id.raw[1]=0x40010000;
        off.count=2;off.rc=-5;
        for(auto &s:off.sample){
            s.pending=(1u<<Rx::IrqWords)-1;
            for(auto &r:s.raw)r=255;
        }
    }
    int run(){return c.collect(g,id,off);}
};
int main(){
    Test base;
    assert(!base.run() && base.g.reads==10 && base.c.same==31 && base.run()==-1);
    unsigned regs=0;
    for(unsigned a=0;a<8192;a++)regs+=unsigned(Settle::allowed(a));
    assert(regs==5 && Settle::ticks==28 && Settle::rate==720000000);
    for(unsigned i=0;i<=10;i++){
        Test t;t.g.block=i;
        assert(t.run()<0 && t.g.reads==i);
    }
    for(unsigned i=0;i<5;++i){
        Test wrong,drift;
        wrong.g.bad=i;drift.g.edge=i;
        assert(wrong.run()==-5 && wrong.c.outside==(1u<<i));
        assert(drift.run()==-6 && drift.c.same==(31u^(1u<<i)));
    }
    for(unsigned i=0;i<32;i++){
        Test t;t.id.raw[0]^=1u<<i;
        assert(t.run()==-1 && !t.g.reads);
    }
    for(unsigned i=0;i<Rx::IrqWords;i++){
        Test t;t.off.sample[1].enable[i]=1;
        assert(t.run()==-1 && !t.g.reads);
    }
    puts("HOST ONLY: five DPHY timing words, 11 lost leases, 10 invalid or moving fields, 32 version and 11 mask negatives");
}
