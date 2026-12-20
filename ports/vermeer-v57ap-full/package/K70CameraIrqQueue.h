// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "K70CameraRdiIrq.h"
namespace K70Slot2 {
namespace RdiIrq {
// One producer (CSID SPI), one camera thread. The slot table and SPI
// cookie must have permanent storage. No user callbacks or allocations
// occur in interrupt context. A new session needs a strictly newer epoch.
struct Queue {
    enum Gate:unsigned {Closed,Open,InHandler,Closing};
    unsigned gate=Closed,generation=0,head=0,tail=0;
    int failure=0;
    Observation slots[MaxDepth]={};
    static_assert((MaxDepth&(MaxDepth-1))==0 && __atomic_always_lock_free(4,nullptr),"IRQ words");
    int error()const{return __atomic_load_n(&failure,__ATOMIC_ACQUIRE);}
    int reject(int v){
        int clear=0;
        __atomic_compare_exchange_n(&failure,&clear,v,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
        return error();
    }
    unsigned state()const{return __atomic_load_n(&gate,__ATOMIC_ACQUIRE);}
    // begin/stop/pop run on the same serialized thread. A closed queue is
    // only reopened after a masked and synchronized SPI and drained IFE.
    template<class Port> bool begin(Port &io,unsigned g){
        if(!g || g<=generation || state()!=Closed || !io.readyMasked(g))return false;
        head=tail=0;generation=g;
        __atomic_store_n(&failure,0,__ATOMIC_RELEASE);
        __atomic_store_n(&gate,unsigned(Open),__ATOMIC_RELEASE);
        return true;
    }
    template<class Port> int irq(Port &io){
        unsigned expected=Open;
        if(!__atomic_compare_exchange_n(&gate,&expected,unsigned(InHandler),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
            return expected==InHandler?reject(-20):-21;
        const unsigned gen=generation;
        const unsigned h=__atomic_load_n(&head,__ATOMIC_RELAXED);
        int rc=error();
        if(!rc && h-__atomic_load_n(&tail,__ATOMIC_ACQUIRE)>=MaxDepth)rc=-22;
        Observation record={};
        if(!rc)rc=capture(io,gen,record);
        if(!rc && !error() && state()==InHandler){
            slots[h&(MaxDepth-1)]=record;
            __atomic_store_n(&head,h+1,__ATOMIC_RELEASE);
        }else if(!rc)rc=-23;
        if(rc || error()){
            rc=reject(rc?rc:-24);
            if(!io.maskOnly(gen))rc=-25;
        }
        io.wake();
        expected=InHandler;
        if(!__atomic_compare_exchange_n(&gate,&expected,unsigned(Open),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
            __atomic_store_n(&gate,unsigned(Closed),__ATOMIC_RELEASE);
        return rc;
    }
    // Return 1 only for a real, fully committed interrupt observation.
    int pop(unsigned gen,Observation &out){
        if(!gen || generation!=gen || (state()!=Open && state()!=InHandler))return -26;
        if(error())return error();
        const unsigned t=__atomic_load_n(&tail,__ATOMIC_RELAXED);
        if(t==__atomic_load_n(&head,__ATOMIC_ACQUIRE))return 0;
        auto copy=slots[t&(MaxDepth-1)];
        if(copy.generation!=gen || !copy.edge.tick || error())return reject(-27);
        __atomic_store_n(&tail,t+1,__ATOMIC_RELEASE);
        out=copy;
        return 1;
    }
    // A false return requires retry with the same mappings still pinned.
    // Never wait in the ISR or free MMIO while the producer can reach it.
    template<class Port> bool close(Port &io,unsigned gen){
        if(!gen || gen!=generation || !io.maskOnly(gen))return false;
        unsigned value=state();
        if(value==Open){
            if(__atomic_compare_exchange_n(&gate,&value,unsigned(Closed),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return true;
        }
        if(value==InHandler){
            __atomic_compare_exchange_n(&gate,&value,unsigned(Closing),false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
        }
        return state()==Closed;
    }
};
}
}
