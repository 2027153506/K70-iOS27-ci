// SPDX-License-Identifier: BSD-2-Clause-Patent
// Finite, volatile copy-on-write layer for the 30 GiB *test seed*. Serialized
// by the block device's existing gate. There is no UFS access in this layer.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "K70ScratchBudget.h"
namespace K70Scratch {
constexpr uint64_t Page=4096, Size=30ull<<30, Pages=Size/Page;
constexpr unsigned Span=256;
static_assert(Pages%(Span*Span)==0,"directory shape");
struct Leaf {uint8_t *p[Span];};
struct Branch {Leaf *p[Span];};
struct Volume {
    Branch *dir[Pages/(Span*Span)]={};
    uint64_t count=0,metadata=0;
    // Materialize modified pages only. Limit wired memory, do not evict
    // or silently discard an acknowledged write under memory pressure.
    static constexpr uint64_t maxResident=K70_SCRATCH_HARD_BYTES;
    static_assert(maxResident-K70_SCRATCH_SOFT_BYTES>=(320ull<<20),"leave room for VFS shutdown");
    uint64_t used() const{return count*Page+metadata;}
    template<class T,class Ops> bool make(T *&p,Ops &ops) {
        if(p)return true;
        if(metadata+count*Page>maxResident-sizeof(T))return false;
        p=static_cast<T*>(ops.zero(sizeof(T)));
        if(!p)return false;
        metadata+=sizeof(T);return true;
    }
    template<class Seed,class Ops>
    uint64_t transfer(const Seed &seed,bool write,uint64_t offset,uint64_t length,Ops &ops,bool &oom) {
        static constexpr uint8_t blank[Page]={};
        oom=false;
        if(seed.bytes!=Size || !length || offset>=Size || length>Size-offset)return 0;
        uint64_t n=0;
        while(n<length){
            const uint64_t at=offset+n,page=at/Page,skip=at%Page;
            const uint64_t chunk=length-n<Page-skip?length-n:Page-skip;
            auto &top=dir[page/(Span*Span)];
            const unsigned k=(page/Span)%Span,i=page%Span;
            if(write && (!make(top,ops) || !make(top->p[k],ops))){oom=true;break;}
            auto *leaf=top?top->p[k]:nullptr;
            auto *dst=leaf?leaf->p[i]:nullptr;
            const uint8_t *source=dst?dst:seed.find(page);
            if(!source)source=blank;
            if(write && !dst){
                if(metadata+count*Page>maxResident-Page || !(dst=static_cast<uint8_t*>(ops.zero(Page)))) {
                    oom=true;break;
                }
                memcpy(dst,source,Page);leaf->p[i]=dst;++count;
            }
            uint64_t part=write?ops.read(n,dst+skip,chunk):ops.copy(n,source+skip,chunk);
            if(part>chunk)break;
            n+=part;
            if(part!=chunk)break;
        }
        return n;
    }
    template<class Ops> void destroy(Ops &ops) {
        for(auto &b:dir){
            if(!b)continue;
            for(auto *l:b->p)if(l){
                for(auto *p:l->p)if(p)ops.release(p,Page);
                ops.release(l,sizeof(Leaf));
            }
            ops.release(b,sizeof(Branch));b=nullptr;
        }
        count=metadata=0;
    }
};
}
