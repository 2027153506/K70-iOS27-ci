// SPDX-License-Identifier: BSD-2-Clause-Patent
// Unlinked until the real-frame and calibration checks on the target have passed.
// Single serial camera worker. No file, still capture or permission side effects.
#pragma once
#include "K70Imx355Surface.h"
#include <CoreGraphics/CGImage.h>
namespace K70Imx {
class Delivery;
class Packet final {
    friend class Delivery;
    CMSampleBufferRef sample=nullptr;
    CGImageRef photo=nullptr;
    CFUUIDRef session=nullptr;
    Completed actual={};
    FrameStats measured={};
    bool still=false;
public:
    Packet()=default;
    ~Packet(){release();}
    Packet(const Packet&)=delete;
    Packet& operator=(const Packet&)=delete;
    // Read-only borrowed reference. An asynchronous renderer must retain it.
    CMSampleBufferRef preview()const{return sample;}
    CFUUIDRef sessionTag()const{return session;}
    const FrameStats &statistics()const{return measured;}
    const Completed &source()const{return actual;}
    bool selected()const{return still;}
    void release();
};
struct Trigger {
    unsigned epoch=0;
    uint64_t tick=0;
    bool arm(unsigned gen,uint64_t press,uint64_t last,int32_t hz){
        if(!gen || epoch || !press || press<last || hz<=0 || press>INT64_MAX-uint64_t(hz)*2)return false;
        epoch=gen;tick=press;
        return true;
    }
    // A previous preview cannot become a still. SOF must occur after
    // this button event, on this same clock and within two seconds.
    bool accept(const Completed &f,int32_t hz){
        if(!epoch)return false;
        if(!ordered(f) || epoch!=f.epoch || hz<=0 || f.times.dma>tick+uint64_t(hz)*2){
            *this={};return false;
        }
        if(f.times.sof<=tick)return false;
        *this={};return true;
    }
};
class Delivery final {
    SurfaceSession surface={};
    CVPixelBufferPoolRef pool=nullptr;
    CFDictionaryRef cap=nullptr;
    CMVideoFormatDescriptionRef format=nullptr;
    CFUUIDRef session=nullptr;
    Trigger button;
    uint64_t stillTick=0;
    unsigned presented=0;
    bool prepare(CVPixelBufferRef image,CMTime pts,CMSampleBufferRef &out);
public:
    Delivery()=default;
    Delivery(const Delivery&)=delete;
    Delivery &operator=(const Delivery&)=delete;
    ~Delivery(){close();}
    bool open(unsigned epoch,int32_t ticksPerSecond,const Calibration &approved);
    void close();
    bool shutter(unsigned epoch,uint64_t buttonTicks);
    bool pending()const{return button.epoch!=0 || stillTick!=0;}
    void cancel();
    unsigned delivered()const{return presented;}
    PixelError receive(const RawView &raw,Scratch &work,Packet &out);
    // Same open session and one consumption per explicit shutter action.
    // The caller must already have the user's permission to add a photo.
    // Use after the completion callback has surrendered the RAW slot, never
    // on the interrupt path. Returns a retained JPEG, or null on failure.
    CFDataRef copySelectedJpeg(Packet &packet);
};
}
