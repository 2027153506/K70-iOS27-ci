// SPDX-License-Identifier: BSD-2-Clause-Patent
#define __STDC_WANT_LIB_EXT1__ 1
#include "K70Imx355Surface.h"
#include <string.h>
namespace K70Imx {
bool SurfaceSession::open(unsigned gen,int32_t rate,const Calibration &cal) {
    if(live || !gen || gen<=epoch || rate<=0 || !cal.valid())return false;
    epoch=gen;lastSequence=0;lastDma=0;ticksPerSecond=rate;calibration=cal;
    live=true;
    return true;
}
PixelError SurfaceSession::copy(const RawView &src,CVPixelBufferPoolRef pool,Scratch &scratch,
                                CVPixelBufferRef &image,CMTime &pts,FrameStats &stats,
                                CFDictionaryRef allocation) {
    if(image)return PixelError::Output; // do not overwrite an unreleased reference
    pts=kCMTimeInvalid;
    stats={};
    const Completed v=src.event;
    if(!live || !pool || !src.data)return PixelError::NotReady;
    if(v.epoch!=epoch || !ordered(v) || lastSequence==UINT32_MAX || v.sequence!=lastSequence+1 ||
       v.times.sof<=lastDma || v.times.dma>INT64_MAX) {
        stop();return PixelError::Sequence;
    }
    if(!src.held())return PixelError::Recycled;
    // Consume this sequence even on allocation failure, but never return an
    // old image. A caller that needs 30 consecutive frames restarts its count.
    lastSequence=v.sequence;lastDma=v.times.dma;
    if(src.length!=Bytes || src.stride!=Stride)return PixelError::Shape;
    CVPixelBufferRef target=nullptr;
    const CVReturn rc=CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(kCFAllocatorDefault,pool,allocation,&target);
    if(rc!=kCVReturnSuccess || !target) {
        if(target)CVPixelBufferRelease(target);
        return PixelError::Output;
    }
    PixelError result=PixelError::Format;
    FrameStats local={};
    if(CVPixelBufferGetPixelFormatType(target)==kCVPixelFormatType_32BGRA &&
       !CVPixelBufferIsPlanar(target) && CVPixelBufferGetIOSurface(target) &&
       CVPixelBufferGetWidth(target)==calibration.width() &&
       CVPixelBufferGetHeight(target)==calibration.height()) {
        result=PixelError::Output;
        if(CVPixelBufferLockBaseAddress(target,0)==kCVReturnSuccess) {
            Target dst={static_cast<uint8_t*>(CVPixelBufferGetBaseAddress(target)),
                CVPixelBufferGetDataSize(target),CVPixelBufferGetBytesPerRow(target),
                calibration.width(),calibration.height()};
            result=convert(src,calibration,dst,scratch,local);
            // Clear temporary colour values, never store or log RAW content.
            memset_s(&scratch,sizeof scratch,0,sizeof scratch);
            if(result==PixelError::Success) {
                const size_t rowBytes=size_t(dst.width)*4;
                // Clear row padding and unused tail allocation, including
                // page rounding, before passing the surface to a consumer.
                if(dst.stride>rowBytes)for(unsigned y=0;y<dst.height;y++)
                    memset(dst.data+size_t(y)*dst.stride+rowBytes,0,dst.stride-rowBytes);
                const size_t n=dst.stride*dst.height;
                if(n<dst.length)memset(dst.data+n,0,dst.length-n);
            }
            if(CVPixelBufferUnlockBaseAddress(target,0)!=kCVReturnSuccess)result=PixelError::Output;
        }
    }
    if(result!=PixelError::Success) {
        CVPixelBufferRelease(target);
        return result;
    }
    if(!src.held()){
        CVPixelBufferRelease(target);
        return PixelError::Recycled;
    }
    pts=CMTimeMake(int64_t(v.times.sof),ticksPerSecond);
    image=target;stats=local;
    return PixelError::Success;
}
}
