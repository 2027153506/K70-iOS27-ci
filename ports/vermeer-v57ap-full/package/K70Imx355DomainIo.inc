// SPDX-License-Identifier: BSD-2-Clause-Patent
// Timed test of the platform's translated camera domain. All context
// changes require idle hardware. The optional receiver callback may run
// between route and unroute, with a separate check at each boundary.
static IFE::Stats mapping;
#if K70_BANK_SURVEY>=3
static unsigned parkWrites;
#endif
#if K70_BANK_SURVEY>=4
static IFE::Reservation bankHold;
#endif
#if K70_BANK_SURVEY>=5
static IFE::Attribute localAttr;
#endif
#if K70_BANK_SURVEY>=6
static IFE::ContextWrites cameraOps;
static unsigned installPolls,stopPolls,rootPolls;
#endif
#if K70_BANK_SURVEY==7
#if defined(K70_RX_BIND)
static IFE::PoweredStreamWrites streamOps;
#else
static IFE::StreamWrites streamOps;
#endif
#if defined(K70_BUFFER_PROOF)
// Pool ownership is serialized by the camera worker. Establish that
// each IOVA still describes the physical backing before taking the
// global SMMU lock. A separate dry profile may clock a disabled VFE
// after setup. No optical source or DMA producer may be enabled here.
static Mem::Binding binding;
static unsigned poolEpoch,blockedWriters,staleRejected,wireChecks;
#if defined(K70_DRY_JOIN)
static unsigned dryDenied,dryAudits,dryClosed;
#endif
struct Backing {
    bool wired(unsigned epoch){
        if(!epoch || epoch!=poolEpoch || !pool.table.mem || !pool.table.cpu || !pool.table.wired ||
           !memLog.built || !memLog.audited || memLog.freed || memLog.step!=7 ||
           pool.plan.table!=pool.table.cpu || pool.plan.region.ranges!=pool.ranges.entries ||
           pool.plan.region.range_count!=pool.ranges.count)return false;
        for(const auto &f:pool.frame)if(!f.mem || !f.cpu || !f.wired)return false;
        return true;
    }
    uint64_t physical(unsigned slot,uint64_t off,uint64_t &len){
        len=0;
        if(slot>=Mem::Buffers || off>=Mem::MapBytes || !pool.frame[slot].wired || !pool.frame[slot].mem)return 0;
        IOByteCount bytes=0;
        auto pa=pool.frame[slot].mem->getPhysicalSegment(off,&bytes,kIOMemoryMapperNone);
        ++wireChecks;len=bytes;return pa;
    }
};
#endif
#endif
static unsigned faults;
#if defined(K70_RX_BIND)
struct Translation;
struct BoundAction {
    void *cookie;
    bool (*locked)(void *);
    int (*visit)(void *,Translation &);
};
static Bound::Record boundReport;
#endif
static void mappingFault(void*){
    __atomic_add_fetch(&faults,1u,__ATOMIC_RELEASE);
    armcpu_spi_mask(IFE::Intid,true);
}
struct Translation {
    ClockIo &clock;
    IFE::Stats &s;
    Map &mm;
#if defined(K70_RX_BIND)
    BoundAction work;
#endif
#if defined(K70_DRY_JOIN)
    ClockSet<ClockIo> &clocks;
    Map &front,&decoder;
#endif
    sm8550_apps_smmu_domain d={};
    sm8550_apps_smmu_io bus={};
    ArmSmmu4KIo kit={};
    ArmSmmu4KContextConfig ctx={};
    ArmSmmu4KAuditConfig audit={};
    unsigned offset=0;
    unsigned saved[7]={};
    uint64_t roots[2]={};
    bool irq=false,claimed=false,configured=false,mayRoute=false,ready=false;
#if K70_BANK_SURVEY>=5
    unsigned commands=2;
    void setLocalAttribute(unsigned value){
        if((value!=3 && value!=IFE::Actlr) || d.asid!=IFE::Asid || !bankHold.held ||
           offset!=IFE::BankOffset || commands!=2){++observed.denied;return;}
        __atomic_store_n(&k70_ife_last_op,0x50000000u|(offset+4),__ATOMIC_RELEASE);
        wr32(mm.va,offset+4,value);__asm__ volatile("dsb sy":::"memory");
    }
    bool syncLocal(unsigned &reads){
        if(!bankHold.held || d.asid!=IFE::Asid || offset!=IFE::BankOffset || commands!=2 ||
           d.routed || mayRoute || read(IFE::TypeReg)!=IFE::Stage1 ||
           read(IFE::FormatReg)!=IFE::Wide || read(offset))return false;
        ArmSmmu4KProgramResult result={};
        commands=0;
        const auto rc=ArmSmmu4KSyncContextTlb(&kit,offset,IFE::Asid,0,IFE::Budget,&result);
        reads=result.poll_reads;
        return rc==ArmSmmu4KSuccess && result.tlb_synchronized && result.phase==9 &&
            commands==2 && !observed.denied;
    }
#endif
    unsigned reg(unsigned i)const{
        if(i<2)return 0x1000+4*d.bank+0x800*i;
        constexpr unsigned fields[]={4,0x10,0x30,0x38,0x3c};
        return offset+fields[i-2];
    }
    unsigned read(unsigned off)const{return rd32(mm.va,off);}
#if K70_BANK_SURVEY>=3
    void disableUnassigned(){
        __atomic_store_n(&k70_ife_last_op,0x30000000u|IFE::BankOffset,__ATOMIC_RELEASE);
        wr32(mm.va,IFE::BankOffset,0);
        __asm__ volatile("dsb sy":::"memory");
        __atomic_store_n(&k70_ife_last_op,0x31000000u|IFE::BankOffset,__ATOMIC_RELEASE);
    }
#endif
#if K70_BANK_SURVEY>=4
    bool isolatedBank(){
        if(!irq || s.attach || !s.pristine || !IFE::observedBank(s) || offset!=IFE::BankOffset ||
           !IFE::candidate(d) || d.bank!=s.bank || d.asid!=s.asid ||
           (read(0)&0x401)!=0x400 || observed.denied || d.routed || mayRoute || ready ||
           claimed || configured || pool.retain)return false;
        for(unsigned j=0;j<2;j++){
            const unsigned slot=s.slot[j]*4;
            uint64_t v=0;
            if(s.slot[j]!=d.slots[j] || read(0x800+slot) || read(0xc00+slot)!=0x20000 ||
               r64(this,offset+0x20+8*j,&v) || v)return false;
        }
        return true;
    }
    void setFormat(){
        __atomic_store_n(&k70_ife_last_op,0x40000000u|IFE::FormatReg,__ATOMIC_RELEASE);
        wr32(mm.va,IFE::FormatReg,IFE::Wide);__asm__ volatile("dsb sy":::"memory");
    }
    void setType(){
        __atomic_store_n(&k70_ife_last_op,0x41000000u|IFE::TypeReg,__ATOMIC_RELEASE);
        wr32(mm.va,IFE::TypeReg,IFE::Stage1);__asm__ volatile("dsb sy":::"memory");
    }
#endif
    void write(unsigned off,unsigned v){
#if K70_BANK_SURVEY==7
        if(!streamOps.allowed(*this,off,v,d.routed)){++observed.denied;return;}
        __atomic_store_n(&k70_ife_last_op,0x70000000u|off,__ATOMIC_RELEASE);
        wr32(mm.va,off,v);__asm__ volatile("dsb sy":::"memory");
#else
        (void)off;(void)v;++observed.denied;
#endif
    }
    static int barrier(void*){__asm__ volatile("dsb sy":::"memory");return 0;}
    static unsigned rd(void *p,unsigned o){return static_cast<Translation*>(p)->read(o);}
    static void wr(void *p,unsigned o,unsigned v){static_cast<Translation*>(p)->write(o,v);}
    static int r32(void *p,size_t o,uint32_t *x){
        if(!x || (o&3) || o>SM8550_APPS_SMMU_SIZE-4)return 1;
        *x=rd(p,unsigned(o));return 0;
    }
    static int r64(void *p,size_t o,uint64_t *x){
        if(!x || (o&7) || o>SM8550_APPS_SMMU_SIZE-8)return 1;
        *x=*reinterpret_cast<volatile uint64_t*>(static_cast<Translation*>(p)->mm.va+o);
        return barrier(p);
    }
    static int w32(void *p,size_t o,uint32_t x){
        if((o&3) || o>SM8550_APPS_SMMU_SIZE-4)return 1;
#if K70_BANK_SURVEY>=5
        auto &io=*static_cast<Translation*>(p);
#if K70_BANK_SURVEY>=6
        if(io.claimed){
            if((o==IFE::BankOffset+0x58 && !io.noFault()) ||
               (o==IFE::BankOffset && x && (!io.noFault() || !io.off() || observed.denied)) ||
               !cameraOps.accept(unsigned(o),x,4)){++observed.denied;return 1;}
            __atomic_store_n(&k70_ife_last_op,0x60000000u|unsigned(o),__ATOMIC_RELEASE);
            wr32(io.mm.va,unsigned(o),x);return barrier(p);
        }
#endif
        if(!IFE::localCommand(io.commands,unsigned(o),x)){++observed.denied;return 1;}
        ++io.commands;
        __atomic_store_n(&k70_ife_last_op,0x51000000u|unsigned(o),__ATOMIC_RELEASE);
        wr32(io.mm.va,unsigned(o),x);return barrier(p);
#else
        wr(p,unsigned(o),x);return 0;
#endif
    }
    static int w64(void *p,size_t o,uint64_t x){
#if K70_BANK_SURVEY>=6
        if((o&7) || o>SM8550_APPS_SMMU_SIZE-8 || !static_cast<Translation*>(p)->claimed ||
           !cameraOps.accept(unsigned(o),x,8)){++observed.denied;return 1;}
        __atomic_store_n(&k70_ife_last_op,0x61000000u|unsigned(o),__ATOMIC_RELEASE);
        *reinterpret_cast<volatile uint64_t*>(static_cast<Translation*>(p)->mm.va+o)=x;
        return barrier(p);
#else
        (void)p;(void)o;(void)x;++observed.denied;return 1;
#endif
    }
    bool noFault(){
        s.fsr|=read(offset+0x58)&IFE::Faults;
        s.irq=__atomic_load_n(&faults,__ATOMIC_ACQUIRE);
        return !s.irq && !s.fsr;
    }
    bool off(){
        IFE::Quiet q={};
        bool ok=q.sample(clock);
        for(unsigned j=0;j<5;j++)s.peers[j]=q.state[j];
        return ok;
    }
    bool routes(){
        if(!d.routed || d.count!=2 || (read(0)&0x401)!=0x400)return false;
        for(unsigned j=0;j<2;j++){
            const auto v=4*s.slot[j];
            if(read(0x800+v)!=(0x80000000u|Front::sids[j]) || read(0xc00+v)!=d.bank)return false;
        }
        return read(offset+4)==IFE::Actlr && noFault();
    }
    bool walk(){
        ArmSmmu4KAuditResult a={};
        s.audit=ArmSmmu4KObserveAuditedContext(&kit,d.bank,&ctx,&audit,&a);
        s.lower=unsigned(a.lower.descriptor_reads);
        if(s.audit || !a.complete || !a.lower.complete || a.lower.leaf_pages!=Mem::Leaves ||
           a.lower.table_pages!=17 || s.lower!=8704 || !noFault())return false;
        ++s.walks;return true;
    }
#if K70_BANK_SURVEY>=6
    bool streamsDetached(){
        if(d.routed || mayRoute || d.count!=2 || (read(0)&0x401)!=0x400)return false;
        for(unsigned j=0;j<2;j++){
            unsigned slot=s.slot[j]*4;
            if(s.slot[j]!=d.slots[j] || read(0x800+slot) || read(0xc00+slot)!=0x20000)return false;
        }
        return true;
    }
#if K70_BANK_SURVEY==7
    bool holdsDomain(){
        return mayRoute && ready && claimed && configured && pool.retain &&
            cameraOps.phase==IFE::Access::Install && cameraOps.count==13 && d.bank==IFE::Bank &&
            streamOps.assigned(d) && s.slot[0]==d.slots[0] && s.slot[1]==d.slots[1] &&
            read(IFE::TypeReg)==IFE::Stage1 && read(IFE::FormatReg)==IFE::Wide &&
            (read(offset)&1) && read(offset+4)==IFE::Actlr && (read(0)&0x401)==0x400;
    }
#if defined(K70_BUFFER_PROOF)
    struct MappedOwner {
        Translation &t;
        bool held(unsigned gen){
            return Backing{}.wired(gen) && t.d.routed && t.holdsDomain() && t.off() &&
                   !observed.denied && t.routes();
        }
        bool audit(unsigned gen){return held(gen) && t.walk() && held(gen);}
        bool ownsWriter(unsigned) const {return false;} // no VFE writer lease
    };
    bool checkBindings(){
        MappedOwner owner{*this};
        return binding.collect(owner,pool.ranges,poolEpoch) &&
               binding.inspectParked(owner,poolEpoch,blockedWriters);
    }
#endif
    int bindAndDrop(){
        if(!streamsDetached() || !off() || !noFault() || !IFE::candidate(d) ||
           !streamOps.assigned(d) || observed.denied)return -62;
        mayRoute=true;
        s.route=sm8550_apps_smmu_route(&bus,&d);
        s.translated=!s.route && routes();
        int status=s.translated && off() && walk() && routes() ? 0 : -63;
        if(!status){
            IODelay(25);
            if(!off() || !routes() || !walk())status=-64;
        }
#if defined(K70_BUFFER_PROOF)
        if(!status && !checkBindings())status=-66;
#if defined(K70_RX_BIND)
        if(!status){
            if(!work.cookie || !work.locked || !work.visit || !work.locked(work.cookie))status=-80;
            else status=work.visit(work.cookie,*this);
            if(!work.cookie || !work.locked || !work.locked(work.cookie) ||
               boundReport.abandon || !off() || !holdsDomain() || !routes()){
                boundReport.abandon=1;
                // The shared lock or a route was lost. Do not touch any
                // other client's stream or allow backing pages to be freed.
                binding.revoke();
                return -84;
            }
        }
#endif
#if defined(K70_DRY_JOIN)
        if(!status){
            DryWindow dry={*this,front,decoder};
            if(!off() || !dry.current())status=-68;
            else{
                islandTest(clock.w,clock,clocks,dry);
                // Require power down before any route or context change.
                if(!off() || !dry.current() || !walk() || !dry.current() || !off())status=-69;
                else if(islandLog.rc || islandLog.close || !islandLog.off || !islandLog.sampled ||
                        dryAudits!=1 || dryDenied!=Mem::Buffers || binding.checks!=2*Mem::Buffers)status=-70;
                else dryClosed=1;
            }
        }
#endif
        binding.revoke();
        MappedOwner retired{*this};
        for(unsigned i=0;i<Mem::Buffers;i++){
            K70Imx::Mapped m={};
            K70Imx::DmaLease grant={};
            if(binding.read(retired,poolEpoch,i,m,grant) || m.mapped || grant.translated)status=-67;
            else ++staleRejected;
        }
#endif
        if(d.routed && off())sm8550_apps_smmu_unroute(&bus,&d);
        mayRoute=false;
        s.faulting=streamsDetached();
        if(!s.faulting || !streamOps.complete() || observed.denied)return -65;
        return status;
    }
#endif
    int holdOnly(){
        if(!walk() || !off() || !streamsDetached())return -53;
#if K70_BANK_SURVEY==7
        int rc=bindAndDrop();
        if(rc)return rc;
#endif
        IODelay(25);
        return walk() && off() && streamsDetached()?0:-54;
    }
    int retireContext(){
        // Leave unknown tables wired on every ambiguous exit. If a
        // fault occurred, never hide it by clearing FSR or restoring an
        // arbitrary prior context. Both S2CRs must still fault.
        if(!ready || !off() || !streamsDetached() || !cameraOps.stopping())return -55;
        ArmSmmu4KProgramResult q={};
        s.stop=ArmSmmu4KDisableOwnedContext(&kit,d.bank,&ctx,IFE::Budget,&q);
        stopPolls=q.poll_reads;
        s.tlb=!s.stop && q.disabled_verified && q.tlb_synchronized && !q.must_retain_tables;
        if(!s.tlb || q.phase!=7 || q.writes!=3 || read(offset) || !noFault() ||
           !off() || !streamsDetached() || !cameraOps.remove())return -56;
        ready=false;
        // Drop the two TTBR references while inactive, leaving the
        // reviewed stage-1 format in place. Never switch to stage 2.
        for(unsigned j=0;j<2;j++){
            uint64_t v=0;
            const unsigned address=offset+0x20+8*j;
            const auto own=j?cameraOps.image.ttbr1:cameraOps.image.ttbr0;
            if(r64(this,address,&v) || v!=own || read(offset) || w64(this,address,0) ||
               r64(this,address,&v) || v)return -57;
        }
        if(!cameraOps.complete() || !noFault() || !streamsDetached() || !off())return -58;
        claimed=configured=false;
        if(!syncLocal(rootPolls) || !noFault() || read(offset) || !off() || !streamsDetached())return -59;
        pool.retain=false;
        return 0;
    }
    int trialDomain(const ArmSmmu4KContextImage &expected){
        if(!localAttr.verify(*this,bankHold,IFE::Actlr) || !streamsDetached() ||
           !cameraOps.start(expected,pool.plan.result.root_physical))return -50;
        pool.retain=claimed=true;
        ArmSmmu4KProgramResult p={};
        s.step=7;
        s.program=ArmSmmu4KProgramDisabledContext(&kit,d.bank,&ctx,IFE::Budget,&p);
        installPolls=p.poll_reads;s.phase=p.phase;
        s.programmed=configured=p.writes!=0;
        s.enabled=ready=!s.program && p.enabled && p.readback_valid && p.tlb_synchronized;
        if(!ready)return -51;
        int status=p.phase==5 && p.writes==13 && p.context_offset==offset && !observed.denied &&
            read(offset+4)==IFE::Actlr && noFault()?holdOnly():-52;
#if defined(K70_RX_BIND)
        if(boundReport.abandon)return -85;
#endif
        int end=retireContext();
        if(end)return end;
        s.step=8;
        return status;
    }
#endif
    int enable(){
        s.step=1;
        if(!armcpu_spi_attach || !armcpu_spi_mask || !pool.plan.table || !memLog.audited ||
           !off() || !mm.va || faults || pool.retain)return -1;
        bus={this,rd,wr};
        kit={this,SM8550_APPS_SMMU_SIZE,r32,r64,w32,w64,barrier};
        s.pick=sm8550_apps_smmu_pick(&bus,Front::sids,2,&d);
        s.bank=d.bank;s.asid=d.asid;s.freeCount=d.free_slots;
        if(s.pick || !IFE::candidate(d))return -2;
#if defined(K70_RX_BIND)
        if(!streamOps.assigned(d) || observed.pick || observed.denied ||
           !streamOps.assigned(observed.choice) || !IFE::candidate(observed.choice) ||
           observed.choice.id0!=d.id0 || observed.choice.id1!=d.id1 || observed.choice.id2!=d.id2 ||
           observed.choice.pages!=d.pages)return -96;
#endif
        offset=(d.pages+d.bank)*4096;
        s.step=2;
        for(unsigned i=0;i<2;i++){
            s.slot[i]=d.slots[i];
            const unsigned a=4*d.slots[i];
            s.original[i]=read(0xc00+a);
            if(read(0x800+a) || (s.original[i]!=0x20000 && s.original[i]!=0))return -3;
        }
        for(unsigned j=0;j<2;j++){
            s.ctrl[j]=read(offset);s.fs[j]=read(offset+0x58);
            if((s.ctrl[j]&1) || !noFault())return -4;
            for(unsigned i=0;i<7;i++)saved[i]=read(reg(i));
            s.prior=saved[2];
            if(saved[0] || saved[1] || s.prior==~0u ||
               r64(this,offset+0x20,&roots[0]) || r64(this,offset+0x28,&roots[1]))return -5;
            s.cbar[j]=saved[0];s.cba[j]=saved[1];s.aux[j]=saved[2];
            s.tcr2[j]=saved[3];s.tcr[j]=saved[4];s.mair[j]=saved[5];s.mair1[j]=saved[6];
            s.tt[j]=unsigned(bool(roots[0]))+2u*unsigned(bool(roots[1]));
            if(!j)IODelay(20);
        }
#if defined(K70_BANK_SURVEY) && K70_BANK_SURVEY==1
        // Read both windows under the same lock. Nothing below this
        // return is reachable, even when the initial SCTLR is zero.
        return 0;
#else
        if(!IFE::observedBank(s))return -4;
        s.pristine=1;
#endif
        s.step=3;
        ctx.lower=&pool.plan.cfg;ctx.lower_tables=&pool.plan.result;
        ctx.id0=d.id0;ctx.id2=d.id2;ctx.asid=d.asid;
        ctx.coherent_walk=0;ctx.stall_on_fault=0;ctx.continue_after_fault=0;
        audit={pool.plan.io,&pool.plan.region,nullptr};
        ArmSmmu4KContextImage expected={};
        if(ArmSmmu4KEncodeContext(&ctx,&expected)!=ArmSmmu4KSuccess)return -6;
        s.attach=armcpu_spi_attach(IFE::Intid,false,mappingFault,nullptr,&s.first,nullptr);
        if(s.attach)return -7;
        irq=true;
        if((s.first&7)!=3 || !noFault() || !off() || read(offset)!=s.ctrl[0])return -8;
        // A second platform allocation check proves the chosen streams
        // are still disjoint, and the context and ASID remain unused.
        sm8550_apps_smmu_domain verify={};
        if(sm8550_apps_smmu_pick(&bus,Front::sids,2,&verify) || !IFE::candidate(verify) ||
           verify.bank!=d.bank || verify.asid!=d.asid || verify.pages!=d.pages || verify.free_slots!=s.freeCount ||
           verify.slots[0]!=d.slots[0] || verify.slots[1]!=d.slots[1])return -8;
        for(unsigned i=0;i<7;i++)if(read(reg(i))!=saved[i])return -8;
        for(unsigned i=0;i<2;i++){
            uint64_t value=0;
            const unsigned a=4*s.slot[i];
            if(read(0x800+a) || read(0xc00+a)!=s.original[i] ||
                r64(this,offset+0x20+8*i,&value) || value)return -8;
        }
#if K70_BANK_SURVEY>=3
        // As in arm_smmu_write_context_bank for an unassigned bank.
        // Both SMRs are invalid and the S2CRs already fault.
        s.rc=IFE::park(*this,s,offset,parkWrites);
        s.step=4;
#if K70_BANK_SURVEY>=4
        if(!s.rc){
            s.step=5;
            s.rc=bankHold.reserve(*this,expected.cba2r,expected.cbar);
        }
#if K70_BANK_SURVEY>=5
        if(!s.rc){
            s.step=6;
            s.rc=localAttr.change(*this,bankHold,0);
#if K70_BANK_SURVEY>=6
            if(!s.rc){
                int status=trialDomain(expected);
                if(!pool.retain){
                    s.rc=localAttr.change(*this,bankHold,1);
                    if(!s.rc)s.rc=status;
                }else s.rc=status?status:-60;
            }
#else
            if(!s.rc)s.rc=localAttr.change(*this,bankHold,1);
#endif
        }
#endif
#endif
        return s.rc;
#elif defined(K70_BANK_SURVEY) && K70_BANK_SURVEY==2
        // IRQ-only diagnostic. All SMMU write callbacks are disabled
        // at compile time. Check both idle streams again after masking.
        return noFault() && off() ? 0 : -29;
#else
        return -29;
#endif
    }
#if defined(K70_BANK_SURVEY) && K70_BANK_SURVEY>=2
    int maskOnly(){
        if(irq)s.mask=armcpu_spi_mask(IFE::Intid,true);
        if(!irq || s.mask || !s.pristine || !offset || !off() || observed.denied ||
           d.routed || mayRoute || ready || claimed || configured || pool.retain)return -30;
        IODelay(20);
        s.finalCtrl=read(offset);s.finalAux=read(offset+4);
        if(s.finalCtrl!=(K70_BANK_SURVEY>=3?0:s.ctrl[0]) || s.finalAux!=s.prior || !noFault())return -31;
#if K70_BANK_SURVEY>=4
        // As in the platform driver, keep the disabled bank reserved
        // for this boot. Never write arbitrary pre-reset attributes.
        if(!bankHold.parked(*this))return -32;
#if K70_BANK_SURVEY>=6
        if(cameraOps.phase!=IFE::Access::Done || !streamsDetached())return -61;
        s.restored=true;
#endif
#else
        for(unsigned i=0;i<7;i++)if(read(reg(i))!=saved[i])return -32;
#endif
        for(unsigned i=0;i<2;i++){
            uint64_t value=0;
            const unsigned a=4*s.slot[i];
            s.last[i]=read(0xc00+a);
            if(read(0x800+a) || s.last[i]!=s.original[i] ||
                r64(this,offset+0x20+8*i,&value) || value)return -33;
        }
        s.quiesced=off();
        return s.quiesced && noFault()?0:-34;
    }
#endif
};
#if !defined(K70_RX_BIND)
#if defined(K70_DRY_JOIN)
bool DryWindow::held(unsigned gen){
    return gen && gen==poolEpoch && binding.valid && !binding.revoked && binding.generation==gen &&
           binding.checked==pool.ranges.entries && binding.segments==pool.ranges.count &&
           !observed.denied && front.va && decoder.va && Backing{}.wired(gen) &&
           owner.clock.cc(Branch[5])==ClkOff && owner.holdsDomain() && owner.routes();
}
bool DryWindow::current(){return held(poolEpoch);}
bool DryWindow::qualify(){
    if(dryAudits || !current() || !owner.walk() || !current() ||
       !binding.inspectParked(*this,poolEpoch,dryDenied))return false;
    ++dryAudits;
    return current();
}
static void mappingTest(Watch &w,ClockIo &io,ClockSet<ClockIo> &set){
#else
static void mappingTest(Watch &w,ClockIo &io){
#endif
    auto &m=memLog;auto &s=mapping;
    m.rc=s.rc=-50;
    if(!isolated() || observed.pick || observed.choice.routed || observed.denied ||
       !observed.sampled || !observed.equal || !observed.before.idle() ||
       !IFE::candidate(observed.choice))return;
    for(unsigned i=0;i<2;i++){
        Front::Shared v={};sharedRead(w,v,i);
        if(!Front::same(v,observed.supply[0][i],i))return;
    }
    uint64_t t=timeUs();
    m.rc=pool.prepare(m);
#if defined(K70_BUFFER_PROOF)
    if(!m.rc){
        Backing source{};
        if(poolEpoch==~0u || !binding.verifyWires(source,pool.ranges,++poolEpoch))m.rc=-43;
    }
#endif
    m.prepareUs=unsigned(timeUs()-t);
    if(!m.rc){
        Map window;
#if defined(K70_DRY_JOIN)
        Map front,decoder;
        if(front.open(0xac62000,0xf000) && decoder.open(Link::Wrapper,Link::Offset+0xd00) &&
           window.open(SM8550_APPS_SMMU_BASE,SM8550_APPS_SMMU_SIZE)){
#else
        if(window.open(SM8550_APPS_SMMU_BASE,SM8550_APPS_SMMU_SIZE)){
#endif
            AppsSmmuLock guard;
            if(guard.ready()){
#if defined(K70_DRY_JOIN)
                Translation transient={io,s,window,set,front,decoder};
#else
                Translation transient={io,s,window};
#endif
                s.rc=transient.enable();
#if defined(K70_BANK_SURVEY) && K70_BANK_SURVEY>=2
                s.close=transient.maskOnly();
#if K70_BANK_SURVEY>=3
                __atomic_store_n(&k70_ife_last_op,0u,__ATOMIC_RELEASE);
#endif
#elif defined(K70_BANK_SURVEY) && K70_BANK_SURVEY
                s.quiesced=transient.off();
                s.close=s.quiesced && !observed.denied && !pool.retain && transient.offset &&
                    transient.noFault() && !transient.d.routed?0:-28;
#else
                s.close=transient.disable();
#endif
            }
        }
    }
#if defined(K70_BUFFER_PROOF)
    if(!binding.revoked)binding.revoke();
#endif
    s.blocked=pool.retain;
    t=timeUs();m.close=pool.release(m);m.releaseUs=unsigned(timeUs()-t);
    if(s.irq || s.fsr)printf("[k70-imx-fault] SMMU fault bank=%u irq=%u fsr=0x%x\n",s.bank,s.irq,s.fsr);
}
#endif
static void showMapping(){
    const auto &s=mapping;
#if defined(K70_DRY_JOIN)
    printf("[k70-imx-dry] live_audits=%u denied=%u closed=%u epoch=%u dma=0 frames=0\n",
           dryAudits,dryDenied,dryClosed,poolEpoch);
#endif
#if defined(K70_BUFFER_PROOF)
    printf("[k70-imx-buffers] epoch=%u wired=%u checked=%u mapped=0x%x views=%u denied=%u revoked=%u stale=%u payload=%u span=%u allocation=%u" K70_IMX_TRANSFER_TRACE "\n",
        poolEpoch,wireChecks,binding.segments,binding.mask,binding.checks,blockedWriters,binding.revoked,
        staleRejected,unsigned(K70Imx::Bytes),unsigned(Mem::MapBytes),unsigned(K70Imx::Alloc));
#endif
#if K70_BANK_SURVEY==7
    printf("[k70-imx-streambind] writes=%u opened=%u selected=%u closed=%u cleared=%u verified=%u\n",
        streamOps.writes,streamOps.opened,streamOps.selected,streamOps.closed,streamOps.verified,s.faulting);
#endif
#if K70_BANK_SURVEY>=6
    printf("[k70-imx-context] step=%u writes=%u polls=%u,%u,%u rollback=%u detached=%u\n",
        unsigned(cameraOps.phase),cameraOps.completed,installPolls,stopPolls,rootPolls,cameraOps.rollback,s.restored);
#endif
#if K70_BANK_SURVEY>=5
    printf("[k70-imx-attribute] writes=%u synced=%u reads=%u,%u seen=0x%x,0x%x asid=%u\n",
        localAttr.writes,localAttr.synced,localAttr.reads[0],localAttr.reads[1],
        localAttr.observed[0],localAttr.observed[1],s.asid);
#endif
#if defined(K70_BANK_SURVEY) && K70_BANK_SURVEY>=2
#if K70_BANK_SURVEY>=4
    printf("[k70-imx-reservation] writes=%u fmt=0x%x type=0x%x held=%u ctrl=0x%x aux=0x%x\n",
        bankHold.writes,bankHold.format,bankHold.type,bankHold.held,bankHold.ctrl,bankHold.aux);
#endif
#if K70_BANK_SURVEY>=3
    printf("[k70-imx-park] before=0x%x end=0x%x writes=%u mask_rc=%d\n",s.ctrl[0],s.finalCtrl,parkWrites,s.mask);
#endif
    printf("[k70-imx-irqcheck] intid=%u match=%u endctrl=0x%x endaux=0x%x denied=%u\n",
        IFE::Intid,s.pristine,s.finalCtrl,s.finalAux,observed.denied);
#elif !defined(K70_BANK_SURVEY) || !K70_BANK_SURVEY
    printf("[k70-imx-return] matched=%u ctrl=0x%x aux=0x%x restored=%u\n",
        s.pristine,s.finalCtrl,s.finalAux,s.restored);
#endif
    if(s.step>=2)for(unsigned i=0;i<2;i++)
        printf("[k70-imx-bank] p=%u ctrl=0x%x aux=0x%x cbar=0x%x cba=0x%x tcr=0x%x tcr2=0x%x fsr=0x%x roots=%u mair=0x%x,0x%x\n",
            i,s.ctrl[i],s.aux[i],s.cbar[i],s.cba[i],s.tcr[i],s.tcr2[i],s.fs[i],s.tt[i],s.mair[i],s.mair1[i]);
    printf("[k70-imx-map] step=%u rc=%d close=%d pick=%d bank=%u asid=%u attach=%d mask=%d first=0x%x irq=%u fsr=0x%x actlr=0x%x peers=0x%x,0x%x,0x%x,0x%x,0x%x\n",
        s.step,s.rc,s.close,s.pick,s.bank,s.asid,s.attach,s.mask,s.first,s.irq,s.fsr,s.prior,
        s.peers[0],s.peers[1],s.peers[2],s.peers[3],s.peers[4]);
    printf("[k70-imx-domain] prog=%d phase=%u audit=%d route=%d stop=%d walks=%u reads=%u written=%u enabled=%u translated=%u quiet=%u unroute=%u tlb=%u restored=%u retained=%u\n",
        s.program,s.phase,s.audit,s.route,s.stop,s.walks,s.lower,s.programmed,s.enabled,s.translated,s.quiesced,s.faulting,s.tlb,s.restored,s.blocked);
    printf("[k70-imx-allocator] free=%u slots=%u,%u\n",s.freeCount,s.slot[0],s.slot[1]);
    printf("[k70-imx-slots] indices=%u,%u before=0x%x,0x%x end=0x%x,0x%x frames=0\n",
        s.slot[0],s.slot[1],s.original[0],s.original[1],s.last[0],s.last[1]);
}
