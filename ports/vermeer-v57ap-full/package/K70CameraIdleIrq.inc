// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only the disabled profile. Decode real status with the production port,
// never invoke an ISR, publish an address or generate a completion.
static RdiIrq::Queue idleQueue;
static unsigned idleProbes,idleOpened,idleStopped,idleReads;
static constexpr unsigned coldFields[]={0x580,0x584,RdiIrq::Shape,0x58c,0x590,
    RdiIrq::Ping,RdiIrq::Pong,RdiIrq::Qsof,RdiIrq::Qsof+4,RdiIrq::Qeof,RdiIrq::Qeof+4};
static unsigned cold[2][sizeof(coldFields)/sizeof(coldFields[0])];
template<class Window> struct IdlePins {
    Window &w;
    bool owned(unsigned gen){return gen==1 && w.current(gen) && w.linesHeld() && w.shut();}
    unsigned frontRead(unsigned off){return w.vfe(off);}
    unsigned wrapperRead(unsigned off){
        return off>=Link::Offset && off<Link::Offset+0xd00?w.csid(off-Link::Offset):~0u;
    }
    unsigned translationErrors(){return w.dry.current()?0:~0u;}
    bool syncedAndMasked(unsigned gen){
        if(!owned(gen) || parkedState(0) || parkedState(1) || !owned(gen))return false;
        ++idleProbes;
        return true;
    }
    bool maskDecoder(unsigned gen){return syncedAndMasked(gen);}
    // No clear, commit, wake, or unmask operation in this profile.
};
template<class Window> static bool maskedQueue(Window &w){
    IdlePins<Window> pins{w};
    RdiIrq::Port<IdlePins<Window>> port{pins};
    if(idleOpened || !idleQueue.begin(port,1))return false;
    idleOpened=1;
    bool ok=true;
    for(unsigned pass=0;pass<2 && ok;++pass){
        if(!pins.syncedAndMasked(1)){ok=false;break;}
        unsigned i=0;
        for(unsigned reg:coldFields){
            if(!pins.owned(1)){ok=false;break;}
            unsigned value=w.csid(reg);
            cold[pass][i]=value;++idleReads;
            if(value==~0u || (pass && value!=cold[0][i])){ok=false;break;}
            ++i;
        }
        w.pause();
    }
    RdiIrq::Observation result={};
    if(idleQueue.pop(1,result)!=0 || result.generation || !port.readyMasked(1))ok=false;
    idleStopped=idleQueue.close(port,1);
    return ok && idleStopped && idleQueue.state()==RdiIrq::Queue::Closed &&
           !idleQueue.error() && !idleQueue.head && !idleQueue.tail && idleProbes==7 && idleReads==22;
}
static void showIdleQueue(){
    printf("[k70-imx-parkirq] opened=%u stopped=%u probes=%u reads=%u state=%u error=%d in=%u out=%u frames=0\n",
        idleOpened,idleStopped,idleProbes,idleReads,idleQueue.state(),idleQueue.error(),idleQueue.head,idleQueue.tail);
    for(unsigned pass=0;pass<2;pass++){
        const auto &c=cold[pass];
        printf("[k70-imx-cold] p=%u cfg=0x%x,0x%x shape=0x%x,0x%x,0x%x cnt=0x%x,0x%x sof=0x%x,0x%x eof=0x%x,0x%x\n",
            pass,c[0],c[1],c[2],c[3],c[4],c[5],c[6],c[7],c[8],c[9],c[10]);
    }
}
