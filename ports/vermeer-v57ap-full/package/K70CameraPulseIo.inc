// SPDX-License-Identifier: BSD-2-Clause-Patent
// A single short pulse in separately selected slot 2 camera diagnostics.
// User approval is checked before boot and immediately before media init.
template<class Wire,class Gates> struct OpticalPort {
    Identity &sensor;
    WakeGuard &guard;
    Wire &path;
    Gates &clock;
    Optical::PulseLog &s;
    unsigned permission;
    uint64_t deadline;
    uint64_t now()const{return timeUs();}
    unsigned csid(unsigned reg){return path.csid(reg);}
    bool granted()const{return permission==1 && !s.attempt && timeUs()<deadline;}
    bool wait(){
#if defined(K70_RX_BURST) || defined(K70_RX_LIVE)
        return guard.gap([&](){path.stepWorker();});
#elif defined(K70_RX_CAPTURE)
        // Wait for the already-registered IRQ with the shared lock
        // released. No device accesses or address changes while waiting.
        if(s.confirmed && !s.stopAttempt && path.nearEnd())
            return guard.gap([&](){path.awaitBoundary();});
#endif
        return guard.gap([](){IOSleep(1);});
    }
    bool current(){
#if defined(K70_RX_CAPTURE)
        return guard.ready() && path.opticalReady() && sensor.valid() && !sensor.queue.tainted &&
            sensor.master.empty() && lease.held && powerLog.on && !powerLog.off && !sensor.io.cci(Irq);
#else
        return guard.ready() && clock.sourced && sensor.valid() && !sensor.queue.tainted &&
            sensor.master.empty() && lease.held && powerLog.on && !powerLog.off && path.shut() &&
            path.wrapper(0)==Ingress::Camera && !path.wrapper(12) && !sensor.io.cci(Irq);
#endif
    }
    bool packetHeld(unsigned epoch){return epoch==1 && s.confirmed && !s.stopAttempt && current();}
    bool retire(unsigned rx,unsigned top){
        if(!s.off || s.drained!=5 || !rx || (rx&~(0x1ffu|(1u<<22))) || (top&~4u) ||
           !current() || csid(0x7c)!=top || csid(0x9c)!=rx ||
           csid(0x80)!=1 || csid(0xa0) || csid(0x8c) || csid(0xec))return false;
        auto base=path.b.io.decoder.va;
        if(!base || csid(0)!=Csid::decoderVersion)return false;
        wr32(base,0xa4,rx);
        if(top)wr32(base,0x84,top);
        __asm__ volatile("dsb sy":::"memory");
        wr32(base,0x14,1);
        __asm__ volatile("dsb sy":::"memory");
        return true;
    }
    bool run(Optical::Access a){
        using Optical::Access;
        s.action=unsigned(a);
        const bool starting=a==Access::Start;
        const bool writing=starting || a==Access::Stop;
        const bool stopping=a==Access::Stop || a==Access::VerifyOff;
        if(starting && (s.attempt!=1 || s.step!=2 || s.started || s.writes || s.reads!=1 ||
           s.stopAttempt || permission!=1 || timeUs()>=deadline || !current()))return false;
        if(stopping && (!s.attempt || !s.stopAttempt || s.off || (a==Access::Stop && s.stopped)))return false;
        if(a==Access::VerifyRunning && (!s.started || s.confirmed || s.stopAttempt))return false;
        if(a==Access::VerifyOff && !s.stopped)return false;
        if(a==Access::VerifyStandby && (s.attempt || !granted() || s.reads))return false;
        auto &m=sensor.master;auto &c=sensor.io;auto &q=sensor.queue;
        Commands ops={};
        auto err=[&](int e){if(!s.control)s.control=e;return false;};
        // STOP is independent of CSI status and of the exposure deadline.
        if(!Optical::command(a,ops) || q.tainted || !sensor.valid() || !m.empty() ||
           !powerLog.on || powerLog.off || !lease.held || c.cci(Irq) || (!stopping && !current()))return err(-1);
        q.tainted=true;
        for(unsigned commandWord:ops.words)c.cwrite(ops.load,commandWord);
        if(c.cci(ops.q+4)!=5)return err(-2);
        c.cwrite(ops.q,5);c.cwrite(8,ops.start);
        unsigned irq=0;
        for(unsigned n=0;n<600;n++){
            irq=c.cci(Irq);
            if(irq)break;
            IODelay(10);
        }
        if(irq!=ops.done){s.errIrq=irq;return err(-3);}
        if(!writing){
            if(c.cci(0x21c)!=1)return err(-4);
            const unsigned raw=c.cci(0x218);
            if((raw&255)!=(masterLog.wire[1]&255))return err(-5);
            ++s.reads;s.mode=(raw>>8)&255;
        }else ++s.writes;
        K70Imx::Drain drained={};
        if(q.retire(ops.q+4,ops.done,drained) || !m.empty())return err(-6);
        q.tainted=false;
        if(!writing && s.mode!=unsigned(a==Access::VerifyRunning))return err(-7);
        return true;
    }
};
#if !defined(K70_RX_CAPTURE)
template<class Port> static void opticalTrial(Port &ops){
    auto &s=ops.s;
    const auto begin=timeUs();
    Optical::OneShot<Port> once{ops,s};
    s.rc=once.start();
    s.close=once.stop();
    if(!s.close)s.close=once.releaseEvents();
    s.elapsed=unsigned(timeUs()-begin);
}
static void showOptical(const Optical::PulseLog &s){
    printf("[k70-imx-pulse] step=%u rc=%d close=%d attempt=%u start=%u on=%u stop=%u sent=%u off=%u reads=%u writes=%u ready=%u timeout=%u us=%u wait=%u drained=%u frames=0 dma=0\n",
        s.step,s.rc,s.close,s.attempt,s.started,s.confirmed,s.stopAttempt,s.stopped,s.off,s.reads,s.writes,s.ready,s.timed,s.elapsed,s.delay,s.drained);
    printf("[k70-imx-packet] input=%u,%u,%u during=%u,%u,%u after=%u,%u,%u wc=%u dt=0x%x vc=%u crc_match=%u rx=0x%x top=0x%x cleared=0x%x sent=%u final=0x%x,0x%x op=%u cci=%d mode=%u irq=0x%x\n",
        s.initial[0],s.initial[1],s.initial[2],s.last[0],s.last[1],s.last[2],s.after[0],s.after[1],s.after[2],
        s.head&65535,(s.head>>16)&63,(s.head>>22)&31,
        unsigned(s.head && s.footer!=~0u && ((s.footer>>16)==(s.footer&65535))),
        s.rx,s.top,s.cleared,s.committed,s.finalRx,s.finalTop,s.action,s.control,s.mode,s.errIrq);
}
#endif
