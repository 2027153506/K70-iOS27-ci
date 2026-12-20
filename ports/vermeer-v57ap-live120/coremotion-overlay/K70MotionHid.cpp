// SPDX-License-Identifier: BSD-2-Clause-Patent
// One IOHIDDevice per valid physical stream. Ordinary sensor reports only.
// No keyboard/digitizer usages, pre-generated reports or special client access.
#include <IOKit/hid/IOHIDDevice.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSString.h>
#include "K70MotionReport.h"
#if defined(K70_MOTION_FEATURE)
#if !defined(K70_MOTION_INTERVAL)
#error A sensor feature needs the acknowledged physical configuration.
#endif
#include "K70MotionFeature.h"
#if defined(K70_MOTION_CURRENT)
#include <kern/clock.h>
#include "K70MotionCurrent.h"
#endif
#endif
static_assert(sizeof(IOHIDDevice)==208,"24A446 sensor provider");
static IOService *provider;
extern "C" uint32_t k70_qrtr_epoch(void);
class K70MotionHid : public IOHIDDevice {
    OSDeclareDefaultStructors(K70MotionHid)
    IOWorkLoop *loop=nullptr;
    unsigned index=0;
    unsigned active=0;
#if defined(K70_MOTION_INTERVAL)
    uint32_t configuredUs=0;
#endif
#if defined(K70_MOTION_FEATURE)
    K70Motion::Period period;
    unsigned sampled=0,requested=0;
#if defined(K70_MOTION_CURRENT)
    K70Motion::Current currentReport;
    unsigned reads=0;
    static uint64_t monotonicUs(){
        uint64_t ns=0;
        absolutetime_to_nanoseconds(mach_absolute_time(),&ns);
        return ns/1000;
    }
    IOReturn readInput(IOMemoryDescriptor *mem,IOOptionBits options){
        if(!mem || !K70Motion::Period::slotEnabled(index) || (options&0xff) ||
           mem->getLength()!=sizeof(K70Motion::Payload))return kIOReturnUnsupported;
        const unsigned epoch=k70_qrtr_epoch();
        if(!__atomic_load_n(&active,__ATOMIC_ACQUIRE) || !epoch)return kIOReturnOffline;
        const unsigned us=period.current(index,epoch,0,sizeof(uint32_t));
        const auto sampleUs=monotonicUs();
        K70Motion::Current::Sample snapshot{};
        if(!currentReport.copy(index,epoch,0,mem->getLength(),us,sampleUs,snapshot))return kIOReturnNotReady;
        if(mem->writeBytes(0,&snapshot.raw,sizeof snapshot.raw)!=sizeof snapshot.raw)return kIOReturnBadArgument;
        if(epoch!=k70_qrtr_epoch() || !__atomic_load_n(&active,__ATOMIC_ACQUIRE) ||
           !currentReport.valid(snapshot,index,epoch,period.current(index,epoch,0,sizeof(uint32_t)),monotonicUs()))
            return kIOReturnNotReady;
        const unsigned n=__atomic_add_fetch(&reads,1u,__ATOMIC_RELAXED);
        if(n<=8 || !(n%256))printf("[k70-input-read] epoch=%u slot=%u n=%u sensor=%llu version=%u age_us=%u\n",
            epoch,index,n,(unsigned long long)snapshot.sensor,snapshot.stamp,unsigned(sampleUs-snapshot.arrival));
        return kIOReturnSuccess;
    }
#endif
    IOReturn feature(IOMemoryDescriptor *mem,IOHIDReportType type,IOOptionBits options,bool put){
        if(!mem || type!=kIOHIDReportTypeFeature || (options&255))return kIOReturnUnsupported;
        const unsigned epoch=k70_qrtr_epoch();
        const uint32_t us=period.current(index,epoch,options&255,mem->getLength());
        if(!us)return kIOReturnNotReady;
        uint32_t value=0;
        if(put){
            if(mem->readBytes(0,&value,sizeof value)!=sizeof value)return kIOReturnBadArgument;
        }else if(mem->writeBytes(0,&us,sizeof us)!=sizeof us)return kIOReturnBadArgument;
        if(epoch!=k70_qrtr_epoch() || period.current(index,epoch,0,sizeof us)!=us)return kIOReturnOffline;
        const bool accepted=!put || us==value;
        unsigned *first=put?&requested:&sampled;
        if(!__atomic_exchange_n(first,1u,__ATOMIC_ACQ_REL))
            printf("[k70-rate-io] epoch=%u slot=%u write=%u current_us=%u requested_us=%u accepted=%u\n",
                epoch,index,unsigned(put),us,value,unsigned(accepted));
        // A different request requires an SSC reconfiguration and acknowledgement.
        return accepted?kIOReturnSuccess:kIOReturnUnsupported;
    }
#endif
public:
    void selectSlot(unsigned i){index=i;}
#if defined(K70_MOTION_FEATURE)
    using IOHIDDevice::getReport;
    using IOHIDDevice::setReport;
    IOReturn getReport(IOMemoryDescriptor *mem,IOHIDReportType type,IOOptionBits options) override{
#if defined(K70_MOTION_CURRENT)
        if(type==kIOHIDReportTypeInput)return readInput(mem,options);
#endif
        return feature(mem,type,options,false);
    }
    IOReturn setReport(IOMemoryDescriptor *mem,IOHIDReportType type,IOOptionBits options) override{
        return feature(mem,type,options,true);
    }
    bool paced(unsigned epoch,uint32_t us,bool initial=false){
        if((!initial && !__atomic_load_n(&active,__ATOMIC_ACQUIRE)) ||
           epoch!=k70_qrtr_epoch() || !configure(us))return false;
        if(!K70Motion::Period::slotEnabled(index))return !us;
        if(!period.publish(index,epoch,us))return false;
        if(epoch!=k70_qrtr_epoch() || (!initial && !__atomic_load_n(&active,__ATOMIC_ACQUIRE))){
            period.revoke();return false;
        }
        return true;
    }
#endif
#if defined(K70_MOTION_INTERVAL)
    // Called only by the receive worker. Install before IOHIDDevice::start()
    // so the interface can see the value during initial enumeration.
    bool configure(uint32_t usec) {
        if(configuredUs==usec)return true;
        if(!usec || !setProperty("ReportInterval",usec,32))return false;
        configuredUs=usec;
        return true;
    }
#endif
    IOWorkLoop *getWorkLoop() const override {return loop;}
    OSString *newTransportString() const override {return OSString::withCString("SSC");}
    OSString *newProductString() const override {
        return OSString::withCString(index==0?"K70 LSM6DSV Acceleration":
            index==1?"K70 LSM6DSV Angular Velocity":index==2?"K70 TCS3720 Illuminance":
            index==3?"K70 TCS3720 Proximity":index==4?"K70 QMC630x Magnetic Field":
            "K70 LSM6DSV Inclination");
    }
    IOReturn newReportDescriptor(IOMemoryDescriptor **result) const override {
#if defined(K70_MOTION_FEATURE)
        K70Motion::FeatureDescriptor d={};
        if(!result || !d.build(index,period.current(index,k70_qrtr_epoch(),0,4)!=0))return kIOReturnBadArgument;
#else
        K70Motion::Descriptor d={};
        if(!result || !d.build(index))return kIOReturnBadArgument;
#endif
        *result=IOBufferMemoryDescriptor::withBytes(d.data,d.n,kIODirectionNone);
        return *result?kIOReturnSuccess:kIOReturnNoMemory;
    }
    bool start(IOService *parent) override {
        loop=IOWorkLoop::workLoop();
        if(!loop || !setProperty("HIDDefaultBehavior",true) || !setProperty("Built-In",true))return false;
#if defined(K70_MOTION_FAST)
#if !defined(K70_MOTION_FEATURE) || !defined(K70_MOTION_INTERVAL)
#error "Physical, interval-qualified SSC reports required"
#endif
        // The provider is created only after the first encoded SSC
        // sample. Request the OS HID fast path on its two supported XYZ
        // inputs. The matched Apple driver determines which events (if
        // any) it supports and dispatches from the descriptor itself.
        if(index<2 && !setProperty("SupportsIOFastPath",true))return false;
#endif
        if(!IOHIDDevice::start(parent))return false;
        __atomic_store_n(&active,1u,__ATOMIC_RELEASE);
        return true;
    }
    void stop(IOService *parent) override {
        __atomic_store_n(&active,0u,__ATOMIC_RELEASE);
#if defined(K70_MOTION_FEATURE)
        period.revoke();
#if defined(K70_MOTION_CURRENT)
        currentReport.close();
#endif
#endif
        IOHIDDevice::stop(parent);
    }
#if defined(K70_MOTION_CURRENT)
    IOReturn submit(K70Motion::Payload &r,unsigned gen,uint64_t ticks,uint64_t received) {
        if(K70Motion::Period::slotEnabled(index)){
            const unsigned us=period.current(index,gen,0,sizeof(uint32_t));
            if(gen!=k70_qrtr_epoch() || !__atomic_load_n(&active,__ATOMIC_ACQUIRE) ||
               !currentReport.publish(index,gen,us,ticks,received,r))return kIOReturnOffline;
        }
#else
    IOReturn submit(K70Motion::Payload &r,unsigned gen) {
#endif
        if(!__atomic_load_n(&active,__ATOMIC_ACQUIRE) || gen!=k70_qrtr_epoch())return kIOReturnOffline;
        const uint8_t nearField=(uint8_t)r.axis[0];
        const void *bytes=index==3?(const void *)&nearField:(const void *)&r;
        size_t size=index==3?sizeof nearField:(index==2?sizeof r.axis[0]:sizeof r);
        auto mem=IOBufferMemoryDescriptor::withBytes(bytes,size,kIODirectionNone);
        if(!mem)return kIOReturnNoMemory;
        IOReturn rc=handleReport(mem,kIOHIDReportTypeInput,0);
        mem->release();
        return rc;
    }
    void free() override {OSSafeReleaseNULL(loop);IOHIDDevice::free();}
};
OSDefineMetaClassAndStructors(K70MotionHid,IOHIDDevice)
extern "C" void k70_motion_provider(IOService *p) {
    if(!p)return;
    p->retain();
    IOService *none=nullptr;
    if(!__atomic_compare_exchange_n(&provider,&none,p,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))p->release();
}
// Sole caller is the validated SSC receive worker. Initial start is lazy to avoid
// advertising absent sensors. A return code is transport evidence only.
#if defined(K70_MOTION_INTERVAL)
extern "C" int k70_motion_report_configured(unsigned epoch,unsigned slot,uint64_t ticks,const int32_t *v,unsigned count,int32_t rateMilli) {
#else
extern "C" int k70_motion_report(unsigned epoch,unsigned slot,uint64_t ticks,const int32_t *v,unsigned count) {
#endif
    static K70MotionHid *dev[6]={};
    static K70Motion::Stream seq[6]={};
    static unsigned failed=0;
    IOService *p=__atomic_load_n(&provider,__ATOMIC_ACQUIRE);
    if(!p || slot>=6 || (failed&(1u<<slot)) || epoch!=k70_qrtr_epoch())return -19;
#if defined(K70_MOTION_INTERVAL)
    const uint32_t usec=K70Motion::configuredInterval(slot,rateMilli);
    if((slot==0 || slot==1 || slot==5) && !usec)return -22;
#endif
#if defined(K70_MOTION_CURRENT)
    uint64_t receivedNs=0;
    absolutetime_to_nanoseconds(mach_absolute_time(),&receivedNs);
#endif
    K70Motion::Payload data={};
    if(!seq[slot].encode(epoch,slot,ticks,v,count,data))return -22;
    if(epoch!=k70_qrtr_epoch())return -19;
    if(!dev[slot]){
        K70MotionHid *h=new K70MotionHid;
        bool init=h && h->init();
        if(init)h->selectSlot(slot);
        bool attached=init && h->attach(p);
#if defined(K70_MOTION_FEATURE)
        if(!attached || !h->paced(epoch,usec,true) || !h->start(p)){
#elif defined(K70_MOTION_INTERVAL)
        if(!attached || !h->configure(usec) || !h->start(p)){
#else
        if(!attached || !h->start(p)){
#endif
            if(attached)h->detach(p);
            OSSafeReleaseNULL(h);failed|=1u<<slot;return -5;
        }
        dev[slot]=h;
#if defined(K70_MOTION_INTERVAL)
        if(usec)printf("[k70-interval] epoch=%u slot=%u hz_milli=%d configured_us=%u consumer=unconfirmed\n",epoch,slot,rateMilli,usec);
#endif
    }
#if defined(K70_MOTION_FEATURE)
    if(!dev[slot]->paced(epoch,usec))return -5;
#elif defined(K70_MOTION_INTERVAL)
    if(!dev[slot]->configure(usec))return -5;
#endif
#if defined(K70_MOTION_CURRENT)
    return (int)dev[slot]->submit(data,epoch,ticks,receivedNs/1000);
#else
    return (int)dev[slot]->submit(data,epoch);
#endif
}
