// SPDX-License-Identifier: BSD-2-Clause-Patent
// Enable and stop the bufferless client only while VC/DT is disabled,
// the sensor has never been started, and all three mappings are private.
static WmGate::Log gateLog;
template<class W> struct WriterControl {
    W &io;
    ReceiverPages<W> &pages;
    DmaWindow::Session<ReceiverPages<W>> &transfer;
    bool held(){
        if(!pages.owns(poolEpoch) || !io.csidBase() || !io.linesHeld() ||
#if !defined(K70_RX_STREAMIRQ)
           parkedState(0) ||
#endif
           parkedState(1) || io.csid(0)!=Csid::decoderVersion ||
           io.csid(Csid::Ctrl) || io.csid(Csid::VcDt)!=PathLatch::Idle ||
           io.csid(0x208) || io.vfe(Writer::Address) || io.vfe(Writer::Consumed) ||
           io.vfe(Writer::Offset) || io.vfe(0)!=0x30010000 || io.vfe(0xc00)!=0x30000000 ||
           io.vfe(Writer::FrameInc)!=K70Imx::Bytes>>8 ||
           !setupLog.off || !setupLog.initStandby || dmaLog.step!=2 || dmaLog.posted ||
           dmaLog.toDevice!=Mem::Buffers || dmaLog.toCpu)return false;
        return pages.owns(poolEpoch);
    }
    bool inactive(){
        for(auto r:Link::FrontIrq)if(io.vfe(r))return false;
        for(unsigned i=1;i<RdiArm::N;++i)if(io.csid(RdiArm::plan[i].reg-4))return false;
        for(auto w:Writer::settings)if(io.vfe(w.reg)!=w.value)return false;
        return !io.vfe(0x2528) && !io.csid(Packet::Total) && !io.csid(Packet::CrcErrors);
    }
    bool prepared(){
#if defined(K70_RX_STREAMIRQ)
        StreamControl<W> edge{io};
        if(!edge.active() || !io.shut())return false;
#else
        if(!io.owned() || !io.shut())return false;
#endif
        for(unsigned j=0;j<Mem::Buffers;j++)
            if(!transfer.same(j) || transfer.slots[j].state!=Mem::Control::Posted ||
               transfer.slots[j].sequence!=j+1)return false;
        return inactive() && held();
    }
    unsigned cfg(){return io.vfe(Writer::Cfg);}
    bool update(unsigned from,unsigned to){
        if(!held() || cfg()!=from)return false;
        if(from==WmGate::Cold){
            if(to!=WmGate::Run || gateLog.issued!=1 || !prepared())return false;
        }else if(from==WmGate::Run){
            if(to!=WmGate::Stop || gateLog.issued!=3)return false;
        }else if(from!=WmGate::Stop || to!=WmGate::Cold || !(gateLog.issued&4))return false;
        wr32(io.front.va,Writer::Cfg,to);
        __asm__ volatile("dsb sy":::"memory");
        return cfg()==to;
    }
    void pause(){IODelay(10);}
};
template<class W> static int gateTrial(W &io,ReceiverPages<W> &p,DmaWindow::Session<ReceiverPages<W>> &x){
    auto &s=gateLog;
    WriterControl<W> c{io,p,x};
    WmGate::Qualify<WriterControl<W>> q{c,s};
    s.rc=q.start();
    s.close=q.stop();
    if(s.issued && (!s.restored || !io.shut()))io.dry.route.r.abandon=1;
    return s.rc || s.close || s.matched!=7 || !s.restored || s.idle!=5?-21:0;
}
static void reportClientGate(){
    const auto &s=gateLog;
    printf("[k70-imx-client] rc=%d close=%d issued=%u matched=%u seen=%u cfg=0x%x,0x%x,0x%x,0x%x,0x%x idle=%u restored=%u posts=0 stream=0 dma=0 frames=0\n",
        s.rc,s.close,s.issued,s.matched,s.seen,s.read[0],s.read[1],s.read[2],s.read[3],s.read[4],s.idle,s.restored);
}
