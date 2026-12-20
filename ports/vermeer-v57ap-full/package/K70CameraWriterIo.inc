// SPDX-License-Identifier: BSD-2-Clause-Patent
// Activated only after the same VFE version and clock checks as profile 2.
static Writer::Log writerLog;
struct WriterIO {
    IFE::Island<ClockIo> &island;
    Map &region;
    bool online(){return region.va && island.stable();}
    void wait(){IODelay(20);}
    unsigned read(unsigned reg){return rd32(region.va,reg);}
    bool update(unsigned reg,unsigned value){
        if(!Writer::selectable(reg) || !online() || read(Writer::Cfg)!=0x10)return false;
        wr32(region.va,reg,value);__asm__ volatile("dsb sy":::"memory");return true;
    }
};
static int testWriter(IFE::Island<ClockIo> &island,Map &region){
    WriterIO io={island,region};
    Writer::Setup<WriterIO> setup={io,writerLog};
    writerLog.rc=setup.prepare();
    writerLog.close=setup.restore();
    return writerLog.rc || writerLog.close?-26:0;
}
static void showWriter(){
    const auto &q=writerLog;
    printf("[k70-imx-wm] wm=23 rc=%d close=%d step=%u changed=0x%x programmed=%u restored=%u ctrl=0x%x,0x%x consumed=0x%x,0x%x fail=0x%x value=0x%x frames=0\n",
        q.rc,q.close,q.step,q.changed,q.verified,q.restored,q.ctrl[0],q.ctrl[1],q.addr[0],q.addr[1],q.fail,q.value);
    printf("[k70-imx-wmscan] read=%u,%u\n",q.reads[0],q.reads[1]);
    for(unsigned j=0;j<Writer::Fields;j++)
        printf("[k70-imx-wmreg] i=%u reg=0x%x before=0x%x repeat=0x%x program=0x%x after=0x%x\n",
            j,Writer::settings[j].reg,q.before[j],q.repeat[j],q.program[j],q.after[j]);
}
