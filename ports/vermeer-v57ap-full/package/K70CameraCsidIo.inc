// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "K70CameraTrace.h"
// IFE0 and CSID0 on XO. Separate images qualify reset IRQs or a reversible
// selector change. No lane startup, enabled RDI, data transfer or DMA.
#if !defined(K70_RX_PATH)
using CsidClock=Rx::Clocks<ClockIo,true>;
static Rx::Log csidLog;
#endif
#if K70_IFE_PROFILE>=5
#if K70_IFE_PROFILE>=6
static Csid::Log pathLog;
#if K70_IFE_PROFILE>=8
static Link::Observation linkState;
#endif
#endif
struct CsidReadout {
    unsigned version,rdi,rx,allow[4];
    K70Imx::Edge irq;
};
static CsidReadout csidRows[2];
static unsigned csidCount;
#if K70_IFE_PROFILE>=11
static Ingress::Evidence ingress;
#if K70_IFE_PROFILE>=12
static Writer::Log preparedWriter;
static Prepare::Result joined;
#if K70_IFE_PROFILE==13
static RdiArm::Log armLog;
#include "K70CameraSignalIo.inc"
#if defined(K70_PARKED_SPI)
#include "K70CameraIdleIrq.inc"
#if defined(K70_RDI_METER)
static Meter::Log meter;
#endif
#endif
#endif
#endif
#if defined(K70_RX_PATH)
static unsigned readySource[2][3];
static int standbyPathRc;
#if defined(K70_RX_LATCH)
static PathLatch::Log pathLatch;
#if defined(K70_RX_DEFER)
#if !defined(K70_RX_STREAMIRQ)
static Deferred::Log deferredLog;
template<class Window> struct DeferredPort {
    Window &io;
    bool quiet(){
        if(!io.usable() || !io.linesHeld() || parkedState(1) || !io.shut() ||
           io.csid(Csid::VcDt)!=PathLatch::Idle || io.csid(Csid::Ctrl) ||
           io.vfe(Writer::Address) || io.vfe(Writer::Consumed) ||
           io.vfe(Writer::Cfg)!=0x10 || !io.dry.current())return false;
        for(auto r:Link::FrontIrq)if(io.vfe(r))return false;
        for(unsigned i=1;i<RdiArm::N;i++){
            auto w=RdiArm::plan[i];
            if(io.csid(w.reg)!=w.on || io.csid(w.reg-4))return false;
        }
        return io.linesHeld();
    }
    bool ready(){return pathLatch.back==3 && pathLatch.checked==15 && !pathLatch.rc &&
        !pathLatch.close && io.owned() && quiet();}
    int check(){return parkedState(0);}
    bool disabled(){return !check();}
    int enable(){return ready()?armcpu_spi_deferred(Signal::Decoder,2,resetIrq,parkedContext(0),nullptr):-1;}
    bool active(){return !armcpu_spi_deferred(Signal::Decoder,3,resetIrq,parkedContext(0),nullptr);}
    int mask(){return armcpu_spi_mask(Signal::Decoder,true);}
    void pause(){IODelay(5);}
};
#endif
#if defined(K70_RX_CACHE)
#include "K70CameraDmaWindowIo.inc"
#endif
#endif
#endif
#else
static unsigned noSource[2][3];
#endif
#elif K70_IFE_PROFILE>=9
#include "K70CameraSignalIo.inc"
#endif
struct CsidWindow {
#if defined(K70_RX_PATH)
    // The wrapper and engine are mapped independently. Decoder offsets
    // never apply to the wrapper, even during a partial rollback.
    Map &decoder,&front,&engine;
    PoweredWindow &dry;
    bool current(unsigned generation){
        return generation==1 && decoder.va && front.va && engine.va && decoder.va!=engine.va &&
               front.va!=decoder.va && front.va!=engine.va && dry.current() &&
               rd32(front.va,0)==0x30010000 && rd32(front.va,0x2500)==0x10;
    }
#else
    IFE::Island<ClockIo> &island;
    CsidClock &clock;
    Map &decoder,&front;
#if defined(K70_DRY_JOIN)
    DryWindow &dry;
#endif
    bool current(unsigned generation){
#if defined(K70_DRY_JOIN)
        if(!dry.current())return false;
#endif
        return generation==1 && decoder.va && front.va && island.stable() && clock.stable() &&
               rd32(front.va,0)==0x30010000 && rd32(front.va,0x2500)==0x10;
    }
#endif
    uint64_t ticks(){return mach_absolute_time();}
#if K70_IFE_PROFILE>=8
    // Both read and write offsets are relative to the decoder. Only wrapper
    // operations may use decoder.va directly on the combined mapping.
    uintptr_t csidBase() const {
        static_assert(Link::Offset==0x1000 && Link::Decoder==0xacb7000 && Link::Wrapper==0xacb6000,
                      "vermeer CSID0 window");
#if defined(K70_RX_PATH)
        return decoder.va && decoder.va<=~uintptr_t(0)-0x1000 && engine.va && front.va &&
               engine.va!=decoder.va && engine.va!=front.va && decoder.va!=front.va &&
               engine.va<=~uintptr_t(0)-0x1000 && front.va<=~uintptr_t(0)-0x3000?engine.va:0;
#else
        return decoder.va && decoder.va<=~uintptr_t(0)-(Link::Offset+0xd00)?decoder.va+Link::Offset:0;
#endif
    }
    unsigned csid(unsigned reg){return csidBase() && !(reg&3) && reg<0xd00?rd32(csidBase(),reg):~0u;}
    unsigned wrapper(unsigned reg){
        return csidBase() && (reg==Link::Route || reg==Link::Dual)?rd32(decoder.va,reg):~0u;
    }
#else
    uintptr_t csidBase() const {return decoder.va;}
    unsigned csid(unsigned reg){return csidBase() && !(reg&3) && reg<0xd00?rd32(csidBase(),reg):~0u;}
#endif
    unsigned vfe(unsigned reg){
#if defined(K70_RX_PATH)
        if(!front.va || (reg&3) || reg>=0x3000)return ~0u;
#endif
        return rd32(front.va,reg);
    }
    unsigned faults(){return ~0u;} // no writer lease, even under the mapped receiver test
#if K70_IFE_PROFILE>=6
    bool usable(){return current(1);}
    void pause(){IODelay(20);}
#if K70_IFE_PROFILE>=11
    bool shut(){
#if defined(K70_RX_PATH)
        return usable() && !csid(0x208) && !csid(Csid::Ctrl) && !(csid(Csid::VcDt)&Csid::PathOn) &&
            Retired::address(vfe(Writer::Address)) && Retired::consumed(vfe(Writer::Consumed)) &&
            vfe(Writer::Cfg)==0x10 && dry.current();
#else
        auto &bus=island.io;
        return isolated() && usable() && padsFree(bus.w) && !observed.choice.routed &&
               bus.cc(Branch[5])==ClkOff && bus.cc(Front::gate[0])==ClkOff &&
               bus.cc(Front::gate[1])==ClkOff && !vfe(0x2574) && vfe(0x2500)==0x10;
#endif
    }
    bool recordPark(unsigned pass){
        if(pass>1 || !shut())return false;
        constexpr unsigned watch[]={Branch[5],Front::gate[0],Front::gate[1]};
        for(unsigned i=0;i<3;i++){
#if defined(K70_RX_PATH)
            readySource[pass][i]=dry.bus.cc(watch[i]);
            if((readySource[pass][i]&(ClkOff|1u))!=1)return false;
#else
            noSource[pass][i]=island.io.cc(watch[i]);
            if(noSource[pass][i]!=ClkOff)return false;
#endif
        }
        return shut();
    }
    unsigned peer(unsigned reg){
        if(!csidBase() || (reg!=4 && reg!=8 && reg!=16 && reg!=20))return ~0u;
        return rd32(decoder.va,reg);
    }
#if K70_IFE_PROFILE>=12
#if K70_IFE_PROFILE==13
    bool linesHeld(){
        return signalLog.registered==2 && signalLog.stage==2 && !signalLog.rc &&
            !signalLog.close && !signalLog.issued && signalLog.returned && signalLog.quiet &&
            !signalLog.mask[0] && !signalLog.mask[1] &&
            !__atomic_load_n(&frontUnexpected,__ATOMIC_ACQUIRE) && csidPulse.available();
    }
#if defined(K70_RX_LATCH)
    bool owned(){
        return csidBase() && linesHeld() && !parkedState(0) && !parkedState(1) &&
            idleStopped && idleQueue.state()==RdiIrq::Queue::Closed && !idleQueue.error() &&
            !idleQueue.head && !idleQueue.tail && !joined.rc && !joined.rollback && joined.step==4 &&
            armLog.step==4 && !armLog.rc && !armLog.back && armLog.checked==RdiArm::All &&
            boundReport.checked && boundReport.blocked==3 && !boundReport.returned &&
            !boundReport.abandon && usable();
    }
    bool write(PathLatch::Op op){
        unsigned i=static_cast<unsigned>(op);
        if(i>=4 || !owned() || !(pathLatch.issued&(1u<<i)) ||
           (pathLatch.checked&(1u<<i)))return false;
        const auto w=PathLatch::change[i];
        if(csid(w.reg)!=w.from || (w.reg==Csid::Ctrl?csid(Csid::VcDt)!=PathLatch::Running:csid(Csid::Ctrl)!=0) ||
           vfe(Writer::Cfg)!=0x10 || vfe(Writer::Address) || vfe(Writer::Consumed))return false;
        wr32(csidBase(),w.reg,w.to);
        __asm__ volatile("dsb sy":::"memory");
        return csid(w.reg)==w.to;
    }
    bool stopUncertain(){
        if(!owned() || !(pathLatch.issued&2) || (pathLatch.issued&4) ||
           csid(Csid::VcDt)!=PathLatch::Running || csid(Csid::Ctrl))return false;
        pathLatch.issued|=4;
        wr32(csidBase(),Csid::Ctrl,0);
        __asm__ volatile("dsb sy":::"memory");
        return !csid(Csid::Ctrl);
    }
#endif
#if defined(K70_RDI_METER)
    bool meterOwned(){
        if(!idleStopped || idleQueue.state()!=RdiIrq::Queue::Closed || idleQueue.error() ||
           idleQueue.head || idleQueue.tail || !linesHeld() || !shut() || !geometryReady() ||
           armLog.step!=4 || armLog.checked!=RdiArm::All || armLog.back || joined.step!=4 ||
           joined.rollback || csid(Csid::Wires)!=Ingress::RxDphy || csid(Csid::Ecc)!=1 ||
           wrapper(Link::Route)!=Ingress::Camera || wrapper(Link::Dual) || !csidBase())return false;
        for(unsigned i=0;i<RdiArm::N;++i){
            const auto p=RdiArm::plan[i];
            if((i?csid(p.reg):vfe(p.reg))!=p.on)return false;
        }
        return linesHeld() && shut();
    }
    bool programMeter(unsigned i,bool back){
        auto refuse=[&](unsigned why){
            if(!meter.where){meter.where=why;meter.last=i|(back?4u:0u);}
            return false;
        };
        if(i>=2)return refuse(1);
        if(!meterOwned())return refuse(2);
        if(meter.stage<2 || meter.stage>3 || meter.restored&(1u<<i) || !(meter.attempt&(1u<<i)))return refuse(3);
        if(!back && (meter.stage!=2 || meter.attempt!=(2u<<i)-1 || meter.restored ||
                     meter.verified!=(1u<<i)-1))return refuse(4);
        if(back && (meter.attempt&~meter.restored)!=(2u<<i)-1)return refuse(5);
        const auto r=Meter::field[i];
        const auto from=back?Meter::active[i]:Meter::inactive[i];
        const auto to=back?Meter::inactive[i]:Meter::active[i];
        if(!Meter::allowed(i,r,from,to))return refuse(6);
        if(parkedState(0) || parkedState(1))return refuse(7);
        if(!meterOwned())return refuse(8);
        if(csid(Csid::VcDt)!=Csid::pathWord || csid(Csid::Ctrl) || csid(Meter::Expected))return refuse(9);
        if(csid(Meter::field[1-i])!=(i?Meter::active[0]:Meter::inactive[1]))return refuse(10);
        const auto pre=csid(r);
        if(!back)meter.prior[i]=pre;
        if(pre!=from)return refuse(11);
        wr32(csidBase(),r,to);
        __asm__ volatile("dsb sy":::"memory");
        const auto actual=csid(r);
        if(back){meter.rolled|=1u<<i;meter.readback[i]=actual;}
        else{meter.issued|=1u<<i;meter.observed[i]=actual;}
        if(actual!=to){meter.bad[i]=actual;return refuse(12);}
        if(parkedState(0) || parkedState(1))return refuse(13);
        return meterOwned() || refuse(14);
    }
#endif
    bool armField(unsigned i,bool restore){
        if(i>=RdiArm::N || !csidBase() || !linesHeld() || !shut() || !Prepare::format(*this) ||
           !geometryReady() || csid(Csid::Ctrl) || csid(Csid::Wires)!=Ingress::RxDphy ||
           wrapper(Link::Route)!=Ingress::Camera || wrapper(Link::Dual))return false;
        if(joined.step!=4 || joined.rollback || !joined.readbacks || !(armLog.attempt&(1u<<i)) ||
           armLog.back&(1u<<i) || armLog.before[i]!=RdiArm::plan[i].off)return false;
        const auto p=RdiArm::plan[i];
        const auto from=restore?p.on:p.off,to=restore?p.off:p.on;
        if(!restore){
            if(armLog.step!=2 || armLog.checked!=(1u<<i)-1 || armLog.back)return false;
            for(unsigned r:Link::FrontIrq)if(vfe(r))return false;
            for(unsigned k=1;k<RdiArm::N;k++)if(csid(RdiArm::plan[k].reg-4))return false;
        }
        if(!linesHeld() || !shut() || (i?csid(p.reg):vfe(p.reg))!=from)return false;
        wr32(i?csidBase():front.va,p.reg,to);
        __asm__ volatile("dsb sy":::"memory");
        return linesHeld() && shut() && (i?csid(p.reg):vfe(p.reg))==to;
    }
#endif
    bool geometryReady(){return Prepare::geometry(*this);}
    bool geometryWrite(unsigned reg,unsigned from,unsigned value){
        if(!Writer::selectable(reg) || !shut() || !Prepare::format(*this) ||
           csid(Csid::Ctrl) || csid(Csid::Wires)!=Csid::disconnected ||
           wrapper(Link::Route)!=1 || wrapper(Link::Dual) || vfe(reg)!=from)return false;
        wr32(front.va,reg,value);__asm__ volatile("dsb sy":::"memory");
        return shut() && vfe(reg)==value;
    }
#endif
    bool select(unsigned i,unsigned from,unsigned to){
#if K70_IFE_PROFILE>=12
        if(!shut() || !Prepare::format(*this) || !geometryReady())return false;
#else
        if(!shut() || csid(Csid::VcDt))return false;
#endif
        if(!shut() || i>1 || !linkState.seen || linkState.rc ||
           csid(Csid::Ctrl) || csid(0x7c) || csid(0x80)!=1 || csid(0x9c) || csid(0xec))return false;
        if(i){
            if(wrapper(0)!=from || csid(Csid::Wires)!=Ingress::RxDphy ||
                !((from==1 && to==Ingress::Camera) || (from==Ingress::Camera && to==1)))return false;
        }else if(csid(Csid::Wires)!=from || wrapper(0)!=1 ||
            !((from==Ingress::RxOff && to==Ingress::RxDphy) ||
              (from==Ingress::RxDphy && to==Ingress::RxOff)))return false;
        if(!csidBase())return false;
        if(i)wr32(decoder.va,Link::Route,to);
        else wr32(csidBase(),Csid::Wires,to);
        __asm__ volatile("dsb sy":::"memory");return true;
    }
#endif
#if K70_IFE_PROFILE==7 || K70_IFE_PROFILE>=12
    bool pathWrite(unsigned reg,unsigned value){
        if(!csidBase() || !Csid::pathRegister(reg) || !usable())return false;
#if K70_IFE_PROFILE>=12
        if(!shut() || wrapper(Link::Route)!=1 || wrapper(Link::Dual))return false;
#endif
        if(csid(0)!=Csid::decoderVersion ||
           csid(Csid::Wires)!=Csid::disconnected || csid(Csid::Ctrl) ||
           (csid(Csid::VcDt)&Csid::PathOn))return false;
        if(csidBase() && Csid::mayWritePath(reg,csid(reg),value)){
            wr32(csidBase(),reg,value);__asm__ volatile("dsb sy":::"memory");return true;
        }
        return false;
    }
#endif
#endif
    int sample(){
        if(!current(1) || csidCount)return -20;
        for(unsigned i=0;i<2;i++){
            auto &q=csidRows[i];
            if(!current(1))return -21;
            q.version=csid(0);
            if(!q.version || q.version==~0u || (i && q.version!=csidRows[0].version))return -22;
            q.rdi=csid(0x500);q.rx=csid(0x200);
            q.allow[0]=csid(0x80);q.allow[1]=csid(0x90);q.allow[2]=csid(0xa0);q.allow[3]=csid(0xf0);
            if(!q.irq.latch(*this,1))return -23;
            ++csidCount;
            if(!i)IODelay(20);
        }
        for(unsigned i=0;i<2;i++){
            const auto &q=csidRows[i];
            if(q.irq.top || q.irq.rdi || q.irq.rx || q.irq.done || q.irq.bus || q.rdi ||
               q.allow[1] || q.allow[2] || q.allow[3])return -24;
#if K70_IFE_PROFILE>=6
            // A reset-only interrupt mask is not a pending reset.
            // Preserve every bit of the observed four-lane, PHY-none state.
            if(q.version!=Csid::decoderVersion || q.rx!=Csid::disconnected || q.allow[0]!=Csid::resetOnly)return -24;
#else
            if(q.rx || q.allow[0])return -24;
#endif
        }
        if(!current(1) || csidRows[1].irq.tick<=csidRows[0].irq.tick)return -25;
#if K70_IFE_PROFILE>=6
        Csid::Setup<CsidWindow> setup={*this,pathLog};
        pathLog.rc=setup.snapshot();
#if K70_IFE_PROFILE==7
        if(!pathLog.rc)pathLog.rc=setup.prepare();
        pathLog.close=setup.restore();
#endif
        if(pathLog.rc || pathLog.close)return -26;
#if K70_IFE_PROFILE>=8
        linkState.rc=linkState.observe(*this);
        if(linkState.rc || !setup.disabled())return -29;
#if K70_IFE_PROFILE>=12
        if(!recordPark(0))return -32;
#if K70_IFE_PROFILE==13
        if(testSignal(*this) || !linesHeld() || !setup.disabled())return -30;
#endif
        Prepare::Disabled<CsidWindow> both={*this,setup,preparedWriter,ingress,joined};
        joined.rc=both.prepare();
#if K70_IFE_PROFILE==13
        if(!joined.rc){
            RdiArm::Stage<CsidWindow> masks={*this,armLog};
            armLog.rc=masks.prepare();
#if defined(K70_DRY_JOIN) || defined(K70_RX_PATH)
            if(!armLog.rc && (!masks.matches(RdiArm::All) || !dry.qualify() ||
                              !masks.matches(RdiArm::All)))armLog.rc=-15;
#if defined(K70_PARKED_SPI)
            if(!armLog.rc && (!maskedQueue(*this) || !masks.matches(RdiArm::All)))armLog.rc=-16;
#if defined(K70_RX_LATCH)
            if(!armLog.rc){
                PathLatch::Standby<CsidWindow> gate{*this,pathLatch};
                pathLatch.rc=gate.start();
                pathLatch.close=gate.stop();
                if(pathLatch.rc || pathLatch.close || pathLatch.back!=3 || pathLatch.checked!=15 ||
                   !masks.matches(RdiArm::All))armLog.rc=-18;
#if defined(K70_RX_DEFER)
                if(!armLog.rc){
#if !defined(K70_RX_STREAMIRQ)
                    DeferredPort<CsidWindow> edge{*this};
                    Deferred::Standby<DeferredPort<CsidWindow>> trial{edge,deferredLog};
                    deferredLog.rc=trial.run();
                    if(deferredLog.rc || !deferredLog.restored || !masks.matches(RdiArm::All))armLog.rc=-19;
#endif
#if defined(K70_RX_CACHE)
                    if(!armLog.rc && (!standbyBuffers(*this) || !masks.matches(RdiArm::All)))armLog.rc=-20;
#endif
                }
#endif
            }
#endif
#if defined(K70_RDI_METER)
            if(!armLog.rc){
                Meter::Trial<CsidWindow> mk={*this,meter};
                meter.rc=mk.start();
                if(!meter.rc && !mk.idle())meter.rc=-12;
                meter.close=mk.stop();
                if(meter.rc || meter.close || !masks.matches(RdiArm::All))armLog.rc=-17;
            }
#endif
#endif
#endif
            armLog.close=masks.restore();
        }
#endif
        joined.close=both.restore();
#if K70_IFE_PROFILE==13
        if(armLog.rc || armLog.close || !linesHeld())return -34;
#endif
        if(!recordPark(1) || joined.rc || joined.close || !setup.disabled())return -33;
#elif K70_IFE_PROFILE==11
        Ingress::Switch<CsidWindow> route={*this,ingress};
        if(!recordPark(0))return -32;
        ingress.rc=route.start();
        ingress.close=route.stop();
        if(!recordPark(1) || ingress.rc || ingress.close || !setup.disabled())return -31;
#elif K70_IFE_PROFILE>=9
        if(testSignal(*this) || !setup.disabled())return -30;
#endif
#endif
#endif
        return 0;
    }
};
#endif
#if !defined(K70_RX_PATH)
#if defined(K70_DRY_JOIN)
static int csidSurvey(IFE::Island<ClockIo> &island,Map &front,DryWindow &dry){
    if(!dry.current())return -27;
#else
static int csidSurvey(IFE::Island<ClockIo> &island,Map &front){
#endif
    auto &z=csidLog;
    if(!island.stable() || !front.va || rd32(front.va,0x2500)!=0x10)return -27;
    CsidClock pair={island.io,island.group,z};
    z.rc=pair.start();
#if K70_IFE_PROFILE>=5
    if(!z.rc && pair.stable()){
#if defined(K70_DRY_JOIN)
        Map &decoder=dry.decoder;
        if(!decoder.va || !dry.current())z.rc=-19;
#else
        Map decoder;
#if K70_IFE_PROFILE>=8
        if(!decoder.open(Link::Wrapper,Link::Offset+0xd00))z.rc=-19;
#else
        if(!decoder.open(0xacb7000,0xd00))z.rc=-19;
#endif
#endif
        else {
#if defined(K70_DRY_JOIN)
            CsidWindow w={island,pair,decoder,front,dry};
#else
            CsidWindow w={island,pair,decoder,front};
#endif
            z.rc=w.sample();
        }
    }else if(!z.rc)z.rc=-18;
#endif
    z.close=pair.stop();
    return z.close || z.rc || !island.stable()?-28:0;
}
#endif
static void showCsid(){
#if defined(K70_PARKED_SPI)
    showIdleQueue();
#if defined(K70_RDI_METER)
    printf("[k70-imx-meter] rc=%d close=%d stage=%u attempt=%u checked=%u back=%u cfg=0x%x,0x%x idle=0x%x,0x%x,0x%x restore=0x%x,0x%x frames=0\n",
        meter.rc,meter.close,meter.stage,meter.attempt,meter.verified,meter.restored,
        meter.running[0],meter.running[1],meter.counters[0],meter.counters[1],meter.counters[2],
        meter.after[0],meter.after[1]);
    printf("[k70-imx-meterio] failed=%u index=%u writes=0x%x undone=0x%x pre=0x%x,0x%x post=0x%x,0x%x undo=0x%x,0x%x bad=0x%x,0x%x\n",
        meter.where,meter.last,meter.issued,meter.rolled,meter.prior[0],meter.prior[1],meter.observed[0],
        meter.observed[1],meter.readback[0],meter.readback[1],meter.bad[0],meter.bad[1]);
#endif
#endif
#if K70_IFE_PROFILE>=11
#if defined(K70_RX_PATH)
#if defined(K70_RX_LATCH)
    const auto &la=pathLatch;
    printf("[k70-imx-pathctl] step=%u rc=%d close=%d issued=0x%x checked=0x%x back=%u seen=0x%x fault=0x%x val=0x%x stream=0 dma=0 frames=0\n",
        la.step,la.rc,la.close,la.issued,la.checked,la.back,la.observed,la.fault,la.word);
    for(unsigned j=0;j<4;j++)printf("[k70-imx-ctlpass] i=%u cfg=0x%x ctrl=0x%x halt=0x%x\n",
        j,la.cfg[j],la.ctrl[j],la.halt[j]);
#if defined(K70_RX_DEFER)
#if !defined(K70_RX_STREAMIRQ)
    const auto &de=deferredLog;
    printf("[k70-imx-defer] rc=%d attempt=%u enabled=%d active=%u quiet=%u mask=%d polls=%u verify=%d disabled=%u restored=%u stream=0 dma=0 frames=0\n",
        de.rc,de.attempt,de.enable,de.active,de.quiet,de.mask,de.polls,de.verify,de.disabled,de.restored);
#else
    reportEdge();
#endif
#if defined(K70_RX_CACHE)
    reportBuffers();
#endif
#endif
#endif
    printf("[k70-imx-readyclock] rc=%d first=0x%x,0x%x,0x%x final=0x%x,0x%x,0x%x" K70_IMX_TRANSFER_TRACE "\n",
        standbyPathRc,readySource[0][0],readySource[0][1],readySource[0][2],readySource[1][0],readySource[1][1],readySource[1][2]);
#else
    printf("[k70-imx-nosource] first=0x%x,0x%x,0x%x final=0x%x,0x%x,0x%x frames=0\n",
        noSource[0][0],noSource[0][1],noSource[0][2],noSource[1][0],noSource[1][1],noSource[1][2]);
#endif
#if K70_IFE_PROFILE>=12
#if K70_IFE_PROFILE==13
    signalReport();
    const auto &a=armLog;
    printf("[k70-imx-masks] rc=%d close=%d step=%u attempted=0x%x checked=0x%x back=0x%x holds=%u pending=0x%x" K70_IMX_TRANSFER_TRACE "\n",
        a.rc,a.close,a.step,a.attempt,a.checked,a.back,a.readbacks,a.pending);
    for(unsigned i=0;i<RdiArm::N;i++)
        printf("[k70-imx-mask] i=%u reg=0x%x before=0x%x live=0x%x after=0x%x\n",
            i,RdiArm::plan[i].reg,a.before[i],a.program[i],a.after[i]);
#endif
    const auto &j=joined;
    const auto &w=preparedWriter;
    printf("[k70-imx-join] rc=%d close=%d step=%u matched=%u path=%u geometry=%u selectors=%u rollback=0x%x frames=0\n",
           j.rc,j.close,j.step,j.readbacks,j.paths,j.geometry,j.links,j.rollback);
    printf("[k70-imx-output] rc=%d close=%d step=%u changed=0x%x restored=%u ctrl=0x%x,0x%x consumed=0x%x,0x%x fail=0x%x value=0x%x\n",
           w.rc,w.close,w.step,w.changed,w.restored,w.ctrl[0],w.ctrl[1],w.addr[0],w.addr[1],w.fail,w.value);
    for(unsigned i=0;i<Writer::Fields;++i)
        printf("[k70-imx-geometry] i=%u reg=0x%x first=0x%x second=0x%x prog=0x%x end=0x%x\n",
               i,Writer::settings[i].reg,w.before[i],w.repeat[i],w.program[i],w.after[i]);
#endif
    const auto &q=ingress;
    printf("[k70-imx-ingress] step=%u rc=%d close=%d tries=%u verified=%u restored=%u before=0x%x,0x%x live=0x%x,0x%x end=0x%x,0x%x peers=0x%x,0x%x,0x%x,0x%x frames=0\n",
        q.stage,q.rc,q.close,q.attempted,q.verified,q.restored,q.before[0],q.before[1],q.live[0],q.live[1],
        q.after[0],q.after[1],q.peer[0],q.peer[1],q.peer[2],q.peer[3]);
#elif K70_IFE_PROFILE>=9
    signalReport();
#endif
#if !defined(K70_RX_PATH)
    const auto &z=csidLog;
    printf("[k70-imx-decoder] profile=%u rc=%d close=%d step=%u fail=0x%x value=0x%x roots=%u gates=%u off=%u restored=%u frames=0\n",
        K70_IFE_PROFILE,z.rc,z.close,z.step,z.fail,z.value,z.roots,z.gates,z.closed,z.restored);
    for(unsigned i=0;i<2;i++)
        printf("[k70-imx-decclk] i=%u cmd=0x%x branch=0x%x on=0x%x rate=0x%x live=0x%x off=0x%x end=0x%x final=0x%x\n",
            i,CsidClock::rcg(i),CsidClock::cbcr(i),z.active[i],z.rate[i],z.running[i],z.after[i],z.ended[i],z.last[i]);
#endif
#if K70_IFE_PROFILE>=5
    for(unsigned i=0;i<2;i++){
        const auto &q=csidRows[i];const auto &e=q.irq;
        printf("[k70-imx-csid] i=%u read=%u ver=0x%x cfg=0x%x,0x%x mask=0x%x,0x%x,0x%x,0x%x irq=0x%x,0x%x,0x%x,0x%x bus=0x%x ticks=%llu\n",
            i,i<csidCount,q.version,q.rdi,q.rx,q.allow[0],q.allow[1],q.allow[2],q.allow[3],e.top,e.done,e.rx,e.rdi,e.bus,(unsigned long long)e.tick);
    }
#if K70_IFE_PROFILE>=6
    const auto &p=pathLog;
    printf("[k70-imx-dtype] phase=%u rc=%d close=%d changed=0x%x verified=%u restored=%u bad=0x%x word=0x%x frames=0\n",
        p.phase,p.rc,p.close,p.changed,p.checked,p.restored,p.bad,p.word);
    for(unsigned i=0;i<Csid::Words;i++)
        printf("[k70-imx-dtreg] i=%u reg=0x%x first=0x%x second=0x%x prog=0x%x end=0x%x\n",
            i,Csid::pathSetup[i].offset,p.initial[i],p.again[i],p.program[i],p.after[i]);
#if K70_IFE_PROFILE>=8
    for(unsigned i=0;i<linkState.seen;i++){
        const auto &s=linkState.samples[i];const auto &a=s.irq;
#if K70_IFE_PROFILE>=11
        printf("[k70-imx-link] i=%u rc=%d route=0x%x dual=0x%x rx=0x%x ecc=0x%x active=0x%x commands=0x%x other=0x%x vfe=0x%x,0x%x,0x%x,0x%x bus=0x%x,0x%x,0x%x,0x%x scan_writes=0 frames=0\n",
#else
        printf("[k70-imx-link] i=%u rc=%d route=0x%x dual=0x%x rx=0x%x ecc=0x%x active=0x%x commands=0x%x other=0x%x vfe=0x%x,0x%x,0x%x,0x%x bus=0x%x,0x%x,0x%x,0x%x writes=0 frames=0\n",
#endif
               i,linkState.rc,s.route,s.dual,s.rx,s.ecc,s.active,s.commands,s.other,
               a[0],a[1],a[2],a[3],a[4],a[5],a[6],a[7]);
    }
#endif
#endif
#endif
}
