// SPDX-License-Identifier: BSD-2-Clause-Patent
// Real CCI0 master 1 only. Does not start streaming, expose camera
// services or accept captures. In Slot2HW, after SupplyDriver.
static MasterLog masterLog;
struct IdentityLog {
    int rc,close;
    uint32_t held,sda,scl,rst,pad;
    uint64_t resetHigh,enable,stable,finish,off,low;
};
static IdentityLog target;
#if K70_IMX_TEST==9 || defined(K70_RX_IMAGER)
#include "K70Imx355SetupIo.inc"
#endif
static bool verifiedIdentity(){
    auto &l=masterLog;
    return !target.rc && !target.close && !target.held && !l.rc && !l.close && l.done &&
        target.stable>=target.enable+8000 && l.tries==2 && K70Imx::id(l.id[0]) &&
        K70Imx::id(l.id[1]) && !((l.wire[0]^l.wire[1])&0xffffff);
}
struct Identity {
    SupplyDriver &s;
    ClockIo &io;
    ClockSet<ClockIo> &clock;
    Master<ClockIo> &master;
    K70Imx::CciIdQueue queue={};
    bool pin(unsigned i){
        if(i>=3 || (target.held&(1u<<i)))return false;
        const auto p=s.w.pins[i].va;
        const auto old=seen[0].pin[i];
        if(rd32(p,0)!=old.ctl || ((rd32(p,4)^old.out)&2) || rd32(p,8)!=old.irq)return false;
        unsigned val=i?7:4;
        target.held|=1u<<i;
        wr32(p,0,val);
        return rd32(p,0)==val;
    }
    bool unpin(unsigned i){
        if(!(target.held&(1u<<i)))return true;
        const auto p=s.w.pins[i].va;const auto old=seen[0].pin[i];
        unsigned val=rd32(p,0);
        if(val!=(i?7u:4u) && val!=old.ctl)return false;
        wr32(p,0,old.ctl);
        if(rd32(p,0)!=old.ctl || ((rd32(p,4)^old.out)&2) || rd32(p,8)!=old.irq)return false;
        target.held&=~(1u<<i);return true;
    }
    bool valid(){
        return clock.opened && clock.gates==6 && s.pinHeld && target.held==7 &&
            (rd32(s.w.pins[3].va,4)&2) && rd32(s.w.pins[0].va,0)==4 &&
            rd32(s.w.pins[1].va,0)==7 && rd32(s.w.pins[2].va,0)==7 &&
            (io.cc(Branch[4])&(ClkOff|1))==1 && (io.cc(Branch[5])&(ClkOff|1))==1 &&
            up(io.cc(Top),io.cc(TopCfg)) && master.live && lease.held &&
            io.cci(M1Mask)==OwnedEvents;
    }
    int start(){
        if(!powerLog.on || !clock.opened || !s.resetIsLow() || !lease.held ||
           timeUs()-powerLog.at[3]<5000 || !s.vioReady())return -51;
        auto rst=s.w.pins[3].va;
        wr32(rst,4,2);
        target.rst=rd32(rst,4);target.resetHigh=timeUs();
        if(!(target.rst&2) || rd32(rst,0)!=0x200)return -52;
        if(!pin(0) || !clock.clock())return -53;
        target.pad=rd32(s.w.pins[0].va,0);target.enable=timeUs();
        s.waitMs(8);
        target.stable=timeUs();
        if(target.stable-target.enable<8000 || !s.vioReady())return -54;
        masterLog.rc=master.begin();
        if(masterLog.rc)return -55;
        if(!pin(1) || !pin(2))return -56;
        IODelay(10);
        target.sda=rd32(s.w.pins[1].va,4);target.scl=rd32(s.w.pins[2].va,4);
        if(!valid())return -57;
        queue.dev=reinterpret_cast<void *>(io.ctrl.va);
        queue.read=geniRd;queue.write=geniWr;queue.wait20us=[](){IODelay(20);};
        queue.powerHeld=queue.clockHeld=queue.resetComplete=queue.queueHeld=true;
        queue.physical=kCci0Pa;
        for(unsigned j=0;j<2;j++){
            if(!valid())return -58;
            ++masterLog.tries;
            uint64_t begin=timeUs();
            K70Imx::CciResult &id=masterLog.id[j];
            queue.before=queue.completion=queue.words=queue.wire=0;queue.tail={};
            id=imxCciRead(&queue,0,1,0x1a,0x0016);
            masterLog.retirement[j]=queue.tail;
            masterLog.usec[j]=uint32_t(timeUs()-begin);
            masterLog.words[j]=queue.words;masterLog.wire[j]=queue.wire;
            if(!K70Imx::id(id))return -59;
            if(!j)IODelay(500);
        }
        if(!s.vioReady() || !valid())return -60;
        return 0;
    }
    int finish(){
        target.finish=timeUs();
        int rc=0;
        queue.queueHeld=false;
        masterLog.close=master.release(queue.tainted);
        if(masterLog.close)rc=-61;
        if(!unpin(2))rc=-62;
        if(!unpin(1))rc=-63;
        if(!clock.stopClock())rc=-64;
        if(!unpin(0))rc=-65;
        target.off=timeUs();
        if(!s.resetLow())rc=-66;
        target.low=timeUs();
        return rc;
    }
};
void measureIdentity(SupplyDriver &s,ClockIo &io,ClockSet<ClockIo> &set){
    Master<ClockIo> m={io,masterLog};
    Identity test={s,io,set,m};
    target.rc=test.start();
#if K70_IMX_TEST==9 || defined(K70_RX_IMAGER)
    if(!target.rc)applyStandby(test);
#endif
    target.close=test.finish();
}
static void showRetire(unsigned i,const K70Imx::Drain &d){
    printf("[k70-imx-retire] p=%u calls=%u phase=%u q=%u rx=%u ack=0x%x wait=%u,%u deferred=%u,%u last=0x%x\n",
        i,d.calls,d.phase,d.initialCount,d.initialRx,d.initialAck,d.busy,d.ackWait,d.deferred,d.acks,d.last);
}
static void showIdentity(){
    auto &v=target;auto &m=masterLog;
    printf("[k70-imx-result] tried=%u rc=%d close=%d held=0x%x valid=%u sda=%u scl=%u rst=%u clk=%u\n",
        m.tries,v.rc,v.close,v.held,verifiedIdentity(),v.sda,v.scl,v.rst,v.pad);
    printf("[k70-imx-time] reset_mclk_settle_finish_gate_low_us=%llu,%llu,%llu,%llu,%llu,%llu\n",
        v.resetHigh,v.enable,v.stable,v.finish,v.off,v.low);
    printf("[k70-imx-master] start=%u rc=%d rst=0x%x irq=0x%x halt=0x%x recover=0x%x final=0x%x old=0x%x mask=0x%x close=%d done=%u\n",
        m.started,m.rc,m.reset,m.irq,m.halt,m.recover,m.final,m.initialMask,m.retained,m.close,m.done);
    for(unsigned j=0;j<m.tries;j++){
        auto &x=m.id[j];
        printf("[k70-imx-ids] p=%u cci=%u m=%u q=1 addr7=0x1a reg=0x16 ver=0x%x rst=%u irq=0x%x n=%u word=0x%x bytes=%u id=0x%04x done=%u rc=%d us=%u\n",
            j,x.cci,x.master,x.version,x.reset,x.irq,m.words[j],m.wire[j],x.bytes,x.value,x.queueDone,x.rc,m.usec[j]);
        showRetire(j,m.retirement[j]);
    }
#if K70_IMX_TEST==9 || defined(K70_RX_IMAGER)
    if(!v.rc){showSetup();showRetire(2,setupLog.drain);}
#endif
}
