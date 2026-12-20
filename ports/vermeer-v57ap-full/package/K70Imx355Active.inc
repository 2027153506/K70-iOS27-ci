// SPDX-License-Identifier: BSD-2-Clause-Patent
// In Slot2HW. This owner has no pointer to any VIO consumer outside slot 2.
// Reread both ID pairs with the new, exclusive hub lease before any write.
static SupplyRecord powerLog;
static HubReceipt tx[96];
static unsigned nTx,attempted,writeCount,nLdo;
static VioLease lease;
static Ldo active[6],finalOff[2];
static int finalRc[2]={-1,-1};
struct SupplyDriver {
    Watch &w;
    HubI2c &hub;
    bool pinHeld=false;
    uint64_t time()const{return timeUs();}
    void waitMs(unsigned n){
        uint64_t end=timeUs()+n*1000;
        if(n>2)IOSleep(n);
        uint64_t now=timeUs();
        if(now<end)IODelay(uint32_t(end-now));
    }
    void hubFault(){if(hub.held)powerLog.hubClean=hub.cleanup();}
    bool ready()const{
        return isolated() && hub.held && !hub.cmdBad && !hub.writes &&
            hub.bus.address==K70Pmic::Address && boardReads.verified() &&
            boardReads.value[0][0]==ResetEn && boardReads.value[0][2]==Dig &&
            boardReads.value[0][3]==DefaultAna && !receipt.rc && receipt.clean;
    }
    bool resetIsLow()const{
#if K70_IMX_TEST==17 && K70_AUX_SLOT==1
        FrontResetIO io={w.pins[3].va};
        return pinHeld && rst4.held && rst4.step==3 && FrontReset::readLow(io,FrontReset::Output);
#else
        return pinHeld && rd32(w.pins[3].va,0)==0x200 && !(rd32(w.pins[3].va,4)&2);
#endif
    }
    bool resetLow(){
        uintptr_t p=w.pins[3].va;
#if K70_IMX_TEST==17 && K70_AUX_SLOT==1
        FrontResetIO io={p};
        auto &r=rst4;
        r.rc=(r.held?r.forceLow(io):r.start(io,seen[0].pin[3],seen[1].pin[3]))?0:-1;
        pinHeld=r.held;
        return !r.rc && resetIsLow();
#else
        if(!pinHeld){
            if(rd32(p,0)!=seen[0].pin[3].ctl || (rd32(p,4)&2) ||
               rd32(p,8)!=seen[0].pin[3].irq)return false;
            pinHeld=true;
        }
        wr32(p,4,0);wr32(p,0,0x200);
        return resetIsLow();
#endif
    }
    bool restorePin(){
        if(!pinHeld)return true;
        uintptr_t p=w.pins[3].va;
#if K70_IMX_TEST==17 && K70_AUX_SLOT==1
        FrontResetIO io={p};
        rst4.close=rst4.stop(io)?0:-1;
        pinHeld=rst4.held;
        return !rst4.close && !pinHeld;
#else
        if(!resetIsLow())return false;
        wr32(p,0,seen[0].pin[3].ctl);
        pinHeld=false;
        return rd32(p,0)==seen[0].pin[3].ctl && !(rd32(p,4)&2);
#endif
    }
    bool transact(uint8_t reg,uint8_t &data,bool writing,uint8_t from=0,uint8_t en=0){
        if(!hub.held || hub.cmdBad || hub.bus.address!=K70Pmic::Address ||
            hub.bus.phase!=GeniIdle || nTx>=96 || (rd32(hub.se.va,0x40)&0x1001) ||
            (rd32(hub.se.va,0x800)&65535) || (rd32(hub.se.va,GENI_RX_FIFO_STATUS)&0x1ffffffu))return false;
#if K70_IMX_TEST==17
#if K70_AUX_SLOT==0
        using Plan=WideRails;
#else
        using Plan=AuxRails<K70_AUX_SLOT>;
#endif
        if(!Plan::readable(reg) || (writing && (!Plan::allowed(reg,from,data,en) ||
            powerLog.pairs!=2 || !resetIsLow())))return false;
#else
        if(reg!=0 && reg!=1 && reg!=4 && reg!=5 && reg!=14)return false;
        if(writing && (!transition(reg,from,data,en) || powerLog.pairs!=2 ||
           !resetIsLow() || (reg==14 && data>from && !lease.held)))return false;
#endif
        auto &g=hub.bus;
        auto &h=tx[nTx++];h.reg=reg;h.value=writing?data:0;h.write=writing;
        const auto start=timeUs();
        if(writing){
            if(geni_i2c_start_write(&g,reg,data))return false;
            ++hub.writes;++writeCount;
        } else if(geni_i2c_start_read(&g,reg))return false;
        for(unsigned stage=0;stage<3;stage++){
            for(unsigned i=0;i<400;i++){
                uint32_t irq=rd32(hub.se.va,GENI_M_IRQ_STATUS);
                if(!irq){IODelay(10);continue;}
                if(!stage){
                    h.phase=g.phase;h.irq=irq;h.cmd=rd32(hub.se.va,GENI_M_CMD0);
                    h.gp=rd32(hub.se.va,0x910);h.lines=rd32(hub.se.va,0x908);
                }
                wr32(hub.se.va,GENI_M_IRQ_CLEAR,irq);
                const int ret=geni_i2c_event(&g,irq);
                if(ret==GeniPending){IODelay(5);continue;}
                h.us=uint32_t(timeUs()-start);
                h.ok=!stage && ret==GeniDone &&
                   (writing ? g.length==2 && !g.reading && h.cmd==0x8005e00 :
                    h.phase==GeniReadDone && g.rx_length==1 && h.cmd==0x10005e00);
                if(h.ok && !writing)h.value=data=g.data;
                return h.ok;
            }
            if(!stage){
                h.phase=g.phase;h.cmd=rd32(hub.se.va,GENI_M_CMD0);
                h.irq=rd32(hub.se.va,GENI_M_IRQ_STATUS);
                h.gp=rd32(hub.se.va,0x910);h.lines=rd32(hub.se.va,0x908);
            }
            if(geni_i2c_timeout(&g)!=GeniPending)break;
        }
        h.us=uint32_t(timeUs()-start);
        hub.cmdBad=true;
        return false;
    }
    bool get(uint8_t reg,uint8_t &v){return transact(reg,v,false);}
    bool put(uint8_t reg,uint8_t from,uint8_t v,uint8_t en){return transact(reg,v,true,from,en);}
    bool vioOn(){
        Channel ch={w.rsc.va};
        Ldo fresh={};
        AppsSmmuLock lock;
        if(!resetIsLow() || !lock.ready() || w.sampleLdo(fresh) || !fixedOff(fresh))return false;
        auto start=timeUs();
        int r=lease.start(ch,seen[0],seen[1],receipt,after[0],after[1],fresh);
        lease.take.us=uint32_t(timeUs()-start);
        return !r && lease.held && lease.take.clean;
    }
    bool vioReady(){
        if(!lease.held || nLdo>=6)return false;
        auto &d=active[nLdo++];
        return !w.sampleLdo(d) && fixedOn(d);
    }
    bool vioOff(){
        if(lease.held){
            Channel ch={w.rsc.va};
            AppsSmmuLock lock;
            if(!lock.ready())return false;
            auto start=timeUs();
            lease.stop(ch,seen[0],seen[1]);
            lease.give.us=uint32_t(timeUs()-start);
        }
        for(unsigned p=0;p<2;p++){
            IODelay(1100);
            finalRc[p]=w.sampleLdo(finalOff[p]);
        }
        return !lease.held && !finalRc[0] && !finalRc[1] && fixedOff(finalOff[0]) && fixedOff(finalOff[1]);
    }
};
#if K70_IMX_TEST!=17
#include "K70Imx355Identity.inc"
void powerTest(Watch &w,unsigned mode){
    if(attempted || !isolated())return;
    ClockIo c(w);
    ClockSet<ClockIo> set={c,clocks};
    if(mode>=8){
        clockRequested=1;
        clocks.rc=padsFree(w)?set.prepare(seen[1]):-31;
        if(clocks.rc){
            clocks.close=set.close();++k70_cam_stats[11];return;
        }
        k70_cam_stats[2]=int32_t(clocks.version);
    }
    attempted=1;
    HubI2c hub;
    auto &p=powerLog;p.result=-1;p.rc=-29;
    if(hub.init()){
        SupplyDriver io={w,hub};
        Power<SupplyDriver> seq={io,p};
        p.rc=seq.raise();
        if(!p.rc && mode>=8)measureIdentity(io,c,set);
        p.release=seq.lower();
    }
    if(hub.held)p.hubClean=hub.cleanup();
    p.result=p.rc?p.rc:p.release?p.release:(!p.hubClean || !p.off)?-47:0;
    if(p.result)++k70_cam_stats[10];
    if(mode>=8){
        clocks.close=set.close();
        if(!clocks.close && !padsFree(w))clocks.close=-34;
        if(!p.result && !clocks.rc && !clocks.close && verifiedIdentity()){
            k70_cam_stats[8]=0x0355;
            k70_cam_stats[5]=4;
            k70_cam_stats[0]=4;
        }else ++k70_cam_stats[11];
    }
}
#endif
void showSupply(){
    auto &p=powerLog;
    printf("[k70-imx-power] tried=%u pairs=%u up=%d down=%d rc=%d reset=%u on=%u off=%u hub=%u pins=%u sel=%u writes=%u tx=%u\n",
        attempted,p.pairs,p.rc,p.release,attempted?p.result:-50,p.resetHeld,p.on,p.off,p.hubClean,p.pinsRestored,p.codesRestored,writeCount,nTx);
    if(!attempted)return;
#if K70_IMX_TEST!=17 || K70_AUX_SLOT==1 || K70_AUX_SLOT==0
    auto &a=lease.take;auto &b=lease.give;
    printf("[k70-imx-lease] on=%u rc=%d irq=0x%x cmd=0x%x clean=%u us=%u off=%u rc=%d irq=0x%x cmd=0x%x clean=%u us=%u held=%u\n",
        a.issued,a.rc,a.irq,a.cmd,a.clean,a.us,b.issued,b.rc,b.irq,b.cmd,b.clean,b.us,lease.held);
#if K70_IMX_TEST!=17
    printf("[k70-imx-rails] en=%02x,%02x,%02x,%02x,%02x l3=%u,%u,%u reset_vio_ana_dig_hold_digoff_anaoff_viooff_us=%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu\n",
        p.enable[0],p.enable[1],p.enable[2],p.enable[3],p.enable[4],p.codes[0],p.codes[1],p.codes[2],
        p.at[0],p.at[1],p.at[2],p.at[3],p.at[4],p.at[5],p.at[6],p.at[7]);
#endif
    for(unsigned j=0;j<nLdo+2;j++){
        auto &v=j<nLdo?active[j]:finalOff[j-nLdo];
        printf("[k70-imx-supply] index=%u on=%u status=0x%x enable=0x%x mv=%u mode=0x%x valid=%u\n",
            j,j<nLdo,v.status,v.enable,v.mv(),v.mode,j<nLdo?fixedOn(v):(!finalRc[j-nLdo]&&fixedOff(v)));
    }
#endif
    for(unsigned i=0;i<nTx;i++){
        auto &e=tx[i];if(e.ok && !e.write && i>=4 && !tx[i-1].write)continue;
        printf("[k70-imx-hub] i=%u w=%u r=%u byte=0x%x ok=%u phase=%u cmd=0x%x irq=0x%x gp=%u bus=0x%x us=%u\n",
            i,e.write,e.reg,e.value,e.ok,e.phase,e.cmd,e.irq,e.gp,e.lines,e.us);
    }
}
