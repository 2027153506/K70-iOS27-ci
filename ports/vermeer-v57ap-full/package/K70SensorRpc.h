// SPDX-License-Identifier: BSD-2-Clause-Patent
// SM8550 FastRPC, little endian. One input, no handles. The DSP never sees a host pointer.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
namespace K70Rpc {
struct Msg {uint32_t pid,tid;uint64_t ctx;uint32_t handle,sc;uint64_t addr,size;};
struct Rsp {uint64_t ctx;int32_t ret;uint32_t flags,earlyUs,version;};
static_assert(sizeof(Msg)==40 && offsetof(Msg,sc)==20 && offsetof(Msg,addr)==24,"smq_msg");
static_assert(sizeof(Rsp)==24 && offsetof(Rsp,earlyUs)==16 && offsetof(Rsp,version)==20,"smq_invoke_rspv2");
constexpr unsigned offset=(16+8+16+16*8+64*4+12*8+4+127)&~127u;
static_assert(offset==640,"single input metadata");
inline bool encode(Msg &m,volatile uint64_t *page,size_t bytes,uint64_t addr,
                   uint32_t epoch,uint32_t tgid,uint32_t tid) {
    if (!epoch || !page || bytes!=4096 || (addr&4095) || !(uint32_t)addr || !tgid || !tid) return false;
    uint64_t ctx=((uint64_t)epoch<<16)|(1u<<6)|2u;
    m={0,tid,ctx,1,0x00010000,addr,bytes};
    for (unsigned i=0;i<bytes/8;i++) page[i]=0;
    page[0]=addr+offset; page[1]=4; page[2]=1; // num=1, pgidx=0
    page[3]=addr;page[4]=bytes;page[offset/8]=tgid;
    return true;
}
inline bool decode(Rsp &r,const void *data,unsigned n) {
    if (!data || (n!=sizeof(Rsp) && n!=16)) return false;
    r={};memcpy(&r,data,n);
    if (n==16) {r.flags=0;r.version=1;return true;} // legacy aligned smq_invoke_rsp
    return r.version==2 && r.flags<=3;
}
enum Stage:unsigned {Idle,Pending,Final,Cancelled,TimedOut};
struct Slot {
    uint32_t epoch;
    uint64_t ctx;
    unsigned stage,hints,flags,len;
    int32_t result;
    void arm(uint32_t gen,uint64_t id) {
        epoch=gen;ctx=id;hints=0;flags=0;len=0;result=0;
        __atomic_store_n(&stage,Pending,__ATOMIC_RELEASE);
    }
    unsigned state()const{return __atomic_load_n(&stage,__ATOMIC_ACQUIRE);}
    bool complete(unsigned to) {
        unsigned expected=Pending;
        return __atomic_compare_exchange_n(&stage,&expected,to,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
    }
    bool receive(const Rsp &r,unsigned n,uint32_t gen) {
        if(state()!=Pending || epoch!=gen || ctx!=r.ctx) return false;
        if (r.flags==1 || r.flags==2) {__atomic_fetch_add(&hints,1u,__ATOMIC_RELAXED);return false;}
        if (r.flags!=0 && r.flags!=3) return false;
        result=r.ret;flags=r.flags;len=n;
        return complete(Final);
    }
};
}
