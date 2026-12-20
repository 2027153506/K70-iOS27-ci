// SPDX-License-Identifier: BSD-3-Clause
// The K70 driver sees a logical read-only image, never a controller or physical
// partition. The transport is a process-local file set opened by the caller.
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "verified_root.h"
#include "RootTransportLayout.h"
using IOReturn = int;
enum {kIOReturnSuccess=0,kIOReturnBadArgument=1,kIOReturnIOError=2,kCorruptData=3};
#include "RootWindowRead.h"

extern "C" int k70Read(uint64_t, uint32_t, void*);
extern "C" int k70Hash(const void*, size_t, uint8_t*);
extern "C" int k70RSA(const uint8_t*, const uint8_t*, const uint8_t*);
static const vr_crypto crypto={k70Hash,k70RSA};

struct Reader {
    vr_view view;
    uint64_t base;
    uint8_t *envelope;
    uint8_t bounce[kDataMax];
    uint8_t *result;
    uint64_t capacity;
    unsigned locked;
    int fault;
    uint64_t verified, reads;
    // One caller per session. Guard misuse is a hard failure.
    void lock(){ if(locked) abort(); locked=1; }
    void unlock(){ if(!locked) abort(); locked=0; }
    int read(uint64_t lba,uint32_t count,uint8_t *dst){
        if(!locked || !count || count>kDataMax/4096 || lba<base/4096 ||
           lba-base/4096>=view.block_count || count>view.block_count-(lba-base/4096))
            return kIOReturnBadArgument;
        ++reads;
        if(fault==2 || !k70Read(lba*4096,count*4096,dst)) return kIOReturnIOError;
        if(fault==1) dst[count*4096-1]^=1; // Negative case changes the private bounce copy only.
        return kIOReturnSuccess;
    }
    int verify(uint64_t index,const uint8_t *data,size_t n){
        if(!locked || vr_verify_block(&view,index,data,n,&crypto)!=VR_OK) return kCorruptData;
        ++verified;
        return kIOReturnSuccess;
    }
    uint64_t copy(uint64_t at,const uint8_t *data,uint64_t count){
        if(!locked || at>capacity || count>capacity-at) return 0;
        memcpy(result+at,data,count);
        return count;
    }
};

extern "C" void k70Close(Reader *r){
    if(!r) return;
    free(r->envelope);
    free(r);
}
extern "C" Reader *k70Open(uint64_t base,uint64_t bytes,uint64_t table,
                            const uint8_t *header,const uint8_t *key,int fault){
    constexpr uint64_t total=16633561088ULL;
    if(!header || !key || !ufsWindowGeometry(base,bytes) || bytes%4096 ||
       base>=total || bytes>total-base || table<base+bytes || table>=total ||
       bytes/4096*32>total-table) return nullptr;
    auto *r=static_cast<Reader*>(calloc(1,sizeof(Reader)));
    if(!r) return nullptr;
    r->base=base;
    const size_t prefix=VR_HEADER_BYTES+VR_SIGNATURE_BYTES;
    const size_t tablesz=bytes/4096*32;
    r->envelope=static_cast<uint8_t*>(malloc(prefix+tablesz));
    if(!r->envelope || !k70Read(table,static_cast<uint32_t>(tablesz),r->envelope+prefix)){
        k70Close(r);
        return nullptr;
    }
    memcpy(r->envelope,header,prefix);
    if(fault==1) r->envelope[prefix-1]^=1;
    if(fault==2) r->envelope[prefix+tablesz-1]^=1;
    if(vr_open(r->envelope,prefix+tablesz,key,1,&crypto,&r->view)!=VR_OK ||
       r->view.image_bytes!=bytes || r->view.block_count!=bytes/4096){
        k70Close(r);
        return nullptr;
    }
    return r;
}
extern "C" int k70Sectors(Reader *r,uint64_t sector,uint64_t count,uint8_t *out,
                           uint64_t capacity,int fault,uint64_t *stats){
    if(!r || !out || !stats || r->locked || count>capacity/512) return -1;
    r->fault=fault;
    r->capacity=capacity;
    r->result=out;
    const auto before=r->verified;
    const auto io=r->reads;
    const UfsWindowResult result=ufsReadWindow(*r,r->base,r->view.image_bytes,sector,count,r->bounce);
    stats[0]=result.done;
    stats[1]=r->verified-before;
    stats[2]=r->reads-io;
    r->result=nullptr;
    r->fault=0;
    r->capacity=0;
    if(r->locked) abort();
    return result.status;
}
