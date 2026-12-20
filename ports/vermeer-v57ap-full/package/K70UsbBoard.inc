// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included after the XDCI board classes. Never take the host role or request
// power negotiation. VBUS comes from the K70 battery service, including disconnect.
#include <IOKit/pwr_mgt/IOPM.h>
#include <libkern/c++/OSString.h>
extern "C" bool k70_usb_return_armed(void);
static int k70Vbus = -1;
static unsigned dmaReady;
extern "C" bool k70_usb_dma_fault(void) {
    if (!__atomic_load_n(&dmaReady,__ATOMIC_ACQUIRE)) return false;
    return !K70Usb::contextReady(gSmmu.va[(gSmmuPages+gSmmuBank)*1024+kCbFsr/4],0);
}
extern "C" void qcom_dwc3_vbus(int online) {
    if (online!=0 && online!=1) return;
    const int old=__atomic_exchange_n(&k70Vbus,online,__ATOMIC_ACQ_REL);
    if (old!=online) printf("[k70-d6] pmic_online=%d previous=%d\n",online,old);
}
static int readVbus() { return __atomic_load_n(&k70Vbus,__ATOMIC_ACQUIRE); }
// The controller has the lifetime of this timed boot. Capture service presence,
// never descriptors, memory addresses, identifiers, or USB payloads.
static QcomDwc3Xdci *k70RunningController;
static bool k70Published(const char *name) {
    OSDictionary *match=IOService::serviceMatching(name);
    if (!match) return false;
    IOService *found=IOService::copyMatchingService(match);
    match->release();
    if (!found) return false;
    found->release();
    return true;
}
// These are independent observations. A live process or a catalogue entry
// must never be reported as a connection or an accepted install request.
#include <IOKit/IOCatalogue.h>
#include <libkern/c++/OSOrderedSet.h>
extern "C" {
    struct proc;
    const char *proc_name_address(void *);
    typedef int (*K70USBProcFn)(struct proc *,void *);
    void proc_iterate(unsigned,K70USBProcFn,void *,K70USBProcFn,void *);
}
static int k70UsbProcess(struct proc *p,void *ctx) {
    const char *n=proc_name_address(p);
    auto &bits=*static_cast<unsigned *>(ctx);
    if (n && !strcmp(n,"configd")) bits|=1u<<16;
    if (n && !strcmp(n,"lockdownd")) bits|=1u<<17;
    if (n && !strcmp(n,"installd")) bits|=1u<<18;
    if (n && !strcmp(n,"SpringBoard")) bits|=1u<<19;
    return 0; // PROC_RETURNED
}
static bool k70UsbText(OSObject *obj,const char *want) {
    OSString *s=OSDynamicCast(OSString,obj);
    return s && s->isEqualTo(want);
}
static unsigned k70UsbObservations(QcomDwc3Xdci *controller) {
    unsigned bits=0;
    proc_iterate(1u,k70UsbProcess,&bits,nullptr,nullptr);
    if (k70Published("IOPMrootDomain")) bits|=1u<<14;
    if (gIOPowerPlane) bits|=1u<<15;
    if (!controller) return bits;
    if (controller->getBusyState()) bits|=1u<<20;
    if (controller->isInactive()) bits|=1u<<21;
    if (controller->isOpen()) bits|=1u<<22;
    if (IOService *provider=controller->getProvider()) {
        if (gIOPowerPlane && provider->inPlane(gIOPowerPlane)) bits|=1u<<23;
    }
    if (OSIterator *it=controller->getClientIterator()) {
        while (OSObject *o=it->getNextObject()) {
            bits|=1u<<24;
            if (o->metaCast("IOUSBDeviceConfigurator")) bits|=1u<<25;
            if (o->metaCast("IOUSBDeviceInterface")) bits|=1u<<26;
            if (o->metaCast("IOUserClient")) bits|=1u<<27;
        }
        it->release();
    }
    SInt32 generation=0;
    if (gIOCatalogue) {
        OSOrderedSet *set=gIOCatalogue->findDrivers(controller,&generation);
        if (set) {
            bits|=1u<<28;
            OSObject *config=controller->copyProperty("ConfigurationType");
            for (unsigned i=0;i<set->getCount();++i) {
                auto *props=OSDynamicCast(OSDictionary,set->getObject(i));
                if (!props || !k70UsbText(props->getObject("IOClass"),"IOUSBDeviceConfigurator")) continue;
                bits|=1u<<29;
                auto *match=OSDynamicCast(OSDictionary,props->getObject("IOPropertyMatch"));
                if (config && match && match->getObject("ConfigurationType") &&
                    config->isEqualTo(match->getObject("ConfigurationType"))) bits|=1u<<30;
            }
            OSSafeReleaseNULL(config);
            set->release();
        }
    }
    return bits;
}
static unsigned k70SampleReady;
#ifdef K70_D6_PMIC_FIRST
static unsigned k70CableStopped;
static void followCable(void *,wait_result_t);
extern "C" void k70_usb_probe_finished() {
    if (!__atomic_load_n(&k70RunningController,__ATOMIC_ACQUIRE))
        __atomic_store_n(&k70CableStopped,1u,__ATOMIC_RELEASE);
}
#endif
extern "C" bool k70_usb_wait_for_services() {
    K70Usb::ServiceWindow window;
    stage(15);
#ifdef K70_D6_PMIC_FIRST
    // Physical cable publication follows the PMIC even during service startup.
    // This is the only follower for this boot. No controller is reachable yet.
    thread_t t=nullptr;
    if (!k70_usb_return_armed() ||
        kernel_thread_start(followCable,nullptr,&t)!=KERN_SUCCESS) {stage(-17);return false;}
    thread_deallocate(t);
    printf("[k70-d6] PMIC observer before enumeration\n");
#endif
#ifdef K70_D6_SECOND_SAMPLE
    constexpr unsigned requiredSnapshots=2, maxWait=153;
    printf("[k70-d6] wait for second snapshot before enumerating\n");
#else
    constexpr unsigned requiredSnapshots=1, maxWait=83;
#endif
    for (unsigned second=0;second<maxWait && k70_usb_return_armed();++second) {
        IOSleep(1000);
#ifdef K70_D6_PMIC_FIRST
        if (__atomic_load_n(&k70CableStopped,__ATOMIC_ACQUIRE)) return false;
#endif
        if (!K70Usb::sampleWindowReady(__atomic_load_n(&k70SampleReady,__ATOMIC_ACQUIRE),requiredSnapshots)) continue;
        unsigned services=0;
        proc_iterate(1u,k70UsbProcess,&services,nullptr,nullptr);
        if (window.observe(true,readVbus(),services)) {
            stage(16);
            return true;
        }
    }
    stage(-20);
    return false;
}
extern "C" void k70_usb_sample(uint32_t *out,unsigned n) {
    if (!out || n!=10) return;
    out[0]=(uint32_t)readVbus();
    out[1]=(k70Published("QcomDwc3Xdci")?1u:0u) |
           (k70Published("IOUSBDeviceController")?2u:0u) |
           (k70Published("IOUSBDeviceInterface")?4u:0u) |
           (k70Published("AppleUSBDeviceMux")?8u:0u) |
           (IOService::getResourceService()->getProperty("AppleUSBCableType")?16u:0u);
    auto *controller=__atomic_load_n(&k70RunningController,__ATOMIC_ACQUIRE);
    out[1]|=k70UsbObservations(controller);
    __atomic_add_fetch(&k70SampleReady,1u,__ATOMIC_RELEASE);
    if (!controller) return;
    if (controller->getProperty("ConfigurationType")) out[1]|=32u;
    if (controller->getProperty("ConfigurationDescriptor")) out[1]|=64u;
    if (controller->k70PMReady()) out[1]|=128u;
    if (gIOPowerPlane && controller->inPlane(gIOPowerPlane)) out[1]|=256u;
    if (k70Published("IOUSBDeviceConfigurator")) out[1]|=512u;
    OSObject *type=controller->copyProperty("ConfigurationType");
    OSString *name=OSDynamicCast(OSString,type);
    if (name && name->isEqualTo("standardMuxOnly")) out[1]|=1024u;
    if (name && name->isEqualTo("standardBringup")) out[1]|=8192u;
    OSSafeReleaseNULL(type);
    if (controller->getProperty("IOPowerManagement")) out[1]|=2048u;
    if (controller->getProperty("DeviceDescription")) out[1]|=4096u;
    out[2]=(uint32_t)controller->getPowerState();
    Region clocks={},core={};
    if (!mapRegion(clocks,kGcc+0x39000,0x1000)) return;
    const auto *c=clocks.va;
    const bool active=(c[1]>>31) && !((c[6]|c[0x88/4]|c[0x8c/4])>>31);
    clocks.map->release();
    if (!active || !mapRegion(core,kAppleWindow,0x1000)) return;
    const auto *r=core.va;
    if (r[0x120/4]==0x33313130 && ((r[0x110/4]>>12)&3)==2) {
        out[3]=1;
        out[4]=r[0x704/4]>>30;
        out[5]=r[0x70c/4]&0x407fffu;
        out[6]=(r[0x700/4]&0x3f8u)!=0;
        out[7]=r[0x720/4];
        out[8]=r[0x40c/4]&0xffffu;
        out[9]=r[0x408/4]&0x8000ffffu;
    }
    core.map->release();
}
static void followCable(void *arg,wait_result_t) {
    auto *controller=static_cast<QcomDwc3Xdci *>(arg);
#ifdef K70_D6_PMIC_FIRST
    struct Stopped {
        ~Stopped() { __atomic_store_n(&k70CableStopped,1u,__ATOMIC_RELEASE); }
    } notify;
#endif
    auto *resources=IOService::getResourceService();
    K70Usb::CableRequests requests;
    OSString *published=nullptr;
    int resourceOnline=0;
    auto clearOwnProperty=[&]() {
        if (!published) return;
        OSObject *current=resources->copyProperty("AppleUSBCableType");
        if (current==published) resources->removeProperty("AppleUSBCableType");
        OSSafeReleaseNULL(current);
        OSSafeReleaseNULL(published);
    };
    while (k70_usb_return_armed() && !k70_usb_dma_fault()) {
#ifdef K70_D6_PMIC_FIRST
        if (__atomic_load_n(&k70CableStopped,__ATOMIC_ACQUIRE)) break;
#endif
        const int online=readVbus();
        if (K70Usb::changeCable(resourceOnline,online)) {
            if (!online) clearOwnProperty();
            else {
                OSObject *existing=resources->copyProperty("AppleUSBCableType");
                if (existing) {
                    const OSString *name=OSDynamicCast(OSString,existing);
                    const bool matches=name && name->isEqualTo("USBHost");
                    existing->release();
                    if (!matches) { stage(-19);return; }
                } else {
                    published=OSString::withCString("USBHost");
                    if (!published) {stage(-19); return;}
                    // setProperty alone does not notify IOKit resource matches.
                    // Announce only the actual transition reported by the PMIC.
                    if (readVbus()!=1) {OSSafeReleaseNULL(published);IOSleep(100);continue;}
                    IOService::publishResource("AppleUSBCableType",published);
                    OSObject *current=resources->copyProperty("AppleUSBCableType");
                    bool ours=current==published;
                    OSSafeReleaseNULL(current);
                    if (!ours) {
                        OSSafeReleaseNULL(published); stage(-19);return;
                    }
                }
            }
            resourceOnline=online;
        }
        if (online!=readVbus()) {
            if (online==1) {clearOwnProperty();resourceOnline=0;}
            IOSleep(100);
            continue;
        }
#ifdef K70_D6_PMIC_FIRST
        if (!controller) controller=__atomic_load_n(&k70RunningController,__ATOMIC_ACQUIRE);
#endif
        if (K70Usb::canNotifyController(controller!=nullptr,online,readVbus()) && requests.shouldRequest(online)) {
            const IOReturn r=controller->cable(online!=0);
            native_usb_stats[20]=(uint32_t)r;
            requests.result(r==kIOReturnSuccess,r==kIOPMNotYetInitialized);
            native_usb_stats[35]=requests.counters();
            if (requests.stopped) {clearOwnProperty(); stage(-18); return;}
            // Request acceptance does not imply that the bus has started.
            stage(r==kIOReturnSuccess?14:13);
        }
        IOSleep(100);
    }
    clearOwnProperty();
}
// The late CDC variant can observe the controller at exactly the native probe
// point. It never writes to the controller, context bank, PHY, port role or IRQ.
extern "C" void k70_usb_observe_handoff(void) {
    Region clocks={},core={};
    if (!mapRegion(clocks,kGcc+0x39000,0x1000)) { printf("[k70-d6] no clocks map\n"); return; }
    const auto *c=clocks.va;
    const unsigned p=c[1],m=c[6],cfg=c[0x88/4],a=c[0x8c/4];
    clocks.map->release();
    const bool clocksOn=(p>>31) && !((m|cfg|a)>>31);
    printf("[k70-d6] observe vbus=%d clocks=%u\n",readVbus(),clocksOn);
    if (clocksOn && mapRegion(core,kAppleWindow,0x1000)) {
        auto *r=core.va;
        const unsigned id=r[0x120/4],gctl=r[0x110/4],dctl=r[0x704/4],dsts=r[0x70c/4];
        const bool ready=K70Usb::initialized(p,m,cfg,a,id,gctl,dctl,dsts);
        printf("[k70-d6] handoff=0x%x mode=%u run=%u reset=%u halted=%u gate=%u\n",
            id,(gctl>>12)&3u,dctl>>31,(dctl>>30)&1u,(dsts>>22)&1u,ready);
        core.map->release();
    }
    const bool ok=smmuIdentity(true);
    OSSafeReleaseNULL(gSmmu.map);
    gSmmu.va=nullptr;
    printf("[k70-d6] dma_inspect=%u vbus=%d policy_only=1\n",ok,readVbus());
}
extern "C" bool qcom_dwc3_bring_up(void) {
    // Preserve the known-good handoff from the K70 loader. Do not replay the
    // reference board's RPMh rail votes or manipulate GPIOs, the PHY or the retimer.
    stage(1);
    // The PMIC service may still be waiting for ADSP. Only the PHY handoff
    // is required here. followCable waits for an actual online notification
    // for this entire boot and suppresses duplicate attach calls.
    printf("[k70-d6] preparing before cable notification vbus=%d\n",readVbus());
    Region clocks={}, core={};
    if (!mapRegion(clocks,kGcc+0x39000,0x1000)) {stage(-3);return false;}
    const auto *c=clocks.va;
    const unsigned power=c[1],master=c[6],cfg=c[0x88/4],aggre=c[0x8c/4];
    clocks.map->release();
    if (!(power>>31) || ((master|cfg|aggre)>>31)) {stage(-3);return false;}
    if (!mapRegion(core,kAppleWindow,0x1000)) {stage(-4);return false;}
    const auto *r=core.va;
    const uint32_t id=r[0x120/4];
    native_usb_stats[1]=id;
    bool valid=K70Usb::initialized(power,master,cfg,aggre,id,r[0x110/4],r[0x704/4],r[0x70c/4]);
    core.map->release();
    if (!valid) {stage(-4);return false;}
    if (!mapRegion(gScratch,kQscratch&~0xfffull,0x1000)) {stage(-5);return false;}
    gScratch.va+=(kQscratch&0xfff)/4;
    if (!smmuIdentity()) {stage(-6);return false;}
    __atomic_store_n(&dmaReady,1u,__ATOMIC_RELEASE);
    stage(9);
    return true;
}
extern "C" void qcom_dwc3_publish(void) {
    QcomDwc3Nub *nub=OSTypeAlloc(QcomDwc3Nub);
    IOService *platform=IOService::getPlatform();
    if (!nub || !platform || !nub->init()) { OSSafeReleaseNULL(nub); stage(-12); return; }
    IODeviceMemory *range=IODeviceMemory::withRange(kAppleWindow,0x1000);
    OSArray *ranges=range? OSArray::withObjects((const OSObject **)&range,1):nullptr;
    OSSafeReleaseNULL(range);
    if (!ranges) { nub->release(); stage(-12); return; }
    nub->setDeviceMemory(ranges);
    ranges->release();
    nub->setName("usb-drd0");
#ifdef K70_D6_SYSTEM_CONFIGURATOR
    // This exact family personality and the OS profile both name AppleUSBMux
    // as the only interface. The system still owns the descriptors and pairing.
    char zero=0,configuration[]="standardBringup";
#else
    char zero=0,configuration[]="standardMuxOnly";
#endif
    if (!nub->setProperty("bus-number",&zero,1) ||
        !nub->setProperty("configuration-string",configuration,sizeof(configuration)) ||
        !nub->setProperty("u1-init-disable",true) || !nub->setProperty("u2-init-disable",true) ||
        !nub->attach(platform)) { nub->release(); stage(-13); return; }
    nub->registerService();
    stage(10);
    auto *controller=OSTypeAlloc(QcomDwc3Xdci);
    if (!controller || !controller->init()) { OSSafeReleaseNULL(controller); stage(-14); return; }
    if (!controller->attach(nub)) {controller->release(); stage(-15); return;}
    if (!controller->start(nub)) {stage(-16);return;}
    native_usb_stats[19]=1;
    QcomDwc3Nub::route(nub);
#ifdef K70_D6_PMIC_FIRST
    if (__atomic_load_n(&k70CableStopped,__ATOMIC_ACQUIRE)) {stage(-19);return;}
    stage(12);
    __atomic_store_n(&k70RunningController,controller,__ATOMIC_RELEASE);
#else
    __atomic_store_n(&k70RunningController,controller,__ATOMIC_RELEASE);
    thread_t t=nullptr;
    if (kernel_thread_start(followCable,controller,&t)!=KERN_SUCCESS) {stage(-17);return;}
    thread_deallocate(t);
    stage(12);
#endif
}
