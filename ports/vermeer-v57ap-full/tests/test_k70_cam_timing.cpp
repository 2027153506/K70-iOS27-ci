// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only execution of the actual timing register adapter and cold mux.
// Offset whitelist is independent of the driver's constexpr array.
#define K70_PHY_STAGE 8
#include "K70CamPhyHost.h"
#include "K70CameraSettle.h"
#include <cstdio>
using namespace K70Slot2;
struct Watch {};
struct ClockIo:CameraClockHarness { Watch w; ClockIo(){v[Branch[5]/4]=ClkOff;} };
static struct {
    struct {bool idle(){return true;}} before;
    struct {bool routed;} choice;
    bool equal,sampled,pick,denied;
    Front::Shared supply[2][2];
} observed;
static bool isolated(){return true;}
static bool padsFree(Watch &){return true;}
static void sharedRead(Watch &,Front::Shared &,unsigned){}
static void IODelay(unsigned t){assert(t==20);}
struct Map {
    uintptr_t va=0;
    bool open(uintptr_t address,unsigned len){
        assert(address==0xace8000 && len==0x2000);va=address;return true;
    }
};
static constexpr unsigned permitted[]={0xe08,0x008,0x408,0x808,0xc08};
static unsigned words[0x2000/4]={},attempts=0,drop=0,registers[16]={};
static bool permittedField(unsigned off){
    for(unsigned x:permitted)if(x==off)return true;
    return false;
}
static unsigned rd32(uintptr_t base,unsigned off){
    assert(base==0xace8000 && off<sizeof words && !(off&3));
    if(off>=Rx::Status && off<Rx::Status+4*Rx::IrqWords)return 255;
    if(off>=Rx::Version && off<Rx::Version+16 && words[Rx::Ctrl/4]==2)
        return (0x40010000u>>(2*(off-Rx::Version)))&255;
    return words[off/4];
}
static void wr32(uintptr_t base,unsigned off,unsigned value){
    assert(base==0xace8000 && off<sizeof words && !(off&3));
    if(off==0x1018){assert(!value || value==2);}
    else {
        assert(permittedField(off) && !words[0x1018/4] && !words[0x1014/4]);
        assert(attempts<10 && ((value==28 && words[off/4]==0) || (value==0 && words[off/4]==28)));
        registers[attempts++]=off;
        if(attempts==drop)return;
    }
    words[off/4]=value;
}
#include "K70CameraPhyIo.inc"
int main(){
    (void)&phyCheck;(void)&showPhy;
    for(unsigned failure=0;failure<=10;failure++){
        ClockIo io;ClockLog log{};ClockSet<ClockIo> group{io,log};group.opened=true;
        Rx::Log clocks{};Rx::Clocks<ClockIo> pair{io,group,clocks};
        assert(!pair.start());
        drop=failure;attempts=0;
        for(auto &x:words)x=0;
        phyState={};phyPost={};phyId={};timing={};timingCheck={};
        assert(readPhy(pair)==-5 && !timing.rc && !phyId.rc && !phyId.close);
        if(!failure){
            assert(!timingCheck.rc && !timingCheck.close && attempts==10 && timingCheck.repaired==31);
            for(unsigned i=0;i<5;i++)assert(registers[i]==permitted[i] && registers[9-i]==permitted[i]);
            for(auto x:words)assert(!x);
        }else if(failure<=5){
            assert(timingCheck.rc && !timingCheck.close);
            for(auto x:words)assert(!x);
        }else assert(!timingCheck.rc && timingCheck.close);
        assert(!pair.stop() && !words[0x1014/4] && !words[0x1018/4]);
    }
    puts("HOST ONLY: production CSIPHY2 map, five timing fields and ten interrupted writes");
}
