// SPDX-License-Identifier: BSD-2-Clause-Patent
// Slot 2 standby only. CCI Q0 writes and Q1 combined reads. Both queues
// require an empty FIFO, a held lease and the same live camera generation.
// The sensor is never started by these operations.
#if !defined(K70_C1_STARTS) || !defined(K70_C1_PAIRS)
#error The diagnostic must be qualified against independent C1 boot logs
#endif
static SetupLog setupLog;
template<class Id> struct BytePort {
    Id &y;
    uint64_t end;
    unsigned epoch;
    bool held(unsigned e)const{
        return epoch && e==epoch && timeUs()<end && !y.queue.tainted &&
            y.valid() && y.master.empty() && !y.io.cci(Irq) &&
            powerLog.on && !powerLog.off && powerLog.pairs==2;
    }
    int perform(uint16_t reg,uint8_t &value,bool write){
        Commands ops={};auto &c=y.io;auto &t=setupLog;
        t.action=write;t.value=0;t.expect=write?value:0;
        if(!write){
            uint8_t expected=0;
            if(lookup(reg,expected))t.expect=expected;
        }
        if(!held(epoch) || !prepare(reg,write,value,ops))return -1;
        y.queue.tainted=true;
        for(unsigned command:ops.words)c.cwrite(ops.load,command);
        if(c.cci(ops.q+4)!=5)return -2;
        c.cwrite(ops.q,5);c.cwrite(8,ops.start);
        auto &irq=write?t.writeIrq:t.readIrq;
        irq=0;
        for(unsigned spin=0;spin<600;spin++){
            irq=c.cci(Irq);
            if(irq || timeUs()>=end)break;
            IODelay(10);
        }
        if(irq!=ops.done)return -3;
        if(!write){
            if(c.cci(0x21c)!=1)return -4;
            const unsigned raw=c.cci(0x218);
            if((raw&255)!=(masterLog.wire[1]&255))return -5;
            value=uint8_t(raw>>8);++t.readCount;
        }else ++t.writeCount;
        t.value=value;
        int rc=y.queue.retire(ops.q+4,ops.done,t.drain);
        if(rc)return rc;
        if(!y.master.empty())return -6;
        y.queue.tainted=false;
        return 0;
    }
    int write(uint16_t r,uint8_t v){return setupLog.transaction=perform(r,v,true);}
    int read(uint16_t r,uint8_t *v){return setupLog.transaction=perform(r,*v,false);}
};
template<class Id>
void applyStandby(Id &y){
    auto &log=setupLog;
    log.rc=-20;
    if(masterLog.tries!=2 || (masterLog.wire[0]&0xffffff)!=(masterLog.wire[1]&0xffffff) ||
       !y.valid() || !powerLog.on || !lease.held || lease.take.rc || !lease.take.clean ||
       powerLog.codes[1]!=Ana || powerLog.enable[2]!=0x86 || nLdo!=6 || !fixedOn(active[5]))return;
    // Only the OEM operating point, not an inferred regulator range.
    K70Imx::Resources owner={K70_C1_STARTS,K70_C1_PAIRS,2704000,2704000,1200000,1200000,
        y.s.hub.held,lease.held,y.s.pinHeld && y.master.live && y.clock.opened,
        K70Imx::approvedMode(K70Imx::slot2Full,K70Imx::ModeCount)};
    const uint64_t start=timeUs();
    BytePort<Id> ops={y,start+900000,attempted};
    log.rc=setup(ops,owner,attempted,masterLog.id[0],masterLog.id[1],log);
    log.us=uint32_t(timeUs()-start);
}
static void showSetup(){
    auto &t=setupLog;auto &v=t.mode;
    printf("[k70-imx-mode] rc=%d complete=%u standby=%u pattern_off=%u init=%u/%u mode=%u/%u flip=%u seen=%u us=%u frames=0\n",
        t.rc,t.complete,t.initStandby,t.off,t.wrote,t.checked,v.wrote,v.verified,v.orientation,v.orientationRead,t.us);
    printf("[k70-imx-byte] first=0x%x action=%u value=0x%x expected=0x%x rc=%d read=%u write=%u irq=0x%x,0x%x\n",
        t.first,t.action,t.value,t.expect,t.transaction,t.readCount,t.writeCount,t.readIrq,t.writeIrq);
}
