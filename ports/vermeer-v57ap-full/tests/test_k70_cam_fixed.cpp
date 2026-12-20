// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only execution of the inactive lane write adapter and cold mux.
// Print the actual forward sequence for an independent board table check.
#define K70_PHY_STAGE 10
#include "K70CamPhyHost.h"
#include "K70CameraLaneTrial.h"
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
static void sharedRead(Watch &,Front::Shared &v,unsigned n){
    assert(n<2);
    v={Ldo{4,0xad,0x87,0x80,uint8_t(n?0xb0:0x80),uint8_t(n?4:3),7},0,n?304:302,4};
}
static unsigned delays;
static void IODelay(unsigned t){assert(t==20 || t==1);if(t==1)++delays;}
struct Map {
    uintptr_t va=0;
    bool open(uintptr_t address,unsigned len){
        assert(address==0xace8000 && len==0x2000);va=address;return true;
    }
};
static unsigned view,writes,mux,storage[0x1000/4];
static unsigned rd32(uintptr_t base,unsigned off){
    assert(base==0xace8000 && off<0x2000 && !(off&3));
    if(off>=Rx::Status && off<Rx::Status+4*Rx::IrqWords)return 255;
    if(off>=Rx::Version && off<Rx::Version+16 && view==2)
        return (0x40010000u>>(2*(off-Rx::Version)))&255;
    if(off==Rx::Ctrl)return view;
    if(off<Rx::Common){assert(!view);return storage[off/4];}
    return 0;
}
static void wr32(uintptr_t base,unsigned off,unsigned value){
    assert(base==0xace8000 && !(off&3));
    if(off==0x1018){assert(mux<2 && value==(mux?0:2));++mux;view=value;return;}
    assert(!view && mux==2 && off<0x1000 && value<=255 && writes<154);
    if(writes<87){
        printf("field %u %x %x\n",writes,off,value);
        assert(!storage[off/4]);
    }else assert(!value && storage[off/4]);
    storage[off/4]=value;++writes;
}
#include "K70CameraPhyIo.inc"
struct Broken {
    unsigned words[0x1000/4]={},fail=0,drift=0,changes=0,passes=0;
    bool after=false,allow=true;
    void laneDelay(){}
    void wait(){++passes;if(passes==1 && drift)words[drift/4]=0x55;}
    bool online(){return true;}
    bool parked(){return allow;}
    unsigned read(unsigned reg){
        if(reg>=Rx::Status && reg<Rx::Status+4*Rx::IrqWords)return 255;
        return reg<0x1000?words[reg/4]:0;
    }
    bool laneField(unsigned n,bool undo){
        assert(n<Dphy::Fixed);
        const auto p=Dphy::lane(n);
        assert(words[p.reg/4]==(undo?p.value:0));
        ++changes;
        if(fail==changes && !after)return false;
        words[p.reg/4]=undo?0:p.value;
        return changes!=fail;
    }
};
int main(){
    (void)&showPhy;
    ClockIo io;ClockLog log{};ClockSet<ClockIo> group{io,log};group.opened=true;
    observed.sampled=true;observed.equal=true;
    for(unsigned i=0;i<2;i++)sharedRead(io.w,observed.supply[0][i],i);
    phyCheck(io.w,io,group);
    assert(!phyClock.rc && !phyClock.close && phyState.rc==-5 && !timing.rc && !phyId.rc && !phyId.close);
    assert(!fixedLog.rc && fixedLog.step==3);
    assert(!laneLog.rc && laneLog.fields==94 && writes==154 && !view && mux==2 && delays==10);
    assert(!fixedLog.rc && !fixedLog.close && fixedLog.success==87 && fixedLog.returned==67);
    assert(fixedLog.verified==2 && fixedLog.waited==5 && !fixedLog.untouched);
    assert(fixedTimers==10 && fixedStores==writes);
    printf("HOST ONLY: %u physical register operations in adapter, %u timing stores\n",fixedStores,fixedTimers);
    for(auto x:storage)assert(!x);
    assert(phyClock.closed==2 && phyClock.restored==2);
    for(unsigned k=1;k<=154;k++)for(unsigned side=0;side<2;side++){
        Broken m;m.fail=k;m.after=side;
        Dphy::LaneTrial s={};const int rc=s.prepare(m,laneLog);
        if(k<=87){
            assert(rc && !s.restore(m,laneLog));
            for(auto x:m.words)assert(!x);
        }else{
            assert(!rc && s.restore(m,laneLog) && m.changes==154);
            if(side)for(auto x:m.words)assert(!x);
        }
    }
    for(unsigned k=0;k<Dphy::Distinct;k++){
        auto map=laneLog;map.value[1][k]=1;
        Broken m;Dphy::LaneTrial s={};assert(s.prepare(m,map) && !m.changes);
    }
    Broken lost;lost.allow=false;Dphy::LaneTrial t={};
    assert(t.prepare(lost,laneLog) && !lost.changes);
    Broken drift;drift.drift=0xe08;Dphy::LaneTrial v={};
    assert(v.prepare(drift,laneLog) && v.restore(drift,laneLog) && drift.words[0xe08/4]==0x55);
    puts("HOST ONLY: 87 unconditional adapter stores, 67 restores, 308 interruptions, 94 conflicts, no lane enable");
}
