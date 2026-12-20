// SPDX-License-Identifier: BSD-2-Clause-Patent
// This variant gives the already tested receiver a real, translated
// buffer pool but neither starts the sensor nor grants a VFE writer.
static int reserveReceivePool(){
    auto &m=memLog;
    if(poolEpoch || m.step || m.freed || pool.retain || !isolated())return -86;
    auto start=timeUs();
    m.rc=pool.prepare(m);
    if(!m.rc){
        Backing backing{};
        if(!binding.verifyWires(backing,pool.ranges,++poolEpoch))m.rc=-43;
    }
    m.prepareUs=unsigned(timeUs()-start);
    return m.rc;
}
static int releaseReceivePool(){
    if(!binding.revoked)binding.revoke();
    mapping.blocked=pool.retain;
    auto start=timeUs();
    memLog.close=pool.release(memLog);
    memLog.releaseUs=unsigned(timeUs()-start);
    return memLog.close;
}
struct BoundOwner {
    Translation &owner;
    WakeGuard &guard;
    bool locked(){return guard.ready();}
    bool wired(unsigned gen){
        return binding.valid && gen==binding.generation && binding.checked==pool.ranges.entries &&
            binding.segments==pool.ranges.count && !binding.revoked && Backing{}.wired(gen);
    }
    bool owned(){return !observed.denied && owner.d.routed && owner.holdsDomain();}
    bool routes(){return owner.routes();}
    bool quiet(){return owner.off();}
    bool audit(){return owner.walk();}
    template<class Session> bool park(Session &s,unsigned gen,unsigned &denied){
        return binding.inspectParked(s,gen,denied);
    }
};
using ReceiveSession=Bound::Session<BoundOwner>;
template<class Fn> struct BoundTask {
    Fn &function;
    WakeGuard &guard;
    static bool locked(void *p){return static_cast<BoundTask*>(p)->guard.ready();}
    static int invoke(void *p,Translation &translation){
        auto &task=*static_cast<BoundTask*>(p);
        BoundOwner owner{translation,task.guard};
        ReceiveSession sessionView{owner,boundReport};
        return sessionView.run(poolEpoch,task.function);
    }
};
// Query the allocation again after Iris initialized. The earlier boot
// survey does not authorize later writes to the same slot numbers.
template<class Fn> static int mappedReceive(Watch &w,ClockIo &io,WakeGuard &guard,Map &window,Fn &visit){
    auto &v=observed;auto &s=mapping;
    v.pick=s.rc=-90;
    if(!guard.ready() || !mediaOwner() || !window.va || !isolated() || !padsFree(w) ||
       pool.retain || !Backing{}.wired(poolEpoch) || binding.valid || binding.revoked ||
       binding.segments!=pool.ranges.count || io.cc(Branch[5])!=ClkOff)return s.rc;
    sm8550_apps_smmu_io bus={&window,[](void *p,uint32_t o){return rd32(static_cast<Map*>(p)->va,o);},
        [](void*,uint32_t,uint32_t){++observed.denied;}};
    v.pick=sm8550_apps_smmu_pick(&bus,Front::sids,2,&v.choice);
    auto &d=v.choice;
    if(v.pick || v.denied || !IFE::candidate(d) || !streamOps.assigned(d))return s.rc=-91;
    for(unsigned j=0;j<2;j++){
        for(unsigned i=0;i<2;i++)sharedRead(w,v.supply[j][i],i);
        (j?v.after:v.before).sample(io);
        if(!j)IODelay(20);
    }
    v.sampled=true;
    v.equal=!memcmp(&v.before,&v.after,sizeof(v.before));
    if(!v.equal || !v.before.idle() || !mediaOwner() || !guard.ready())return s.rc=-92;
    for(unsigned i=0;i<2;i++)if(!Front::same(v.supply[0][i],v.supply[1][i],i))return s.rc=-93;
    using Task=BoundTask<Fn>;
    Task task{visit,guard};
    Translation active{io,s,window,{&task,Task::locked,Task::invoke}};
    s.rc=active.enable();
    if(!guard.ready() || boundReport.abandon){
        if(active.irq)s.mask=armcpu_spi_mask(IFE::Intid,true);
        s.close=-94;
        return s.close;
    }
    s.close=active.maskOnly();
    __atomic_store_n(&k70_ife_last_op,0u,__ATOMIC_RELEASE);
    if(!s.close && s.quiesced && s.faulting && s.restored && s.tlb && !pool.retain &&
       binding.revoked && staleRejected==Mem::Buffers && boundReport.parked)boundReport.detached=1;
    if(s.irq || s.fsr)printf("[k70-imx-fault] SMMU fault bank=%u irq=%u fsr=0x%x\n",s.bank,s.irq,s.fsr);
    if(s.rc || s.close || !boundReport.detached || !mediaOwner())return -95;
    return 0;
}
static void printBound(){
    const auto &r=boundReport;
    printf("[k70-imx-handoff] generation=%u entered=%u live=%u returned=%u quiet=%u detached=%u denied=%u retain=%u result=%d" K70_IMX_TRANSFER_TRACE "\n",
        r.epoch,r.entered,r.checked,r.returned,r.parked,r.detached,r.blocked,r.abandon,r.result);
    showFront();showMemory();showMapping();
}
