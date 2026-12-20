// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pinned decoder window. The sole caller of clear/commit is RdiIrq::capture.
// Host actions such as closing and invalidating the mapping run on the worker.
#pragma once
#include "K70CameraIrqQueue.h"
#include "K70CameraSignal.h"
namespace K70Slot2 {
namespace RdiIrq {
constexpr unsigned status[]={I::Top,I::Rx,I::Done,I::Rdi};
constexpr unsigned accepted[]={I::TopPath|I::TopDone,0,I::Group12,I::PathBits|RdiArm::Update};
static_assert(status[0]+8==0x84 && status[1]+8==0xa4 && status[2]+8==0x94 && status[3]+8==0xf4,
              "CSID780 full RDI0 registers");
template<class Pinned> struct Port {
    Pinned &w;
    // A consumed pointer is always the full IFE0 WM23 register. The bus
    // fault word is a separate read and is never used as a completion.
    unsigned vfe(unsigned reg){
        if(reg!=I::Bus && reg!=I::Consumed)return ~0u;
        return w.frontRead(reg);
    }
    unsigned csid(unsigned reg){
        switch(reg){
        case I::Top:case I::Rx:case I::Done:case I::Rdi:
        case Qsof:case Qsof+4:case Qeof:case Qeof+4:
        case Shape:case Ping:case Pong:
            return w.wrapperRead(Link::Offset+reg);
        default:return ~0u;
        }
    }
    bool current(unsigned gen){return gen && w.owned(gen);}
    uint64_t ticks(){return w.ticks();}
    unsigned faults(){return w.translationErrors();}
    bool maskOnly(unsigned gen){return w.maskDecoder(gen);}
    void wake(){w.signalWorker();}
    bool readyMasked(unsigned gen){
        if(!current(gen) || !w.syncedAndMasked(gen) || faults() || vfe(I::Bus))return false;
        for(unsigned x:status)if(csid(x))return false;
        for(unsigned i=1;i<RdiArm::N;i++){
            const auto p=RdiArm::plan[i];
            if(w.wrapperRead(Link::Offset+p.reg)!=p.on)return false;
        }
        return current(gen) && w.syncedAndMasked(gen);
    }
    bool clear(unsigned g,unsigned i,unsigned bits){
        if(i>=4 || !bits || bits&~accepted[i] || !current(g) || faults() ||
           csid(status[i])!=bits || !current(g))return false;
        // Even if called outside the normal capture sequence the port can
        // neither acknowledge reset nor touch wrapper/common or VFE fields.
        return w.acknowledge(g,Link::Offset+status[i]+8,bits);
    }
    bool commit(unsigned g){
        return current(g) && !faults() && w.acknowledge(g,Link::Offset+Commit,1);
    }
};
}
}
