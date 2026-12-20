// SPDX-License-Identifier: BSD-2-Clause-Patent
// Isolated diagnostic, IMX355 slot 2 to CSID0/RDI0 and IFE0/WM23 only.
// Destinations stay wired after closing the engine. The consumer runs
// only after physical shutdown, SMMU detach, TLB sync and lease retirement.
struct CaptureLog {
    unsigned phase,permit,select,path,writer,entries,updates,resumed;
    unsigned sensorOff,paused,disabled,halted,headerOff,quiesced,staged,dropped;
    unsigned addrRead[2],ctrl,client,raw[4],front[4],after,finished,guarded,cleared;
    unsigned bytes,doneMask,classified,complete,ordered,invalid,irqDone,rawLines;
    int rc,stop,edge,cleanup,retire;
    Packet::Raw packet;
    Optical::PulseLog optical;
    Capture::Exposure pulse;
    StreamIrq::Sample finalSample;
    FrontAck::Log frontAck;
    Arrival::Sequence timing;
    Duo::Gate gate;
    Duo::Difference delta;
    unsigned rapid,reason,stampUs,entryAt,totalAt,addrAt,usedAt,topAt,failUs;
    unsigned acceptedUs,issuedUs,updatedUs,finishedUs;
    unsigned outside[2],rejectedUs,cancelled;
    unsigned reservedAt,checkedAt,validatedAt;
    unsigned priorRx,afterRx;
    Layout::Note layout[Mem::Buffers];
    unsigned anchor;
    StreamStats::Frame stats[Mem::Buffers];
};
static CaptureLog flight;
struct Kept {
    K70Imx::Mapped spans[Mem::Buffers];
    Mem::Window windows[Mem::Buffers];
    Mem::Ownership slots[Mem::Buffers];
};
static Kept captured;
template<class W> struct CapturePath {
    W &io;
    ReceiverPages<W> &pages;
    DmaWindow::Session<ReceiverPages<W>> &x;
    StreamControl<W> &line;
    CaptureLog &s;
    unsigned reserveWord=0;
    bool owned(){
        return io.csidBase() && io.linesHeld() && pages.owns(poolEpoch) && livePins.valid() &&
            livePins.front==io.front.va && livePins.engine==io.csidBase() &&
            io.csid(0)==Csid::decoderVersion && io.vfe(0)==0x30010000 &&
            io.wrapper(Link::Route)==Ingress::Camera && !io.wrapper(Link::Dual) &&
            io.csid(Csid::Wires)==Ingress::RxDphy && io.csid(Csid::Ecc)==1 &&
            !parkedState(1);
    }
    unsigned packets(){return io.csid(Packet::Total);}
    bool nearEnd(){
        // Called only after Pulse's second current() and before guard.gap.
        if(!livePins.valid() || liveJournal.failure() || s.rapid>=96)return false;
        if(!Duo::near(packets(),s.gate))return false;
        ++s.rapid;
        return true;
    }
    void awaitBoundary(){
        // This interval can inspect only the published atomics. The
        // complete domain and clock checks run again on reacquisition.
        struct Poll {
            bool healthy(){
                return !liveJournal.failure() && !signalFaults() &&
                    !__atomic_load_n(&liveJournal.late,__ATOMIC_ACQUIRE);
            }
            unsigned size(){return liveJournal.size();}
            void wait(unsigned us){IODelay(us);}
        } poll;
        unsigned i=s.gate.ready()?1:0;
        s.outside[i]+=Margin::awaitDone(poll,i?4u:2u);
    }
    bool opticalReady(){
        return s.permit && s.resumed && s.entries==3 && s.updates==3 && dmaLog.posted==3 &&
            s.phase==5 && !s.paused && !s.optical.stopAttempt && !s.staged && current();
    }
    bool current(){
        const auto allowed=StreamIrq::RxInfo|
            (liveJournal.strobeState()==1?StreamIrq::ResetDone:0u);
        return !s.gate.rc && owned() && !liveJournal.failure() && !io.vfe(0xc28) && !io.vfe(0xc2c) &&
            io.vfe(Writer::Cfg)==WmGate::Run && !io.vfe(Writer::Offset) &&
            io.csid(Packet::Control)==Packet::Select && !io.csid(Packet::Corrections) &&
            !io.csid(Packet::CrcErrors) && !(io.csid(Packet::Status)&~allowed) &&
            io.csid(Csid::VcDt)==PathLatch::Running && io.csid(Csid::Ctrl)==1;
    }
    bool ready(){
        return opticalReady() && !packets() && !io.vfe(Writer::Consumed) &&
            !io.csid(Packet::Header) && !io.csid(Packet::Footer) && !liveJournal.failure();
    }
    unsigned age(){
        if(liveJournal.size()<2)return 0;
        const auto irq=liveJournal.records[1].e.tick,now=mach_absolute_time();
        uint64_t ns=0;
        if(now>=irq)absolutetime_to_nanoseconds(now-irq,&ns);
        return unsigned(ns/1000);
    }
    bool refused(unsigned tag){
        if(!s.reason){
            s.reason=tag;s.failUs=age();
            if(owned()){
                s.totalAt=packets();s.topAt=io.csid(K70Imx::Irq780::Top);
                s.addrAt=Duo::number(io.vfe(Writer::Address));
                s.usedAt=Duo::number(io.vfe(Writer::Consumed));
            }
        }
        return false;
    }
    bool between(){
        const auto &g=s.gate;
        if(!pages.blank.live(timeUs()))return refused(16);
        if(!g.step || g.step>3 || !s.optical.confirmed || s.optical.stopAttempt ||
           s.phase!=5 || !s.resumed || s.paused || s.entries!=(g.entry?7u:3u) ||
           s.updates!=(g.update?7u:3u) || s.entries!=dmaLog.posted)return refused(1);
        if(!current())return refused(2);
        if(!pinned())return refused(3);
        // current() acquired the full live domain check through
        // pages.owns(). No lock drop is allowed until this step ends.
        if(!io.dry.route.owner.guard.ready())return refused(4);
        if(liveJournal.size()!=2 || liveJournal.state()!=StreamIrq::Journal::Open)return refused(5);
        if(io.csid(K70Imx::Irq780::Top) || io.csid(K70Imx::Irq780::Done))return refused(6);
        if(io.csid(Packet::Header)!=g.header || io.csid(Packet::Footer)!=g.footer)return refused(7);
        if(io.vfe(Writer::Consumed)!=Mem::base(0)>>8)return refused(8);
        if(io.csid(K70Imx::Irq780::Rdi)&StreamIrq::Events)return refused(9);
        if(packets()!=g.words)return refused(10);
        if(!pages.blank.live(timeUs()) || age()>=Blank::LimitUs)return refused(17);
        return true;
    }
    bool pinned(){
        // Full per-slot binding/ownership, one domain for all three
        // slots. current() checked the live mapping on this acquisition.
        if(!x.live || !poolEpoch || dmaLog.gen!=poolEpoch || dmaLog.step!=2 ||
           !pages.blank.live(timeUs()) || dmaLog.toDevice!=3 || dmaLog.toCpu)return false;
        for(unsigned i=0;i<Mem::Buffers;i++){
            auto &w=x.windows[i];auto &m=x.spans[i];auto &slot=x.slots[i];
            if(w.index!=i || w.epoch!=dmaLog.gen || !pages.same(w,m) ||
               !slot.same(w,m) || slot.sequence!=i+1 || slot.state!=Mem::Control::Posted ||
               m.iova!=Mem::base(i))return false;
        }
        return true;
    }
    bool commitWindow(unsigned &at){
        at=age();
        return at && at<Blank::LimitUs && pages.blank.live(timeUs()) &&
            !liveJournal.failure() && liveJournal.state()==StreamIrq::Journal::Open &&
            liveJournal.size()==2 && livePins.valid() && !io.csid(K70Imx::Irq780::Top) &&
            !io.csid(K70Imx::Irq780::Done) && !(io.csid(K70Imx::Irq780::Rdi)&StreamIrq::Events) &&
            io.vfe(Writer::Consumed)==Mem::base(0)>>8 && packets()==s.gate.words &&
            pages.blank.live(timeUs()) && age()<Blank::LimitUs;
    }
    bool address(){
        auto &g=s.gate;
        if(g.step!=1 || s.entries!=3 || s.updates!=3 || !pages.blank.live(timeUs()))return refused(11);
        if(io.vfe(Writer::Address)!=Mem::base(1)>>8)return refused(12);
        // Resolve the immutable part before START. The interval still
        // checks all current windows, slot owners and live mappings.
        const unsigned word=reserveWord;
        s.reservedAt=age();
        pages.refilling=true;
        const bool resolved=pages.ready(poolEpoch,2);
        pages.refilling=false;
        s.checkedAt=age();
        if(!resolved || !word || (uint64_t(word)<<8)!=Mem::base(2) ||
           x.spans[2].iova!=(uint64_t(word)<<8) || !current() || !pinned() ||
           io.vfe(Writer::Consumed)!=Mem::base(0)>>8 || packets()!=g.words)return refused(13);
        s.validatedAt=age();
        unsigned at=0;
        if(!commitWindow(at) || dmaLog.posted!=3 || !Margin::timely(age())){
            s.rejectedUs=age();return refused(18);
        }
        s.issuedUs=at;
        dmaLog.posted|=4;
        s.entries|=4;
        store(io.front.va,Writer::Address,word);
        return true;
    }
    bool readback(){return io.vfe(Writer::Address)==Mem::base(2)>>8;}
    bool update(){
        if(s.gate.step!=2 || s.updates!=3 || !readback() || !commitWindow(s.updatedUs))return refused(19);
        s.updates|=4;
        store(io.csidBase(),0x18,0x100010);
        return true;
    }
    bool resetPacket(){
        if(s.gate.step!=3 || s.gate.strobe || !readback() || !commitWindow(s.finishedUs))return refused(20);
        // CSID780 0x20c bit 0 resets the captured long packet latch only.
        s.priorRx=io.csid(Packet::Status);
        if((s.priorRx&~StreamIrq::RxInfo) || liveJournal.strobeState() ||
           !pages.blank.live(timeUs()) || age()>=Blank::LimitUs)return refused(22);
        store(io.csidBase(),Packet::Strobe,1);
        if(!liveJournal.strobed(poolEpoch,s.priorRx))return refused(23);
        s.afterRx=io.csid(Packet::Status);
        return true;
    }
    bool completion(){
        auto &g=s.gate;
        const unsigned n=liveJournal.size();
        unsigned done=0;
        for(unsigned i=0;i<n && i<StreamIrq::Limit;i++){
            const auto &a=liveJournal.records[i];
            if(!a.result && (a.e.done&K70Imx::Irq780::Group12))++done;
        }
        if(!done)return false;
        if(!g.step){
            s.stampUs=age();s.entryAt=n;
            if(done!=1 || !g.crossing(liveJournal,unsigned(Mem::base(0)>>8))){g.rc=-10;return refused(14);}
            // Pulse checked current() after the last relock. There is
            // no drop, sleep or IRQ-side mutation of the mapping here.
            const auto now=timeUs();s.acceptedUs=age();
            if(!pages.blank.begin(now,s.acceptedUs)){g.rc=-12;return refused(21);}
            {
                Blank::Scope transaction(pages.blank);
                g.rc=Duo::advance(*this,g);
            }
            if(g.rc)return refused(15);
            return false;
        }
        if(!g.ready() || done>2){g.rc=-11;return false;}
        return done==2;
    }
    static void store(uintptr_t va,unsigned o,unsigned v){
        wr32(va,o,v);__asm__ volatile("dsb sy":::"memory");
    }
    int arm(){
        if(!s.permit || s.phase || s.entries || s.optical.attempt || !io.shut() ||
           !sane() || !line.active() || !gateLog.restored || gateLog.close || gateLog.rc ||
           !ownsBuffers() || !owned() || !io.shut())return -1;
        s.phase=1;
        s.select=1;store(io.csidBase(),Packet::Control,Packet::Select);
        if(!owned() || io.csid(Packet::Control)!=Packet::Select || io.csid(Csid::Ctrl) ||
           io.csid(Csid::VcDt)!=PathLatch::Idle || !sane())return -2;
        s.phase=2;
        s.path=1;store(io.csidBase(),Csid::VcDt,PathLatch::Running);
        if(!owned() || io.csid(Csid::VcDt)!=PathLatch::Running || !sane() ||
           io.vfe(Writer::Cfg)!=WmGate::Cold || !ownsBuffers())return -3;
        s.phase=3;
        s.writer=1;store(io.front.va,Writer::Cfg,WmGate::Run);
        if(!owned() || io.vfe(Writer::Cfg)!=WmGate::Run || !sane())return -4;
        s.phase=4;
        for(unsigned i=0;i<2;i++){
            unsigned word=0;
            pages.submitting=true;
            bool ok=x.destination(i,i+1,word);
            pages.submitting=false;
            if(!ok || !word || (uint64_t(word)<<8)!=Mem::base(i) || !owned() ||
               io.vfe(Writer::Cfg)!=WmGate::Run || io.csid(Csid::Ctrl) ||
               packets() || io.vfe(Writer::Offset) || io.vfe(Writer::Consumed) ||
               !ownsBuffers() || liveJournal.failure())return -5;
            s.entries|=1u<<i;
            store(io.front.va,Writer::Address,word);
            s.addrRead[i]=io.vfe(Writer::Address);
            if(!Retired::Record::allowed(s.entries,s.addrRead[i]) || !owned() || !io.dry.route.held(1) ||
               io.csid(Csid::Ctrl) || packets() || io.vfe(Writer::Cfg)!=WmGate::Run ||
               io.vfe(Writer::Offset) || io.vfe(0xc28) || liveJournal.failure())return -6;
            s.updates|=1u<<i;
            store(io.csidBase(),0x18,0x100010);
        }
        if(!owned() || s.updates!=3 || !ownsBuffers() || liveJournal.failure() ||
           io.csid(Csid::Ctrl) || io.csid(Csid::VcDt)!=PathLatch::Running || packets() ||
           io.vfe(Writer::Consumed) || io.vfe(Writer::Cfg)!=WmGate::Run)return -7;
        if(reserveWord || dmaLog.posted!=3 || !x.prepared(2,3,reserveWord) ||
           !reserveWord || (uint64_t(reserveWord)<<8)!=Mem::base(2) || dmaLog.posted!=3 ||
           !owned() || !ownsBuffers() || !livePins.valid() || liveJournal.failure() ||
           io.vfe(Writer::Consumed) || io.csid(Csid::Ctrl) || packets())return -9;
        s.resumed=1;store(io.csidBase(),Csid::Ctrl,1);
        s.phase=5;
        return ready()?0:-8;
    }
    bool sane(){
        if(!owned() || packets() || io.csid(Csid::Ctrl) || io.vfe(Writer::Address) ||
           io.vfe(Writer::Consumed) || io.vfe(Writer::Offset) || io.vfe(0x2528) ||
           io.vfe(Writer::FrameInc)!=(K70Imx::Bytes>>8) ||
           io.csid(Packet::Corrections) || io.csid(Packet::CrcErrors) || liveJournal.failure())return false;
        for(auto r:Link::FrontIrq)if(io.vfe(r))return false;
        for(auto w:Writer::settings)if(io.vfe(w.reg)!=w.value)return false;
        for(unsigned i=1;i<RdiArm::N;i++){
            auto w=RdiArm::plan[i];
            if(io.csid(w.reg)!=w.on || io.csid(w.reg-4))return false;
        }
        return true;
    }
    bool ownsBuffers(){
        for(unsigned j=0;j<Mem::Buffers;j++)if(!x.same(j) || x.slots[j].sequence!=j+1 ||
            x.slots[j].state!=Mem::Control::Posted)return false;
        return true;
    }
    int halt(){
        if(!owned())return -11;
        auto &raw=s.packet;
        raw.count=packets();raw.corrected=io.csid(Packet::Corrections);raw.errors=io.csid(Packet::CrcErrors);
        raw.header=io.csid(Packet::Header);raw.ecc=io.csid(Packet::Ecc);raw.footer=io.csid(Packet::Footer);
        s.sensorOff=(!s.optical.attempt || (s.optical.off && s.pulse.drain))?1:0;
        s.ctrl=io.csid(Csid::Ctrl);
        if(s.resumed){
            if(s.ctrl>1 || io.csid(Csid::VcDt)!=PathLatch::Running)return -12;
            store(io.csidBase(),Csid::Ctrl,0);
            IODelay(30);
        }
        if(!owned() || io.csid(Csid::Ctrl))return -13;
        s.paused=1;
        if(s.path && io.csid(Csid::VcDt)==PathLatch::Running)
            store(io.csidBase(),Csid::VcDt,PathLatch::Idle);
        if(!owned() || io.csid(Csid::VcDt)!=PathLatch::Idle)return -14;
        s.disabled=1;s.client=io.vfe(Writer::Cfg);
        if(s.writer){
            if(s.client==WmGate::Run)store(io.front.va,Writer::Cfg,WmGate::Stop);
            IODelay(30);
            if(!owned())return -15;
            if(io.vfe(Writer::Cfg)==WmGate::Stop)store(io.front.va,Writer::Cfg,WmGate::Cold);
        }
        if(!owned() || io.vfe(Writer::Cfg)!=WmGate::Cold)return -16;
        s.halted=1;
        if(s.select && io.csid(Packet::Control)==Packet::Select)store(io.csidBase(),Packet::Control,0);
        if(!owned() || io.csid(Packet::Control))return -17;
        s.headerOff=1;
        return s.sensorOff?0:-18;
    }
    bool halted(){
        if(!s.sensorOff || !s.halted || !s.headerOff || !s.disabled || !s.paused ||
           !edgeLog.closed || !edgeLog.quiesced || !owned() || parkedState(0) || parkedState(1) ||
           liveJournal.state()!=StreamIrq::Journal::Closed || io.vfe(Writer::Cfg)!=WmGate::Cold ||
           io.csid(Csid::Ctrl) || io.csid(Csid::VcDt)!=PathLatch::Idle || io.csid(Packet::Control) ||
           io.vfe(0x2528) || packets()!=s.packet.count)return false;
        for(auto r:Link::FrontIrq)if(r!=FrontAck::Status && io.vfe(r))return false;
        for(auto r:RdiIrq::status)if(io.csid(r))return false;
        return owned();
    }
    bool ownsPosted(){
        if((s.entries!=3 && s.entries!=7) || dmaLog.posted!=s.entries || !s.optical.attempt ||
           !s.optical.off || !s.pulse.drain || !ownsBuffers())return false;
        if(s.updates==s.entries)return true;
        // Never complete an interrupted AUP after the sensor has
        // stopped. Only permit disposal of a proven, held third word.
        // Dead, foreign or ambiguous readers still quarantine the pool.
        if(!s.gate.rc || !s.pulse.rc || s.pulse.close || s.pulse.complete ||
           !s.reason || s.gate.strobe || s.updates!=3 || (s.updatedUs && s.reason!=19) ||
           !pages.blank.closed || !s.paused || !s.disabled || !s.headerOff ||
           !s.sensorOff || !s.halted || !s.pulse.stopped || !s.pulse.off ||
           s.stop || s.edge || !edgeLog.quiesced || !edgeLog.closed ||
           liveJournal.state()!=StreamIrq::Journal::Closed || signalFaults() ||
           !io.dry.route.held(poolEpoch) || !halted())return false;
        const auto last=io.vfe(Writer::Address),done=io.vfe(Writer::Consumed);
        const auto idx=Duo::number(done);
        const auto n=liveJournal.size();
        if(!n || n>StreamIrq::Limit)return false;
        const auto &e=liveJournal.records[n-1];
        if(e.result || !e.line() || e.post || e.e.done!=K70Imx::Irq780::Group12 ||
           e.e.consumed!=done || e.count!=s.packet.count || !s.packet.completeLine())return false;
        Margin::Cancel abort{s.entries,s.updates,s.gate.step,s.gate.entry,s.gate.update,
            s.issuedUs,Duo::number(last),idx,s.pulse.stopped,s.pulse.drain,edgeLog.closed,
            s.halted,s.optical.off,s.pulse.confirmed,unsigned(liveJournal.failure()),liveJournal.late};
        if(!abort.known() || !halted() || io.vfe(Writer::Address)!=last ||
           io.vfe(Writer::Consumed)!=done || !ownsBuffers())return false;
        s.cancelled=1;
        return true;
    }
    unsigned read(unsigned reg){return reg==FrontAck::Status?io.vfe(reg):~0u;}
    void pause(){IODelay(20);}
    bool clear(unsigned bits){
        if(!bits || (bits&~FrontAck::Both) || !halted() || !ownsPosted() ||
           read(FrontAck::Status)!=bits || s.frontAck.issued!=1)return false;
        store(io.front.va,FrontAck::Clear,bits);
        return true;
    }
    bool commit(){
        if(s.frontAck.issued!=2 || !halted() || !ownsPosted())return false;
        store(io.front.va,FrontAck::Commit,1u);
        return true;
    }
    int retire(){
        if(!owned() || !edgeLog.closed || !edgeLog.quiesced || s.edge || s.stop ||
            liveJournal.state()!=StreamIrq::Journal::Closed || !s.sensorOff || !s.halted ||
            !s.headerOff || !s.disabled || io.csid(Csid::Ctrl))return -19;
        for(unsigned i=0;i<4;i++){
            s.raw[i]=io.csid(RdiIrq::status[i]);
            s.front[i]=io.vfe(Link::FrontIrq[i<2?i+2:i+4]);
        }
        if(StreamIrq::latch(livePins,s.finalSample) ||
            StreamIrq::acknowledge(livePins,s.finalSample,true))return -20;
        s.frontAck.rc=FrontAck::retire(*this,s.frontAck);
        if(s.frontAck.rc)return -28;
        for(unsigned j=0;j<3;j++){
            IODelay(50);
            if(!owned() || io.csid(Csid::VcDt)!=PathLatch::Idle ||
               io.csid(Csid::Ctrl) || io.csid(Packet::Control) || packets()!=s.packet.count ||
               io.vfe(Writer::Cfg)!=WmGate::Cold || io.vfe(Writer::Offset) || io.vfe(0x2528))return -21;
            for(auto r:RdiIrq::status)if(io.csid(r))return -22;
            for(auto r:Link::FrontIrq)if(io.vfe(r))return -23;
            if(s.entries && !Retired::wmEnd.record(s.entries,io.vfe(Writer::Address),io.vfe(Writer::Consumed)))return -24;
        }
        if(!io.owned() || !io.shut() || !ownsBuffers())return -25;
        s.quiesced=1;
        if(s.entries!=dmaLog.posted)return -26;
        // Save only internal descriptors. Access remains prohibited
        // through clock teardown and the translation revocation.
        for(unsigned i=0;i<Mem::Buffers;i++){
            captured.spans[i]=x.spans[i];captured.windows[i]=x.windows[i];captured.slots[i]=x.slots[i];
        }
        if(!pages.release(poolEpoch))return -27;
        x.live=false;
        dmaLog.released=1;
        s.staged=1;return 0;
    }
};
template<class W> static bool streamBuffers(W &io,ReceiverPages<W> &pages,
        DmaWindow::Session<ReceiverPages<W>> &x,StreamControl<W> &edge){
    auto &s=flight;
    unsigned arg=0;
    PE_parse_boot_argn("csil",&arg,sizeof arg);
    s.permit=arg==1;
    CapturePath<W> path{io,pages,x,edge,s};
    s.rc=path.arm();
    if(!s.rc){
        auto &dry=io.dry;
        OpticalPort<CapturePath<W>,W> wire{dry.sensor,dry.route.owner.guard,path,io,s.optical,s.permit,timeUs()+150000};
        Capture::Pulse<decltype(wire),CapturePath<W>> expose{wire,path,s.pulse};
        s.pulse.rc=expose.begin();
        s.pulse.close=expose.stop();
    }
    s.stop=path.halt();
    s.edge=edge.close();
    s.cleanup=path.retire();
    s.dropped=livePins.drop();
    if(s.cleanup || s.edge || s.stop || !s.dropped || !s.staged){
        dmaLog.close=-31;
        if(s.writer || s.entries || !edgeLog.closed || !io.dry.route.owner.guard.ready())io.dry.route.r.abandon=1;
        return false;
    }
    // The controller returns the mechanical close state. Sensor, IRQ,
    // memory, and frame checks retain their own independent error codes.
    return true;
}
struct RetiredPages:Mem::Arm64Lines {
    bool current(const Mem::Window &w,const K70Imx::Mapped &m){
        return flight.staged && flight.quiesced && !flight.cleanup && flight.dropped &&
            edgeLog.closed && !edgeLog.retained && !signalFaults() && w.epoch==poolEpoch &&
            w.matches(m) && w.cpu==pool.frame[w.index].cpu && Backing{}.wired(w.epoch) &&
            binding.revoked && !binding.valid && !pool.retain && boundReport.detached &&
            !boundReport.abandon && mapping.quiesced && mapping.faulting && mapping.restored &&
            mapping.tlb && !mapping.fsr && !mapping.irq && !mapping.close &&
            !lease.held && powerLog.off && powerLog.hubClean && !powerLog.release &&
            clocks.closed && !clocks.close && !__atomic_load_n(&dmaEpoch,__ATOMIC_ACQUIRE);
    }
};
// One-direction transition after translation and power are both gone.
// Never infer a completion from data or read any cache line in flight.
static int retireImages(bool shutdown){
    auto &s=flight;
    if(!s.staged)return -32;
    if(!shutdown || !s.quiesced || !s.dropped || !s.staged || s.after || !dmaLog.released)return -33;
    RetiredPages retired;
    for(unsigned i=0;i<Mem::Buffers;i++){
        const auto &w=captured.windows[i];auto &m=captured.spans[i];auto &slot=captured.slots[i];
        if(!retired.current(w,m) || !slot.same(w,m) || slot.state!=Mem::Control::Posted ||
           w.index!=i || slot.sequence!=i+1)return -34;
        slot.state=Mem::Control::Reading;
        if(slot.transition(retired,w,m,true) || !retired.current(w,m))return -35;
        ++dmaLog.toCpu;++dmaChanges;
        if(!slot.tail(w))return -36;
        ++s.guarded;++dmaLog.guarded;
        slot.state=Mem::Control::Ready;
    }
    s.after=1;
    auto &timing=s.timing;
    bool order=!liveJournal.failure() && !liveJournal.late && !s.rc && !s.pulse.rc &&
        !s.pulse.close && s.pulse.confirmed && s.pulse.off && s.pulse.elapsed<Capture::BudgetUs &&
        s.packet.completeLine() && !s.packet.errors && !s.packet.corrected && s.packet.count;
    for(unsigned i=0;i<liveJournal.size() && i<StreamIrq::Limit;i++){
        const auto &sample=liveJournal.records[i];RdiIrq::Observation obs{};
        if(!sample.event(obs,poolEpoch)){++s.invalid;order=false;continue;}
        ++s.classified;
        if(obs.edge.done){
            ++s.irqDone;
            for(unsigned k=0;k<2;k++)
                if((s.entries&(1u<<k)) && obs.edge.consumed==captured.spans[k].iova>>8)
                    s.doneMask|=1u<<k;
        }
        if(s.gate.ready() && timing.seen<2 && (sample.e.rx&Packet::Event) &&
           (sample.e.rdi&24)==16 && !sample.e.done &&
           sample.header==(timing.seen?s.packet.header:s.gate.header) &&
           sample.footer==(timing.seen?s.packet.footer:s.gate.footer) &&
           s.packet.completeLine())s.anchor|=1u<<timing.seen;
        if(!order || timing.seen>=2){order=false;continue;}
        uint64_t elapsed=0;
        if(timing.firstIRQ && obs.edge.tick>timing.firstIRQ)
            absolutetime_to_nanoseconds(obs.edge.tick-timing.firstIRQ,&elapsed);
        if(timing.observe(sample,captured.spans[timing.seen],poolEpoch,elapsed)<0)order=false;
    }
    s.ordered=timing.seen;
    s.finished=order && timing.closed() && !s.invalid && s.anchor==3 && s.ordered==2 &&
        s.gate.ready() && liveJournal.strobeState()==2 && s.irqDone==2 && s.doneMask==3 && s.entries==7 && s.updates==7 &&
        s.packet.count>=s.gate.words+K70Imx::Height+2 && s.packet.count<=s.gate.words+K70Imx::Height+4;
    for(unsigned i=0;i<Mem::Buffers;i++){
        auto &w=captured.windows[i];auto &m=captured.spans[i];auto &slot=captured.slots[i];
        if(!retired.current(w,m) || !slot.tail(w))return -37;
        if(!s.cancelled && (s.entries&(1u<<i))){
            const unsigned crc=(i?s.packet.footer:s.gate.footer)&65535u;
            bool anchored=Layout::measure(w.cpu,K70Imx::Bytes,crc,(s.anchor&(1u<<i))!=0,s.layout[i]);
            bool valid=StreamStats::scan(w.cpu,K70Imx::Bytes,s.stats[i],&s.layout[i]);
            if(s.finished && i<s.ordered && anchored && valid && (s.doneMask&(1u<<i)))++s.complete;
        }
    }
    if(s.complete!=2 || s.layout[2].used || s.stats[0].stride!=s.stats[1].stride ||
       !Duo::compare(captured.windows[0].cpu,captured.windows[1].cpu,K70Imx::Bytes,s.stats[0].stride,s.delta))
        s.complete=0;
    for(unsigned i=0;i<Mem::Buffers;i++){
        auto &w=captured.windows[i];auto &m=captured.spans[i];auto &slot=captured.slots[i];
        if(!retired.current(w,m) || !slot.tail(w))return -38;
        bzero(w.cpu,K70Imx::Alloc);
        cacheToPoc(w.cpu,K70Imx::Alloc);
        ++s.cleared;++dmaLog.retired;
        slot={};m={};w={};
    }
    dmaLog.completed=s.doneMask;dmaLog.step=3;
    return 0;
}
static void reportCapture(){
    const auto &s=flight;const auto &p=s.pulse;const auto &m=s.optical;
    printf("[k70-imx-frontack] rc=%d before=0x%x again=0x%x steps=%u after=0x%x\n",
        s.frontAck.rc,s.frontAck.before,s.frontAck.second,s.frontAck.issued,s.frontAck.after);
    printf("[k70-imx-flight] phase=%u permit=%u rc=%d controls=%u,%u,%u posts=0x%x updates=0x%x resume=%u stop=%d edge=%d cleanup=%d retire=%d quiet=%u staged=%u drop=%u\n",
        s.phase,s.permit,s.rc,s.select,s.path,s.writer,s.entries,s.updates,s.resumed,s.stop,s.edge,s.cleanup,s.retire,s.quiesced,s.staged,s.dropped);
    printf("[k70-imx-exposure] rc=%d close=%d before=%u attempt=%u start=%u on=%u stop=%u sent=%u off=%u us=%u drain=%u loops=%u timed=%u done=%u reads=%u writes=%u cci=%d op=%u irq=0x%x\n",
        p.rc,p.close,p.before,m.attempt,m.started,p.confirmed,m.stopAttempt,p.stopped,p.off,p.elapsed,p.drain,p.loop,p.timed,p.complete,m.reads,m.writes,m.control,m.action,m.errIrq);
    printf("[k70-imx-payload] packets=%u vc=%u dt=0x%x wc=%u header=%u ecc=%u crc=%u readback=%u,%u stable=%u\n",
        s.packet.count,s.packet.vc(),s.packet.dt(),s.packet.bytes(),unsigned(s.packet.completeLine()),s.packet.corrected,s.packet.errors,
        unsigned(s.addrRead[0]==Mem::base(0)>>8),unsigned(s.addrRead[1]==Mem::base(1)>>8),Retired::wmEnd.stable);
    printf("[k70-imx-idleout] held=%u pause=%u disabled=%u halt=%u header=%u ctrl=0x%x wm=0x%x end=0x%x,0x%x,0x%x,0x%x front=0x%x,0x%x,0x%x,0x%x\n",
        s.sensorOff,s.paused,s.disabled,s.halted,s.headerOff,s.ctrl,s.client,s.raw[0],s.raw[1],s.raw[2],s.raw[3],s.front[0],s.front[1],s.front[2],s.front[3]);
    for(unsigned i=0;i<liveJournal.size() && i<StreamIrq::Limit;i++){
        const auto &a=liveJournal.records[i];const auto &e=a.e;
        unsigned index=0;
        for(unsigned k=0;k<Mem::Buffers;k++)if(e.consumed==Mem::base(k)>>8)index=k+1;
        printf("[k70-imx-event] n=%u rc=%d t=%llu bits=0x%x,0x%x,0x%x,0x%x bus=0x%x fault=%u slot=%u sof=%llu eof=%llu pkt=%u bytes=%u,%u shape=0x%x ack=0x%x next=0x%x\n",
            i,a.result,e.tick,e.top,e.rx,e.done,e.rdi,e.bus,e.faults,index,a.first,a.last,a.count,a.ping,a.pong,a.shape,a.written,a.post);
    }
    const auto &t=s.timing;
    printf("[k70-imx-timing] rc=%d completed=%u together=%u split=%u ticks=%u,%u span_us=%u,%u anchor=%u closed=%u\n",
        t.error,t.seen,t.together,t.single,t.ticks[0],t.ticks[1],t.usec[0],t.usec[1],s.anchor,unsigned(t.closed()));
    const auto &g=s.gate;
    printf("[k70-imx-strobe] state=%u before=0x%x after=0x%x second=%u\n",
        liveJournal.strobeState(),s.priorRx,s.afterRx,liveJournal.size()>2?liveJournal.records[2].strobeAck:0);
    printf("[k70-imx-prepared] resolve=%u checked=%u valid=%u\n",
        s.reservedAt,s.checkedAt,s.validatedAt);
    printf("[k70-imx-margin] outside=%u,%u skipped_us=%u cancelled=%u limit=%u\n",
        s.outside[0],s.outside[1],s.rejectedUs,s.cancelled,Margin::LastAddressUs);
    printf("[k70-imx-issue] begin=%u addr=%u update=%u strobe=%u limit=%u\n",
        s.acceptedUs,s.issuedUs,s.updatedUs,s.finishedUs,Blank::LimitUs);
    printf("[k70-imx-gap] quick=%u irq=%u age_us=%u fail=%u fail_us=%u packets=%u queued=%u consumed=%u top=0x%x\n",
        s.rapid,s.entryAt,s.stampUs,s.reason,s.failUs,s.totalAt,s.addrAt,s.usedAt,s.topAt);
    printf("[k70-imx-refill] rc=%d phase=%u first=%u posted=%u update=%u readback=%u rearm=%u ready=%u\n",
        g.rc,g.step,g.words,g.entry,g.update,g.readback,g.strobe,unsigned(g.ready()));
    printf("[k70-imx-contrast] compared=%u changed=%u magnitude=%llu\n",
        s.delta.count,s.delta.changed,(unsigned long long)s.delta.absolute);
    for(unsigned i=0;i<Mem::Buffers;i++)if(s.entries&(1u<<i)){
        const auto &a=s.layout[i];
        printf("[k70-imx-layout] n=%u used=%u lead=%u blocks=%u extra=%u fits=%u pitch=%u empty=%u aligned=%u q1=%u q4=%u flat=%u match=%u offset=%u hits=%u proof=%u\n",
            i,a.used,a.lead,a.blocks,a.extra,a.single,a.period,a.empty,a.aligned,a.top,a.bottom,a.flat,a.first,a.crcAt,a.crcHits,a.evidence);
        const auto &f=s.stats[i];
        printf("[k70-imx-light] n=%u stride=%u rows=%u lit=%u short=%u tail=%u levels=%u changed=%u mean=%u check=0x%x\n",
            i,f.stride,f.rows,f.nonempty,f.partial,f.tail,f.bands,f.variation,f.mean,f.checksum);
    }
    printf("[k70-imx-done] decoded=%u rejected=%u interrupts=%u mask=0x%x ordered=%u after=%u guards=%u cleared=%u payload=%u valid=%u delivered=0\n",
        s.classified,s.invalid,s.irqDone,s.doneMask,s.ordered,s.after,s.guarded,s.cleared,s.finished,s.complete);
}
