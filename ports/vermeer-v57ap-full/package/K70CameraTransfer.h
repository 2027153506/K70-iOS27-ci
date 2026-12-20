// SPDX-License-Identifier: BSD-2-Clause-Patent
// Trusted owner is a single serialized camera worker. It supplies private wired
// windows; clients cannot choose addresses, registers, strides or cache lines.
#pragma once
#include "K70CameraCache.h"
namespace K70Imx {
namespace Memory {
using CopyFinished = int (*)(void*,const uint8_t*,size_t,const Completed*);
template<class WirePort> struct Transfer {
    Pipe &p;
    WirePort &io;
    void *consumer;
    CopyFinished copy;
    Ownership flow[Buffers];
    bool opened=false;
    bool allow(unsigned gen)const{
        return opened && gen && p.epoch==gen && !p.stuck && io.permitted(gen);
    }
    bool current(const Window &w,const Mapped &m){
        return w.matches(m) && allow(w.epoch) && io.valid(w,m);
    }
    unsigned lineSize(){return io.lineSize();}
    void barrier(){io.barrier();}
    void maintain(uint8_t *ptr,bool after){io.maintain(ptr,after);}
    bool resolve(const Mapped *m,Window &w){
        if(!m || !allow(m->generation) || !buffer(*m,p.epoch))return false;
        for(unsigned i=0;i<Buffers;i++)if(m->iova==base(i)){
            if(!io.window(p.epoch,i,w) || w.index!=i || !current(w,*m))return false;
            return p.ring[i].iova==m->iova && buffer(p.ring[i],p.epoch);
        }
        return false;
    }
    static int sync(void *ctx,const Mapped *m,bool cpu){
        if(!ctx)return -1;
        auto &t=*static_cast<Transfer*>(ctx);Window w={};
        if(!t.resolve(m,w))return -2;
        auto &s=t.flow[w.index];
        return cpu?s.take(t,t.p,w,*m):s.give(t,t.p,w,*m);
    }
    static int consume(void *ctx,const Mapped *m,const Completed *e){
        if(!ctx || !e || !ordered(*e))return -1;
        auto &t=*static_cast<Transfer*>(ctx);Window w={};
        if(!t.copy || !t.consumer || !t.resolve(m,w) || w.index!=e->index)return -2;
        auto &s=t.flow[w.index];
        if(!s.readable(w,*m,*e) || !t.p.allMapped() || !t.current(w,*m) || !s.tail(w))return s.fail(-3);
        // Never expose page padding, IOVAs or a kernel pointer to a user client.
        // This callback is kernel-local and must finish its bounded copy now.
        if(t.copy(t.consumer,w.cpu,Bytes,e))return s.fail(-4);
        return s.finish(t,t.p,w,*m,*e)?0:-5;
    }
    static int lease(void *ctx,const Mapped *m,DmaLease *l){
        if(l)*l={};
        if(!ctx || !m || !l)return -1;
        auto &t=*static_cast<Transfer*>(ctx);
        if(!t.allow(m->generation) || !buffer(*m,t.p.epoch))return -2;
        for(unsigned i=0;i<Buffers;i++)if(m->iova==base(i)){
            Mapped current={};DmaLease rights={};
            if(!t.io.mapping(t.p.epoch,i,current,rights) || !translationHeld(rights,t.p.epoch) ||
               current.iova!=m->iova || !buffer(current,t.p.epoch) || !t.allow(t.p.epoch))return -3;
            *l=rights;return 0;
        }
        return -4;
    }
    static int get(void *ctx,Mapped *m,unsigned i){
        if(m)*m={};
        if(!ctx || !m || i>=Buffers)return -1;
        auto &t=*static_cast<Transfer*>(ctx);
        Mapped found={};DmaLease rights={};
        if(!t.allow(t.p.epoch) || !t.io.mapping(t.p.epoch,i,found,rights) || !translationHeld(rights,t.p.epoch) ||
           !buffer(found,t.p.epoch) || found.iova!=base(i) || !t.allow(t.p.epoch))return -2;
        *m=found;return 0;
    }
    // Called only after stream stop and the hardware writer drain. This is
    // intentionally independent of a now-revoked capture permission.
    bool retire(){
        if(!io.drained(p.epoch))return false;
        for(auto &f:flow)if(!f.retire(p))return false;
        opened=false;return true;
    }
};
}
}
