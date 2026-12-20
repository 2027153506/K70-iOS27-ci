// SPDX-License-Identifier: BSD-2-Clause-Patent
static Supply::Index supplyMap[2];
static int supplyRc=-1;
static unsigned supplyN;
#if K70_SUPPLY_STAGE>=3
static Supply::Monitor supplyMonitor;
#endif
#if K70_SUPPLY_STAGE>=2
static Supply::Identity supplyId;
struct SupplyReader {
    Watch &w;
    unsigned page(unsigned j){return (rd32(w.pm.va,BR_APID_MAP+4*j)>>8)&4095;}
    unsigned owner(unsigned j){return rd32(w.cnfg.va,BR_CNFG_OWNER+4*j)&7;}
    void pause(){IODelay(25);}
    int fetch(unsigned j,unsigned off,uint8_t *v){
        if(!w.obs.va || !v || j>=supplyN || w.arb.ee || !padsFree(w))return -1;
        if(off!=4 && off!=5){
#if K70_SUPPLY_STAGE>=3
            if(!Supply::field(off) || supplyId.seen!=2*Supply::Count)return -1;
#else
            return -1;
#endif
        }
        return br_read8(reinterpret_cast<volatile uint32_t*>(w.obs.va),&w.arb,int(j),uint8_t(off),v);
    }
};
#endif
static int supplySurvey(Watch &w){
    if(!isolated() || !boardReads.verified() || !padsFree(w) || !w.pm.va || !w.cnfg.va ||
       w.arb.ee || supplyN)return -2;
    for(unsigned p=0;p<2;p++){
        const auto n=rd32(w.pm.va,BR_FEATURES)&BR_FEATURES_APIDS_MASK;
        if(!n || n>1024 || (p && supplyN!=n))return -3;
        supplyN=n;
        for(unsigned j=0;j<n;j++){
            const unsigned id=(rd32(w.pm.va,BR_APID_MAP+4*j)>>8)&4095;
            if(id>>8<Supply::First || id>>8>Supply::Last)continue;
            if(!supplyMap[p].add(id,rd32(w.cnfg.va,BR_CNFG_OWNER+4*j)&7))return -4;
        }
        if(!p)IODelay(25);
    }
    if(!padsFree(w) || !supplyMap[0].valid() || !supplyMap[0].same(supplyMap[1]))return -5;
#if K70_SUPPLY_STAGE>=2
    SupplyReader r={w};
    int rc=supplyId.inspect(r,supplyMap[0],supplyN);
#if K70_SUPPLY_STAGE>=3
    if(!rc)rc=supplyMonitor.observe(r,supplyId);
#endif
    return rc;
#else
    return 0;
#endif
}
static void showSupplies(){
#if K70_SUPPLY_STAGE>=2
    unsigned reads=supplyId.bytes;
#if K70_SUPPLY_STAGE>=3
    reads+=supplyMonitor.reads;
    printf("[k70-imx-monitor] bytes=%u windows=%u changed=0x%x writes=0\n",
        supplyMonitor.reads,supplyMonitor.valid,supplyMonitor.diff);
    for(unsigned k=0;k<supplyMonitor.valid;k++){
        const unsigned p=k/Supply::Count,i=k%Supply::Count;
        auto &s=supplyMonitor.log[p][i];
        printf("[k70-imx-buck] phase=%u page=0x%x status=0x%x enable=0x%x selector=%u mode=0x%x\n",
            p,Supply::Pages[i],s.raw[0],s.raw[1],s.selector(),s.raw[4]);
    }
#endif
    printf("[k70-imx-index] rc=%d entries=%u equal=%u peripheral_reads=%u writes=0 frames=0\n",
        supplyRc,supplyN,supplyMap[0].same(supplyMap[1]),reads);
    for(unsigned i=0;i<Supply::Count;i++){
        auto &v=supplyId.target[i];
        printf("[k70-imx-element] ppid=0x%x slot=%u owner=%u hits=%u types=0x%x,0x%x sub=0x%x,0x%x\n",
            Supply::Pages[i],v.slot,v.owner,v.hits,supplyId.type[0][i],supplyId.type[1][i],supplyId.sub[0][i],supplyId.sub[1][i]);
    }
#else
    printf("[k70-imx-index] rc=%d entries=%u equal=%u peripheral_reads=0 writes=0 frames=0\n",
        supplyRc,supplyN,supplyMap[0].same(supplyMap[1]));
#endif
    const auto &map=supplyMap[0];
    for(unsigned i=0;i<2;i++){
        printf("[k70-imx-slave] sid=%u count=%u local=%u duplicates=%u ambiguous=%u\n",
            i+Supply::First,map.count[i],map.owned[i],map.multiple[i],map.ambiguous[i]);
        for(unsigned j=0;j<Supply::Words;j++)
            printf("[k70-imx-peripherals] sid=%u word=%u present=0x%x local=0x%x duplicate=0x%x\n",
                i+Supply::First,j,map.present[i][j],map.local[i][j],map.duplicate[i][j]);
    }
}
