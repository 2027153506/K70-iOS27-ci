// SPDX-License-Identifier: BSD-2-Clause-Patent
// In Slot2HW. Clock-only test leaves MCLK and CCI disconnected at the
// pads, preserves the existing reset pin and sends no CCI commands or regulator votes.
static ClockLog clocks;
static unsigned clockRequested;
struct ClockIo {
    Watch &w;
    Map domain,ctrl;
    explicit ClockIo(Watch &v):w(v){}
    void wait(){IODelay(5);}
    bool mapCC(){return domain.open(kCamCcPa,0x20000);}
    bool mapCci(){return ctrl.open(K70Ports::selected.physical(),0x1000);}
    unsigned gcc(unsigned reg){return rd32(w.gcc.va,reg);}
    bool toggle(unsigned reg,bool on){
        auto *cell=reinterpret_cast<volatile uint32_t *>(w.gcc.va+reg);
        return sm8550_gcc_update32(cell,on?0:1,on?1:0);
    }
    unsigned cc(unsigned reg){return rd32(domain.va,reg);}
    void set(unsigned reg,unsigned v){wr32(domain.va,reg,v);}
    unsigned cci(unsigned off){return rd32(ctrl.va,off);}
    void cwrite(unsigned off,unsigned value){wr32(ctrl.va,off,value);}
};
static bool padsFree(Watch &w){
    for(unsigned i=0;i<4;i++){
        auto va=w.pins[i].va;
        if(rd32(va,0)!=seen[0].pin[i].ctl || (rd32(va,4)&2) ||
            rd32(va,8)!=seen[0].pin[i].irq)return false;
    }
    return true;
}
static void gateTest(Watch &w){
    auto &r=clocks;
    clockRequested=1;
    if(!padsFree(w)){r.rc=-31;return;}
    ClockIo io(w);
    ClockSet<ClockIo> set={io,r};
    r.rc=set.prepare(seen[1]);
    if(!r.rc && (!padsFree(w) || !set.clock()))r.rc=-32;
    if(!set.stopClock() && !r.rc)r.rc=-33;
    r.close=set.close();
    if(!r.close && !padsFree(w))r.close=-34;
    if(r.rc || r.close)++k70_cam_stats[11];
    else k70_cam_stats[2+K70Ports::selected.cci]=int32_t(r.version);
}
static void showClock(){
    const auto &r=clocks;
#if K70_AUX_SLOT==2
    printf("[k70-imx-rcg] phase=%u rc=%d close=%d fail=0x%x value=0x%x open=%u mclk1=%u closed=%u\n",
#else
    printf("[k70-imx-rcg] phase=%u rc=%d close=%d fail=0x%x value=0x%x open=%u mclk_on=%u closed=%u\n",
#endif
        r.stage,r.rc,r.close,r.failReg,r.failValue,r.opened,r.loaded,r.closed);
    printf("[k70-imx-parent] gcc=0x%x,0x%x,0x%x,0x%x,0x%x,0x%x crit=0x%x,0x%x pd=0x%x,0x%x up=0x%x,0x%x end=0x%x,0x%x\n",
        r.globalRunning[0],r.globalRunning[1],r.globalRunning[2],r.globalRunning[3],r.globalRunning[4],r.globalRunning[5],
        r.cc[0],r.cc[1],r.pd[0],r.pd[1],r.active[0],r.active[1],r.end[0],r.end[1]);
    printf("[k70-imx-roots] prev=0x%x,0x%x,0x%x,0x%x,0x%x cfg=0x%x,0x%x,0x%x,0x%x,0x%x\n",
        r.root[0],r.root[1],r.root[2],r.root[3],r.root[4],r.cfg[0],r.cfg[1],r.cfg[2],r.cfg[3],r.cfg[4]);
    printf("[k70-imx-branches] prev=0x%x,0x%x,0x%x,0x%x,0x%x,0x%x active=0x%x,0x%x,0x%x,0x%x,0x%x,0x%x\n",
        r.branch[0],r.branch[1],r.branch[2],r.branch[3],r.branch[4],r.branch[5],
        r.running[0],r.running[1],r.running[2],r.running[3],r.running[4],r.running[5]);
    printf("[k70-imx-cci] version=0x%x mask=0x%x,0x%x irq=0x%x,0x%x q=%u,%u,%u,%u rx=%u,%u\n",
        r.version,r.mask[0],r.mask[1],r.status[0],r.status[1],r.counts[0],r.counts[1],r.counts[2],r.counts[3],r.counts[4],r.counts[5]);
}
