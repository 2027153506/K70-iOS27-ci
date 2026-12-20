// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "K70Imx355Mode.h"
namespace K70Imx {
// Live vermeer IFE aperture, not the separate JPEG or ICP contexts. XNU
// Reserve 16 KiB of untranslatable IOVA on either side, independently
// of the CPU page size. Individual SMMU translations use 4 KiB.
constexpr uint64_t Page=16384, First=0x100000, Limit=0xffff00000ULL;
constexpr uint64_t Alloc=(Bytes+Page-1)&~(Page-1);
inline bool buffer(const Mapped &buf,unsigned generation) {
    return generation && buf.generation==generation && buf.mapped && buf.guarded &&
        !(buf.iova&(Page-1)) && buf.capacity==Alloc && buf.iova>=First+Page &&
        buf.iova<=Limit-Page-Alloc;
}
struct DmaLease {
    unsigned generation,sid,mask;
    bool translated,expanded,exclusiveWm,guardPagesInvalid;
};
inline bool translationHeld(const DmaLease &l,unsigned epoch){
    return epoch && l.generation==epoch && l.translated && l.expanded &&
        l.guardPagesInvalid && l.sid==0x800 && l.mask==0x20;
}
inline bool validLease(const DmaLease &l,unsigned epoch){
    return l.exclusiveWm && translationHeld(l,epoch);
}
// Titan 780 sends full-IFE RDI0 completion to CSID (0x8c bit 14).
// VFE bus status (0xc28) supplies faults only. In particular, bus
// bit 14 must never release a buffer. No shared IRQ clears here.
namespace Irq780 {
constexpr unsigned Top=0x7c,Done=0x8c,Rx=0x9c,Rdi=0xec,Bus=0xc28,Consumed=0x2574;
constexpr unsigned TopPath=0x100,TopDone=0x2000,PathBits=0x18,Group12=0x4000;
constexpr unsigned TopErrors=0x180002,RxErrors=0x19fa800|0x1000|0x200000;
constexpr unsigned RdiErrors=0x10186005,BusErrors=0xd0000000;
}
struct Edge {
    uint64_t tick;
    unsigned top,rx,rdi,done,bus,consumed,faults;
    bool unsafe()const{
        return faults || (top&(Irq780::TopErrors|1u)) || (rx&Irq780::RxErrors) ||
               (rdi&Irq780::RdiErrors) || (bus&Irq780::BusErrors);
    }
    template<class Port> bool latch(Port &io,unsigned gen){
        // Called by the owning ISR with both I/O windows pinned. The
        // timestamp is captured before the first status register read.
        if(tick || !gen || !io.current(gen))return false;
        const auto t=io.ticks();
        if(!t)return false;
        Edge e={};e.tick=t;
        e.top=io.csid(Irq780::Top);e.rx=io.csid(Irq780::Rx);
        e.rdi=io.csid(Irq780::Rdi);e.done=io.csid(Irq780::Done);
        e.bus=io.vfe(Irq780::Bus);
        if(e.done&Irq780::Group12)e.consumed=io.vfe(Irq780::Consumed);
        e.faults=io.faults();
        if(!io.current(gen) || io.csid(Irq780::Top)!=e.top)return false;
        *this=e;return true;
    }
};
struct Edges {
    uint64_t sof,eof,dma;
    int accept(const Edge &e,const Mapped &b,unsigned epoch,uint64_t prev) {
        if(!buffer(b,epoch) || !e.tick || e.tick<=prev || dma || e.unsafe())return -1;
        const unsigned path=e.rdi&Irq780::PathBits,complete=e.done&Irq780::Group12;
        if((path && !(e.top&Irq780::TopPath)) || (complete && !(e.top&Irq780::TopDone)))return -1;
        unsigned what=path|complete;
        if(!what)return 0;
        // A coalesced SOF+EOF cannot establish their order or durations.
        if(what==0x10u && !sof){sof=e.tick;return 0;}
        if(what==8u && sof && !eof && e.tick>sof){eof=e.tick;return 0;}
        if(what==0x4000u && eof && e.tick>=eof && e.consumed==(b.iova>>8)){
            dma=e.tick;return 1;
        }
        return -2;
    }
};
// Synchronous owner callback. The observer may copy the active pixels while
// the mapping is CPU-owned. Neither IOVA nor kernel pointers enter the HAL.
struct Completed {
    unsigned epoch,index,sequence,length;
    Edges times;
    uint8_t orientation;
};
inline bool ordered(const Completed &v) {
    return v.epoch && v.index<3 && v.sequence && v.index==(v.sequence-1)%3 &&
           v.length==Bytes && v.times.sof && v.times.sof<v.times.eof &&
           v.times.eof<=v.times.dma && v.orientation<4;
}
using Consumer = int (*)(void*,const Mapped*,const Completed*);
struct Io {
    void *ctx;
    // acquire must restore its own partial operation on error. Release drains
    // in-flight writes before unmap and retains the lease if draining fails.
    int (*acquire)(void*,Step,const Path*,unsigned);
    int (*release)(void*,Step);
    CciResult (*read)(void*,unsigned,unsigned,unsigned,unsigned);
    int (*get)(void*,Mapped*,unsigned);
    int (*lease)(void*,const Mapped*,DmaLease*);
    int (*write)(void*,unsigned,unsigned);
    int (*sync)(void*,const Mapped*,bool);
    // ProgramMode acquire only locks the mode controls. The checked
    // transaction below owns all 54 register writes and reads.
    ModeIo mode;
};
struct Pipe {
    Io io;unsigned acquired,epoch,frames;
    Mapped ring[3];unsigned next;uint64_t last;
    bool live,stuck;Edges edges;ModeReceipt program;
    unsigned armed; // bit remains set while ownership/drain is uncertain
    enum class Phase {TranslationOnly,WriterOwned};
    int checkMapping(unsigned index,Phase phase=Phase::WriterOwned) const {
        DmaLease lease={};
        if(index>=3 || !io.ctx || !io.lease || !buffer(ring[index],epoch))return -1;
        const Mapped before=ring[index];
        if(io.lease(io.ctx,&before,&lease) || !buffer(ring[index],epoch) ||
           ring[index].iova!=before.iova || ring[index].generation!=before.generation)return -1;
        if(phase==Phase::TranslationOnly)return translationHeld(lease,epoch)?0:-1;
        return validLease(lease,epoch)?0:-1;
    }
    bool allMapped(Phase phase=Phase::WriterOwned) const {
        for(unsigned i=0;i<3;++i){
            if(checkMapping(i,phase))return false;
            for(unsigned j=0;j<i;j++)
                if(ring[i].iova<ring[j].iova+Alloc+2*Page && ring[j].iova<ring[i].iova+Alloc+2*Page)return false;
        }
        return true;
    }
    int stop(){
        live=false;
        while(acquired) {
            int r=io.release(io.ctx,order[acquired-1].op);
            if(r){stuck=true;return r;}
            if(order[acquired-1].op==InitVfeRdi)armed=0;
            --acquired;
        }
        stuck=false;return 0;
    }
    int fail(int r){int e=stop();return e?e:r;}
    int queue(unsigned i) {
        if(armed || stuck || acquired<=unsigned(InitVfeRdi) || i>=3 || !io.sync || !io.write || !allMapped())return -1;
        const Mapped target=ring[i];
        const auto stillOwned=[&](){return allMapped() && ring[i].iova==target.iova && epoch==target.generation;};
        if(io.sync(io.ctx,&target,false) || !stillOwned())return -1;
        edges={};
        // Even a failed doorbell may have posted. Do not recycle until
        // completion or positive confirmation of writer shutdown.
        armed=1u<<i;
        // Units of 256 bytes per VFE780 BUS, full IFE RDI0, client 23.
        // Register updates must run inside the same serialized owner as
        // translation and teardown. Stop at the first lost lease. If it
        // disappears after the final post, leave armed set until drain.
        const uint64_t addr=target.iova;
        if(io.write(io.ctx,0x2570,0) || !stillOwned() ||
           io.write(io.ctx,0x2508,Bytes>>8) || !stillOwned() ||
           io.write(io.ctx,0x2504,unsigned(addr>>8)) || !stillOwned())return -2;
        next=i;return 0;
    }
    int start(Io transport,const Resources &owner,const Path &p) {
        if(live || acquired || stuck || armed || !rails(owner) || !path(p) || !transport.ctx ||
           !transport.acquire || !transport.release || !transport.read ||
           !transport.get || !transport.lease || !transport.write || !transport.sync || !transport.mode.ctx ||
           !transport.mode.held || !transport.mode.read8 || !transport.mode.write8 || epoch==0xffffffffu)return -1;
        io=transport;++epoch;frames=0;last=0;program={};
        CciResult identity[2]={};
        for(auto step:order) {
            if(step.op==Stream && (armed!=1 || !allMapped()))return fail(-6);
            int r=io.acquire(io.ctx,step.op,&p,step.delayMs);
            if(r)return fail(r);
            ++acquired;
            if(step.op==InitCCI0M1) {
                for(unsigned i=0;i<2;++i) {
                    identity[i]=io.read(io.ctx,0,1,0x1a,0x16);
                    if(!id(identity[i]))return fail(-3);
                }
            }
            if(step.op==ProgramMode) {
                if(applyMode(transport.mode,owner,epoch,identity[0],identity[1],slot2Full,program) ||
                   !program.orientationRead || program.verified!=ModeCount)return fail(-11);
            }
            if(step.op==MapDma) {
                for(unsigned j=0;j<3;++j) {
                    ring[j]={};
                    if(io.get(io.ctx,&ring[j],j) || !buffer(ring[j],epoch))return fail(-4);
                    for(unsigned i=0;i<j;++i)
                        if(ring[j].iova<ring[i].iova+Alloc+2*Page && ring[i].iova<ring[j].iova+Alloc+2*Page)return fail(-5);
                }
                // At MapDma only translations exist. InitVfeRdi separately
                // acquires WM23 before queue() can touch memory or registers.
                if(!allMapped(Phase::TranslationOnly))return fail(-6);
            }
            if(step.op==InitVfeRdi && queue(0))return fail(-6);
        }
        live=true;return 0;
    }
    // Called on a serialized completion worker. Reject stale callbacks before touching leases.
    int interrupt(unsigned gen,unsigned index,unsigned seq,const Edge &e,
                  unsigned validBytes,bool pattern,Consumer consume) {
        if(!live || gen!=epoch)return -7;
        if(index>=3 || index!=next || armed!=(1u<<index) || pattern || !consume ||
           frames==0xffffffffu || seq!=frames+1)return fail(-8);
        int complete=edges.accept(e,ring[index],epoch,last);
        if(complete<0)return fail(-8);
        if(!complete)return 0;
        const Mapped target=ring[index];
        if(validBytes!=Bytes || checkMapping(index) || io.sync(io.ctx,&target,true) ||
           checkMapping(index) || ring[index].iova!=target.iova || epoch!=target.generation)return fail(-9);
        armed=0;
        Completed done={epoch,index,seq,validBytes,edges,program.orientation};
        if(!program.orientationRead || !ordered(done) || consume(io.ctx,&target,&done))
            return fail(-10);
        last=edges.dma;++frames;
        int r=queue((next+1)%3);
        return r?fail(r):0;
    }
};
// MIPI CSI-2 RAW10 packs the two least significant bits of four pixels into byte five.
inline bool unpack(const uint8_t *raw,size_t bytes,uint16_t *dst,size_t pixels) {
    if(!raw || !dst || !pixels || pixels%4 || pixels>Width || bytes<pixels/4*5)return false;
    for(size_t i=0;i<pixels;i+=4,raw+=5)
        for(unsigned j=0;j<4;++j)dst[i+j]=uint16_t((unsigned(raw[j])<<2)|((raw[4]>>(j*2))&3));
    return true;
}
}
