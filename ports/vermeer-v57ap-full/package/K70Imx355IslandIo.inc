// SPDX-License-Identifier: BSD-2-Clause-Patent
// Select just one of power/clocks or power/clocks plus read-only VFE.
static IFE::IslandLog islandLog;
#if K70_IFE_PROFILE==3
#include "K70CameraWriterIo.inc"
#elif K70_IFE_PROFILE>=4
#include "K70CameraCsidIo.inc"
#endif
#if defined(K70_DRY_JOIN)
static void islandTest(Watch &w,ClockIo &io,ClockSet<ClockIo> &set,DryWindow &dry){
#else
static void islandTest(Watch &w,ClockIo &io,ClockSet<ClockIo> &set){
#endif
    auto &r=islandLog;r.rc=-20;
    if(!isolated() || !observed.equal || !observed.sampled || !observed.before.idle() ||
       observed.pick || observed.choice.routed || observed.denied || !padsFree(w))return;
    for(unsigned i=0;i<2;i++){
        Front::Shared check={};sharedRead(w,check,i);
        if(!Front::same(observed.supply[0][i],check,i))return;
    }
    IFE::Island<ClockIo> island={io,set,r};
#if defined(K70_DRY_JOIN)
    if(!dry.current())return;
#endif
    r.rc=island.start();
#if K70_IFE_PROFILE>=2
    if(!r.rc && island.stable()){
#if defined(K70_DRY_JOIN)
        Map &block=dry.front;
        if(!block.va || !dry.current())r.rc=-21;
#else
        Map block;
        if(!block.open(0xac62000,0xf000))r.rc=-21;
#endif
        else if(!island.stable())r.rc=-22;
        else {
            for(unsigned j=0;j<2;j++){
                if(!island.stable()){r.rc=-23;break;}
                r.top[j]=rd32(block.va,0);r.bus[j]=rd32(block.va,0xc00);
                io.wait();
            }
            if(!r.top[0] || r.top[0]==~0u || r.top[0]!=r.top[1] ||
               !r.bus[0] || r.bus[0]==~0u || r.bus[0]!=r.bus[1])r.rc=-24;
            if(!r.rc && island.stable()){
                r.cap=rd32(block.va,4);r.irq[0]=rd32(block.va,0x44);r.irq[1]=rd32(block.va,0x48);
                r.irq[2]=rd32(block.va,0xc28);r.irq[3]=rd32(block.va,0xc2c);
                r.writer=rd32(block.va,0x2500);
                r.sampled=true;
                if(!island.stable() || r.writer&1)r.rc=-25;
#if K70_IFE_PROFILE==3
                if(!r.rc)r.rc=testWriter(island,block);
#elif K70_IFE_PROFILE>=4
                if(!r.rc && !r.irq[0] && !r.irq[1] && !r.irq[2] && !r.irq[3] &&
                   r.top[0]==0x30010000 && r.bus[0]==0x30000000 && r.cap==0x7c80011a && r.writer==0x10)
#if defined(K70_DRY_JOIN)
                    r.rc=csidSurvey(island,block,dry);
#else
                    r.rc=csidSurvey(island,block);
#endif
                else r.rc=-29;
#endif
            }
        }
    }
#endif
    r.close=island.stop();
}
static void showIsland(){
    auto &v=islandLog;
    printf("[k70-imx-island] step=%u rc=%d close=%d fail=0x%x value=0x%x on=%u off=%u sampled=%u frames=0\n",
        v.step,v.rc,v.close,v.fail,v.value,v.on,v.off,v.sampled);
    printf("[k70-imx-gdsc] prev=0x%x,0x%x up=0x%x,0x%x end=0x%x,0x%x roots=0x%x,0x%x,0x%x\n",
        v.orig[0],v.orig[1],v.active[0],v.active[1],v.end[0],v.end[1],v.rootBefore,v.rootOn,v.rootAfter);
    printf("[k70-imx-ifegates] enabled=0x%x,0x%x,0x%x disabled=0x%x,0x%x,0x%x\n",
        v.gate[0],v.gate[1],v.gate[2],v.closed[0],v.closed[1],v.closed[2]);
#if K70_IFE_PROFILE>=2
    printf("[k70-imx-vfe] version=0x%x,0x%x bus=0x%x,0x%x cap=0x%x irq=0x%x,0x%x,0x%x,0x%x wm=0x%x\n",
        v.top[0],v.top[1],v.bus[0],v.bus[1],v.cap,v.irq[0],v.irq[1],v.irq[2],v.irq[3],v.writer);
#endif
#if K70_IFE_PROFILE==3
    if(v.sampled)showWriter();
#elif K70_IFE_PROFILE>=4
    if(v.sampled)showCsid();
#endif
}
