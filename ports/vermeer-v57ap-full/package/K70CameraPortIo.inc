// SPDX-License-Identifier: BSD-2-Clause-Patent
// Build-time selected port. First-stage runs are strictly observational
// except for the same bounded internal clock test as the slot-2 survey.
struct SnapAux {
    int rc,slot,ee;
    unsigned ppid;
    Ldo ldo;
};
static SnapAux otherRail[2][2];
static Pin fixed[2];
static int portStatus=-1;
static void inspectPort(Watch &w){
    const unsigned slot=K70Ports::selected.slot;
    Map extra;
    if(slot==3 && !extra.open(kTlmmPa+66*4096,4096))return;
    for(unsigned pass=0;pass<2;pass++){
        if(slot==3)fixed[pass]={rd32(extra.va,0),rd32(extra.va,4),rd32(extra.va,8)};
        if(!slot)for(unsigned j=0;j<2;j++){
            auto &r=otherRail[pass][j];
            r.ppid=j?0x1d0:0x2c1;r.slot=-1;r.ee=-1;
            const auto n=rd32(w.pm.va,BR_FEATURES)&BR_FEATURES_APIDS_MASK;
            if(!n || n>1024 || w.arb.ee)return;
            for(unsigned i=0;i<n;i++){
                if(((rd32(w.pm.va,BR_APID_MAP+i*4)>>8)&4095)!=r.ppid)continue;
                int owner=int(rd32(w.cnfg.va,BR_CNFG_OWNER+i*4)&7);
                if(r.slot<0 || !owner){r.slot=int(i);r.ee=owner;}
            }
            r.rc=r.slot<0?-1:w.readLdo(r.ldo,r.slot);
        }
        if(!pass)IODelay(500);
    }
    portStatus=0;
}
static void showPort(){
    constexpr auto p=K70Ports::selected;
    printf("[k70-imx-port] slot=%u cci=%u base=0x%x master=%u mclk=%u gpio=%u,%u,%u,%u rc=%d\n",
        p.slot,p.cci,p.physical(),p.m,p.mclk,Pins[0],Pins[1],Pins[2],Pins[3],portStatus);
    if(portStatus)return;
    for(unsigned i=0;i<2;i++){
        if(p.slot==3)printf("[k70-imx-macro] p=%u gpio=66 ctl=0x%x io=0x%x irq=0x%x\n",i,
            fixed[i].ctl,fixed[i].out,fixed[i].irq);
        if(!p.slot)for(auto &v:otherRail[i])
            printf("[k70-imx-wide] p=%u ppid=0x%x apid=%d ee=%d rc=%d type=0x%x sub=0x%x status=0x%x enable=0x%x mode=0x%x mv=%u\n",
                i,v.ppid,v.slot,v.ee,v.rc,v.ldo.type,v.ldo.subtype,v.ldo.status,v.ldo.enable,v.ldo.mode,v.ldo.mv());
    }
}
