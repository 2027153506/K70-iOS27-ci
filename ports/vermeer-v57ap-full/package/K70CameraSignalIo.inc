// SPDX-License-Identifier: BSD-2-Clause-Patent
// Earliest test registers the real lines and masks them, with no CSID
// writes. A separate binary may request one immediate hardware reset.
static Signal::Pulse csidPulse;
static Signal::Log signalLog;
static unsigned frontUnexpected;
#if defined(K70_RX_STREAMIRQ)
#include "K70CameraStreamPins.inc"
#if defined(K70_RX_BURST) || defined(K70_RX_LIVE)
static unsigned k70BurstArmed;
static void k70BurstIrq();
#endif
#endif
static void resetIrq(void*){
#if defined(K70_RX_STREAMIRQ)
    if(__atomic_load_n(&livePins.published,__ATOMIC_ACQUIRE)){
#if defined(K70_RX_BURST) || defined(K70_RX_LIVE)
        if(__atomic_load_n(&k70BurstArmed,__ATOMIC_ACQUIRE))k70BurstIrq();
        else
#endif
        liveJournal.interrupt(livePins);
        return;
    }
#endif
    const uint64_t at=mach_absolute_time();
    const int rc=armcpu_spi_mask(Signal::Decoder,true);
    csidPulse.take(at,rc);
}
static void frontIrq(void*){
    __atomic_fetch_add(&frontUnexpected,1u,__ATOMIC_RELEASE);
    armcpu_spi_mask(Signal::FrontEnd,true);
}
#if defined(K70_PARKED_SPI)
static void *parkedContext(unsigned i){
    return i?static_cast<void*>(&frontUnexpected):static_cast<void*>(&csidPulse);
}
static int parkedState(unsigned i){
#if defined(K70_RX_DEFER)
    if(!i)return armcpu_spi_deferred(Signal::Decoder,1,resetIrq,parkedContext(0),nullptr);
#endif
    return i>1?-1:armcpu_spi_check_masked(i?Signal::FrontEnd:Signal::Decoder,
        i?frontIrq:resetIrq,parkedContext(i));
}
#endif
template<class Window> struct SignalPort {
    Window &io;
    bool usable(){return io.usable() && io.csid(0)==Csid::decoderVersion;}
    unsigned csid(unsigned off){return io.csid(off);}
    void delay(){IODelay(5);}
    bool frontQuiet(){return !__atomic_load_n(&frontUnexpected,__ATOMIC_ACQUIRE);}
    bool othersQuiet(){
        if(!usable() || io.vfe(0x2500)!=0x10 || io.vfe(0x2574) || !frontQuiet())return false;
        constexpr unsigned regs[]={0x8c,0x90,0x9c,0xa0,0xec,0xf0};
        for(unsigned r:regs)if(io.csid(r))return false;
        for(unsigned r:Link::FrontIrq)if(io.vfe(r))return false;
        return true;
    }
    bool idle(){
        if(!othersQuiet() || io.csid(Signal::Top) || io.csid(Signal::Mask)!=1 ||
           linkState.seen!=2 || linkState.rc)return false;
        Link::State now={};
        if(now.read(io) || now.active || now.commands || now.other || now.dual ||
           now.rx!=Csid::disconnected || !now.equal(linkState.samples[0]))return false;
        for(unsigned i=0;i<Csid::Words;i++)
            if(io.csid(Csid::pathSetup[i].offset)!=Csid::idlePath[i])return false;
        return true;
    }
    int attach(unsigned i,unsigned *flags){
#if defined(K70_PARKED_SPI)
#if defined(K70_RX_DEFER)
        if(!i)return armcpu_spi_deferred(Signal::Decoder,0,resetIrq,parkedContext(0),flags);
#endif
        return i>1?-1:armcpu_spi_attach_masked(i?Signal::FrontEnd:Signal::Decoder,true,
            i?frontIrq:resetIrq,parkedContext(i),flags,nullptr);
    }
    int mask(unsigned i,bool on){return on?parkedState(i):-1;}
#else
        return armcpu_spi_attach(i?Signal::FrontEnd:Signal::Decoder,true,
            i?frontIrq:resetIrq,nullptr,flags,nullptr);
    }
    int mask(unsigned i,bool on){return armcpu_spi_mask(i?Signal::FrontEnd:Signal::Decoder,on);}
#endif
#if K70_IFE_PROFILE==10
    uint64_t time(){return mach_absolute_time();}
    bool write(unsigned reg,unsigned v){
        if(!usable() || signalLog.registered!=2)return false;
        if(reg==Signal::Config){
            if(v!=Signal::FullImmediate && v!=signalLog.prior)return false;
        }else if(reg==Signal::Command){
            if(v!=Signal::Preserve || signalLog.issued || signalLog.stage!=4 || !idle() ||
               io.csid(Signal::Config)!=Signal::FullImmediate || csidPulse.complete())return false;
            signalLog.issue=mach_absolute_time();
            if(!signalLog.issue || csidPulse.complete())return false;
        }else if(reg==Signal::Clear){
            if(v!=1 || !signalLog.issued || !(io.csid(Signal::Top)&1))return false;
        }else if(reg==Signal::Commit){
            if(v!=1 || !signalLog.issued)return false;
        }else return false;
        if(!io.csidBase())return false;
        wr32(io.csidBase(),reg,v);
        __asm__ volatile("dsb sy":::"memory");
        return true;
    }
#else
    bool write(unsigned,unsigned){return false;}
#endif
};
template<class Window> static int testSignal(Window &io){
    SignalPort<Window> port={io};
    Signal::Reset<SignalPort<Window>> sensor={port,csidPulse,signalLog};
    signalLog.rc=sensor.connect();
#if K70_IFE_PROFILE==10
    if(!signalLog.rc)signalLog.rc=sensor.trigger();
#endif
    signalLog.close=sensor.stop();
    return signalLog.rc || signalLog.close?-30:0;
}
static void signalReport(){
    const auto &s=signalLog;
    printf("[k70-imx-spis] step=%u rc=%d end=%d attached=%u attach=%d,%d flags=0x%x,0x%x mask=%d,%d c0=%u v0=%u cfg=0x%x,0x%x,0x%x back=%u quiet=%u frames=0\n",
        s.stage,s.rc,s.close,s.registered,s.attach[0],s.attach[1],s.flags[0],s.flags[1],s.mask[0],s.mask[1],
        __atomic_load_n(&csidPulse.count,__ATOMIC_ACQUIRE),__atomic_load_n(&frontUnexpected,__ATOMIC_ACQUIRE),
        s.prior,s.again,s.final,s.returned,s.quiet);
#if K70_IFE_PROFILE==10
    printf("[k70-imx-csidreset] issued=%u enable=%d polls=%u pending=0x%x acked=%u issue=%llu received=%llu done=%llu frames=0\n",
        s.issued,s.unmask,s.polls,s.pending,s.acked,s.issue,s.at,s.until);
#endif
}
