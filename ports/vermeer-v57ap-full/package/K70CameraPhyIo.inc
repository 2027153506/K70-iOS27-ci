// SPDX-License-Identifier: BSD-2-Clause-Patent
static Rx::Log phyClock;
static bool samePhyRails(Watch &w){
    for(unsigned i=0;i<2;i++){
        Front::Shared check={};
        sharedRead(w,check,i);
        if(!Front::same(observed.supply[0][i],check,i))return false;
    }
    return true;
}
#if K70_PHY_STAGE>=2
static Rx::Probe phyState;
#if K70_PHY_STAGE>=5
static Rx::Probe phyPost;
#endif
#if K70_PHY_STAGE==6
static Rx::Reset phyReset;
#elif K70_PHY_STAGE>=7
static Settle::Census timing;
#if K70_PHY_STAGE==8
static Settle::Trial timingCheck;
#elif K70_PHY_STAGE>=9
static Dphy::Census laneLog;
#if K70_PHY_STAGE==10
static Dphy::LaneTrial fixedLog;
static unsigned fixedStores,fixedTimers;
#endif
#endif
#endif
#if K70_PHY_STAGE==3 || K70_PHY_STAGE>=5
static Rx::Identification phyId;
#endif
struct PhyPort {
    Rx::Clocks<ClockIo> &clocks;
    Map &map;
    bool online(){return map.va && clocks.stable();}
    unsigned read(unsigned reg){return rd32(map.va,reg);}
    void wait(){IODelay(20);}
#if K70_PHY_STAGE>=7
#if K70_PHY_STAGE==8
    bool timingWrite(unsigned reg,unsigned from,unsigned to){
        if(!Settle::allowed(reg) || !((from==0 && to==Settle::ticks) || (from==Settle::ticks && to==0)) ||
           !Settle::cold(*this) || read(reg)!=from)return false;
        wr32(map.va,reg,to);__asm__ volatile("dsb sy":::"memory");return true;
    }
#endif
#if K70_PHY_STAGE==10
    void laneDelay(){IODelay(1);}
    bool laneField(unsigned n,bool undo){
        if(n>=Dphy::Fixed || !Settle::cold(*this) || laneLog.rc || timing.rc ||
           !fixedLog.step || n>=fixedLog.attempt || (!undo &&
           (fixedLog.step!=1 || n!=fixedLog.success || fixedLog.attempt!=n+1)))return false;
        const auto p=Dphy::lane(n);
        if(p.reg>=Rx::Common || (p.reg&3u) || p.value>255 || (undo && !p.value) ||
           read(p.reg)!=(undo?p.value:0) || !online() || !parked())return false;
        wr32(map.va,p.reg,undo?0:p.value);
        __asm__ volatile("dsb sy":::"memory");
        ++fixedStores;
        if(Settle::allowed(p.reg))++fixedTimers;
        return true;
    }
#endif
    bool parked(){
        return isolated() && clocks.b.cc(Branch[5])==ClkOff && padsFree(clocks.b.w) &&
               !observed.choice.routed && !observed.denied;
    }
#endif
#if K70_PHY_STAGE==6
    void reset(bool on){
        wr32(map.va,Rx::Common,on?1u:0u);
        __asm__ volatile("dsb sy":::"memory");
    }
    unsigned hold(){
        const uint64_t start=timeUs();
        IOSleep(5);
        const auto elapsed=timeUs()-start;
        if(elapsed<5500)IODelay(unsigned(5500-elapsed));
        return unsigned(timeUs()-start);
    }
#endif
#if K70_PHY_STAGE==3 || K70_PHY_STAGE>=5
    bool revision(bool on){
        if(!online() || read(Rx::Lane) || read(Rx::Ctrl)!=(on?0u:Rx::SelectRevision))return false;
        wr32(map.va,Rx::Ctrl,on?Rx::SelectRevision:0u);
        __asm__ volatile("dsb sy":::"memory");
        return true;
    }
#endif
};
static int readPhy(Rx::Clocks<ClockIo> &clocks){
    Map m;
    if(!clocks.stable() || !m.open(0xace8000,0x2000))return -30;
    PhyPort port={clocks,m};
    int rc=phyState.probe(port);
#if K70_PHY_STAGE==3
    if(!rc){
        phyState.rc=rc;
        phyId.rc=phyId.select(port,phyState);
        phyId.close=phyId.stop(port);
    }
#elif K70_PHY_STAGE>=5
    phyState.rc=rc;
    phyId.rc=phyId.poweredDown(port,phyState);
    phyId.close=phyId.finishCold(port,phyPost);
#if K70_PHY_STAGE==6
    phyReset.rc=phyReset.cycle(port,phyId,phyPost);
#elif K70_PHY_STAGE>=7
    timing.rc=timing.collect(port,phyId,phyPost);
#if K70_PHY_STAGE==8
    if(!timing.rc){
        timingCheck.rc=timingCheck.apply(port,timing);
        timingCheck.close=timingCheck.restore(port);
    }
#elif K70_PHY_STAGE>=9
    if(!timing.rc)laneLog.rc=laneLog.scan(port,timing);
#if K70_PHY_STAGE==10
    if(!timing.rc && !laneLog.rc && fixedLog.rc==-37 && !fixedLog.step && !fixedLog.attempt){
        // Consume only the outer entry's not-yet-run marker. Do not
        // reset the safety checks or replay a partial transaction.
        fixedLog.rc=0;
        fixedLog.rc=fixedLog.prepare(port,laneLog);
        if(fixedLog.step)fixedLog.close=fixedLog.restore(port,laneLog);
    }
#endif
#endif
#endif
#endif
    return rc;
}
#endif
static void phyCheck(Watch &w,ClockIo &io,ClockSet<ClockIo> &set){
    auto &v=phyClock;v.rc=-20;
#if K70_PHY_STAGE==6
    phyReset.rc=-33;
#elif K70_PHY_STAGE>=7
    timing.rc=-34;
#if K70_PHY_STAGE==8
    timingCheck.rc=-35;
#elif K70_PHY_STAGE>=9
    laneLog.rc=-36;
#if K70_PHY_STAGE==10
    fixedLog.rc=-37;
#endif
#endif
#endif
#if K70_PHY_STAGE>=2
    phyState.rc=-31;
#if K70_PHY_STAGE==3 || K70_PHY_STAGE>=5
    phyId.rc=-32;
#endif
#endif
    if(!isolated() || !observed.equal || !observed.sampled || !observed.before.idle() ||
       observed.pick || observed.choice.routed || observed.denied || !padsFree(w) || !samePhyRails(w))return;
    Rx::Clocks<ClockIo> rx={io,set,v};
    v.rc=rx.start();
    if(!v.rc){
        IODelay(20);
        if(!rx.stable() || !samePhyRails(w) || !padsFree(w) || !rx.stable())v.rc=-21;
    }
#if K70_PHY_STAGE>=2
    if(!v.rc)phyState.rc=readPhy(rx);
#endif
    v.close=rx.stop();
    if(!v.close && (!samePhyRails(w) || !padsFree(w)))v.close=-22;
}
static void showPhy(){
    const auto &v=phyClock;
    printf("[k70-imx-rxclock] stage=%u step=%u rc=%d close=%d roots=%u gates=%u closed=%u restored=%u fail=0x%x value=0x%x frames=0\n",
        K70_PHY_STAGE,v.step,v.rc,v.close,v.roots,v.gates,v.closed,v.restored,v.fail,v.value);
    for(unsigned i=0;i<2;i++)
        printf("[k70-imx-rxbranch] i=%u cmd=0x%x gate=0x%x cfg=0x%x running=0x%x open=0x%x closed=0x%x end=0x%x last=0x%x\n",
            i,Rx::root[i],Rx::branch[i],v.rate[i],v.running[i],v.active[i],v.after[i],v.ended[i],v.last[i]);
#if K70_PHY_STAGE>=2
    printf("[k70-imx-phystatus] count=%u rc=%d\n",phyState.count,phyState.rc);
    for(unsigned i=0;i<phyState.count;i++){
        const auto &s=phyState.sample[i];
        printf("[k70-imx-phyidle] p=%u lane=0x%x ctrl=0x%x pending=0x%x mask=0x%x\n",i,s.lane,s.ctrl,s.pending,s.mask);
#if K70_PHY_STAGE==4
        for(unsigned j=0;j<Rx::IrqWords;j++)
            printf("[k70-imx-phystat] p=%u i=%u addr=0x%x raw=0x%x enable=0x%x\n",
                i,j,Rx::Status+4*j,s.raw[j],s.enable[j]);
#endif
    }
#if K70_PHY_STAGE==3 || K70_PHY_STAGE>=5
    const auto &z=phyId;
#if K70_PHY_STAGE>=7
    const auto &t=timing;
#if K70_PHY_STAGE>=9
#if K70_PHY_STAGE==10
    const auto &fixed=fixedLog;
    printf("[k70-imx-fixed] rc=%d close=%d step=%u attempt=%u success=%u changed=%u waited=%u verified=%u back=%u untouched=%u fail=0x%x value=0x%x skew_writes=0 enable=0 frames=0\n",
        fixed.rc,fixed.close,fixed.step,fixed.attempt,fixed.success,fixed.changed,fixed.waited,fixed.verified,
        fixed.returned,fixed.untouched,fixed.fail,fixed.saw);
#endif
    const auto &lane=laneLog;
#if K70_PHY_STAGE==10
    printf("[k70-imx-lanemap] rc=%d words=%u reads=%u,%u changes=%u wide=%u bad=0x%x writes=%u frames=0\n",
        lane.rc,lane.fields,lane.read[0],lane.read[1],lane.changes,lane.outside,lane.firstBad,fixedStores);
#else
    printf("[k70-imx-lanemap] rc=%d words=%u reads=%u,%u changes=%u wide=%u bad=0x%x writes=0 frames=0\n",
        lane.rc,lane.fields,lane.read[0],lane.read[1],lane.changes,lane.outside,lane.firstBad);
#endif
    if(!lane.rc)for(unsigned i=0;i<Dphy::Distinct;i+=12){
        unsigned lo[3]={},hi[3]={};
        for(unsigned k=0;k<12 && i+k<Dphy::Distinct;k++){
            lo[k/4]|=unsigned(lane.value[0][i+k])<<(8*(k%4));
            hi[k/4]|=unsigned(lane.value[1][i+k])<<(8*(k%4));
        }
        printf("[k70-imx-laneset] index=%u first=0x%x,0x%x,0x%x second=0x%x,0x%x,0x%x\n",
            i,lo[0],lo[1],lo[2],hi[0],hi[1],hi[2]);
    }
#endif
#if K70_PHY_STAGE==8
    const auto &test=timingCheck;
    printf("[k70-imx-timing] rc=%d close=%d step=%u attempted=0x%x verified=0x%x restored=0x%x transfers=%u bad=0x%x seen=0x%x frames=0\n",
        test.rc,test.close,test.step,test.attempted,test.verified,test.repaired,test.transfers,test.bad,test.seen);
    for(unsigned i=0;i<5;i++)
        printf("[k70-imx-setvalue] index=%u reg=0x%x live=0x%x end=0x%x\n",i,Settle::reg[i],test.active[i],test.after[i]);
    printf("[k70-imx-settle] rc=%d reads=%u,%u equal=0x%x outside=0x%x expected=%u rate=%u timing_writes=%u frames=0\n",
        t.rc,t.done[0],t.done[1],t.same,t.outside,Settle::ticks,Settle::rate,test.transfers);
#elif K70_PHY_STAGE==10
    printf("[k70-imx-settle] rc=%d reads=%u,%u equal=0x%x outside=0x%x expected=%u rate=%u timing_writes=%u frames=0\n",
        t.rc,t.done[0],t.done[1],t.same,t.outside,Settle::ticks,Settle::rate,fixedTimers);
#else
    printf("[k70-imx-settle] rc=%d reads=%u,%u equal=0x%x outside=0x%x expected=%u rate=%u timing_writes=0 frames=0\n",
        t.rc,t.done[0],t.done[1],t.same,t.outside,Settle::ticks,Settle::rate);
#endif
    for(unsigned i=0;i<5;i++)
        printf("[k70-imx-setreg] index=%u reg=0x%x first=0x%x second=0x%x\n",i,Settle::reg[i],t.data[0][i],t.data[1][i]);
#endif
#if K70_PHY_STAGE==6
    const auto &r=phyReset;
    printf("[k70-imx-phyreset] rc=%d writes=%u hold_us=%u asserted=%u ended=%u post=%u idle_rc=%d same_off=%u\n",
        r.rc,r.writes,r.duration,r.asserted,r.ended,r.after.count,r.after.rc,r.after.maskedOff());
    for(unsigned i=0;i<r.after.count;i++){
        const auto &a=r.after.sample[i];
        printf("[k70-imx-afterreset] phase=%u lane=0x%x ctrl=0x%x mask=0x%x pending=0x%x\n",
               i,a.lane,a.ctrl,a.mask,a.pending);
    }
#endif
#if K70_PHY_STAGE>=5
    printf("[k70-imx-phymux] matched=%u before=0x%x,0x%x,0x%x,0x%x after=0x%x,0x%x,0x%x,0x%x post=%u again=%u unchanged=%u\n",
        z.cold,z.before[0],z.before[1],z.before[2],z.before[3],z.after[0],z.after[1],z.after[2],z.after[3],
        phyPost.count,phyState.maskedOff(),phyPost.maskedOff());
#endif
    printf("[k70-imx-phyrev] rc=%d close=%d count=%u raw=0x%x,0x%x changed=%u stable=%u restored=%u end=0x%x,0x%x\n",
           z.rc,z.close,z.count,z.raw[0],z.raw[1],z.changed,z.verified,z.restored,z.finalLane,z.finalCtrl);
#endif
#endif
}
