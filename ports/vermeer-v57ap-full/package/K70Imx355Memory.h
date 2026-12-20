// SPDX-License-Identifier: BSD-2-Clause-Patent
// IFE camera domain only. The table is inactive until separately audited,
// leased and programmed. No pixel content is produced by this allocator.
#pragma once
#include "K70Imx355Rdi.h"
#include "ArmSmmu4KAudit.h"
namespace K70Imx {
namespace Memory {
constexpr unsigned Buffers=3,LevelPage=4096,TablePages=20,TableSize=LevelPage*TablePages;
constexpr unsigned MapBytes=(Bytes+LevelPage-1)&~(LevelPage-1);
constexpr unsigned Leaves=MapBytes/LevelPage*Buffers,MaxRanges=Leaves;
constexpr uint64_t base(unsigned slot){return 0x10000000ULL+slot*0x1000000ULL;}
static_assert(Alloc==10141696 && MapBytes==10133504 && Leaves==7422,"3280x2464 RAW10");
static_assert(base(0)>=First+Page && base(2)+Alloc+Page<=Limit && base(1)-base(0)>Alloc+2*Page,"guard gaps");
struct Ranges {
    ArmSmmu4KRange *entries;
    unsigned count,used,total;
    bool add(unsigned slot,uint64_t pa,uint64_t len){
        if(!entries || !pa || slot>=Buffers || slot!=total || count>=MaxRanges ||
           used>=MapBytes || !len || len>Alloc-used || ((pa|len)&(LevelPage-1)) ||
           pa>=(1ULL<<36) || len>(1ULL<<36)-pa)return false;
        for(unsigned i=0;i<count;i++){
            const auto &p=entries[i];
            if(pa<p.physical+p.bytes && p.physical<pa+len)return false;
        }
        const uint64_t map=len>MapBytes-used?MapBytes-used:len;
        // No executable device pages. Normal inner-shareable WB. Cache
        // transitions are explicit, even on a DMA-coherent DT declaration.
        entries[count++]={base(slot)+used,pa,map,ArmSmmu4KRead|ArmSmmu4KWrite,1,3};
        used+=unsigned(map);
        if(used==MapBytes){used=0;++total;}
        return true;
    }
    bool ready()const{return entries && count>=Buffers && total==Buffers && used==0;}
};
struct Plan {
    ArmSmmu4KConfig cfg;
    ArmSmmu4KResult result;
    ArmSmmu4KAuditRegion region;
    ArmSmmu4KTableIo io;
    uint64_t *table;
    uint8_t visited[TablePages];
    static int descriptor(void *v,uint64_t pa,uint64_t *out){
        auto &p=*static_cast<Plan*>(v);
        if(!out || (pa&7) || !p.table || pa<p.cfg.table_physical || pa-p.cfg.table_physical>=TableSize)return -1;
        *out=static_cast<volatile uint64_t*>(p.table)[(pa-p.cfg.table_physical)/8];
        return 0;
    }
    int build(Ranges &r,uint64_t pa,uint64_t *mem){
        if(!r.ready() || table || !pa || !mem || (pa&(Page-1)) ||
           pa>(1ULL<<36)-TableSize || (reinterpret_cast<uintptr_t>(mem)&7))return -1;
        cfg={36,36,pa,Leaves};table=mem;
        region={r.entries,r.count,TablePages,TablePages*512,visited,TablePages};
        io={this,descriptor};
        if(ArmSmmu4KBuild(&cfg,r.entries,r.count,table,TablePages,&result)!=ArmSmmu4KSuccess)return -2;
        return (result.root_physical==pa && result.start_level==1 && result.leaf_pages==Leaves &&
                result.table_pages==17 && !result.upper_region)?0:-3;
    }
    bool audit(ArmSmmu4KTableAuditResult &a){
        if(!table || !result.root_physical)return false;
        return ArmSmmu4KAuditTables(&io,&cfg,&result,&region,cfg.table_physical,&a)==ArmSmmu4KSuccess &&
            a.complete && a.table_pages==17 && a.leaf_pages==Leaves && a.descriptor_reads==17*512;
    }
};
}
}
