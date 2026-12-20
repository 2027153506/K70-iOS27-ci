// SPDX-License-Identifier: BSD-2-Clause-Patent
// Board-local observation. Mode 5 is read only. Mode 6 checks one voltage
// selector with the output disabled. The SPMI observer reads SID1:C8.
namespace Slot2HW {
using namespace K70Slot2;
static Survey seen[2];
static unsigned ready;
static Receipt receipt;
static Ldo after[2];
static int afterRc[2]={-1,-1};
static unsigned requested;
struct Channel {
    uintptr_t base;
    uint32_t read(uint32_t off)const{return rd32(base,kTcsOffset+off);}
    void write(uint32_t off,uint32_t v){wr32(base,kTcsOffset+off,v);}
    void delay(){IODelay(10);}
};
static bool isolated(){
    unsigned d=99,lg=99,wd=0,prot=0;
    return PE_parse_boot_argn("data-persist",&d,sizeof d) && !d &&
        PE_parse_boot_argn("log",&lg,sizeof lg) && !lg &&
        PE_parse_boot_argn("k70_reset_s",&wd,sizeof wd) && wd==360 &&
        PE_parse_boot_argn("owner-dataprotect",&prot,sizeof prot) && prot==1;
}
struct Watch {
    Map pins[4],gcc,pm,cnfg,obs,rsc,db;
    br_arbiter arb={};int apid=-1,owner=-1;
    QcomRpmhResource vio={},cx={},mx={};
#if (K70_IMX_TEST==16 || K70_IMX_TEST==17) && K70_AUX_SLOT==0
    // The observed VDIG regulator uses the VRM path. Read the live table
    // before freeing the snapshot. This port diagnostic never issues votes.
    bool wideTable=false;
    void inspectWideTable(const uint8_t *buf){
        QcomRpmhResource d={},n={};
        const int dig=qcom_cmd_db_find(buf,kCmdDbSz,"ldoc1",&d);
        const int shared=qcom_cmd_db_find(buf,kCmdDbSz,"ldob16",&n);
        wideTable=!dig && !shared && d.address==WideDigitalAddress && d.level_count==1 &&
                  n.address==0x41800 && n.level_count==1 && !dbRc && vio.address==VioAddress;
        printf("[k70-imx-wide-db] vdig_rc=%d vdig=0x%x levels=%u custom_rc=%d custom=0x%x levels=%u votes=0\n",
            dig,d.address,d.level_count,shared,n.address,n.level_count);
    }
#endif
#if K70_IMX_TEST==18 || K70_IMX_TEST==20 || K70_IMX_TEST==21
    QcomRpmhResource parent={},memory={};
#endif
    int dbRc=-1;
    int open(){
        for(unsigned i=0;i<4;i++)if(!pins[i].open(kTlmmPa+Pins[i]*0x1000ull,0x1000))return -1;
        if(!gcc.open(kGccPa+0x26000,4096) || !rsc.open(kAppsRscDrv2,0x10000) ||
           !db.open(kCmdDbPa,kCmdDbSz) || !pm.open(0xc400000,0x3000) ||
           !cnfg.open(0xc42d000,0x4000))return -2;
        auto *buf=static_cast<uint8_t*>(IOMallocData(kCmdDbSz));
        if(!buf)return -3;
        for(unsigned j=0;j<kCmdDbSz;j+=4){
            uint32_t w=rd32(db.va,j);memcpy(buf+j,&w,4);
        }
        dbRc=qcom_cmd_db_find(buf,kCmdDbSz,"ldob8",&vio);
#if (K70_IMX_TEST==16 || K70_IMX_TEST==17) && K70_AUX_SLOT==0
        inspectWideTable(buf);
#endif
        int a=qcom_cmd_db_find(buf,kCmdDbSz,"mmcx.lvl",&cx);
        int b=qcom_cmd_db_find(buf,kCmdDbSz,"mxc.lvl",&mx);
        if(a)cx={};
        if(b)mx={};
#if K70_IMX_TEST==18 || K70_IMX_TEST==20 || K70_IMX_TEST==21
        if(qcom_cmd_db_find(buf,kCmdDbSz,"cx.lvl",&parent))parent={};
        if(qcom_cmd_db_find(buf,kCmdDbSz,"mx.lvl",&memory))memory={};
#endif
        IOFreeData(buf,kCmdDbSz);
        arb.core=reinterpret_cast<volatile uint32_t*>(pm.va);
        arb.cnfg=reinterpret_cast<volatile uint32_t*>(cnfg.va);
        arb.ee=0;
        uint32_t version=rd32(pm.va,0),n=rd32(pm.va,BR_FEATURES)&BR_FEATURES_APIDS_MASK;
        if(version<BR_VERSION_V7_MIN || version>=BR_VERSION_V8_MIN || n==0 || n>1024)return -4;
        for(uint32_t i=0;i<n;i++){
            uint32_t info=rd32(pm.va,BR_APID_MAP+i*4);
            if(((info>>8)&0xfff)!=VioPpid)continue;
            int mine=int(rd32(cnfg.va,BR_CNFG_OWNER+i*4)&7);
            if(apid<0 || mine==arb.ee){apid=int(i);owner=mine;}
        }
        if(apid<0)return -5;
        if(!obs.open(0xc440000,((n*BR_OBS_APID_STRIDE)+4095)&~4095u))return -6;
        return 0;
    }
    int sampleLdo(Ldo &d){return readLdo(d,apid);}
    int readLdo(Ldo &d,int slot){
        if(slot<0 || !obs.va || unsigned(slot)>=(rd32(pm.va,BR_FEATURES)&BR_FEATURES_APIDS_MASK))return -6;
        uint8_t *out[]={&d.type,&d.subtype,&d.status,&d.enable,&d.lo,&d.hi,&d.mode};
        constexpr uint8_t off[]={4,5,8,0x46,0x40,0x41,0x45};
        for(unsigned j=0;j<7;j++){
            int rc=br_read8(reinterpret_cast<volatile uint32_t*>(obs.va),&arb,slot,off[j],out[j]);
            if(rc)return -(100+int(10*j)+rc);
            if(!j && d.type!=4)return -7;
        }
        return 0;
    }
    int sample(Survey &s){
        s.apid=apid;s.owner=owner;s.db=dbRc;s.ldob8=vio.address;s.cx=cx.address;s.mx=mx.address;
        for(unsigned i=0;i<4;i++)s.pin[i]={rd32(pins[i].va,0),rd32(pins[i].va,4),rd32(pins[i].va,8)};
        for(unsigned j=0;j<6;j++)s.gcc[j]=rd32(gcc.va,Gates[j]);
        {
            AppsSmmuLock lock;if(!lock.ready())return -8;
            s.rsc=rd32(rsc.va,0);
            QcomRscLayout l=qcom_rsc_layout(s.rsc);
            unsigned base=kTcsOffset+kOwnedTcs*l.tcs_stride;
            s.ie=rd32(rsc.va,kTcsOffset);
            s.is=rd32(rsc.va,kTcsOffset+l.irq_status);
            s.ctl=rd32(rsc.va,base+l.control);
            s.status=rd32(rsc.va,base+l.status);
            s.enabled=rd32(rsc.va,base+l.cmd_enable);
        }
        return sampleLdo(s.vio);
    }
};
#if K70_IMX_TEST
#include "K70Imx355ClockIo.inc"
#if K70_IMX_TEST==19 || (K70_IMX_TEST==17 && K70_AUX_SLOT==1)
#include "K70CameraFrontResetIo.inc"
#endif
#include "K70Imx355Active.inc"
#if K70_IMX_TEST==23
#include "K70CameraSuppliesIo.inc"
#if defined(K70_RX_BIND)
#include "K70Imx355FrontIo.inc"
#include "K70Imx355MemoryIo.inc"
#include "K70Imx355DomainIo.inc"
#endif
#if K70_SUPPLY_STAGE>=5
#include "K70CameraWakeIo.inc"
#endif
#if K70_SUPPLY_STAGE>=4
#include "K70CameraMediaIo.inc"
#endif
#elif K70_IMX_TEST==18
#include "K70CameraArcIo.inc"
#elif K70_IMX_TEST==20 || K70_IMX_TEST==21
#include "K70CameraCornerIo.inc"
#elif K70_IMX_TEST==16 || K70_IMX_TEST==17 || K70_IMX_TEST==19
#include "K70CameraPortIo.inc"
#if defined(K70_WIDE_SELECT)
#include "K70CameraWideDigitalIo.inc"
#endif
#if K70_IMX_TEST==17
#include "K70CameraAuxIo.inc"
#endif
#elif K70_IMX_TEST>=12
#include "K70Imx355FrontIo.inc"
#if K70_IMX_TEST==13 || K70_IMX_TEST==14
#include "K70Imx355MemoryIo.inc"
#if K70_IMX_TEST==14
#include "K70Imx355DomainIo.inc"
#endif
#endif
#endif
#endif
void print(){
    if(!__atomic_load_n(&ready,__ATOMIC_ACQUIRE))return;
    for(unsigned i=0;i<2;i++){
        auto &s=seen[i];auto &q=s.vio;
        printf("[k70-imx-vio] p=%u rc=%d db=%d addr=0x%x ppid=0x%x apid=%d ee=%d type=0x%x sub=0x%x status=0x%x enable=0x%x mv=%u mode=0x%x\n",
            i,s.rc,s.db,s.ldob8,VioPpid,s.apid,s.owner,q.type,q.subtype,q.status,q.enable,q.mv(),q.mode);
    }
    auto &v=seen[0];
    printf("[k70-imx-tcs] rsc=0x%x mmcx=0x%x mxc=0x%x ie=0x%x is=0x%x ctrl=0x%x status=0x%x enable=0x%x\n",
        v.rsc,v.cx,v.mx,v.ie,v.is,v.ctl,v.status,v.enabled);
    for(unsigned i=0;i<4;i++)printf("[k70-imx-pin] gpio=%u ctl=0x%x out=0x%x irq=0x%x\n",Pins[i],v.pin[i].ctl,v.pin[i].out,v.pin[i].irq);
#if defined(K70_RX_IMAGER)
    const unsigned reportStage=__atomic_load_n(&receiverState,__ATOMIC_ACQUIRE);
    if(reportStage==1)return;
    unsigned selectors=reportStage==2?receipt.issued:0u;
#else
    unsigned selectors=receipt.issued;
#endif
#if defined(K70_WIDE_SELECT)
    selectors+=wideDig.vote[0].issued;
#endif
    printf("[k70-imx-gcc] ahb=0x%x xo=0x%x hfm=0x%x sfm=0x%x hf=0x%x sf=0x%x stable=%u idle=%u selector_votes=%u frames=0\n",
        v.gcc[0],v.gcc[1],v.gcc[2],v.gcc[3],v.gcc[4],v.gcc[5],noChange(v,seen[1]),v.pinsIdle(),selectors);
#if K70_IMX_TEST
    if((requested>=6 && requested<=10) || (requested==17 && (K70_AUX_SLOT==1 || K70_AUX_SLOT==0))){
        auto &r=receipt;
        printf("[k70-imx-vote] addr=0x%x mv=%u issued=%u rc=%d before=0x%x irq=0x%x stat=%u cmd=0x%x resp=0x%x ctrl=0x%x clean=%u us=%u\n",
           VioAddress,VioMv,r.issued,r.rc,r.before,r.irq,r.status,r.cmd,r.answer,r.ctrl,r.clean,r.us);
        for(unsigned i=0;i<2;i++){
            const auto &d=after[i];
            printf("[k70-imx-hold] p=%u rc=%d type=0x%x sub=0x%x status=0x%x enable=0x%x mv=%u mode=0x%x off1800=%u\n",
                i,afterRc[i],d.type,d.subtype,d.status,d.enable,d.mv(),d.mode,!afterRc[i]&&offKnown(d)&&d.mv()==VioMv);
        }
    }
    if((requested>=7 && requested<=10) || requested==17)showSupply();
    if(clockRequested)showClock();
#if K70_IMX_TEST==23
    showSupplies();
#if defined(K70_RX_JOIN)
    replayReceiver();
#endif
#elif K70_IMX_TEST==18
    showArc();
#elif K70_IMX_TEST==20 || K70_IMX_TEST==21
    showCorner();
#if K70_IMX_TEST==21
    showSource();
#endif
#elif K70_IMX_TEST==16 || K70_IMX_TEST==17 || K70_IMX_TEST==19
    showPort();
#if defined(K70_WIDE_SELECT)
    showWideDigital();
#endif
#if K70_IMX_TEST==19 || (K70_IMX_TEST==17 && K70_AUX_SLOT==1)
    showHandoff();
#endif
#if K70_IMX_TEST==17
    showAux();
#endif
#elif K70_IMX_TEST>=12
    if(requested==K70_IMX_TEST)showFront();
#if defined(K70_DRY_JOIN)
    if(requested==14)showIsland();
#elif K70_IMX_TEST==15
    if(requested==15)showIsland();
#elif K70_IMX_TEST==22
    if(requested==22)showPhy();
#endif
#if K70_IMX_TEST==13 || K70_IMX_TEST==14
    if(requested==K70_IMX_TEST)showMemory();
#if K70_IMX_TEST==14
    if(requested==14)showMapping();
#endif
#endif
#endif
#if K70_IMX_TEST!=17
    if(requested>=8 && requested<=10)showIdentity();
#endif
#endif
}
void survey(unsigned mode){
    Watch w;
    int rc=w.open();
    for(unsigned i=0;i<2;i++){
        seen[i].rc=rc?rc:w.sample(seen[i]);
        if(!i)IOSleep(3);
    }
#if K70_IMX_TEST==23
    if(mode==23 && !rc && idle(seen[0]) && idle(seen[1]) && noChange(seen[0],seen[1]))supplyRc=supplySurvey(w);
#elif K70_IMX_TEST==18
    if(mode==18 && !rc && idle(seen[0]) && idle(seen[1]) && noChange(seen[0],seen[1]))readArc(w);
#elif K70_IMX_TEST==20 || K70_IMX_TEST==21
    if(mode==K70_IMX_TEST && !rc && idle(seen[0]) && idle(seen[1]) && noChange(seen[0],seen[1]))mxcTest(w);
#elif K70_IMX_TEST==19
    if(mode==19 && !rc && isolated() && boardReads.verified() && idle(seen[0]) &&
       idle(seen[1]) && noChange(seen[0],seen[1])){
        inspectPort(w);
        if(!portStatus)handoffTest(w);
    }
#elif K70_IMX_TEST==16
    if(mode==16 && !rc && isolated() && boardReads.verified() && noChange(seen[0],seen[1])){
        inspectPort(w);
#if defined(K70_WIDE_SELECT)
        if(!prepareWideDigital(w))return;
#endif
        if(idle(seen[0]) && idle(seen[1]))gateTest(w);
    }
#elif K70_IMX_TEST==17
    if(mode==17 && !rc && isolated() && boardReads.verified() && idle(seen[0]) &&
       idle(seen[1]) && noChange(seen[0],seen[1])){
        inspectPort(w);
#if defined(K70_WIDE_SELECT)
        if(!prepareWideDigital(w))return;
#endif
        if(!portStatus)auxTest(w);
    }
#elif K70_IMX_TEST>=12
    if(mode==K70_IMX_TEST && !rc && isolated() && boardReads.verified() && idle(seen[0]) &&
       idle(seen[1]) && noChange(seen[0],seen[1])){
        frontSurvey(w);
#if K70_IMX_TEST==13
        memoryTest();
#endif
    }
#elif K70_IMX_TEST==11
    if(mode==11 && !rc && isolated() && boardReads.verified() &&
       idle(seen[0]) && idle(seen[1]) && noChange(seen[0],seen[1]))gateTest(w);
#elif K70_IMX_TEST >= 6 && K70_IMX_TEST <= 10
    if(mode==K70_IMX_TEST){
        requested=mode;receipt.rc=-20;
        if(isolated() && boardReads.verified() && idle(seen[0]) && idle(seen[1]) && noChange(seen[0],seen[1])){
            Channel ch={w.rsc.va};
            {
                AppsSmmuLock lock;
                Ldo last={};
                if(lock.ready() && !w.sampleLdo(last) && offKnown(last) && last.mv()==seen[1].vio.mv()){
                    uint64_t start=timeUs();
                    receipt.rc=voltage(ch,seen[0],seen[1],receipt);
                    receipt.us=(uint32_t)(timeUs()-start);
                } else receipt.rc=-21;
            }
            for(unsigned p=0;p<2;p++){
                IOSleep(p?8:2);
                afterRc[p]=w.sampleLdo(after[p]);
            }
            if(K70_IMX_TEST>=7 && !receipt.rc && receipt.clean && !afterRc[0] && !afterRc[1] &&
               fixedOff(after[0]) && fixedOff(after[1]))powerTest(w,K70_IMX_TEST);
        }
    }
#endif
    __atomic_store_n(&ready,1u,__ATOMIC_RELEASE);
    print();
}
#if K70_IMX_TEST==23 && K70_SUPPLY_STAGE>=4
// Run only after the ordinary fingerprint-disable branch has returned.
// Never delay a sibling probe or hold its maps while awaiting the client.
static void waitMedia(){
    if(!isolated() || !__atomic_load_n(&ready,__ATOMIC_ACQUIRE) || supplyRc || supplyN!=768 ||
       supplyMonitor.valid!=8 || !boardReads.verified())return;
    Watch check;
    if(!check.open())mediaCompare(check);
}
#endif
}
