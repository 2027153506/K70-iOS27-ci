// SPDX-License-Identifier: BSD-2-Clause-Patent
// Start the single decoder SPI for one worker after page handoff. Never
// unmask the VFE line. No hook outlives the permanent callback storage.
template<class Window> struct StreamControl {
    Window &io;
    bool valid(){
        return livePins.valid() && !liveJournal.failure() && livePins.engine==io.csidBase() &&
            livePins.front==io.front.va && io.dry.current() && io.linesHeld() && !parkedState(1);
    }
    int arm(){
        auto &s=edgeLog;
        if(s.opened || s.attempt || s.closed || !io.owned() || !io.shut() ||
           dmaLog.toDevice!=Mem::Buffers || dmaLog.toCpu || dmaLog.posted ||
           dmaLog.step!=2 || __atomic_load_n(&dmaEpoch,__ATOMIC_ACQUIRE)!=1)return -1;
        for(unsigned i=1;i<RdiArm::N;i++){
            auto w=RdiArm::plan[i];
            if(io.csid(w.reg)!=w.on || io.csid(w.reg-4))return -2;
        }
        if(!livePins.publish(io.csidBase(),io.front.va))return -3;
        s.opened=1;
        if(!valid() || !io.owned() || !io.shut())return -4;
        s.attempt=1;
        s.enabled=armcpu_spi_deferred(Signal::Decoder,2,resetIrq,parkedContext(0),nullptr);
        if(s.enabled)return -5;
        for(unsigned i=0;i<2;i++){
            IODelay(5);
            if(armcpu_spi_deferred(Signal::Decoder,3,resetIrq,parkedContext(0),nullptr) ||
               !valid() || !io.shut() || liveJournal.size())return -6;
            ++s.checks;
        }
        return 0;
    }
    bool active(){
        return edgeLog.checks==2 && !edgeLog.closed && valid() &&
            liveJournal.state()==StreamIrq::Journal::Open && !liveJournal.size() &&
            !armcpu_spi_deferred(Signal::Decoder,3,resetIrq,parkedContext(0),nullptr);
    }
    int close(){
        auto &s=edgeLog;
        if(!s.opened || s.closed)return -7;
        s.masked=livePins.mask();
        for(unsigned i=0;i<200;i++){
            ++s.retries;
            bool done=liveJournal.close();
            s.check=parkedState(0);
            if(done && !s.check){s.quiesced=1;break;}
            IODelay(5);
        }
        if(liveJournal.state()!=StreamIrq::Journal::Closed){
            // No map may disappear while a producer can still reach it.
            // Quarantine to this boot. No new submission or CPU recovery.
            io.engine.mm->retain();io.front.mm->retain();
            s.retained=1;io.dry.route.r.abandon=1;return -8;
        }
        s.closed=1;
        return s.masked || !s.quiesced || s.check || !livePins.valid() ||
            __atomic_load_n(&livePins.maskErrors,__ATOMIC_ACQUIRE) ? -9:0;
    }
};
static void reportEdge(){
    const auto &s=edgeLog;
    printf("[k70-imx-edgeline] open=%u attempt=%u enabled=%d checked=%u mask=%d verify=%d polls=%u quiet=%u closed=%u retained=%u state=%u error=%d irqs=%u late=%u acks=%u commit=%u\n",
        s.opened,s.attempt,s.enabled,s.checks,s.masked,s.check,s.retries,s.quiesced,s.closed,s.retained,
        liveJournal.state(),liveJournal.failure(),liveJournal.size(),__atomic_load_n(&liveJournal.late,__ATOMIC_ACQUIRE),
        livePins.clears,livePins.commits);
}
