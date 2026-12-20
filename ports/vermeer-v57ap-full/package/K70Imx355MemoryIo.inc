// SPDX-License-Identifier: BSD-2-Clause-Patent
// All allocation, cache maintenance and unwiring are done on a worker.
// No DMA or stream route is armed by prepare(). No bytes are exported.
namespace Mem=K70Imx::Memory;
static void cacheToPoc(void *ptr,size_t bytes){
    uint64_t ctr;
    __asm__ volatile("mrs %0, ctr_el0":"=r"(ctr));
    const uintptr_t line=uintptr_t(4)<<((ctr>>16)&15);
    const auto first=reinterpret_cast<uintptr_t>(ptr);
    for(uintptr_t p=first&~(line-1);p<first+bytes;p+=line)
        __asm__ volatile("dc civac, %0"::"r"(p):"memory");
    __asm__ volatile("dsb sy":::"memory");
}
static unsigned cpuPage,vaLow[4],paLow[4],seenLength[4],firstLength[4];
struct Wire {
    IOBufferMemoryDescriptor *mem;
    void *cpu;
    bool wired;
    int create(unsigned index){
        bool tables=!index;
        if(index>3)return -7;
        if(mem)return -1;
        const auto dir=static_cast<IOOptionBits>(kIODirectionInOut);
        if(tables)mem=IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,
            dir|static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous),Mem::TableSize,0xfffffc000ULL);
        else mem=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
            dir|static_cast<IOOptionBits>(kIOMemoryPageable),K70Imx::Alloc,Mem::LevelPage);
        if(!mem)return -2;
        if(mem->prepare()!=kIOReturnSuccess)return -3;
        wired=true;
        cpu=mem->getBytesNoCopy();
        const unsigned long long n=tables?Mem::TableSize:K70Imx::Alloc;
        vaLow[index]=unsigned(reinterpret_cast<uintptr_t>(cpu)&(K70Imx::Page-1));
        seenLength[index]=unsigned(mem->getLength());
        if(!cpu)return -4;
        if(vaLow[index]&(Mem::LevelPage-1))return -5;
        if(mem->getLength()!=n)return -6;
        // Clear storage to prevent stale data disclosure. Never count
        // these buffers or their initial contents as captured frames.
        bzero(cpu,n);cacheToPoc(cpu,n);
        return 0;
    }
    bool release(){
        if(!mem)return true;
        if(wired && mem->complete()!=kIOReturnSuccess)return false;
        wired=false;mem->release();mem=nullptr;cpu=nullptr;return true;
    }
};
struct MemLog {
    unsigned step,wired,freed,ranges,leaves,tables,reads,prepareUs,releaseUs,slot;
    int rc,close;
    bool built,audited,retained;
};
static MemLog memLog;
struct IFEPool {
    Wire table,frame[Mem::Buffers];
    Mem::Ranges ranges;
    Mem::Plan plan;
    bool retain;
    int prepare(MemLog &m){
        m.step=1;
        if(table.mem || ranges.entries || retain)return -1;
        ranges.entries=static_cast<ArmSmmu4KRange*>(IOMallocData(sizeof(ArmSmmu4KRange)*Mem::MaxRanges));
        if(!ranges.entries)return -2;
        m.step=2;
        cpuPage=unsigned(PAGE_SIZE);
        if(cpuPage!=Mem::LevelPage && cpuPage!=K70Imx::Page)return -8;
        int rc=table.create(0);
        if(table.wired)++m.wired;
        if(rc)return -10+rc;
        IOByteCount length=0;
        auto pa=table.mem->getPhysicalSegment(0,&length,kIOMemoryMapperNone);
        paLow[0]=unsigned(pa&(K70Imx::Page-1));firstLength[0]=unsigned(length);
        if(!pa || length<Mem::TableSize || (pa&(K70Imx::Page-1)))return -19;
        for(unsigned i=0;i<Mem::Buffers;i++){
            m.step=3;m.slot=i;
            rc=frame[i].create(i+1);
            if(frame[i].wired)++m.wired;
            if(rc)return -20+rc;
            m.step=4;
            for(uint64_t off=0;off<Mem::MapBytes;){
                length=0;
                const auto f=frame[i].mem->getPhysicalSegment(off,&length,kIOMemoryMapperNone);
                if(!off){paLow[i+1]=unsigned(f&(K70Imx::Page-1));firstLength[i+1]=unsigned(length);}
                if(!ranges.add(i,f,length))return -28;
                off+=length;
            }
        }
        m.step=5;m.ranges=ranges.count;
        rc=plan.build(ranges,pa,static_cast<uint64_t*>(table.cpu));
        if(rc)return -30+rc;
        m.built=true;m.tables=unsigned(plan.result.table_pages);m.leaves=unsigned(plan.result.leaf_pages);
        cacheToPoc(table.cpu,Mem::TableSize);
        m.step=6;
        ArmSmmu4KTableAuditResult checked={};
        m.audited=plan.audit(checked);m.reads=unsigned(checked.descriptor_reads);
        if(!m.audited)return -40;
        m.step=7;return 0;
    }
    int release(MemLog &m){
        m.retained=retain;
        if(retain)return -41;
        int rc=0;
        for(unsigned j=Mem::Buffers+1;j;j--){
            auto &w=j==1?table:frame[j-2];
            bool exists=w.wired;
            if(!w.release()){rc=-42;continue;}
            if(exists)++m.freed;
        }
        if(ranges.entries)IOFreeData(ranges.entries,sizeof(ArmSmmu4KRange)*Mem::MaxRanges);
        ranges={};plan={};
        if(rc)m.retained=true;
        return rc;
    }
};
static IFEPool pool;
#if !defined(K70_RX_BIND)
static void memoryTest(){
    auto &m=memLog;
    m.rc=-50;
    if(!isolated() || clocks.rc || clocks.close || !clocks.closed || observed.pick ||
       observed.choice.routed || observed.denied || !observed.sampled || !observed.equal ||
       !observed.before.idle() || ((observed.choice.id2>>4)&15)!=1)return;
    uint64_t t=timeUs();
    m.rc=pool.prepare(m);
    uint64_t u=timeUs();m.prepareUs=unsigned(u-t);
    m.close=pool.release(m);m.releaseUs=unsigned(timeUs()-u);
}
#endif
static void showMemory(){
    auto &m=memLog;
    printf("[k70-imx-memory] step=%u rc=%d close=%d wired=%u freed=%u retain=%u slot=%u ranges=%u tables=%u leaves=%u reads=%u built=%u audit=%u us=%u,%u frames=0\n",
        m.step,m.rc,m.close,m.wired,m.freed,m.retained,m.slot,m.ranges,m.tables,m.leaves,
        m.reads,m.built,m.audited,m.prepareUs,m.releaseUs);
    printf("[k70-imx-pages] cpu=%u guard=16384 translation=4096 va_mod=%u,%u,%u,%u pa_mod=%u,%u,%u,%u lengths=%u,%u,%u,%u segment=%u,%u,%u,%u\n",
        cpuPage,vaLow[0],vaLow[1],vaLow[2],vaLow[3],paLow[0],paLow[1],paLow[2],paLow[3],
        seenLength[0],seenLength[1],seenLength[2],seenLength[3],firstLength[0],firstLength[1],firstLength[2],firstLength[3]);
}
