// SPDX-License-Identifier: BSD-2-Clause-Patent
// Construct RDI descriptors only while the same audited SMMU bank is held.
// An address is never authority to submit: WM23 has a separate owner.
#pragma once
#include "K70Imx355Memory.h"
namespace K70Imx {
namespace Memory {
struct Binding {
    Mapped slots[Buffers];
    unsigned generation,segments,mask,checks,revoked;
    const ArmSmmu4KRange *checked;
    bool valid;
    // Every page in the audited active mapping must be accounted for by a
    // wired segment, in order. The end padding is deliberately inaccessible.
    // Complete all IOKit segment queries before taking the SMMU lock.
    template<class Source> bool verifyWires(Source &src,const Ranges &r,unsigned gen){
        if(valid || generation || revoked || !gen || !r.ready() || r.count>MaxRanges || !src.wired(gen))return false;
        unsigned pos=0;
        for(unsigned i=0;i<Buffers;i++){
            uint64_t used=0;
            while(used<MapBytes){
                if(pos>=r.count)return false;
                const auto &part=r.entries[pos++];
                uint64_t len=0;
                const auto pa=src.physical(i,used,len);
                if(!pa || !len || len>Alloc-used || ((pa|len)&(LevelPage-1)) ||
                   pa>=(1ULL<<36) || len>(1ULL<<36)-pa || part.iova!=base(i)+used ||
                   part.physical!=pa || part.bytes!=(len<MapBytes-used?len:MapBytes-used) ||
                   part.permissions!=(ArmSmmu4KRead|ArmSmmu4KWrite) ||
                   part.writeback!=1 || part.shareability!=3)return false;
                used+=part.bytes;
            }
            if(used!=MapBytes || !src.wired(gen))return false;
        }
        if(pos!=r.count || !src.wired(gen))return false;
        checked=r.entries;generation=gen;segments=pos;return true;
    }
    template<class Source> bool collect(Source &src,const Ranges &r,unsigned gen){
        if(valid || revoked || !gen || generation!=gen || !r.ready() || r.entries!=checked ||
           r.count!=segments || !src.held(gen) || !src.audit(gen) || !src.held(gen))return false;
        for(unsigned i=0;i<Buffers;i++)slots[i]={base(i),Alloc,gen,true,true};
        valid=true;return true;
    }
    template<class Source> bool read(Source &src,unsigned gen,unsigned i,Mapped &out,DmaLease &result){
        out={};result={};
        if(!valid || !gen || gen!=generation || i>=Buffers || !buffer(slots[i],gen) ||
           slots[i].iova!=base(i) || !src.held(gen))return false;
        const bool owned=src.ownsWriter(gen);
        if(!src.held(gen))return false;
        out=slots[i];
        result={gen,0x800,0x20,true,true,owned,true};
        mask|=1u<<i;++checks;
        return true;
    }
    // Both off-line and clocked, the parked WM must have no DMA lease.
    template<class Source> bool inspectParked(Source &src,unsigned gen,unsigned &denied){
        if(denied || !src.held(gen))return false;
        for(unsigned i=0;i<Buffers;i++){
            Mapped m={};
            DmaLease grant={};
            if(!read(src,gen,i,m,grant) || !buffer(m,gen) || m.iova!=base(i) ||
               grant.generation!=gen || !grant.translated || !grant.expanded ||
               !grant.guardPagesInvalid || grant.exclusiveWm || validLease(grant,gen))return false;
            ++denied;
        }
        return denied==Buffers && src.held(gen);
    }
    void revoke(){
        valid=false;
        for(auto &m:slots)m={};
        checked=nullptr;revoked=1;
    }
};
}
}
