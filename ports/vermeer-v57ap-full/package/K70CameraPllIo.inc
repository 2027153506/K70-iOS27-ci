// SPDX-License-Identifier: BSD-2-Clause-Patent
// One PLL at a time, without switching any root to that PLL.
static CamPll::Receipt pllLog;
static CamPll::Parking parking;
static constexpr unsigned whichPll=K70_CAM_PLL==3?1:0;
struct PllIo {
    ClockIo &b;
    CornerIo &supply;
    unsigned cc(unsigned off){return b.cc(off);}
    void set(unsigned off,unsigned data){
        const unsigned rel=off-CamPll::target[whichPll].offset;
        bool valid=rel==0 || rel==4;
        for(unsigned reg:CamPll::regs)if(reg==rel)valid=true;
        if(valid)b.set(off,data);
    }
    void wait(){b.wait();}
    uint64_t time(){return timeUs();}
    bool powered(){
        unsigned vote=0;
        return supply.exclusive() && corner.ready && corner.line[Arc::Mxc].changed &&
            up(cc(Top),cc(TopCfg)) && supply.observe(Arc::Mxc,vote) && vote==4;
    }
    bool parked(){
        return supply.guard.ready() && padsFree(supply.w) && up(cc(Top),cc(TopCfg)) &&
            parking.check(b);
    }
};
static bool sourceTest(CornerIo &io){
    clockRequested=1;
    ClockIo bus(io.w);
    ClockSet<ClockIo> set={bus,clocks};
    clocks.rc=set.prepare(seen[1]);
    if(!clocks.rc && (!padsFree(io.w) || !set.clock()))clocks.rc=-32;
    pllLog.rc=-18;
    if(!clocks.rc){
        PllIo pll={bus,io};
        CamPll::Source<PllIo> src={pll,pllLog,whichPll};
        pllLog.rc=src.start();
        if(!pllLog.rc){
            IODelay(100);
            if(!src.stable() || !pll.parked())pllLog.rc=-19;
        }
        pllLog.close=src.stop();
        // Do not collapse the domain or remove an active vote if
        // the source failed to stop or another user became active.
        if(pllLog.close || src.owned || !pll.parked()){clocks.close=-35;return false;}
    }
    if(!set.stopClock() && !clocks.rc)clocks.rc=-33;
    clocks.close=set.close();
    if(!clocks.close && !io.parked())clocks.close=-34;
    return !clocks.close;
}
static void showSource(){
    const auto &r=pllLog;
    const auto &p=CamPll::target[whichPll];
    printf("[k70-imx-source] id=%u rc=%d close=%d stage=%u before=0x%x reset=%u calibrated=0x%x lock=0x%x us=%u post=0x%x op=%u user=0x%x frames=0\n",
        K70_CAM_PLL,r.rc,r.close,r.stage,r.before,r.resetConfirmed,r.calibrated,r.locked,r.lockedUs,r.post,r.op,r.user);
    printf("[k70-imx-calibration] attempts=%u target=%u edited=%u restored=%u end=0x%x,0x%x,0x%x failed=0x%x actual=0x%x scans=%u busy=0x%x,0x%x,0x%x\n",
        r.attempts,unsigned(p.rateHz()),r.changed,r.restored,r.last,r.lastOp,r.lastUser,r.fail,r.value,
        parking.scans,parking.off,parking.command,parking.cfg);
}
