// SPDX-License-Identifier: BSD-2-Clause-Patent
// Vermeer, isolated single camera worker. Never return CPU addresses,
// contents, or IOVAs to the observer. A cache transition can run only
// outside the platform lock, never in the sensor IRQ handler.
static DmaWindow::Log dmaLog;
#if !defined(K70_RX_STREAMIRQ)
static unsigned dmaEpoch;
#endif
static unsigned dmaChanges;
static uint64_t dmaUs[2];
template<class Window> struct ReceiverPages:Mem::Arm64Lines {
    Window &io;
    explicit ReceiverPages(Window &w):io(w){}
#if defined(K70_RX_CAPTURE) && !defined(K70_RX_BURST) && !defined(K70_RX_LIVE)
    Blank::Window blank{};
    // Caller already validated the full clock tree on this lock
    // acquisition. Never reuse this across a yield, even after an error.
    // Keep route, wire ownership, fault, sensor and power checks live.
    bool power(){
        if(!blank.entered || blank.closed)return io.dry.current();
        auto &d=io.dry;
        return blank.live(timeUs()) && d.entry && d.online && mediaOwner() &&
            session.step==4 && powerLog.on && !powerLog.off && lease.held &&
            d.sensor.master.empty() && d.sensor.valid() && !d.sensor.queue.tainted &&
            !d.bus.cci(Irq) && !setupLog.rc && setupLog.complete &&
            setupLog.initStandby && setupLog.off && blank.live(timeUs());
    }
#else
    bool power(){return io.dry.current();}
#endif
    bool held(unsigned gen){
        return gen==poolEpoch && gen==1 && binding.valid && !binding.revoked && pool.retain &&
            io.dry.route.held(gen) && !io.dry.route.r.abandon && !observed.denied &&
            !__atomic_load_n(&faults,__ATOMIC_ACQUIRE) && power();
    }
    bool owns(unsigned gen){
        return __atomic_load_n(&dmaEpoch,__ATOMIC_ACQUIRE)==gen && held(gen);
    }
    bool acquire(unsigned gen){
        if(!held(gen) || !io.owned() || !io.shut() ||
#if defined(K70_RX_STREAMIRQ)
           edgeLog.opened || edgeLog.attempt || liveJournal.state()!=StreamIrq::Journal::Closed ||
#else
           !deferredLog.restored || deferredLog.rc ||
#endif
           !io.dry.route.owner.owner.noFault() || !isolated() || !io.dry.route.r.checked ||
           io.dry.route.r.blocked!=3 || binding.checks!=6)return false;
        unsigned old=0;
        return __atomic_compare_exchange_n(&dmaEpoch,&old,gen,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
    }
    bool release(unsigned gen){
        if(!owns(gen) || !io.owned() || !io.shut())return false;
        return __atomic_compare_exchange_n(&dmaEpoch,&gen,0u,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
    }
    bool view(unsigned gen,unsigned i,Mem::Window &w){
        if(i>=Mem::Buffers || !owns(gen))return false;
        auto &f=pool.frame[i];
        if(!f.mem || !f.cpu || !f.wired || seenLength[i+1]!=K70Imx::Alloc)return false;
        w={static_cast<uint8_t*>(f.cpu),seenLength[i+1],gen,i,true};
        return w.matches(binding.slots[i]);
    }
    // Check the pinned objects without touching any device register.
    bool same(const Mem::Window &w,const K70Imx::Mapped &m){
        return w.epoch && w.epoch==poolEpoch && w.matches(m) && w.cpu==pool.frame[w.index].cpu &&
            w.epoch==__atomic_load_n(&dmaEpoch,__ATOMIC_ACQUIRE) &&
            Backing{}.wired(w.epoch) && binding.valid && binding.checked==pool.ranges.entries &&
            !binding.revoked && binding.slots[w.index].iova==m.iova && pool.retain &&
            !__atomic_load_n(&faults,__ATOMIC_ACQUIRE);
    }
    bool current(const Mem::Window &w,const K70Imx::Mapped &m){
        return !io.dry.route.owner.guard.ready() && same(w,m);
    }
    bool safeForCpu(unsigned gen,unsigned i){
        return i<Mem::Buffers && owns(gen) && io.owned() && io.shut() &&
            !io.csid(0x7c) && !io.csid(0xec) && !io.csid(0x8c) && !io.csid(0x9c) &&
            !io.vfe(0xc28) && !io.vfe(0xc2c) && !io.vfe(0x2528);
    }
    // Only the opt-in isolated stream build can issue a destination.
    // Recover posted buffers after shutdown in retireImages().
#if defined(K70_RX_CAPTURE) && !defined(K70_RX_BURST) && !defined(K70_RX_LIVE)
    bool submitting=false,refilling=false;
    bool ready(unsigned gen,unsigned i){
        if(refilling){
            return !submitting && i==2 && owns(gen) && dmaLog.step==2 && dmaLog.toDevice==3 &&
                !dmaLog.toCpu && dmaLog.posted==3 && !dmaLog.completed && !liveJournal.failure() &&
                liveJournal.size()==2 && liveJournal.state()==StreamIrq::Journal::Open &&
                livePins.valid() && io.vfe(Writer::Cfg)==WmGate::Run &&
                io.vfe(Writer::Consumed)==Mem::base(0)>>8 && !io.vfe(Writer::Offset) &&
                !io.vfe(0xc28) && !io.vfe(0xc2c) && io.csid(Packet::Control)==Packet::Select &&
                io.csid(Packet::Total)==liveJournal.records[1].count &&
                io.csid(Csid::VcDt)==PathLatch::Running && io.csid(Csid::Ctrl)==1;
        }
        return submitting && owns(gen) && i<2 && dmaLog.step==2 && dmaLog.toDevice==3 && !dmaLog.toCpu &&
            dmaLog.posted==((1u<<i)-1u) && io.vfe(Writer::Cfg)==WmGate::Run &&
            !io.vfe(Writer::Consumed) && !io.vfe(Writer::Offset) && !io.vfe(0xc28) &&
            io.csid(Packet::Control)==Packet::Select && !io.csid(Packet::Total) &&
            io.csid(Csid::VcDt)==PathLatch::Running && !io.csid(Csid::Ctrl) &&
            !liveJournal.failure() && livePins.valid();
    }
#else
    bool ready(unsigned,unsigned){return false;}
#endif
    bool drained(unsigned,unsigned,const K70Imx::Mapped &){return false;}
    bool change(Mem::Ownership &slot,const Mem::Window &w,const K70Imx::Mapped &m,bool cpu){
        if(!safeForCpu(w.epoch,w.index) || !same(w,m))return false;
        bool moved=false;
        auto start=timeUs();
        bool locked=io.dry.route.owner.guard.gap([&](){
            if(!current(w,m))return;
            if(!cpu)slot.markTail(w);
            moved=!slot.transition(*this,w,m,cpu);
        });
        dmaUs[cpu?1:0]+=timeUs()-start;
        if(!locked || !moved || !safeForCpu(w.epoch,w.index) || !same(w,m))return false;
        ++dmaChanges;
        return true;
    }
};
#if defined(K70_RX_WMCTL)
#if defined(K70_RX_STREAMIRQ)
#include "K70CameraStreamControl.inc"
#endif
#include "K70CameraWmGateIo.inc"
#endif
#if defined(K70_RX_LIVE)
#include "K70CameraLiveIo.inc"
#elif defined(K70_RX_BURST)
#include "K70CameraBurstIo.inc"
#elif defined(K70_RX_CAPTURE)
#include "K70CameraCaptureIo.inc"
#endif
template<class Window> static bool standbyBuffers(Window &io){
    ReceiverPages<Window> pages(io);
    DmaWindow::Session<ReceiverPages<Window>> sessionDma{pages,dmaLog};
    auto &s=dmaLog;
    s.rc=sessionDma.begin(poolEpoch,binding);
    for(unsigned i=0;!s.rc && i<Mem::Buffers;i++)s.rc=sessionDma.prepare(i,i+1);
#if defined(K70_RX_WMCTL)
#if defined(K70_RX_STREAMIRQ)
    StreamControl<Window> edge{io};
    if(!s.rc)s.rc=edge.arm();
    if(!s.rc && !edge.active())s.rc=-22;
#endif
    if(!s.rc)s.rc=gateTrial(io,pages,sessionDma);
#if defined(K70_RX_CAPTURE)
    if(!s.rc)return streamBuffers(io,pages,sessionDma,edge);
#endif
#if defined(K70_RX_STREAMIRQ)
    if(edgeLog.opened){
        const int close=edge.close();
        if(!livePins.drop() || close || liveJournal.size() || liveJournal.failure() ||
           __atomic_load_n(&liveJournal.late,__ATOMIC_ACQUIRE))s.rc=-23;
    }
#endif
#endif
    for(unsigned i=0;!s.rc && i<Mem::Buffers;i++)s.rc=sessionDma.recover(i);
    if(sessionDma.live)s.close=sessionDma.end();
    if(!io.dry.route.owner.guard.ready() || (sessionDma.live && s.posted!=s.completed)){
        io.dry.route.r.abandon=1;
        return false;
    }
    return !s.rc && !s.close && s.released && !s.posted && !s.completed &&
        s.guarded==3 && s.retired==3 && s.toCpu==3 && s.toDevice==3 &&
        !__atomic_load_n(&dmaEpoch,__ATOMIC_ACQUIRE) && dmaChanges==6 && io.owned();
}
static void reportBuffers(){
#if defined(K70_RX_CAPTURE)
    reportCapture();
#endif
#if defined(K70_RX_WMCTL)
    reportClientGate();
#endif
    const auto &r=dmaLog;
    printf("[k70-imx-cache] step=%u rc=%d close=%d gen=%u views=%u line=%u give=%u take=%u tails=%u retired=%u gaps=%u us=%llu,%llu release=%u posts=%u done=%u" K70_IMX_CACHE_TRACE "\n",
        r.step,r.rc,r.close,r.gen,r.views,r.line,r.toDevice,r.toCpu,r.guarded,r.retired,dmaChanges,dmaUs[0],dmaUs[1],
        r.released,r.posted,r.completed);
}
