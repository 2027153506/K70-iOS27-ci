// SPDX-License-Identifier: BSD-2-Clause-Patent
// Identity only. No mode, OTP, focus, stream, DMA or camera service.
using AuxMaster=Master<ClockIo,0>;
static constexpr auto port=K70Ports::selected;
static MasterLog auxMasterLog;
struct AuxLog {
    int rc,close;
    unsigned pads,mask,rst,sda,scl,up,down,held;
    uint64_t clk,high,valid,finish,off,low,fixedOff;
};
static AuxLog aux;
#if K70_AUX_SLOT==0
#include "K70CameraWideDriver.inc"
#else
struct AuxDriver:SupplyDriver {
    Map fixedMap;
    AuxDriver(Watch &watch,HubI2c &driver):SupplyDriver{watch,driver}{}
    bool ready()const{
        if(!isolated() || !hub.held || hub.cmdBad || hub.writes || hub.bus.address!=K70Pmic::Address ||
           !boardReads.verified() || boardReads.value[0][0]!=ResetEn ||
           boardReads.value[0][AuxRails<K70_AUX_SLOT>::regA-2]!=DefaultAna)return false;
        if(port.slot==1)return boardReads.value[0][1]==Dig && receipt.issued && !receipt.rc &&
            receipt.clean && fixedOff(after[0]) && fixedOff(after[1]);
        return !receipt.issued && !lease.held && fixedMap.va && idlePin();
    }
    bool idlePin()const{
        const uintptr_t b=fixedMap.va;
        return b && rd32(b,0)==1 && !(rd32(b,4)&2) && rd32(b,8)==fixed[0].irq && !(fixed[0].irq&1);
    }
    bool acquire(){
        if(port.slot==1)return true;
        for(auto &s:fixed)if(s.ctl!=1 || (s.out&2) || s.irq!=fixed[0].irq || !available(s))return false;
        return fixedMap.open(kTlmmPa+66*4096,4096) && idlePin();
    }
    bool vioOn(){
        if(port.slot==1)return SupplyDriver::vioOn();
        if(!resetIsLow() || aux.held || !idlePin())return false;
        uintptr_t b=fixedMap.va;
        aux.held=1;
        wr32(b,4,0);wr32(b,0,0x200);
        if(rd32(b,0)!=0x200 || rd32(b,4)&2)return false;
        wr32(b,4,2);IODelay(110);
        aux.up=rd32(b,4);
        return vioReady();
    }
    bool vioReady(){
        if(port.slot==1)return SupplyDriver::vioReady();
        uintptr_t b=fixedMap.va;
        return aux.held && rd32(b,0)==0x200 && rd32(b,8)==fixed[0].irq && (rd32(b,4)&2);
    }
    bool vioOff(){
        if(port.slot==1)return SupplyDriver::vioOff();
        uintptr_t b=fixedMap.va;
        if(!aux.held)return idlePin();
        unsigned ctl=rd32(b,0);
        if((ctl!=0x200 && ctl!=1) || rd32(b,8)!=fixed[0].irq)return false;
        wr32(b,4,0);IODelay(110);
        aux.down=rd32(b,4);
        if(aux.down&2)return false;
        wr32(b,0,1);
        if(!idlePin())return false;
        aux.held=0;aux.fixedOff=timeUs();return true;
    }
};
#endif
struct AuxSensor {
    static constexpr unsigned resetCtl=port.slot==1?0x1a00:0x200;
    AuxDriver &s;
    ClockIo &io;
    ClockSet<ClockIo> &clock;
    AuxMaster &master;
    K70Imx::SlotIdQueue<K70_AUX_SLOT> queue={};
    bool pad(unsigned i,bool take){
        if(i>=3)return false;
        const bool owned=(aux.pads&(1u<<i))!=0;
        if(owned==take)return !take;
        const auto b=s.w.pins[i].va;
        const auto initial=seen[0].pin[i];
        const unsigned target=i?7:4;
        const unsigned ctl=rd32(b,0);
        if(initial.ctl!=1 || (ctl!=initial.ctl && (take || ctl!=target)) ||
           ((rd32(b,4)^initial.out)&2) || rd32(b,8)!=initial.irq)return false;
        if(take)aux.pads|=1u<<i;
        const unsigned next=take?target:initial.ctl;
        wr32(b,0,next);
        if(rd32(b,0)!=next || rd32(b,8)!=initial.irq)return false;
        if(!take)aux.pads&=~(1u<<i);
        return true;
    }
    bool valid(){
        if(!clock.opened || clock.gates!=6 || !master.live || !s.pinHeld || aux.pads!=7 ||
           !(rd32(s.w.pins[3].va,4)&2) || rd32(s.w.pins[3].va,0)!=resetCtl ||
           rd32(s.w.pins[0].va,0)!=4 || rd32(s.w.pins[1].va,0)!=7 || rd32(s.w.pins[2].va,0)!=7 ||
           (io.cc(Branch[4])&(ClkOff|1))!=1 || (io.cc(Branch[5])&(ClkOff|1))!=1 ||
           !up(io.cc(Top),io.cc(TopCfg)))return false;
        aux.mask=io.cci(M1Mask);
        return aux.mask==AuxMaster::Events && s.vioReady();
    }
    int start(){
        if(!powerLog.on || !clock.opened || !s.resetIsLow() || !s.vioReady())return -51;
        if(!pad(0,true) || !clock.clock())return -52;
        aux.clk=timeUs();s.waitMs(1);
        if(!s.resetIsLow() || timeUs()-aux.clk<1000)return -53;
        auto b=s.w.pins[3].va;
        wr32(b,4,2);aux.rst=rd32(b,4);aux.high=timeUs();
        if(!(aux.rst&2) || rd32(b,0)!=resetCtl)return -54;
        s.waitMs(5);aux.valid=timeUs();
        if(aux.valid-aux.high<5000)return -55;
        auto &l=auxMasterLog;
        l.rc=master.begin();
        if(l.rc)return -56;
        if(!pad(1,true) || !pad(2,true))return -57;
        IODelay(10);
        aux.sda=rd32(s.w.pins[1].va,4);aux.scl=rd32(s.w.pins[2].va,4);
        if(!(aux.sda&1) || !(aux.scl&1))return -58;
        queue.dev=reinterpret_cast<void*>(io.ctrl.va);queue.physical=port.physical();
        queue.read=geniRd;queue.write=geniWr;queue.wait20us=[](){IODelay(20);};
        queue.clockHeld=queue.powerHeld=queue.queueHeld=queue.resetComplete=true;
        for(unsigned j=0;j<2;j++){
            if(!valid())return -59;
            ++l.tries;
            queue.before=queue.completion=queue.words=queue.wire=0;queue.tail={};
            const auto begin=timeUs();
            auto &id=l.id[j];
            id=queue.run(port.cci,port.m,port.addr,port.reg);
            l.usec[j]=uint32_t(timeUs()-begin);
            l.words[j]=queue.words;l.wire[j]=queue.wire;l.retirement[j]=queue.tail;
            if(id.rc || !id.queueDone || id.value!=port.id || id.bytes!=2 || id.irq!=1 ||
               id.version!=0x10070000 || queue.words!=1 || queue.tail.phase!=4)return -60;
            if(!j)IODelay(500);
        }
        return valid() && !((l.wire[0]^l.wire[1])&0xffffff)?0:-61;
    }
    int finish(){
        aux.finish=timeUs();queue.queueHeld=false;
        auxMasterLog.close=master.release(queue.tainted);
        int rc=auxMasterLog.close?-62:0;
        if(!pad(2,false))rc=-63;
        if(!pad(1,false))rc=-64;
        if(port.slot==3 || port.slot==0){
            if(!s.resetLow())rc=-65;
            aux.low=timeUs();s.waitMs(1);
        }
        if(!clock.stopClock())rc=-66;
        aux.off=timeUs();
        if(!pad(0,false))rc=-67;
        if(port.slot==1){
            if(!s.resetLow())rc=-68;
            aux.low=timeUs();
        }
        return rc;
    }
};
static bool setupSelector(Watch &w){
    if(port.slot==3)return !receipt.issued;
    Channel ch={w.rsc.va};
    {
        AppsSmmuLock lock;
        Ldo last={};
        if(!lock.ready() || w.sampleLdo(last) || !offKnown(last) || last.mv()!=seen[1].vio.mv())return false;
        auto t=timeUs();
        receipt.rc=voltage(ch,seen[0],seen[1],receipt);
        receipt.us=uint32_t(timeUs()-t);
    }
    for(unsigned i=0;i<2;i++){
        IOSleep(i?8:2);
        afterRc[i]=w.sampleLdo(after[i]);
    }
    return !receipt.rc && receipt.clean && !afterRc[0] && !afterRc[1] &&
        fixedOff(after[0]) && fixedOff(after[1]);
}
static void auxTest(Watch &w){
    if(attempted || !isolated() || !padsFree(w))return;
    requested=17;aux.rc=-50;
    if(!setupSelector(w))return;
    clockRequested=1;
    ClockIo c(w);ClockSet<ClockIo> set={c,clocks};
    clocks.rc=padsFree(w)?set.prepare(seen[1]):-31;
    if(clocks.rc){clocks.close=set.close();++k70_cam_stats[11];return;}
    k70_cam_stats[2+port.cci]=int32_t(clocks.version);
    attempted=1;
    HubI2c hub;
    auto &p=powerLog;p.result=-1;p.rc=-29;
    if(hub.init()){
        AuxDriver d(w,hub);
        if(d.acquire()){
#if K70_AUX_SLOT==0
            WidePower<AuxDriver> seq(d,p);
#else
            AuxPower<K70_AUX_SLOT,AuxDriver> seq(d,p);
#endif
            p.rc=seq.raise();
            if(!p.rc){
                AuxMaster m={c,auxMasterLog};AuxSensor sensor={d,c,set,m};
                aux.rc=sensor.start();
                aux.close=sensor.finish();
            }
            p.release=seq.lower();
        }
    }
    if(hub.held)p.hubClean=hub.cleanup();
    p.result=p.rc?p.rc:p.release?p.release:(!p.hubClean || !p.off || aux.held)?-47:0;
    if(p.result)++k70_cam_stats[10];
    clocks.close=set.close();
    if(!clocks.close && !padsFree(w))clocks.close=-34;
    if(!p.result && !clocks.close && !aux.rc && !aux.close && !aux.pads && !lease.held &&
       auxMasterLog.done && auxMasterLog.tries==2){
        k70_cam_stats[6+port.slot]=int32_t(auxMasterLog.id[1].value);
        k70_cam_stats[5]=int32_t(1u<<port.slot);
        k70_cam_stats[0]=4;
    }else ++k70_cam_stats[11];
}
static void showAux(){
    if(requested!=17)return;
    const auto &l=auxMasterLog;const auto &s=powerLog;
    printf("[k70-imx-aux] slot=%u rc=%d close=%d pads=%u rst=0x%x sda=0x%x scl=0x%x held=%u vio66=0x%x,0x%x mask=0x%x frames=0\n",
        port.slot,aux.rc,aux.close,aux.pads,aux.rst,aux.sda,aux.scl,aux.held,aux.up,aux.down,aux.mask);
    printf("[k70-imx-auxpower] en=0x%x,0x%x,0x%x,0x%x,0x%x at=%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu\n",
        s.enable[0],s.enable[1],s.enable[2],s.enable[3],s.enable[4],
        s.at[0],s.at[1],s.at[2],s.at[3],s.at[4],s.at[5],s.at[6],s.at[7]);
    printf("[k70-imx-auxtime] clk=%llu high=%llu valid=%llu finish=%llu low=%llu off=%llu v66off=%llu\n",
        aux.clk,aux.high,aux.valid,aux.finish,aux.low,aux.off,aux.fixedOff);
    printf("[k70-imx-auxmaster] rc=%d close=%d tries=%u started=%u done=%u before=0x%x reset=0x%x irq=0x%x halt=0x%x recover=0x%x end=0x%x retained=0x%x\n",
        l.rc,l.close,l.tries,l.started,l.done,l.initialMask,l.reset,l.irq,l.halt,l.recover,l.final,l.retained);
    for(unsigned i=0;i<l.tries;i++){
        const auto &id=l.id[i];const auto &d=l.retirement[i];
        printf("[k70-imx-auxid] p=%u cci=%u m=%u q=1 addr7=0x%x reg=0x%x aw=%u ver=0x%x rst=%u irq=0x%x n=%u word=0x%x bytes=%u id=0x%04x done=%u rc=%d us=%u phase=%u wait=%u,%u\n",
            i,id.cci,id.master,port.addr,port.reg,port.regBytes,id.version,id.reset,id.irq,l.words[i],l.wire[i],
            id.bytes,id.value,id.queueDone,id.rc,l.usec[i],d.phase,d.busy,d.ackWait);
    }
}
