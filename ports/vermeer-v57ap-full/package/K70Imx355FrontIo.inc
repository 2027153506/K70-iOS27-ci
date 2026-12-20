// SPDX-License-Identifier: BSD-2-Clause-Patent
// The shared front-end survey uses the tested low-rate Titan clock
// sequence. Explicit separate profiles own any subsequent changes.
struct FrontSurvey {
    Front::Shared supply[2][2];
    Front::State before,after;
    sm8550_apps_smmu_domain choice;
    int pick;
    unsigned denied;
    bool sampled,equal;
};
static FrontSurvey observed;
#if defined(K70_DRY_JOIN)
// Borrowed only inside the camera worker while holding AppsSmmuLock.
// No IRQ callback is allowed a pointer to this stack frame.
struct Translation;
struct DryWindow {
    Translation &owner;
    Map &front,&decoder;
    bool held(unsigned gen);
    bool current();
    bool ownsWriter(unsigned)const{return false;}
    bool qualify();
};
static void mappingTest(Watch &,ClockIo &,ClockSet<ClockIo> &);
#elif K70_IMX_TEST==14
static void mappingTest(Watch &,ClockIo &);
#endif
static void sharedRead(Watch &w,Front::Shared &v,unsigned index){
    v.rc=-1;v.apid=-1;v.owner=-1;
    if(index>=2 || !w.obs.va || !w.pm.va || !w.cnfg.va || w.arb.ee)return;
    const auto n=rd32(w.pm.va,BR_FEATURES)&BR_FEATURES_APIDS_MASK;
    if(!n || n>1024)return;
    Front::Observe route;
    for(unsigned i=0;i<n;i++){
        if(((rd32(w.pm.va,BR_APID_MAP+i*4)>>8)&0xfff)!=Front::ppids[index])continue;
        unsigned ee=rd32(w.cnfg.va,BR_CNFG_OWNER+i*4)&7;
        route.consider(index,Front::ppids[index],i,ee);
    }
    v.owner=route.writer;v.apid=route.slot;
    if(!route.picked()){v.rc=route.matches?-2:-3;return;}
    if(((rd32(w.pm.va,BR_APID_MAP+4u*unsigned(v.apid))>>8)&0xfff)!=Front::ppids[index] ||
       (rd32(w.cnfg.va,BR_CNFG_OWNER+4u*unsigned(v.apid))&7)!=unsigned(v.owner)){v.rc=-4;return;}
    v.rc=w.readLdo(v.a,v.apid);
}
#if K70_IMX_TEST==15 || defined(K70_DRY_JOIN)
#include "K70Imx355IslandIo.inc"
#elif K70_IMX_TEST==22
#include "K70CameraPhyIo.inc"
#endif
#if !defined(K70_RX_BIND)
static void frontSurvey(Watch &w){
    requested=K70_IMX_TEST;
    auto &v=observed;
    v.pick=-1;
    for(unsigned i=0;i<2;i++)sharedRead(w,v.supply[0][i],i);
    {
        Map mm;
        if(mm.open(SM8550_APPS_SMMU_BASE,SM8550_APPS_SMMU_SIZE)){
            sm8550_apps_smmu_io bus={&mm,[](void *p,uint32_t o){return rd32(static_cast<Map*>(p)->va,o);},
                [](void*,uint32_t,uint32_t){++observed.denied;}};
            AppsSmmuLock lock;
            if(lock.ready())v.pick=sm8550_apps_smmu_pick(&bus,Front::sids,2,&v.choice);
        }
    }
    auto &r=clocks;clockRequested=1;
    ClockIo io(w);
    ClockSet<ClockIo> set={io,r};
    r.rc=padsFree(w)?set.prepare(seen[1]):-31;
    if(!r.rc && (!padsFree(w) || !set.clock()))r.rc=-32;
    if(!r.rc && up(io.cc(Top),io.cc(TopCfg))){
        v.before.sample(io);
        IODelay(20);
        v.after.sample(io);
        v.sampled=true;v.equal=!memcmp(&v.before,&v.after,sizeof(v.before));
#if K70_IMX_TEST==14
#if defined(K70_DRY_JOIN)
        if(!set.stopClock() || io.cc(Branch[5])!=ClkOff || !padsFree(w))r.rc=-35;
        else mappingTest(w,io,set);
#else
        mappingTest(w,io);
#endif
#elif K70_IMX_TEST==15
#if K70_IFE_PROFILE>=11
        // The common survey exercised the isolated MCLK branch only.
        // Resolve it before selecting any receiver and check again at use.
        if(!set.stopClock() || io.cc(Branch[5])!=ClkOff || !padsFree(w))r.rc=-35;
        else islandTest(w,io,set);
#else
        islandTest(w,io,set);
#endif
#elif K70_IMX_TEST==22
#if K70_PHY_STAGE>=7
        if(!set.stopClock() || io.cc(Branch[5])!=ClkOff || !padsFree(w))r.rc=-35;
        else phyCheck(w,io,set);
#else
        phyCheck(w,io,set);
#endif
#endif
    }
    if(!set.stopClock() && !r.rc)r.rc=-33;
    r.close=set.close();
    if(!r.close && !padsFree(w))r.close=-34;
    for(unsigned i=0;i<2;i++)sharedRead(w,v.supply[1][i],i);
    if(r.rc || r.close)++k70_cam_stats[11];
    else k70_cam_stats[2]=int32_t(r.version);
}
#endif
static void showFront(){
    const auto &v=observed;const auto &d=v.choice;
    printf("[k70-imx-front] rc=%d bank=%u asid=%u slots=%u,%u count=%u free=%u routes=%u denied=%u sampled=%u equal=%u idle=%u frames=0\n",
        v.pick,d.bank,d.asid,d.slots[0],d.slots[1],d.count,d.free_slots,d.routed,v.denied,v.sampled,v.equal,v.sampled && v.before.idle());
    for(unsigned i=0;i<2;i++)for(unsigned j=0;j<2;j++){
        const auto &a=v.supply[i][j];
        printf("[k70-imx-shared] p=%u index=%u ppid=0x%x rc=%d apid=%d ee=%d type=0x%x sub=0x%x status=0x%x enable=0x%x mv=%u mode=0x%x good=%u\n",
            i,j,Front::ppids[j],a.rc,a.apid,a.owner,a.a.type,a.a.subtype,a.a.status,a.a.enable,a.a.mv(),a.a.mode,a.valid(j));
    }
    if(!v.sampled)return;
    for(unsigned j=0;j<(v.equal?1u:2u);j++){
        const auto &s=j?v.after:v.before;
        printf("[k70-imx-ife] p=%u pd=0x%x,0x%x branches=0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x\n",j,s.pd[0],s.pd[1],
            s.gates[0],s.gates[1],s.gates[2],s.gates[3],s.gates[4],s.gates[5],s.gates[6]);
        printf("[k70-imx-phyclk] p=%u cmd=0x%x,0x%x,0x%x,0x%x cfg=0x%x,0x%x,0x%x,0x%x\n",
            j,s.cmd[0],s.cmd[1],s.cmd[2],s.cmd[3],s.cfg[0],s.cfg[1],s.cfg[2],s.cfg[3]);
        for(unsigned i=0;i<2;i++){
            const auto &p=s.p[i];
            printf("[k70-imx-pll] p=%u id=%u mode=0x%x op=0x%x state=0x%x stat=0x%x l=0x%x alpha=0x%x user=0x%x,0x%x\n",
                j,i*3,p.mode,p.op,p.state,p.status,p.l,p.alpha,p.user,p.upper);
            printf("[k70-imx-pllctl] p=%u id=%u cfg=0x%x,0x%x,0x%x test=0x%x,0x%x,0x%x,0x%x\n",
                j,i*3,p.ctl,p.hi,p.hi1,p.t0,p.t1,p.t2,p.t3);
        }
    }
}
