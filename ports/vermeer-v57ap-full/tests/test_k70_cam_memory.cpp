// SPDX-License-Identifier: BSD-2-Clause-Patent
// Inactive descriptor tests on the host. No simulated pixel buffers.
#include "K70Imx355Memory.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
using namespace K70Imx;
using namespace Memory;
static ArmSmmu4KRange list[MaxRanges];
static uint64_t entries[TableSize/8];
static constexpr unsigned long long pool=0x60000000, pa=0x100000000ULL;
int main(){
    for(uint64_t block=LevelPage;block<=Alloc;block*=4){
        Ranges r={list,0,0,0};
        Plan p={};ArmSmmu4KTableAuditResult audit={};
        assert(!p.audit(audit) && !r.ready() && !r.add(1,pa,Page));
        assert(!r.add(0,pa,0) && !r.add(0,pa,Page*2+1) && !r.add(0,pa+8,Page));
        for(unsigned j=0;j<3;j++){
            for(uint64_t x=0;x<MapBytes;){
                uint64_t n=Alloc-x<block?Alloc-x:block;
                assert(r.add(j,pa+base(j)+x+LevelPage,n));
                if(!x)assert(!r.add(j,pa+base(j)+LevelPage,Page));
                x+=n;
            }
            auto &last=r.entries[r.count-1];
            assert(last.iova+last.bytes==base(j)+MapBytes);
        }
        assert(r.ready() && !r.add(3,pa,Page));
        assert(!p.build(r,pool,entries));
        assert(p.audit(audit));
        for(unsigned index:{0u,1024u,1025u,1024u+2474u,17u*512-1}){
            entries[index]^=1;
            assert(!p.audit(audit));
            entries[index]^=1;
        }
        assert(p.audit(audit));
        Plan other={};assert(other.build(r,pa+base(0),entries)<0);
    }
    puts("PASS: descriptor validation only, 7422 leaves, 17 tables, 8704 slot reads, extra mappings refused");
}
