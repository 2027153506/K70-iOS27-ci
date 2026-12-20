// SPDX-License-Identifier: BSD-2-Clause-Patent
static_assert(K70_AUX_SLOT==1 && Pins[3]==120,"front pin only");
static FrontReset rst4;
struct FrontResetIO {
    uintptr_t va;
    unsigned read(unsigned off){return rd32(va,off);}
    void write(unsigned off,unsigned val){wr32(va,off,val);}
    void wait(){IODelay(25);}
};
static void showHandoff(){
    const auto &r=rst4;
    printf("[k70-imx-ownership] gpio=120 rc=%d close=%d step=%u held=%u released=%u ctl=0x%x,0x%x,0x%x,0x%x,0x%x io=0x%x,0x%x,0x%x frames=0\n",
        r.rc,r.close,r.step,r.held,r.released,r.before,r.take,r.driven,r.releasing,r.after,r.priorOut,r.down,r.finalOut);
}
#if K70_IMX_TEST==19
static void handoffTest(Watch &w){
    auto &r=rst4;
    r.rc=-1;r.close=-1;
    if(!isolated() || receipt.issued || !padsFree(w) || boardReads.value[0][0]!=ResetEn)return;
    FrontResetIO io={w.pins[3].va};
    r.rc=r.start(io,seen[0].pin[3],seen[1].pin[3])?0:-2;
    if(!r.rc){IODelay(1100);if(!r.forceLow(io))r.rc=-3;}
    r.close=r.stop(io) && padsFree(w)?0:-4;
    Ldo afterReset={};
    if(w.sampleLdo(afterReset) || !offKnown(afterReset) || afterReset.mv()!=seen[0].vio.mv())r.close=-5;
}
#endif
