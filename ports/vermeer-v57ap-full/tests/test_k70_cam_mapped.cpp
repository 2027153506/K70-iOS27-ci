// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host only. Run the production profile and all of its offset arithmetic.
// No image data, signal source, DMA transfer or device access.
#ifndef K70_IFE_PROFILE
#define K70_IFE_PROFILE 12
#endif
#include "K70CamPhyHost.h"

#include <cstdio>
#include <cassert>
#include <cstring>
#include "K70CameraPrepare.h"
using namespace K70Slot2;
constexpr uintptr_t top=0xacb6000,frontBase=0xac62000;
static unsigned dec[0x1d00/4],vfeRegs[0x2600/4];
static unsigned writes=0;
static uintptr_t trace[32]={};

static unsigned &word(uintptr_t addr){
    assert(!(addr&3));
    if(addr>=top && addr<top+sizeof dec)return dec[(addr-top)/4];
    assert(addr>=frontBase && addr<frontBase+sizeof vfeRegs);
    return vfeRegs[(addr-frontBase)/4];
}
static unsigned rd32(uintptr_t base,unsigned off){return word(base+off);}
static void wr32(uintptr_t base,unsigned off,unsigned value){
    assert(writes<32);
    trace[writes++]=base+off;
#if defined(K70_TEST_METER_DROP)
    if(base+off==top+0x1510 && value==0x485e8)return;
#endif
    word(base+off)=value;
}

struct ClockIo:CameraClockHarness {
    unsigned w=0;
    ClockIo():CameraClockHarness(true){v[Branch[5]/4]=ClkOff;}
};
namespace K70Slot2::IFE {
template<class T> struct Island {
    T &io;
    ClockSet<T> &group;
    bool stable(){return group.opened && up(io.cc(Front::bank),io.cc(Front::bank+4));}
};
}
struct Map {
    uintptr_t va=0;
    bool open(uintptr_t address,unsigned length){
        assert(address==top && length==sizeof dec);
        va=address;
        return true;
    }
};
static bool isolated(){return true;}
static bool padsFree(unsigned x){return !x;}
static struct {struct {bool routed;} choice;bool denied;} observed;
static uint64_t mach_absolute_time(){static uint64_t n=0;return ++n;}
#if K70_IFE_PROFILE==13
#include "K70CameraSignal.h"
#include "K70CameraRdiArm.h"
static void IODelay(unsigned n){assert(n==20 || n==5);}
static unsigned masked,attached;
#if defined(K70_PARKED_SPI)
#include "K70CameraIrqPort.h"
#if defined(K70_RDI_METER)
#include "K70CameraMeter.h"
#endif
struct Registration {void(*handler)(void*);void *ctx;};
static Registration handlers[2]={};
static int armcpu_spi_attach_masked(uint32_t id,bool edge,void(*cb)(void*),void *ctx,uint32_t *flags,uint64_t *extra){
    assert(id==633+attached && edge && cb && ctx && flags && !extra && attached<2);
    handlers[attached++]={cb,ctx};
    *flags=0xa005;
    return 0;
}
static int armcpu_spi_check_masked(uint32_t id,void(*cb)(void*),void *ctx){
    assert((id==633 || id==634) && handlers[id-633].handler==cb && handlers[id-633].ctx==ctx);
    ++masked;
#ifdef K70_TEST_SPI_RACE
    if(masked==9)return -1;
#endif
    return 0;
}
#else
static int armcpu_spi_attach(uint32_t id,bool exclusive,void(*cb)(void*),void *ctx,uint32_t *flags,uint64_t *extra){
    assert(id==633+attached && exclusive && cb && !ctx && flags && !extra && attached<2);
    ++attached;
    *flags=Signal::Readback;
    return 0;
}
#endif
static int armcpu_spi_mask(uint32_t id,bool mask){
    assert(mask && (id==633 || id==634));
    ++masked;
    return 0;
}
#else
static void IODelay(unsigned n){assert(n==20);}
#endif
#if defined(K70_RX_PATH)
struct PoweredWindow {
    ClockIo &bus;
    bool valid=true;
    unsigned calls=0;
    bool current()const{return valid;}
    bool qualify(){
        assert(!calls++ && valid && writes==13 && masked==4);
#ifdef K70_TEST_LOST_AUDIT
        return false;
#else
        return true;
#endif
    }
};
#elif defined(K70_DRY_JOIN)
struct DryWindow {
    Map &decoder;
    unsigned live=0;
    bool valid=true;
    bool current()const{return valid;}
    bool qualify(){
        assert(!live && valid && writes==13 && masked==4);
        for(unsigned i=0;i<RdiArm::N;i++){
            auto m=RdiArm::plan[i];
            assert(word((i?top+0x1000:frontBase)+m.reg)==m.on);
        }
        ++live;
#ifdef K70_TEST_LOST_AUDIT
        return false;
#else
        return true;
#endif
    }
};
#endif
#include "K70CameraCsidIo.inc"
int main(){
    // Values from the earlier read-only surveys. No frames are generated.
    dec[0]=dec[1]=dec[2]=1;
    word(top+0x1000)=Csid::decoderVersion;word(top+0x1080)=1;word(top+0x1200)=Csid::disconnected;
    word(top+0x1204)=1;word(top+0x1510)=Csid::cfgIdle;word(top+0x1548)=1;
#if defined(K70_RDI_METER)
    word(top+0x158c)=0xfff;
#endif
    vfeRegs[0]=0x30010000;vfeRegs[1]=0x7c80011a;vfeRegs[0xc00/4]=0x30000000;
    vfeRegs[0x2500/4]=0x10;vfeRegs[0x2534/4]=vfeRegs[0x253c/4]=~0u;
    unsigned before[sizeof dec/4],initial[sizeof vfeRegs/4];
    memcpy(before,dec,sizeof dec);memcpy(initial,vfeRegs,sizeof vfeRegs);

    ClockIo bus;
    ClockLog log{};
    ClockSet<ClockIo> group{bus,log};group.opened=true;
    IFE::Island<ClockIo> ife{bus,group};
    Map front{frontBase};
    (void)&showCsid;
#if defined(K70_RX_PATH)
    (void)ife;(void)&isolated;(void)&padsFree;(void)&observed;
    bus.v[Branch[5]/4]=1;bus.v[Front::gate[0]/4]=1;bus.v[Front::gate[1]/4]=1;
    Map decoder{top},engine{top+0x1000};
    PoweredWindow live{bus};
    CsidWindow io{decoder,front,engine,live};
    live.valid=false;
    assert(!io.usable() && io.sample()==-20 && writes==0);
    live.valid=true;
    engine.va=top;
    assert(!io.usable() && !io.csidBase() && !writes);
    engine.va=top+0x1000;
#if defined(K70_TEST_LOST_AUDIT)
    assert(io.sample()==-34 && armLog.rc==-15 && live.calls==1);
#elif defined(K70_TEST_SPI_RACE)
    assert(io.sample()==-34 && armLog.rc==-16 && live.calls==1);
#else
    assert(!io.sample() && live.calls==1);
    for(auto &row:readySource)for(auto value:row)assert(value==1);
#endif
#elif defined(K70_DRY_JOIN)
    Map decoder{top};
    DryWindow dry{decoder};
    dry.valid=false;
    assert(csidSurvey(ife,front,dry)==-27 && !writes);
    dry.valid=true;
#ifdef K70_TEST_LOST_AUDIT
    assert(csidSurvey(ife,front,dry)==-28 && csidLog.rc==-34 && armLog.rc==-15);
#elif defined(K70_TEST_SPI_RACE)
    assert(csidSurvey(ife,front,dry)==-28 && csidLog.rc==-34 && armLog.rc==-16);
    assert(idleStopped && idleOpened && !idleReads && idleQueue.state()==RdiIrq::Queue::Closed);
#elif defined(K70_TEST_METER_DROP)
    assert(csidSurvey(ife,front,dry)==-28 && csidLog.rc==-34 && armLog.rc==-17);
    assert(meter.rc==-4 && !meter.close && meter.issued==1 && !meter.rolled && meter.where==12);
    assert(meter.verified==0 && meter.restored==1 && meter.observed[0]==0x485e0 && meter.bad[0]==0x485e0);
#else
    assert(!csidSurvey(ife,front,dry) && !armLog.rc);
#endif
    assert(dry.live==1);
#else
    assert(!csidSurvey(ife,front));
#endif
#if K70_IFE_PROFILE==13
#if defined(K70_TEST_METER_DROP)
    constexpr unsigned count=27;
    assert(trace[13]==top+0x1510 && !meter.last);
#elif defined(K70_RDI_METER)
    constexpr unsigned count=30;
    assert(meter.issued==3 && meter.rolled==3 && !meter.where && !meter.last);
    assert(meter.attempt==3 && meter.verified==3 && meter.restored==3 && !meter.rc && !meter.close);
    assert(trace[13]==top+0x1510 && trace[14]==top+0x1580);
    assert(trace[15]==top+0x1580 && trace[16]==top+0x1510);
    assert(meter.running[0]==0x485e8 && meter.running[1]==12 && meter.after[0]==0x485e0 && !meter.after[1]);
#else
    constexpr unsigned count=26;
#endif
#if !defined(K70_TEST_LOST_AUDIT) && !defined(K70_TEST_SPI_RACE) && !defined(K70_TEST_METER_DROP)
    assert(!armLog.rc);
#endif
    assert(!armLog.close && armLog.back==31 && armLog.checked==31 && armLog.readbacks==2);
    assert(attached==2 && csidPulse.available() && !frontUnexpected);
#if defined(K70_PARKED_SPI)
#if defined(K70_TEST_LOST_AUDIT)
    assert(masked==4 && !idleOpened && !idleStopped && !idleQueue.head && !idleQueue.tail);
#else
    assert(masked>=9 && handlers[0].ctx!=handlers[1].ctx && !idleQueue.error());
    assert(!idleQueue.head && !idleQueue.tail);
#ifndef K70_TEST_SPI_RACE
    assert(masked==(count==27?20:18+(count-26)*4) && idleProbes==7 && idleReads==22 && idleStopped && idleOpened);
#endif
#endif
#else
    assert(masked==4);
#endif
    constexpr uintptr_t fields[]={frontBase+0x2508,top+0x10a0,top+0x10f0,top+0x1090,top+0x1080};
    constexpr unsigned programmed[]={10131968u>>8,0x19fa800|0x1000|0x200000,0x10186005|0x18|0x800000,0x4000,0x182107};
    for(unsigned i=0;i<5;i++){
        assert(trace[8+i]==fields[i] && trace[count-9-i]==fields[i]);
        assert(armLog.before[i]==(i==4) && armLog.after[i]==(i==4) && armLog.program[i]==programmed[i]);
    }
#else
    constexpr unsigned count=16;
#endif
    assert(joined.readbacks==2 && joined.rollback==7 && writes==count);
    constexpr uintptr_t order[]={top+0x1500,top+0x1510,frontBase+0x250c,frontBase+0x2514,frontBase+0x2534,
        frontBase+0x253c,top+0x1200,top};
    for(unsigned i=0;i<8;i++){
        assert(trace[i]==order[i] && trace[count-1-i]==order[i]);
        if(trace[i]>=top)printf("decoder/wrapper offset 0x%lx\n",trace[i]-top);
        else printf("VFE relative offset 0x%lx\n",trace[i]-frontBase);
    }
    assert(!memcmp(before,dec,sizeof dec) && !memcmp(initial,vfeRegs,sizeof vfeRegs));

#if !defined(K70_RX_PATH)
    Rx::Log second{};
    CsidClock pair{bus,group,second};
    assert(!pair.start() && pair.stable());
#if defined(K70_DRY_JOIN)
    CsidWindow io{ife,pair,decoder,front,dry};
    dry.valid=false;
    assert(!io.usable());
    dry.valid=true;
#else
    Map decoder{top};
    CsidWindow io{ife,pair,decoder,front};
#endif
#else
    assert(io.vfe(3)==~0u && io.vfe(0x3000)==~0u);
#endif
    assert(io.csid(0xd00)==~0u && io.csid(0x501)==~0u);
    for(unsigned i=0;i<0x1d00;i++){
        if(i==Csid::VcDt || i==Csid::Cfg1)continue;
        assert(!io.pathWrite(i,Csid::pathWord));
    }
    decoder.va=0;
    assert(!io.csidBase() && !io.pathWrite(Csid::VcDt,Csid::pathWord));
    decoder.va=~uintptr_t(0)-16;
    assert(!io.csidBase() && !io.pathWrite(Csid::VcDt,Csid::pathWord));
#if defined(K70_RX_PATH)
    assert(writes==count);
    decoder.va=top;
    engine.va=~uintptr_t(0)-16;
    assert(!io.csidBase());
    engine.va=front.va;
    assert(!io.csidBase() && !io.usable());
#else
    assert(writes==count && !pair.stop());
#endif
    printf("HOST ONLY: production CSID0 map, clock sequence, all %u stores verified\n",count);
}
