// SPDX-License-Identifier: BSD-2-Clause-Patent
// One operation only. Q1 sensor ID, repeated START. No clock/reset writes.
// Queue ABI checked against vermeer modules 92a9fde479d3, cam_cci_core.c.
#pragma once
#include "K70Imx355Rdi.h"
#include "K70CameraPorts.h"
namespace K70Imx {
// RD_DONE reports the data. The final queue instruction (UNLOCK)
// can still be retiring. Wait only for our own command to drain.
// No retries, additional FIFO reads, or clearing of unrelated bits.
struct Drain {
    unsigned initialCount,initialRx,initialAck,busy,ackWait,calls,deferred,acks,phase,last;
};
template<unsigned Slot> struct SlotIdQueue {
    static_assert(Slot<4,"unqualified sensor ID path");
    constexpr static auto port=K70Ports::all[Slot];
    static_assert(Slot!=0 || (port.cci==0 && port.m==0 && port.addr==0x10 &&
        port.reg==0x300a && port.regBytes==2 && port.id==0x5650),"vermeer wide identity");
    constexpr static unsigned doneMask=port.m?M1Done:1u;
    constexpr static unsigned errorMask=port.m?M1Error:0x18000ee6u;
    void *dev;
    uint32_t (*read)(void *,uint32_t);
    void (*write)(void *,uint32_t,uint32_t);
    void (*wait20us)();
    bool powerHeld,clockHeld,resetComplete,queueHeld,tainted;
    uint64_t physical;
    uint32_t before,completion,words,wire;
    Drain tail;
    constexpr static uint32_t execute=port.m?0x600:0x400,count=execute+4,load=execute+0x10;
    constexpr static uint32_t status=0xc0c,clear=0xc08,ack=0xc00;
    constexpr static uint32_t data=port.m?0x218:0x118,level=data+4;
    constexpr static uint32_t pointer=port.regBytes==2?
        (((port.reg&255)<<16)|(port.reg&0xff00)):port.reg<<8;
    constexpr static uint32_t sequence[5]={1u|(port.addr<<4),6u,11u|(port.regBytes<<4)|pointer,10u|(2u<<4),7u};
    int retire(uint32_t q,uint32_t done,Drain &d){
        if(!tainted || !queueHeld || !clockHeld ||
           !((q==count && done==doneMask) || (Slot==2 && q==0x504 && done==0x10000)))return -71;
        ++d.calls;
        d.busy=d.ackWait=d.initialAck=0;d.phase=1;
        for(;;){
            unsigned rx=read(dev,level),pending=read(dev,q);
            if(!d.busy){d.initialCount=pending;d.initialRx=rx;}
            d.last=read(dev,status);
            if(d.last!=done || rx>1 || pending>5)return -72;
            if(!rx && !pending)break;
            if(d.busy>=16)return -73;
            ++d.busy;wait20us();
        }
        if(d.busy)++d.deferred;
        d.phase=2;
        write(dev,clear,done);write(dev,ack,1);
        for(;;){
            d.last=read(dev,status);
            if(!d.ackWait)d.initialAck=d.last;
            if(!d.last)break;
            if(d.last!=done || d.ackWait>=16)return -74;
            ++d.ackWait;wait20us();
        }
        if(d.ackWait)++d.acks;
        d.phase=3;
        if(read(dev,q) || read(dev,level) || read(dev,status))return -75;
        d.phase=4;
        return 0;
    }
    CciResult run(unsigned controller,unsigned master,unsigned addr7,unsigned reg){
        CciResult r={-22,controller,master,0,0,0,0,resetComplete,false};
        if(controller!=port.cci || master!=port.m || physical!=port.physical() ||
           addr7!=port.addr || reg!=port.reg || !dev ||
           !read || !write || !wait20us || !powerHeld || !clockHeld || !queueHeld || !resetComplete || tainted)return r;
        r.version=read(dev,0);
        if(r.version!=0x10070000){r.rc=-19;return r;}
        before=read(dev,status);
        if(read(dev,count) || read(dev,level) || before){r.rc=-16;return r;}
        // A failure from this point poisons the queue until an explicit owner drain/reset.
        tainted=true;r.rc=-5;
        for(uint32_t command:sequence)write(dev,load,command);
        if(read(dev,count)!=5)return r;
        write(dev,execute,5);write(dev,8,2u<<(port.m*2));
        for(unsigned i=0;i<3000;++i){
            completion=read(dev,status);
            if(completion&(doneMask|errorMask))break;
            wait20us();
        }
        r.irq=completion;
        if(completion&errorMask)return r;
        if(!(completion&doneMask)){r.rc=-110;return r;}
        words=read(dev,level);
        if(words!=1)return r;
        const unsigned v=read(dev,data);wire=v;
        int rc=retire(count,doneMask,tail);
        if(rc){r.rc=rc;return r;}
        r.value=(v&0xff00u)|((v>>16)&255u);r.bytes=2;r.queueDone=true;
        // Byte zero is the controller's SID header, not sensor data.
        // Record it independently and reject unrelated addresses.
        const unsigned lead=v&255;
        r.rc=r.value==port.id && (Slot==2?(lead==addr7 || (lead>>1)==addr7):lead==((addr7<<1)|1u))?0:-19;
        tainted=false;
        return r;
    }
};
using CciIdQueue=SlotIdQueue<2>;
}
