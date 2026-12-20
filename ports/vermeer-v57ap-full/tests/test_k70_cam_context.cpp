// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host test of the programming kit and exact camera callback contract.
#include "K70CameraContext.h"
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace K70Slot2::IFE;
using namespace K70Imx::Memory;
static ArmSmmu4KRange mappings[MaxRanges];
alignas(16384) static uint64_t pages[TableSize/8];
static uint8_t registers[2*128*4096];
static ContextWrites guard;
static unsigned broken,attempts;
static int r32(void*,size_t off,uint32_t *v){
    assert(off<sizeof registers && !(off&3));
    memcpy(v,registers+off,4);
    return 0;
}
static int r64(void*,size_t off,uint64_t *v){
    assert(off<sizeof registers && !(off&7));
    memcpy(v,registers+off,8);return 0;
}
static int w32(void*,size_t off,uint32_t v){
    assert(guard.accept(unsigned(off),v,4));
    if(off==BankOffset+0x58)v=0;
    if(off==BankOffset+0x10)v|=0x60; // variant with read-as-one bits
    if(off==BankOffset)v&=~0x1000u;
    memcpy(registers+off,&v,4);
    return ++attempts==broken;
}
static int w64(void*,size_t off,uint64_t v){
    assert(guard.accept(unsigned(off),v,8));
    memcpy(registers+off,&v,8);return ++attempts==broken;
}
int main(){
    constexpr uint64_t root=0x60000000;
    Ranges ranges={mappings,0,0,0};
    for(unsigned i=0;i<Buffers;i++)assert(ranges.add(i,0x100000000ull+base(i),MapBytes));
    Plan table={};
    assert(!table.build(ranges,root,pages));
    ArmSmmu4KContextConfig c={};
    c.lower=&table.cfg;c.lower_tables=&table.result;c.id0=0x48000080;c.id2=0x1511;c.asid=2;
    ArmSmmu4KContextImage image={};
    assert(!ArmSmmu4KEncodeContext(&c,&image));
    ArmSmmu4KIo io={nullptr,sizeof registers,r32,r64,w32,w64,[](void*){return 0;}};
    ArmSmmu4KAuditConfig audit={table.io,&table.region,nullptr};
    for(broken=0;broken<=18;broken++){
        attempts=0;guard={};
        memset(registers,0,sizeof registers);
        const unsigned ids[]={c.id0,0x60020060,c.id2};
        memcpy(registers+0x20,ids,sizeof ids);
        assert(guard.start(image,root));
        ArmSmmu4KProgramResult p={};
        auto rc=ArmSmmu4KProgramDisabledContext(&io,Bank,&c,32,&p);
        if(broken && broken<=13){
            assert(rc && p.disabled_verified && guard.rollback && guard.phase==Access::Stop && !guard.complete());
            continue;
        }
        assert(!rc && p.writes==13 && p.enabled && p.phase==5 && p.context_offset==BankOffset);
        for(int pass=0;pass<2;pass++){
            ArmSmmu4KAuditResult v={};
            assert(!ArmSmmu4KObserveAuditedContext(&io,Bank,&c,&audit,&v));
            assert(v.complete && v.lower.complete && v.lower.leaf_pages==Leaves && v.lower.descriptor_reads==8704);
        }
        assert(guard.stopping());
        rc=ArmSmmu4KDisableOwnedContext(&io,Bank,&c,32,&p);
        if(broken && broken<=16){assert(rc && p.must_retain_tables && !guard.complete());continue;}
        assert(!rc && p.writes==3 && p.phase==7 && p.tlb_synchronized && guard.remove());
        if(w64(nullptr,BankOffset+32,0) || w64(nullptr,BankOffset+40,0)){
            assert(broken>=17);continue;
        }
        assert(!broken && guard.complete());
    }
    puts("HOST ONLY: kit install, two 8704-slot walks, stop, TTBR removal and 18 post-write failures");
}
