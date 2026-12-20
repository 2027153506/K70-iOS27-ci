// SPDX-License-Identifier: BSD-2-Clause-Patent
// Loaded for the isolated IMX355 + CSIPHY2 standby variant only.
// No start-stream opcode is compiled in this variant. Keep the two low
// speed regulators and CCI on their original, board-qualified sequences.
struct BusLocks {
    bool acquire(){return sm8550_apps_smmu_lock();}
    void release(){sm8550_apps_smmu_unlock();}
};
using WakeGuard=Receiver::SessionLock<BusLocks>;
struct StandbyCheck {
    unsigned step,left,reentered,off;
    int rc;
};
static StandbyCheck session;
static bool standbyRailsIdle(){
    return !lease.held && (!attempted ||
        (powerLog.hubClean && powerLog.off && !powerLog.release && !target.held));
}
static int standbySupply(Watch &w){
    if(!mediaOwner() || !padsFree(w) || !isolated() || !boardReads.verified() ||
       attempted || nTx || nLdo || lease.attempted || receipt.issued || !idle(seen[1]))return -1;
    receipt.rc=-20;
    Channel ch={w.rsc.va};
    {
        AppsSmmuLock owner;
        Ldo d={};
        if(!owner.ready() || w.sampleLdo(d) || !offKnown(d) || d.mv()!=seen[1].vio.mv())return -2;
        uint64_t start=timeUs();
        receipt.rc=voltage(ch,seen[0],seen[1],receipt);
        receipt.us=uint32_t(timeUs()-start);
    }
    for(unsigned i=0;i<2;i++){
        IOSleep(i?8:2);
        afterRc[i]=w.sampleLdo(after[i]);
    }
    if(receipt.rc || !receipt.issued || !receipt.clean ||
       afterRc[0] || afterRc[1] || !fixedOff(after[0]) || !fixedOff(after[1]))return -3;
    return 0;
}
#if K70_RX_JOIN>=5
template<class Work>
static int slot2Standby(Watch &w,ClockIo &bus,ClockSet<ClockIo> &set,Work visit){
    int witness=-9;
#else
static int slot2Standby(Watch &w,ClockIo &bus,ClockSet<ClockIo> &set){
#endif
    if(session.step || !set.opened || set.gates!=5 || !freeBus(clocks) ||
       bus.cc(Branch[5])!=ClkOff || !up(bus.cc(Top),bus.cc(TopCfg)))return -1;
    session.step=1;
    int e=standbySupply(w);
    if(e)return e-1;
    if(!mediaOwner() || !padsFree(w) || !isolated() || !set.opened || set.gates!=5 ||
       bus.cc(Branch[5])!=ClkOff || bus.cci(0)!=0x10070000)return -5;
    session.step=2;
    HubI2c hub;
    auto &p=powerLog;
    attempted=1;p.result=-1;p.rc=-29;
    if(hub.init()){
        SupplyDriver io={w,hub};
        Power<SupplyDriver> seq={io,p};
        session.step=3;
        p.rc=seq.raise();
        if(!p.rc){
            session.step=4;
            if(mediaOwner() && isolated()){
#if K70_RX_JOIN>=5
                Master<ClockIo> master={bus,masterLog};
                Identity sensor={io,bus,set,master};
                target.rc=sensor.start();
                if(!target.rc){
                    applyStandby(sensor);
                    if(!setupLog.rc && setupLog.complete && setupLog.initStandby && setupLog.off &&
                       sensor.valid() && sensor.master.empty() && !sensor.queue.tainted && mediaOwner() && isolated())
                        witness=visit(sensor);
                }
                target.close=sensor.finish();
#else
                measureIdentity(io,bus,set);
#endif
            }
            else target.rc=-72;
        }
        p.release=seq.lower();
    }
    if(hub.held)p.hubClean=hub.cleanup();
    p.result=p.rc?p.rc:p.release?p.release:(!p.hubClean || !p.off)?-47:0;
    if(p.result || !standbyRailsIdle() || !padsFree(w) || set.gates!=5 ||
       bus.cc(Branch[5])!=ClkOff || !set.opened)return -6;
    session.off=1;
    if(!verifiedIdentity())return -7;
    session.step=5;
    if(setupLog.rc || !setupLog.complete || !setupLog.initStandby || !setupLog.off)return -8;
    session.step=6;
#if K70_RX_JOIN>=5
    if(witness)return witness;
    session.step=7;
#endif
    return 0;
}
static void showStandby(){
    const auto &x=session;
    printf("[k70-imx-sourcecheck] step=%u rc=%d leave=%u return=%u off=%u votes=%u" K70_IMX_SOURCE_TRACE "\n",
        x.step,x.rc,x.left,x.reentered,x.off,receipt.issued);
    if(x.step){
        auto &r=receipt;
        printf("[k70-imx-vote] addr=0x%x mv=%u issued=%u rc=%d before=0x%x irq=0x%x stat=%u cmd=0x%x resp=0x%x ctrl=0x%x clean=%u us=%u\n",
           VioAddress,VioMv,r.issued,r.rc,r.before,r.irq,r.status,r.cmd,r.answer,r.ctrl,r.clean,r.us);
        for(unsigned i=0;i<2;i++){
            const auto &d=after[i];
            printf("[k70-imx-hold] p=%u rc=%d type=0x%x sub=0x%x status=0x%x enable=0x%x mv=%u mode=0x%x off1800=%u\n",
                i,afterRc[i],d.type,d.subtype,d.status,d.enable,d.mv(),d.mode,!afterRc[i]&&fixedOff(d));
        }
    }
    if(attempted)showSupply();
    if(x.step>=4)showIdentity();
}
