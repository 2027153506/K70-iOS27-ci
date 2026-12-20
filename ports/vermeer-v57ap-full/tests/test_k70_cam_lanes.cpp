// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only execution of the actual passive register adapter and cold mux.
// Offset whitelist is independent of the driver's constexpr array.
#define K70_PHY_STAGE 9
#include "K70CamPhyHost.h"
#include "K70CameraDphyPlan.h"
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
static unsigned view=0,reads=0,writes=0,offsets[Dphy::Distinct];
static unsigned rd32(uintptr_t base,unsigned off){
    assert(base==0xace8000 && off<0x2000 && !(off&3));
    if(off>=Rx::Status && off<Rx::Status+4*Rx::IrqWords)return 255;
    if(off>=Rx::Version && off<Rx::Version+16 && view==2)
        return (0x40010000u>>(2*(off-Rx::Version)))&255;
    if(off==Rx::Ctrl)return view;
    if(off<Rx::Common){
        assert(!view && reads<198);
        if(reads<10)assert(off==Settle::reg[reads%5]);
        else assert(off==offsets[(reads-10)%Dphy::Distinct]);
        ++reads;
    }
    return 0;
}
static void wr32(uintptr_t base,unsigned off,unsigned value){
    assert(base==0xace8000 && off==0x1018 && writes<2 && value==(writes?0:2));
    ++writes;view=value;
}
#include "K70CameraPhyIo.inc"
int main(){
    (void)&phyCheck;(void)&showPhy;
    for(unsigned &v:offsets)assert(std::scanf("%u",&v)==1);
    unsigned extra=0;assert(std::scanf("%u",&extra)==EOF);
    ClockIo io;ClockLog log{};ClockSet<ClockIo> group{io,log};group.opened=true;
    Rx::Log clocks{};Rx::Clocks<ClockIo> pair{io,group,clocks};
    assert(!pair.start());
    assert(readPhy(pair)==-5 && !timing.rc && !phyId.rc && !phyId.close);
    assert(!laneLog.rc && laneLog.fields==94 && reads==198 && writes==2 && !view);
    assert(!pair.stop());
    puts("HOST ONLY: 198 production lane reads in exact order, only two version mux changes");
}
