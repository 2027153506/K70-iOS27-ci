// SPDX-License-Identifier: BSD-2-Clause-Patent
// Isolated CAM_CC qualification. RX_JOIN >= 2 runs the D-PHY lane program.
// RX_JOIN=3 and 5 also configure the real sensor, strictly in standby.
// Only RX_JOIN=6 admits a brief, separately consented optical metadata trial. Scan parked roots
// before either source can be programmed. Never lower Iris's votes.
static unsigned ownerBits(){
    return __atomic_load_n(&k70_iris_confirmed_votes,__ATOMIC_ACQUIRE);
}
static bool mediaOwner(){
    const unsigned done=ownerBits();
    return Wake::owner(VideoState::read(native_video_stats),done,
        unsigned(native_video_stats[8]),unsigned(native_video_stats[9]));
}
#if K70_SUPPLY_STAGE>=6
static constexpr unsigned wakeSource=(K70_SUPPLY_STAGE==7 || K70_SUPPLY_STAGE==9)?1:0;
#endif
#if defined(K70_RX_IMAGER)
#include "K70CameraStandbyIo.inc"
#if defined(K70_RX_BIND)
#include "K70CameraBoundIo.inc"
#endif
#else
using WakeGuard=AppsSmmuLock;
#endif
struct WakePort {
    ClockIo &bus;
    WakeGuard &guard;
    CamPll::Parking &parking;
#if K70_SUPPLY_STAGE==11
    const unsigned sourceIndex=wakeSource;
#endif
    unsigned cc(unsigned off){return bus.cc(off);}
#if defined(K70_RX_JOIN) && K70_RX_JOIN>=5
    Identity *imager=nullptr;
#endif
    bool current(){
#if defined(K70_RX_JOIN) && K70_RX_JOIN>=5
        if(imager)return guard.ready() && mediaOwner() && imager->valid() && !imager->queue.tainted &&
            powerLog.on && !powerLog.off && receipt.issued && !receipt.rc && lease.held &&
            imager->clock.gates==6 && imager->master.live && up(cc(Top),cc(TopCfg));
#endif
        return guard.ready() && mediaOwner() && padsFree(bus.w) &&
#if defined(K70_RX_IMAGER)
            (!receipt.issued || (session.left && session.reentered && standbyRailsIdle())) &&
#else
            !receipt.issued &&
#endif
            up(cc(Top),cc(TopCfg));
    }
    bool powered(){return current();}
    bool parked(){
        return guard.ready() && padsFree(bus.w) && up(cc(Top),cc(TopCfg)) && parking.check(bus);
    }
#if K70_SUPPLY_STAGE>=6
    void wait(){bus.wait();}
    uint64_t time(){return timeUs();}
    void set(unsigned off,unsigned data){
#if K70_SUPPLY_STAGE==11
        if(sourceIndex>1)return;
        const unsigned base=CamPll::target[sourceIndex].offset;
#else
        constexpr unsigned base=CamPll::target[wakeSource].offset;
#endif
        unsigned rel=off-base;
        bool valid=rel==0 || rel==4;
        for(unsigned r:CamPll::regs)if(rel==r)valid=true;
        if(valid && guard.ready())bus.set(off,data);
    }
#endif
};
#if defined(K70_RX_JOIN) && K70_RX_JOIN>=2
template<class R> struct DphyPort {
    R &rx; WakePort &a,&b; Map &phy,&decoder;
    unsigned read(unsigned reg){return rd32(phy.va,reg);}
    void delay(unsigned us){IODelay(us);}
    bool owned(){
        if(!rx.stable() || !a.current() || !b.current())return false;
        return rd32(decoder.va,0)==Csid::decoderVersion && !rd32(decoder.va,Csid::VcDt) &&
               !rd32(decoder.va,Csid::Ctrl) && !rd32(decoder.va,Packet::Control);
    }
    bool replace(unsigned reg,unsigned from,unsigned to){
        if(!Dphy::transition(reg,from,to) || !owned() || read(reg)!=from)return false;
        if(reg!=Rx::Common && read(Rx::Common)!=1)return false;
        wr32(phy.va,reg,to);
        __asm__ volatile("dsb sy":::"memory");
        return true;
    }
};
#endif
#if defined(K70_RX_JOIN) && K70_RX_JOIN>=4
#include "K70CameraHeaderIo.inc"
#if defined(K70_RX_CAPTURE)
#include "K70CameraPulseIo.inc"
#endif
#if defined(K70_RX_PATH)
struct PoweredWindow {
    ClockIo &bus;
    ReceiveSession &route;
    Identity &sensor;
    void *entry;
    bool (*online)(void *);
    bool current(){
        return entry && online && route.held(poolEpoch) && isolated() && mediaOwner() &&
            session.step==4 && powerLog.on && !powerLog.off && lease.held && sensor.master.empty() &&
            sensor.valid() && !sensor.queue.tainted && !bus.cci(Irq) && !setupLog.rc && setupLog.complete &&
            setupLog.initStandby && setupLog.off && online(entry);
    }
    bool qualify(){
        return current() && route.sample(poolEpoch) && current();
    }
};
#include "K70CameraCsidIo.inc"
#endif
#if K70_RX_JOIN==6
#include "K70CameraPulseIo.inc"
#endif
#endif
struct WakeLog {
    int rc,close,control;
    unsigned mask,checks,shutdown,confirmed;
    CamPll::Parking parking;
    CamPll::Receipt pll;
#if K70_SUPPLY_STAGE==8
    Rate::Log timer;
#elif K70_SUPPLY_STAGE==9
    IFE::IslandLog fast;
#elif K70_SUPPLY_STAGE==10
    IFE::IslandLog fast;
    Rate::Log decoder;
#elif K70_SUPPLY_STAGE==11
    CamPll::Receipt second;
    IFE::IslandLog fast;
    Dual::State pair;
#if defined(K70_RX_JOIN)
    Receiver::Result rx;
    unsigned phy[2][7],packet[2][7],samples;
    int suspended,resumed;
#if K70_RX_JOIN>=2
    Dphy::Activation live;
#if K70_RX_JOIN>=4
    Packet::Selection filter;
#if K70_RX_JOIN==6
    Optical::PulseLog exposure;
#endif
#if K70_RX_JOIN>=5
    static constexpr unsigned Phases=K70_RX_JOIN==6?6:4;
    unsigned status[Phases][Rx::IrqWords],observations;
#endif
#endif
#endif
#endif
#endif
};
static bool unchangedGates(Watch &w){
    if(!padsFree(w))return false;
    for(unsigned i=0;i<6;i++)if(rd32(w.gcc.va,Gates[i])!=seen[1].gcc[i])return false;
    return true;
}
static int verifyWake(Watch &w,const Supply::Monitor &post,WakeLog &s){
    s.control=Wake::control(post);s.confirmed=ownerBits();
    if(s.control || !mediaOwner() || !isolated() || !boardReads.verified() || !unchangedGates(w) || clockRequested)return -1;
    Survey recent={};
    recent.rc=w.sample(recent);
    if(!idle(recent) || !noChange(recent,seen[1]))return -2;
#if defined(K70_RX_JOIN)
    Map phy,decoder;
    if(!phy.open(0xace8000,0x2000) || !decoder.open(0xacb7000,0x1000))return -21;
#if K70_RX_JOIN>=4
    HeaderMaps maps;
    if(!maps.open())return -23;
#endif
#endif
#if defined(K70_RX_BIND)
    Map appsWindow;
    if(!appsWindow.open(SM8550_APPS_SMMU_BASE,SM8550_APPS_SMMU_SIZE))return -96;
#endif
#if defined(K70_RX_IMAGER)
    BusLocks backend;
    WakeGuard lock(backend);
#else
    AppsSmmuLock lock;
#endif
    if(!lock.ready() || !mediaOwner() || !unchangedGates(w))return -3;
    ClockIo bus(w);
    ClockSet<ClockIo> set={bus,clocks};
    WakePort port={bus,lock,s.parking};
    // Local XO only, MCLK1 stays gated. No external consumer may be
    // routed to PLL0 or PLL3 during this trial.
    clocks.rc=set.prepare(recent);
    int rc=clocks.rc?-4:0;
    for(unsigned pass=0;!rc && pass<2;pass++){
        if(pass)bus.wait();
        for(unsigned i=0;i<2;i++){
            CamPll::Source<WakePort> test={port,s.pll,i};
            ++s.checks;
            if(!test.initial()){rc=-5;break;}
            s.mask|=1u<<(pass*2+i);
        }
    }
#if defined(K70_RX_BIND)
    auto receive=[&](ReceiveSession &held)->int{
        if(!held.held(poolEpoch) || !mediaOwner())return -97;
#endif
#if K70_SUPPLY_STAGE>=6
    if(!rc){
        CamPll::Source<WakePort> src={port,s.pll,wakeSource};
        s.pll.rc=src.start();
        if(!s.pll.rc){
            IODelay(100);
            if(!src.stable() || !port.parked())s.pll.rc=-19;
        }
#if K70_SUPPLY_STAGE==8
        if(!s.pll.rc){
            Rate::Timer<ClockIo,CamPll::Source<WakePort>> timer={bus,set,src,s.timer};
            s.timer.rc=timer.start();
            if(!s.timer.rc){
                IODelay(100);
                if(!timer.stable())s.timer.rc=-13;
            }
            s.timer.close=timer.stop();
            if(s.timer.close || timer.root || timer.gate || !port.parked()){
                s.close=clocks.close=-36;return -9;
            }
            if(s.timer.rc)rc=-10;
        }
#elif K70_SUPPLY_STAGE==9 || K70_SUPPLY_STAGE==10
        // Only IFE0 and its clock gates. No VFE transactions, data
        // routes, sensor clock, bus clients or interrupt enables here.
        if(!s.pll.rc){
            IFE::Island<ClockIo> high={bus,set,s.fast};
#if K70_SUPPLY_STAGE==9
            s.fast.rc=high.start466(src);
            if(!s.fast.rc){
                IODelay(100);
                if(!src.stable() || !high.stable())s.fast.rc=-19;
            }
#else
            // CSID0 core only. Keep IFE0 at XO and both RX gates shut.
            s.fast.rc=high.start();
            if(!s.fast.rc){
                Rate::Decoder<ClockIo,CamPll::Source<WakePort>> core={bus,set,src,s.decoder};
                s.decoder.rc=core.start();
                if(!s.decoder.rc){
                    IODelay(100);
                    if(!core.stable() || !high.stable())s.decoder.rc=-13;
                }
                s.decoder.close=core.stop();
                if(s.decoder.close || core.root || core.gate){
                    s.close=clocks.close=-38;return -13;
                }
                if(s.decoder.rc)rc=-14;
            }
#endif
            s.fast.close=high.stop();
            if(s.fast.close || high.owned || high.rooted || high.gates || !port.parked()){
                s.close=clocks.close=-37;return -11;
            }
            if(s.fast.rc)rc=-12;
        }
#elif K70_SUPPLY_STAGE==11
        if(!s.pll.rc){
            WakePort other={bus,lock,s.parking,1};
            CamPll::Source<WakePort> aux={other,s.second,1};
            s.second.rc=src.stable() && other.parked()?aux.start():-20;
            if(!s.second.rc && src.stable() && aux.stable() && port.parked()){
                IFE::Island<ClockIo> high={bus,set,s.fast};
                s.fast.rc=high.start466(aux);
                if(!s.fast.rc){
                    Dual::Pair<ClockIo,CamPll::Source<WakePort>,IFE::Island<ClockIo>> pair={
                        bus,set,src,aux,high,s.pair};
                    s.pair.rc=pair.start();
                    if(!s.pair.rc){
                        IODelay(100);
                        if(!pair.both() || !port.current() || !other.current())s.pair.rc=-10;
#if defined(K70_RX_JOIN)
                        if(!s.pair.rc){
                            auto &r=s.rx;
                            Receiver::Joint<decltype(pair),(K70_RX_JOIN>=5)> rx{pair,r};
                            r.rc=rx.start();
                            if(!r.rc){
                                constexpr unsigned common[]={Rx::Common,Rx::Lane,Rx::Ctrl,0x101c,0x1084,0x108c,0x1028};
                                constexpr unsigned fields[]={Packet::Control,Packet::Header,Packet::Ecc,Packet::Footer,
                                    Packet::Total,Packet::Corrections,Packet::CrcErrors};
                                for(unsigned j=0;j<2;j++){
                                    IODelay(20);
                                    if(!rx.stable() || !port.current() || !other.current() ||
                                       rd32(decoder.va,0)!=Csid::decoderVersion){r.rc=-20;break;}
                                    for(unsigned i=0;i<7;i++){
                                        s.phy[j][i]=rd32(phy.va,common[i]);
                                        s.packet[j][i]=rd32(decoder.va,fields[i]);
                                    }
                                    ++s.samples;
                                }
#if K70_RX_JOIN>=2
                                if(!r.rc && s.samples==2){
                                    auto &t=s.live;
                                    DphyPort<decltype(rx)> io{rx,port,other,phy,decoder};
                                    Dphy::Session<decltype(io)> line{io,t};
                                    for(unsigned i=0;i<7;i++)
                                        if(s.phy[0][i] || s.phy[1][i] || s.packet[0][i]!=s.packet[1][i])t.rc=-20;
#if K70_RX_JOIN>=5
                                    auto powered=[&](Identity &sensor)->int{
                                        return lock.during([&]()->int{
                                            port.imager=other.imager=&sensor;
                                            rx.sourced=true;
                                            auto record=[&](unsigned pass){
                                                if(pass>=WakeLog::Phases || !rx.stable() || !port.current() || !other.current())return false;
                                                for(unsigned j=0;j<Rx::IrqWords;j++){
                                                    s.status[pass][j]=io.read(Rx::Status+4*j);
                                                    if(s.status[pass][j]>255 || io.read(0x102c+4*j))return false;
                                                }
                                                s.observations|=1u<<pass;
                                                return true;
                                            };
                                            if(!record(0))t.rc=-26;
                                            for(auto v:s.status[0])if(v!=255)t.rc=-27;
#endif
                                    if(!t.rc)t.rc=line.start();
                                    if(!t.rc && !line.live())t.rc=-21;
#if K70_RX_JOIN==3
                                    if(!t.rc && line.live() && !session.left){
                                        session.rc=lock.outside([&](){
                                            session.left=1;
                                            return slot2Standby(w,bus,set);
                                        });
                                        session.reentered=lock.ready();
                                        if(session.rc || !line.live())t.rc=-22;
                                    }else if(!t.rc)t.rc=-23;
#elif K70_RX_JOIN>=4
#if K70_RX_JOIN>=5
                                    if(!t.rc && !record(1))t.rc=-28;
#endif
                                    if(!t.rc && line.live()){
                                        auto &f=s.filter;
                                        HeaderIo<decltype(io)> backend{io,maps};
                                        Packet::HeaderPort<decltype(backend)> hp{backend};
                                        Packet::Filter<decltype(hp)> filter{hp,f};
                                        f.rc=filter.start();
#if K70_RX_JOIN==6
                                        if(!f.rc && f.step==3 && f.verified && record(4)){
                                            unsigned grant=0;
                                            PE_parse_boot_argn("csil",&grant,sizeof grant);
                                            OpticalPort<decltype(hp),Receiver::Joint<decltype(pair),true>> capture{
                                                sensor,lock,hp,rx,s.exposure,grant,timeUs()+250000};
                                            opticalTrial(capture);
                                            if(!record(5) || s.exposure.rc || s.exposure.close)t.rc=-31;
                                        }else t.rc=-32;
                                        f.close=filter.stop(s.exposure.attempt!=0);
#else
                                        f.close=filter.stop();
#endif
#if defined(K70_RX_BIND)
                                        if(!filter.released())t.rc=-24;
                                        else if(!line.live())t.rc=-43;
#if !defined(K70_RX_PATH)
                                        else if(!held.sample(poolEpoch))t.rc=-40;
                                        else if(!filter.released() || !line.live())t.rc=-44;
#endif
#else
                                        if(f.rc || f.close || !line.live())t.rc=-24;
#endif
#if defined(K70_RX_PATH)
                                        if(!t.rc && filter.released()){
                                            PoweredWindow poweredPath{bus,held,sensor,&backend,
                                                [](void *p){return static_cast<decltype(backend)*>(p)->valid();}};
                                            CsidWindow portView{maps.wrapper,maps.front,decoder,poweredPath};
                                            standbyPathRc=portView.sample();
                                            if(standbyPathRc || !hp.shut() || !line.live())t.rc=-41;
                                        }else if(!t.rc)t.rc=-42;
#endif
                                    }else if(!t.rc)t.rc=-25;
#endif
#if K70_RX_JOIN>=5
                                    if(!t.rc && !record(2))t.rc=-29;
#endif
                                    t.close=line.stop();
#if K70_RX_JOIN>=5
                                            if(!record(3) && !t.close)t.close=-30;
                                            rx.sourced=false;
                                            port.imager=other.imager=nullptr;
                                            return t.close || t.rc?-10:0;
                                        });
                                    };
                                    if(!t.rc && !session.left){
                                        session.rc=lock.outside([&](){
                                            session.left=1;
                                            return slot2Standby(w,bus,set,powered);
                                        });
                                        session.reentered=lock.ready();
                                        if(session.rc || !session.reentered || !rx.stable())r.rc=-23;
                                    }else r.rc=-24;
#endif
                                    if(t.close || t.rc)r.rc=-21;
                                }
#endif
                            }
                            r.close=rx.stop();
                            if(r.close || rx.claims || rx.selected){s.close=clocks.close=-42;return -22;}
                            if(r.rc)s.pair.rc=-11;
                        }
#endif
                    }
                    s.pair.close=pair.stop();
                    if(s.pair.close || pair.timerLive || pair.coreLive){
                        s.close=clocks.close=-39;return -15;
                    }
                    if(s.pair.rc)rc=-16;
                }
                s.fast.close=high.stop();
                if(s.fast.close || high.owned || high.rooted || high.gates || !port.parked()){
                    s.close=clocks.close=-40;return -17;
                }
                if(s.fast.rc)rc=-18;
            }else rc=-19;
            s.second.close=aux.stop();
            if(s.second.close || aux.owned || !port.parked()){
                s.close=clocks.close=-41;return -20;
            }
            if(!src.stable())rc=-21;
        }
#endif
        s.pll.close=src.stop();
        if(s.pll.close || src.owned || !port.parked()){
            // Do not collapse a domain with unresolved consumers.
            s.close=clocks.close=-35;return -6;
        }
        if(s.pll.rc)rc=-7;
    }
#endif
#if defined(K70_RX_BIND)
        return rc;
    };
    if(!rc)rc=mappedReceive(w,bus,lock,appsWindow,receive);
    if(!lock.ready() || boundReport.abandon || s.close){
        if(!s.close)s.close=clocks.close=-98;
        return -98;
    }
#endif
    s.shutdown=1;
    clocks.close=set.close();
    if(!clocks.close && !unchangedGates(w))clocks.close=-34;
    s.close=clocks.close;
    if(!mediaOwner() && !rc)rc=-8;
    return rc;
}
#if defined(K70_RX_JOIN)
// Publish only after all clock ownership and rollback checks have finished.
// A later m6 request is read-only and cannot start a second transaction.
static WakeLog receiverReceipt;
static unsigned receiverState;
#if defined(K70_RX_PM)
struct MediaPort {
    using Handle=qcom_iris_core*;
    template<class F> int locked(F f){
        if(!QcomIrisDeviceReady())return -10;
        auto l=QcomIrisDeviceLock();
        if(!l)return -11;
        IOLockLock(l);
        const int rc=f(QcomIrisDeviceCore());
        IOLockUnlock(l);
        return rc;
    }
    bool ready(Handle h){return h->state==QcomIrisCoreInit;}
    bool ack(){return mediaOwner();}
    uint64_t now(){return timeUs()/1000;}
    unsigned delay(){return QCOM_IRIS_AUTOSUSPEND_MS;}
    int get(Handle h){return qcom_iris_core_get(h);}
    void put(Handle h){qcom_iris_core_put(h);}
    void pause(unsigned ms){IOSleep(ms);}
};
static MediaRef::Report mediaRef;
#endif
static void printReceiver(const WakeLog &s){
#if defined(K70_RX_PM)
    const auto &ref=mediaRef;
    printf("[k70-imx-ownerref] rc=%d close=%d got=%u put=%u users=%u,%u,%u,%u start=%llu due=%llu finish=%llu wait=%u crossed=%u frames=0\n",
        ref.rc,ref.close,ref.got,ref.put,ref.before,ref.active,ref.ending,ref.after,
        ref.start,ref.due,ref.finish,ref.waitMs,ref.crossed);
#endif
#if defined(K70_RX_BIND)
    if(s.shutdown || s.close)showClock();
    printBound();
#if defined(K70_RX_PATH)
    showCsid();
#endif
#endif
#else
static void qualifyWake(Watch &w,const Supply::Monitor &post){
    WakeLog s={};
    s.rc=verifyWake(w,post,s);
    if(s.shutdown || s.close)showClock();
#endif
    const auto &p=s.parking;
    printf("[k70-imx-wake] stage=%u rc=%d close=%d ctrl=%d ack=0x%x passes=0x%x checks=%u scans=%u off=0x%x cmd=0x%x cfg=0x%x shutdown=%u suspends=%d resumes=%d frames=0\n",
        K70_SUPPLY_STAGE,s.rc,s.close,s.control,s.confirmed,s.mask,s.checks,p.scans,p.off,p.command,p.cfg,s.shutdown,
#if defined(K70_RX_JOIN)
        s.suspended,s.resumed);
#else
        native_video_stats[8],native_video_stats[9]);
#endif
#if K70_SUPPLY_STAGE>=6
    const auto &v=s.pll;
    printf("[k70-imx-phasepll] id=%u stage=%u rc=%d close=%d before=0x%x reset=%u calibrated=0x%x lock=0x%x us=%u post=0x%x op=%u user=0x%x attempts=%u edited=%u restored=%u end=0x%x,0x%x,0x%x failed=0x%x actual=0x%x\n",
        (wakeSource?3u:0u),v.stage,v.rc,v.close,v.before,v.resetConfirmed,v.calibrated,v.locked,v.lockedUs,
        v.post,v.op,v.user,v.attempts,v.changed,v.restored,v.last,v.lastOp,v.lastUser,v.fail,v.value);
#if K70_SUPPLY_STAGE==8
    const auto &u=s.timer;
    printf("[k70-imx-timer] phase=%u rc=%d close=%d root=%u gate=%u cfg=0x%x cmd=0x%x on=0x%x off=0x%x final=0x%x end=0x%x restored=%u frames=0\n",
        u.phase,u.rc,u.close,u.rooted,u.opened,u.cfg,u.command,u.active,u.stopped,u.final,u.ended,u.restored);
#elif K70_SUPPLY_STAGE==9 || K70_SUPPLY_STAGE==10 || K70_SUPPLY_STAGE==11
    const auto &h=s.fast;
#if K70_SUPPLY_STAGE==11
    const auto &q=s.second;
    printf("[k70-imx-auxpll] id=3 stage=%u rc=%d close=%d calibrated=%u locked=%u us=%u post=0x%x op=%u user=0x%x edited=%u restored=%u end=0x%x,0x%x,0x%x failed=0x%x\n",
        q.stage,q.rc,q.close,q.calibrated,q.locked,q.lockedUs,q.post,q.op,q.user,q.changed,q.restored,q.last,q.lastOp,q.lastUser,q.fail);
    const auto &p2=s.pair;
#if defined(K70_RX_JOIN)
    const auto &rx=s.rx;
    printf("[k70-imx-rxjoin] step=%u rc=%d close=%d take=%u active=%u checks=%u back=%u first=0x%x after=0x%x cfg=0x%x final=0x%x on=0x%x,0x%x off=0x%x,0x%x samples=%u frames=0\n",
        rx.step,rx.rc,rx.close,rx.attempt,rx.active,rx.checks,rx.unwound,rx.first,rx.after,rx.selected,rx.retired,
        rx.on[0],rx.on[1],rx.off[0],rx.off[1],s.samples);
    for(unsigned j=0;j<s.samples;j++){
        auto a=s.phy[j],b=s.packet[j];
        printf("[k70-imx-rxbase] pass=%u common=0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x packet=0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x\n",
            j,a[0],a[1],a[2],a[3],a[4],a[5],a[6],b[0],b[1],b[2],b[3],b[4],b[5],b[6]);
    }
#if K70_RX_JOIN>=2
#if defined(K70_RX_IMAGER)
    showStandby();
#endif
#if K70_RX_JOIN>=5
    for(unsigned j=0;j<WakeLog::Phases;j++)if(s.observations&(1u<<j)){
        auto a=s.status[j];
        printf("[k70-imx-laneirq] pass=%u val=0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x,0x%x\n",
            j,a[0],a[1],a[2],a[3],a[4],a[5],a[6],a[7],a[8],a[9],a[10]);
    }
#endif
#if K70_RX_JOIN>=4
    showFilter(s.filter);
#if K70_RX_JOIN==6
    showOptical(s.exposure);
#endif
#endif
    const auto &t=s.live;
    printf("[k70-imx-dphy] step=%u rc=%d close=%d ctrl=%u lanes=%u checked=%u waits=%u release=%u stable=%u reset=%u restored=%u cleared=%u dirty=%u frames=0\n",
        t.step,t.rc,t.close,t.commands,t.lanes,t.checked,t.waited,t.released,t.stable,t.reset,t.restored,t.cleared,t.dirty);
    printf("[k70-imx-dphyst] seen=0x%x,0x%x first=0x%x,0x%x last=0x%x,0x%x fault=%u addr=0x%x old=0x%x wanted=0x%x got=0x%x\n",
        t.first,t.after,t.hot[0],t.hot[1],t.quiet[0],t.quiet[1],unsigned(t.fault!=0),t.fault?t.fault-1:0,t.before,t.want,t.got);
#endif
#endif
#if defined(K70_RX_JOIN)
    printf("[k70-imx-rxproof] profile=%u step=%u result=%d close=%d samples=%u restored=0x%x frames=0\n",
        K70_RX_JOIN,s.rx.step,s.rx.rc,s.rx.close,s.samples,s.rx.unwound);
#endif
    printf("[k70-imx-dualclock] step=%u rc=%d close=%d checks=%u shutdown=%u frames=0\n",
        p2.steps,p2.rc,p2.close,p2.verified,p2.shutdown);
    for(unsigned i=0;i<2;i++){
        const auto &a=i?p2.core:p2.timer;
        printf("[k70-imx-together] i=%u phase=%u rc=%d close=%d root=%u gate=%u cfg=0x%x cmd=0x%x on=0x%x off=0x%x final=0x%x end=0x%x restored=%u\n",
               i,a.phase,a.rc,a.close,a.rooted,a.opened,a.cfg,a.command,a.active,a.stopped,a.final,a.ended,a.restored);
    }
#endif
#if K70_SUPPLY_STAGE==10
    const auto &d=s.decoder;
    printf("[k70-imx-coreclk] phase=%u rc=%d close=%d root=%u gate=%u cfg=0x%x cmd=0x%x on=0x%x off=0x%x final=0x%x end=0x%x restored=%u frames=0\n",
        d.phase,d.rc,d.close,d.rooted,d.opened,d.cfg,d.command,d.active,d.stopped,d.final,d.ended,d.restored);
    printf("[k70-imx-ifeparent] step=%u rc=%d close=%d start=%u stop=%u cfg=0x%x,0x%x,0x%x gates=0x%x,0x%x,0x%x off=0x%x,0x%x,0x%x fail=0x%x value=0x%x frames=0\n",
#else
    printf("[k70-imx-ifehigh] step=%u rc=%d close=%d start=%u stop=%u cfg=0x%x,0x%x,0x%x gates=0x%x,0x%x,0x%x off=0x%x,0x%x,0x%x fail=0x%x value=0x%x frames=0\n",
#endif
        h.step,h.rc,h.close,unsigned(h.on),unsigned(h.off),h.rootBefore,h.rootOn,h.rootAfter,
        h.gate[0],h.gate[1],h.gate[2],h.closed[0],h.closed[1],h.closed[2],h.fail,h.value);
    printf("[k70-imx-ifepower] orig=0x%x,0x%x live=0x%x,0x%x final=0x%x,0x%x reads=%u frames=0\n",
        h.orig[0],h.orig[1],h.active[0],h.active[1],h.end[0],h.end[1],unsigned(h.sampled));
#endif
#endif
}
#if defined(K70_RX_JOIN)
static void replayReceiver(){
    if(__atomic_load_n(&receiverState,__ATOMIC_ACQUIRE)==2)printReceiver(receiverReceipt);
}
static void qualifyWake(Watch &w,const Supply::Monitor &post){
    unsigned cold=0;
    if(!__atomic_compare_exchange_n(&receiverState,&cold,1,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return;
    auto &s=receiverReceipt;
#if defined(K70_RX_PM)
    // Do not enter Iris with the Apps SMMU lock held. All SMMU and
    // receiver lock objects are local to verifyWake().
    MediaPort owner;
    MediaRef::Hold<MediaPort> power{owner,mediaRef};
    mediaRef.rc=power.take();
    s.rc=mediaRef.rc?-100:verifyWake(w,post,s);
#else
    s.rc=verifyWake(w,post,s);
#endif
#if defined(K70_RX_BIND)
#if defined(K70_RX_CAPTURE)
    if(flight.staged){
        flight.retire=retireImages(s.shutdown && !s.close && standbyRailsIdle());
        if(flight.retire){
            pool.retain=true;
            if(!s.rc)s.rc=-104;
        }
    }else if(flight.entries || flight.writer){
        pool.retain=true;
        if(!s.rc)s.rc=-105;
    }
#endif
    if(releaseReceivePool() && !s.rc)s.rc=-99;
#endif
#if defined(K70_RX_PM)
    if(!s.rc && (s.close || !s.shutdown ||
#if defined(K70_RX_BIND)
                !boundReport.detached ||
#endif
                !standbyRailsIdle() ||
                !power.cover()))s.rc=-101;
    if(mediaRef.got)mediaRef.close=power.drop();
    if(!s.rc && (mediaRef.close || !mediaRef.crossed || !mediaRef.put))s.rc=-102;
#endif
    s.suspended=native_video_stats[8];
    s.resumed=native_video_stats[9];
#if !defined(K70_RX_BIND)
    if(s.shutdown || s.close)showClock();
#endif
    printReceiver(s);
    __atomic_store_n(&receiverState,2,__ATOMIC_RELEASE);
}
#endif
