// SPDX-License-Identifier: BSD-2-Clause-Patent
// Permanent registration. The callback is passed no stack address, buffer,
// temporary map or trace output. Mappings are referenced only while the
// producer has exclusively entered StreamIrq::Journal::Inside.
static unsigned dmaEpoch;
static StreamIrq::Journal liveJournal;
static unsigned signalFaults(){
    return __atomic_load_n(&faults,__ATOMIC_ACQUIRE);
}
struct StreamPins {
    uintptr_t engine,front;
    unsigned published,clears,commits,masked,maskErrors;
    unsigned epoch(){return __atomic_load_n(&dmaEpoch,__ATOMIC_ACQUIRE);}
    unsigned faults(){return signalFaults();}
    uint64_t ticks(){return mach_absolute_time();}
    bool valid(){
        return __atomic_load_n(&published,__ATOMIC_ACQUIRE)==1 && epoch()==1 &&
            engine && front && engine!=front && !faults();
    }
    unsigned csid(unsigned off){
        if((off&3) || off>=0x600 || !valid())return ~0u;
        return rd32(engine,off);
    }
    unsigned vfe(unsigned off){
        if((off!=K70Imx::Irq780::Bus && off!=Writer::Consumed) || !valid())return ~0u;
        return rd32(front,off);
    }
    bool clear(unsigned i,unsigned bits){
        constexpr unsigned allowed[]={StreamIrq::Top,StreamIrq::RxInfo|FrameTag::Status|StreamIrq::ResetDone,
            K70Imx::Irq780::Group12,StreamIrq::Events|StreamIrq::PathInfo};
        if(i>=4 || !bits || (bits&~allowed[i]) || !valid())return false;
        if(i==1 && (bits&FrameTag::Status) && csid(Packet::Control)!=FrameTag::Select)return false;
        if(i==1 && (bits&StreamIrq::ResetDone) &&
           (liveJournal.state()!=StreamIrq::Journal::Inside || liveJournal.size()!=2 ||
            liveJournal.strobeState()!=1 || liveJournal.records[2].strobeAck!=1 ||
            liveJournal.records[2].e.rx!=bits))return false;
        const unsigned off=RdiIrq::status[i];
        if((csid(off)&bits)!=bits || !valid())return false;
        wr32(engine,off+8,bits);
        ++clears;
        return true;
    }
    bool commit(){
        if(!valid())return false;
        __asm__ volatile("dsb sy":::"memory");
        wr32(engine,RdiIrq::Commit,1);
        __asm__ volatile("dsb sy":::"memory");
        ++commits;
        return true;
    }
    int mask(){
        const int rc=armcpu_spi_mask(Signal::Decoder,true);
        __atomic_add_fetch(&masked,1u,__ATOMIC_RELEASE);
        if(rc)__atomic_add_fetch(&maskErrors,1u,__ATOMIC_RELEASE);
        return rc;
    }
    bool publish(uintptr_t decoderVA,uintptr_t frontVA){
        if(!decoderVA || !frontVA || decoderVA==frontVA || decoderVA>~uintptr_t(0)-0x1000 ||
           frontVA>~uintptr_t(0)-0x3000 || engine || front || epoch()!=1 || faults() ||
           __atomic_load_n(&published,__ATOMIC_ACQUIRE) || liveJournal.state()!=StreamIrq::Journal::Closed ||
           rd32(decoderVA,0)!=Csid::decoderVersion || rd32(frontVA,0)!=0x30010000)return false;
        engine=decoderVA;front=frontVA;
        __atomic_store_n(&published,1u,__ATOMIC_RELEASE);
        return liveJournal.open(epoch());
    }
    bool drop(){
        if(liveJournal.state()!=StreamIrq::Journal::Closed)return false;
        __atomic_store_n(&published,0u,__ATOMIC_RELEASE);
        engine=front=0;return true;
    }
};
static StreamPins livePins;
struct StreamEdgeLog {
    unsigned opened,attempt,checks,quiesced,retries,closed,retained;
    int enabled,masked,check;
};
static StreamEdgeLog edgeLog;
